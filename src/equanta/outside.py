"""Figures found outside a listing: filings, registries, press, databases.

Claude finds and saves them; Equanta checks, stores, fills and scores them.
A figure never overwrites listing text. It fills a blank or invalid listing
field, goes through the same parser and sanity checks as listing text, and is
labelled and weighted by how far it can be trusted (kind, then age).
Text comes from web pages, so it is cleaned here and escaped wherever shown.
"""

import datetime
import re
from dataclasses import replace
from urllib.parse import urlsplit

from .config import Config, OutsideSettings, Sanity
from .evidence import AMOUNT, MAX_QUOTE, _candidates, _same, check_quotes
from .ingest import parse_row, to_number
from .models import FIELD_NAMES, KINDS, OLD_FIGURE, OUTSIDE_FIELDS, Listing, OutsideFigure
from .portfolio import PortfolioError, checked_link, safe_url
from .research import _one_line

# which kinds each field accepts. Equanta never estimates what a business is worth, and an SDE
# is a reported or derived figure; a benchmark margin times revenue is not one.
ALLOWED_KINDS = {
    "asking_price": ("reported",),
    "revenue": KINDS,
    "sde": ("reported", "derived"),
    "years_in_business": ("reported", "derived", "estimate"),
    "established_year": ("reported", "derived", "estimate"),
}
# listing fields a figure can fill
FILLABLE = ("asking_price", "revenue", "sde", "years_in_business")
KEYS = ("field", "value", "kind", "quote", "source_url", "source_title", "as_of", "note")
STORED_KEYS = KEYS + ("added",)

AS_OF = re.compile(r"[0-9]{4}(-[0-9]{2}-[0-9]{2})?")
DAYS_IN_YEAR = 365.25  # calendar constant, for the age of a figure

AMOUNT_FIELDS = ("asking_price", "revenue", "sde")
# only US dollar figures are accepted for now: a marker for any other currency is refused, never converted
CURRENCY = re.compile(
    r"[€£¥₹₩₽₺₪₫₱฿₦]"
    r"|(?<![A-Za-z])(?:C|A|NZ|HK|S|CA|AU|R)\$"
    r"|\b(?:EUR|GBP|CHF|CAD|AUD|NZD|AED|SAR|INR|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|PLN|CZK|HUF|MXN|BRL|ZAR"
    r"|KRW|TRY|RUB|ILS|THB|IDR|MYR|PHP|TWD|NGN|EGP|QAR|KWD|BHD|OMR)\b"
    r"|\b(?i:euros?|pounds? sterling|yuan|rupees?|dirhams?|yen|riyals?|francs?)\b"
    # short local markers count only right before or after an amount, so "R&D" or a name is never caught
    r"|(?<![A-Za-z])(?:Rs\.?|kr\.?|zł|Rp|RM|Dhs?|SR|QR|KD|BD|Fr\.?|R)(?=\s?\d)"
    r"|(?<=\d)(?:\s?(?:mm|thousand|million|billion|k|m|b))?\s?(?P<after>Rs|kr|zł|Rp|RM|Dhs?|SR|QR|KD|BD|Fr)\b")
# a derived note that names where a margin came from is not arithmetic on reported figures
MARGIN_WORDS = re.compile(r"\b(?:benchmark\w*|industry|averag\w*|typical\w*|median|assum\w*|estimat\w*)\b",
                          re.IGNORECASE)

# personal data is refused: an email address, a phone number, a LinkedIn personal profile
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+", re.ASCII)
PHONE = re.compile(
    r"\+\d[\d ().-]{7,}\d|\(\d{2,4}\)[ .-]?\d{3,4}[ .-]?\d{3,4}|\b\d{3}[-.]\d{3,4}[-.]\d{4}\b", re.ASCII)
PERSONAL_LINK = re.compile(r"linkedin\.com/(in|pub)/", re.IGNORECASE)
PERSONAL = "Not saved: it holds personal data (an email address, phone number or personal profile link)."


def label(field: str) -> str:
    return FIELD_NAMES.get(field, field)


def _date(as_of: str) -> datetime.date:
    # a year alone counts as the last day of that year, the kindest reading for its age
    if len(as_of) == 4:
        return datetime.date(int(as_of), 12, 31)
    return datetime.date.fromisoformat(as_of)


def as_of_ok(as_of: str, sanity: Sanity, today: str) -> bool:
    if not AS_OF.fullmatch(as_of):
        return False
    try:
        d = _date(as_of)
    except ValueError:
        return False
    year = int(as_of[:4])
    return sanity.min_established_year <= year <= datetime.date.fromisoformat(today).year \
        and (len(as_of) == 4 or d <= datetime.date.fromisoformat(today))


def is_stale(as_of: str, today: str, ocfg: OutsideSettings) -> bool:
    age = (datetime.date.fromisoformat(today) - _date(as_of)).days / DAYS_IN_YEAR
    return age > ocfg.stale_years


def counted_kind(kind: str, stale: bool) -> str:
    """The kind a figure counts as: one lower when it is old (benchmark is the bottom)."""
    if not stale:
        return kind
    return KINDS[min(KINDS.index(kind) + 1, len(KINDS) - 1)]


def _personal(*texts: str) -> bool:
    return any(EMAIL.search(t) or PHONE.search(t) or PERSONAL_LINK.search(t) for t in texts)


def _field_issue(field: str, value: str, sanity: Sanity, today: str) -> bool:
    """True if the same parser as listing text would not accept this value for this field."""
    trial = parse_row(0, {field: value}, sanity, today)
    if any(i.field == field for i in trial.issues):
        return True
    return getattr(trial, field) is None


def _check_note(field: str, value: str, quote: str, note: str) -> None:
    """A derived figure is arithmetic on reported figures. The result may be in the note; every other
    number in the note must be in the quote, and the note may not lean on a margin from elsewhere."""
    words = MARGIN_WORDS.search(note)
    if words:
        raise PortfolioError(f"{field}: a derived figure may only use numbers from its quote, not an outside "
                             f"margin or average (\"{words.group(0)}\" in the note). Save it as a benchmark "
                             "or estimate if it is one.")
    known = [abs(c) for c in _candidates("revenue", quote) + _candidates("revenue", value)]
    for m in AMOUNT.finditer(note):
        n = to_number(m.group("num"))
        if n is not None and not any(_same(n, k) for k in known):
            raise PortfolioError(f"{field}: the note's number \"{m.group('num').strip()}\" is not in the quote. "
                                 "A derived figure may only use numbers from its quote.")


def _text(f: dict, key: str, what: str) -> str:
    v = f.get(key, "")
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise PortfolioError(f"an outside figure's {what} must be text")
    return _one_line(v)


def _clean_one(f, cfg: Config, today: str) -> dict:
    o = cfg.outside
    if not isinstance(f, dict):
        raise PortfolioError("each outside figure needs a field, value, kind, quote, source link and as_of")
    unknown = sorted(set(f) - set(KEYS))
    if unknown:
        raise PortfolioError(f"an outside figure has unknown parts: {', '.join(unknown)[:200]}. Use: {', '.join(KEYS)}")
    field = _text(f, "field", "field").lower()
    if field not in OUTSIDE_FIELDS:
        raise PortfolioError(f"outside figure field must be one of: {', '.join(OUTSIDE_FIELDS)}")
    kind = _text(f, "kind", "kind").lower()
    if kind not in KINDS:
        raise PortfolioError(f"outside figure kind must be one of: {', '.join(KINDS)}")
    if kind not in ALLOWED_KINDS[field]:
        extra = " Equanta never estimates what a business is worth." if field == "asking_price" else ""
        raise PortfolioError(f"{field} accepts only {' or '.join(ALLOWED_KINDS[field])} figures, not {kind}.{extra}")
    value, quote, note = _text(f, "value", "value"), _text(f, "quote", "quote"), _text(f, "note", "note")
    if not value:
        raise PortfolioError(f"{field}: the figure has no value")
    if not quote:
        raise PortfolioError(f"{field}: no quote. Give the exact source text the figure came from.")
    if len(quote) > MAX_QUOTE:
        raise PortfolioError(f"{field}: quote too long. Quote only the line the figure is on.")
    if len(note) > o.note_max_chars:
        raise PortfolioError(f"{field}: the note is {len(note)} characters; the limit is "
                             f"{o.note_max_chars} (outside.note_max_chars)")
    if kind == "derived" and not note:
        raise PortfolioError(f"{field}: a derived figure needs a note with its arithmetic, "
                             "e.g. \"revenue 1.8M x reported margin 10% = 180,000\".")
    try:
        url = checked_link(_text(f, "source_url", "source link"))
    except PortfolioError as e:
        raise PortfolioError(f"{field}: {e}") from None
    if not url:
        raise PortfolioError(f"{field}: every figure needs a source link (http or https).")
    title = _text(f, "source_title", "source name") or urlsplit(url).netloc or url
    if len(title) > o.title_max_chars:
        raise PortfolioError(f"{field}: the source name is {len(title)} characters; the limit is "
                             f"{o.title_max_chars} (outside.title_max_chars)")
    as_of = _text(f, "as_of", "as_of")
    if not as_of_ok(as_of, cfg.sanity, today):
        raise PortfolioError(f"{field}: as_of must be the year or date the figure refers to, as YYYY or "
                             f"YYYY-MM-DD, not in the future and not before {cfg.sanity.min_established_year}.")
    if _personal(value, quote, note, title, url):
        raise PortfolioError(f"{field}: " + PERSONAL)
    if field in AMOUNT_FIELDS:
        found = CURRENCY.search(" ".join((value, quote, note)))
        if found:
            raise PortfolioError(f"{field}: only US dollar figures for now; this one is in {found.group("after") or found.group(0)}. "
                                 "Nothing is converted.")
    ch = cfg.companies_house
    link = urlsplit(url)
    if (field in AMOUNT_FIELDS and "$" not in value + quote + note
            and (link.hostname or "").endswith(ch.source_host_suffix) and ch.source_path_marker in link.path):
        # Companies House accounts are in pounds, and a tagged number carries no pound sign in its
        # text, so a figure from there needs an explicit dollar sign to pass
        raise PortfolioError(f"{field}: Companies House accounts are in pounds; only US dollar figures for now. "
                             "Nothing is converted.")
    # the value must be in its quote, the same check listings use. A derived figure is worked out
    # from reported ones, so its result may sit in the note instead.
    problems = check_quotes({field: value}, {field: quote})
    if problems and kind == "derived" and note:
        problems = check_quotes({field: value}, {field: note})
    if problems:
        raise PortfolioError("Not saved. " + " ".join(problems))
    if kind == "derived":
        _check_note(field, value, quote, note)
    if _field_issue(field, value, cfg.sanity, today):
        raise PortfolioError(f"{field}: \"{value[:80]}\" is not a value Equanta can read for this field. "
                             "Copy the number exactly as the source writes it.")
    out = {"field": field, "value": value, "kind": kind, "quote": quote, "source_url": url,
           "source_title": title, "as_of": as_of, "added": today}
    if note:
        out["note"] = note
    return out


def _key(f: dict) -> tuple:
    return (f["field"], f["source_url"], f["as_of"])


def set_outside(data: dict, listing_id: int, figures, today: str, cfg: Config) -> list[dict]:
    """Save outside figures on a listing. A figure with the same field, source and date replaces
    the earlier one; every other saved figure stays. Returns the figures saved."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    if not isinstance(figures, list) or not figures:
        raise PortfolioError("give at least one outside figure")
    if len(figures) > cfg.outside.max_figures:
        raise PortfolioError(f"{len(figures)} figures; the limit is {cfg.outside.max_figures} (outside.max_figures)")
    clean = {}
    for f in figures:
        c = _clean_one(f, cfg, today)
        clean[_key(c)] = c  # the same figure twice in one call: the later wins
    kept = [f for f in entry.get("outside", []) if _key(f) not in clean]
    merged = [*kept, *clean.values()]
    if len(merged) > cfg.outside.max_figures:
        raise PortfolioError(f"that would make {len(merged)} saved figures; the limit is "
                             f"{cfg.outside.max_figures} (outside.max_figures)")
    entry["outside"] = merged
    return list(clean.values())


def clean_saved(figures: list, cfg: Config, today: str) -> None:
    """Hold already-saved figures to the limits new ones meet (used for an uploaded portfolio)."""
    if len(figures) > cfg.outside.max_figures:
        raise PortfolioError("too many outside figures")
    for f in figures:
        _clean_one({k: v for k, v in f.items() if k != "added"}, cfg, today)


def check_outside(obj, where: str = "") -> None:
    """Check the shape of a listing's saved figures. Missing is fine. A saved file may be hand-edited."""
    bad = PortfolioError("portfolio file has unexpected outside figures")
    if not isinstance(obj, list):
        raise bad
    for f in obj:
        if not (
            isinstance(f, dict)
            and set(f) <= set(STORED_KEYS)
            and f.get("field") in OUTSIDE_FIELDS
            and f.get("kind") in KINDS
            and f["kind"] in ALLOWED_KINDS[f["field"]]
            and all(isinstance(f.get(k), str) for k in ("value", "quote", "source_title", "as_of", "added"))
            and isinstance(f.get("note", ""), str)
            and isinstance(f.get("source_url"), str)
            and safe_url(f["source_url"])
            and AS_OF.fullmatch(f["as_of"])
        ):
            raise bad
        try:
            _date(f["as_of"])
        except ValueError:
            raise bad from None


# --- reading them back, and filling blanks ---

def _read(f: dict, today: str, o: OutsideSettings) -> OutsideFigure:
    stale = is_stale(f["as_of"], today, o)
    return OutsideFigure(
        f["field"], f["value"], f["kind"], counted_kind(f["kind"], stale), stale, f["quote"],
        f["source_url"], f["source_title"], f["as_of"], f.get("added", ""), f.get("note", ""))


def _order(fig: OutsideFigure) -> tuple:
    # best counted kind first, then the newest as_of (the caller has put the newest saved first)
    return (KINDS.index(fig.eff_kind), -_date(fig.as_of).toordinal())


def apply(fields: dict[str, str], figures: list[dict], listing: Listing, sanity: Sanity, today: str,
          o: OutsideSettings) -> Listing:
    """The listing with its blank or invalid fields filled from outside figures, parsed the same way
    as listing text. A field the listing filled itself is never touched. Every saved figure is
    attached to the listing, with `used` set on the ones that filled a blank."""
    today = today or datetime.date.today().isoformat()
    figs = [_read(f, today, o) for f in figures]
    figs = [replace(f, unreadable=_field_issue(f.field, f.value, sanity, today)) for f in figs]
    newest_saved = sorted(figs, key=lambda f: f.added, reverse=True)  # the tie-break for _order
    row = dict(fields)
    chosen: dict[str, OutsideFigure] = {}
    for target in FILLABLE:
        if getattr(listing, target) is not None:
            continue  # the listing's own value always wins
        for fig in sorted((f for f in newest_saved if f.target == target and not f.unreadable), key=_order):
            row[fig.field] = fig.value
            chosen[target] = fig
            break
    if chosen:
        listing = parse_row(listing.row, row, sanity, today)
    listing.outside = [replace(f, used=True) if chosen.get(f.target) is f else f for f in figs]
    return listing


CANT_READ = "Can't be read"
CANT_READ_WHY = "Equanta could not read this saved value, so it was not used."
NOT_USED_WHY = "Not used: the listing has its own figure, or a better outside one does."


def why_not_used(fig: OutsideFigure) -> str:
    """Why a figure did not fill a blank, in plain words."""
    return f"{CANT_READ}. {CANT_READ_WHY}" if fig.unreadable else NOT_USED_WHY


# --- plain words for the flags ---

def weak_flag(fig: OutsideFigure) -> str:
    """The red flag for a used estimate or benchmark, e.g. "Revenue is an estimate (ZoomInfo), check it"."""
    article = "an" if fig.eff_kind[0] in "aeiou" else "a"
    old = f", {OLD_FIGURE}" if fig.stale else ""
    return f"{label(fig.target)} is {article} {fig.eff_kind} ({fig.source_title}{old}), check it"


CAPPED_FIELDS = ("asking_price", "revenue", "sde")


def cap_figures(listing: Listing) -> list[OutsideFigure]:
    """Used estimates or benchmarks standing in for the price, revenue or SDE."""
    return [f for f in listing.weak_outside if f.target in CAPPED_FIELDS]
