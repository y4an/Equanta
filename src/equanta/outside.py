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

from .config import Config, FxSettings, OutsideSettings, Sanity, rate_text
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
KEYS = ("field", "value", "kind", "quote", "source_url", "source_title", "as_of", "note", "currency", "year")
STORED_KEYS = KEYS + ("added",)

AS_OF = re.compile(r"[0-9]{4}(-[0-9]{2}-[0-9]{2})?")
DAYS_IN_YEAR = 365.25  # calendar constant, for the age of a figure

AMOUNT_FIELDS = ("asking_price", "revenue", "sde")
# a figure in another currency is converted to US dollars from the rates in [fx]; a marker for any
# currency must agree with the currency code the figure states
CURRENCY = re.compile(
    r"[€£¥₹₩₽₺₪₫₱฿₦]"
    r"|(?<![A-Za-z])(?:C|A|NZ|HK|S|CA|AU|R)\$"
    r"|\b(?:EUR|GBP|CHF|CAD|AUD|NZD|AED|SAR|INR|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|PLN|CZK|HUF|MXN|BRL|ZAR"
    r"|KRW|TRY|RUB|ILS|THB|IDR|MYR|PHP|TWD|NGN|EGP|QAR|KWD|BHD|OMR)\b"
    r"|\b(?i:euros?|pounds? sterling|yuan|rupees?|dirhams?|yen|riyals?|francs?)\b"
    # short local markers count only right before or after an amount, so "R&D" or a name is never caught
    r"|(?<![A-Za-z])(?:Rs\.?|kr\.?|zł|Rp|RM|Dhs?|SR|QR|KD|BD|Fr\.?|R)(?=\s?\d)"
    r"|(?<=\d)(?:\s?(?i:mm|thousand|million|billion|k|m|b))?\s?(?P<after>Rs|kr|zł|Rp|RM|Dhs?|SR|QR|KD|BD|Fr)\b")
# a derived note that names where a margin came from is not arithmetic on reported figures
MARGIN_WORDS = re.compile(r"\b(?:benchmark\w*|industry|averag\w*|typical\w*|median|assum\w*|estimat\w*)\b",
                          re.IGNORECASE)

HOME = "USD"  # figures are scored in US dollars
# "$" and "US$" are markers too: a figure stated in euros must not sit beside a dollar amount
# (a bare "$" can be US dollars or another dollar currency; "US$" and "USD" are US dollars only)
DOLLAR = re.compile(r"(?<![A-Za-z])US\$|\bUSD\b|(?<![A-Za-z])\$")
DOLLAR_CODES = frozenset("USD CAD AUD NZD SGD HKD".split())
# Equanta reads plain digits with k, M or B only. For another currency these are refused, never guessed:
# a comma that is not a thousands separator ("33,5M"), a scale word it does not read ("4 crore",
# "2,5 Mrd", "5 Mio"), and a scale letter glued to a code ("MEUR", "TSEK")
DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d)(?!\d{3}(?!\d))")
SCALE_WORD = re.compile(
    r"(?<![A-Za-z])\d[\d.,]*\s?(?i:mio|mrd|mdr|mld|mia|mn|mln|bn|bln|tn|tsd|crores?|cr|lakhs?|lacs?|millionen|"
    r"millones|milliarden|milliards?|miljoner|miljarder|miljard|tusen|trillions?)\.?(?![A-Za-z])")
GLUED_SCALE = re.compile(
    r"(?<![A-Za-z])[TMKBtmkb](?:EUR|GBP|CHF|CAD|AUD|NZD|AED|SAR|INR|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|PLN|CZK|HUF"
    r"|MXN|BRL|ZAR|KRW|TRY|RUB|ILS|THB|IDR|MYR|PHP|TWD|NGN|EGP|QAR|KWD|BHD|OMR|USD)\b")
# a dot followed by exactly three digits is a thousands separator in much of Europe ("125.000 €")
DOT_THOUSANDS = re.compile(r"(?<=\d)\.(?=\d{3}(?!\d))")
# the accounts state their amounts in thousands: "£'000", "000s", "(000)", "in thousands", "in Tausend"
THOUSANDS_HEADER = re.compile(
    r"['’‘`]000|(?<![\d,.])000s?(?![\d,.])|\bin\s+(?:thousands|tausend|milliers|miles|duizend)\b", re.IGNORECASE)
# the word (letters of any script) right after an amount
AFTER_AMOUNT = re.compile(r"\s?([^\W\d_]+)")
CURRENCY_WORDS = frozenset(("pound", "pounds", "sterling"))
FORMAT_HELP = ("Write the amount in the source's own digits with k, M or B, e.g. 33.5M or 1,500,000, "
               "and quote the line that shows it. If the source writes it another way, leave the figure out. "
               "Equanta never guesses a conversion.")
CODE = re.compile(r"[A-Z]{3}")
YEAR = re.compile(r"[0-9]{4}")
# what each marker can mean (a marker such as "kr" or "Rs" is shared by several currencies)
_RUPEE, _DIRHAM, _RIYAL, _FRANC, _KRONA = ("INR PKR LKR NPR", "AED MAD", "SAR QAR OMR YER", "CHF XAF XOF",
                                          "SEK NOK DKK ISK")
MARKERS = {key: frozenset(codes.split()) for keys, codes in (
    ("€ euro euros", "EUR"), ("£ pound sterling|pounds sterling", "GBP"), ("¥", "JPY CNY"), ("₹", "INR"),
    ("₩", "KRW"), ("₽", "RUB"), ("₺", "TRY"), ("₪", "ILS"), ("₫", "VND"), ("₱", "PHP"), ("฿", "THB"),
    ("₦", "NGN"), ("c$ ca$", "CAD"), ("a$ au$", "AUD"), ("nz$", "NZD"), ("hk$", "HKD"), ("s$", "SGD"),
    ("r$", "BRL"), ("yuan rmb", "CNY"), ("yen", "JPY"), ("rupee rupees rs", _RUPEE),
    ("dirham dirhams dh dhs", _DIRHAM), ("riyal riyals", _RIYAL), ("franc francs fr", _FRANC), ("kr", _KRONA),
    ("zł", "PLN"), ("rp", "IDR"), ("rm", "MYR"), ("sr", "SAR"), ("qr", "QAR"), ("kd", "KWD"), ("bd", "BHD"),
    ("r", "ZAR"))
    for key in (keys.replace("pound sterling|pounds sterling", "pound_sterling pounds_sterling").split())}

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


def _marker_codes(m: re.Match) -> frozenset:
    """The currency codes a marker found by CURRENCY can stand for."""
    key = " ".join((m.group("after") or m.group(0)).split()).rstrip(".")
    if CODE.fullmatch(key):
        return frozenset((key,))
    return MARKERS.get(key.lower().replace(" ", "_"), frozenset())


def _markers(*texts: str) -> list[tuple[str, frozenset]]:
    return [(m.group("after") or m.group(0), _marker_codes(m)) for m in CURRENCY.finditer(" ".join(texts))]


def _strip_markers(value: str) -> str:
    """The amount without its currency marker, e.g. "€33.5M" -> "33.5M"; "12m Fr" keeps its "m"."""
    def keep(m: re.Match) -> str:
        return m.group(0)[: m.start("after") - m.start(0)] if m.group("after") else ""
    return " ".join(DOLLAR.sub("", CURRENCY.sub(keep, value)).split())


class Rate:
    """A conversion rate as the source quotes it, and how to show it."""

    def __init__(self, code: str, year: str, fx: FxSettings | None):
        self.problem = ""
        self.usd_per_unit = 0.0
        self.text = self.source = ""
        cur = fx.currencies.get(code) if fx else None
        if cur is None:
            have = ", ".join(sorted(fx.currencies)) if fx else "none"
            self.problem = f"Equanta has no {code} exchange rate in its settings (fx.rates). Supported: {have}."
            return
        quoted = cur.rate(int(year))
        if quoted is None:
            years = ", ".join(str(y) for y in sorted(cur.years))
            self.problem = f"Equanta has no {code} exchange rate for {year} in its settings (fx.rates.{code}). Years it has: {years}."
            return
        self.usd_per_unit = cur.usd_per_unit(quoted)
        written = rate_text(quoted)  # as config writes it, e.g. 1.0820
        self.text = f"{written} USD/{code}" if cur.quote == "usd_per_unit" else f"{written} {code}/USD"
        if cur.peg is None:
            self.source = f"{cur.source} {year} average"
        else:
            self.source = f"{code} peg ({cur.source or 'assumption'})"


SYMBOLS = {"EUR": "€", "GBP": "£"}  # other currencies are shown with their code, e.g. "AED 120M"


def original_amount(code: str, value: str) -> str:
    return f"{SYMBOLS[code]}{value}" if code in SYMBOLS else f"{code} {value}"


def _allowed_after(run: str, code: str, fx: FxSettings | None) -> bool:
    """True if a word right after an amount is a currency word or code (the scales Equanta reads are
    already part of the amount)."""
    return (run.lower().replace(" ", "_") in MARKERS or run.lower() in CURRENCY_WORDS
            or CURRENCY.fullmatch(run) is not None or run == code or bool(fx and run in fx.currencies))


def _check_format(field: str, value: str, quote: str, note: str, code: str, fx: FxSettings | None) -> None:
    """Refuse the number formats of other countries that Equanta would misread."""
    text = " ".join((value, quote, note))
    for m in re.finditer(r"\d[\d.,]*\d|\d", text):
        shown = text[m.start():m.end() + 3].strip()
        if DECIMAL_COMMA.search(m.group(0)):
            raise PortfolioError(f"{field}: \"{shown}\" has a comma that is not a thousands separator, so "
                                 f"Equanta cannot read it safely. {FORMAT_HELP}")
        if DOT_THOUSANDS.search(m.group(0)):
            raise PortfolioError(f"{field}: \"{shown}\" has a dot that may be a thousands separator, not a decimal "
                                 f"point, so Equanta cannot read it safely. {FORMAT_HELP}")
    m = THOUSANDS_HEADER.search(text)
    if m:
        raise PortfolioError(f"{field}: the source states its amounts in thousands (\"{m.group(0).strip()}\"), so the "
                             "number in the quote is not the full amount. Leave the figure out unless the source "
                             "also gives the full amount in plain digits. Equanta never guesses a conversion.")
    m = SCALE_WORD.search(text) or GLUED_SCALE.search(text)
    if m:
        raise PortfolioError(f"{field}: Equanta cannot read the scale in \"{m.group(0).strip()}\". {FORMAT_HELP}")
    # allow-list: after the amount itself only a scale Equanta reads (already part of the amount) or a
    # currency word or code may follow; any other word or script could be a scale it cannot read
    number = to_number(_strip_markers(value))
    if number is None:
        return
    for where in (quote, note):
        for a in AMOUNT.finditer(where):
            n = to_number(a.group("num"))
            if n is None or not _same(abs(n), abs(number)):
                continue
            after = AFTER_AMOUNT.match(where, a.end())
            if after and not _allowed_after(after.group(1), code, fx):
                raise PortfolioError(
                    f"{field}: the amount \"{a.group('num').strip()}\" is followed by \"{after.group(1)}\", which Equanta "
                    f"does not read as a scale or a currency. {FORMAT_HELP} Quote just the amount, "
                    "e.g. \"Revenue €33.5M\".")


def _currency_of(f: dict, field: str, value: str, quote: str, note: str, as_of: str,
                 cfg: Config) -> tuple[str, str, str]:
    """(code, year, value without its marker) for a figure, or ("", "", value) for US dollars.
    Refuses a marker that is not the stated currency, and a currency or year Equanta has no rate for."""
    code = _text(f, "currency", "currency").upper()
    raw_year = f.get("year")
    if isinstance(raw_year, bool) or not isinstance(raw_year, (str, int, type(None))):
        raise PortfolioError(f"{field}: year must be the four-digit year the figure refers to")
    year = _one_line(str(raw_year)) if raw_year is not None else ""
    found = _markers(value, quote, note) if field in AMOUNT_FIELDS else []
    if code in ("", HOME):
        if year:
            raise PortfolioError(f"{field}: year is for a figure in another currency; this one is in US dollars.")
        if found:
            raise PortfolioError(f"{field}: this figure is in {found[0][0].strip()}, not US dollars. Give its "
                                 'currency code and year, e.g. "currency": "EUR", "year": 2024, and Equanta '
                                 "will convert it.")
        return "", "", value
    if not CODE.fullmatch(code):
        raise PortfolioError(f"{field}: currency must be a three-letter code such as EUR, not \"{code[:20]}\".")
    if field not in AMOUNT_FIELDS:
        raise PortfolioError(f"{field}: currency applies only to {', '.join(AMOUNT_FIELDS)}.")
    for marker, codes in found:
        if code not in codes:
            raise PortfolioError(f"{field}: the quote shows \"{marker.strip()}\" but the currency is {code}. "
                                 "State the currency the source uses.")
    for m in DOLLAR.finditer(" ".join((value, quote, note))):
        if code not in (DOLLAR_CODES if m.group(0) == "$" else {HOME}):
            raise PortfolioError(f"{field}: the quote shows \"{m.group(0)}\" but the currency is {code}. A dollar "
                                 f"amount is not a {code} amount. Quote the line that shows the {code} figure, or "
                                 "leave currency and year out if the figure is in US dollars.")
    _check_format(field, value, quote, note, code, cfg.outside.fx)
    if not year:
        raise PortfolioError(f"{field}: a {code} figure needs a year (the calendar year it refers to) so Equanta "
                             "can pick that year's average rate.")
    if not YEAR.fullmatch(year):
        raise PortfolioError(f"{field}: year must be four digits, e.g. 2024.")
    year_n, as_of_year = int(year), int(as_of[:4])
    last = cfg.outside.fx.prior_year_until_month if cfg.outside.fx else 0
    prior_ok = len(as_of) == 10 and int(as_of[5:7]) <= last  # a fiscal year that ended early in as_of's year
    if year_n < cfg.sanity.min_established_year or year_n not in ((as_of_year, as_of_year - 1) if prior_ok
                                                                 else (as_of_year,)):
        which = (f"{as_of_year} or {as_of_year - 1} (a fiscal year that ended early in {as_of_year})" if prior_ok
                 else f"{as_of_year}, the as_of year. The year before is accepted only when as_of is a full date "
                      f"(YYYY-MM-DD) in month 1 to {last}")
        raise PortfolioError(f"{field}: year {year} does not fit as_of {as_of}. The year must be {which}, and "
                             f"not before {cfg.sanity.min_established_year}.")
    rate = Rate(code, year, cfg.outside.fx)
    if rate.problem:
        raise PortfolioError(f"{field}: {rate.problem}")
    return code, year, _strip_markers(value)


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
    if len(url) > o.url_max_chars:
        raise PortfolioError(f"{field}: the source link is {len(url)} characters; the limit is "
                             f"{o.url_max_chars} (outside.url_max_chars)")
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
    code, year, value = _currency_of(f, field, value, quote, note, as_of, cfg)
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
    if code:
        out["currency"], out["year"] = code, year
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


def _saved_currency_ok(f: dict) -> bool:
    # an old figure has neither part and is US dollars; a converted one has both, on an amount field
    cur, year = f.get("currency"), f.get("year")
    if cur is None and year is None:
        return True
    return (isinstance(cur, str) and isinstance(year, str) and CODE.fullmatch(cur) is not None and cur != HOME
            and YEAR.fullmatch(year) is not None and f["field"] in AMOUNT_FIELDS)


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
            and _saved_currency_ok(f)
        ):
            raise bad
        try:
            _date(f["as_of"])
        except ValueError:
            raise bad from None


# --- reading them back, and filling blanks ---

def _read(f: dict, today: str, o: OutsideSettings) -> OutsideFigure:
    stale = is_stale(f["as_of"], today, o)
    kind, fx = f["kind"], {}
    code, year = f.get("currency", ""), f.get("year", "")
    if code:
        # a converted figure is worked out by Equanta, so it is never better than derived
        kind = KINDS[max(KINDS.index(kind), KINDS.index("derived"))]
        rate = Rate(code, year, o.fx)
        amount = to_number(f["value"])
        fx = {"currency": code, "fx_year": year, "amount": original_amount(code, f["value"]),
              "rate_text": rate.text, "rate_source": rate.source, "fx_problem": rate.problem}
        if not rate.problem and amount is not None:
            usd = amount * rate.usd_per_unit  # full precision; only the display is rounded
            fx.update(usd=usd, usd_value=repr(usd))
    return OutsideFigure(
        f["field"], f["value"], kind, counted_kind(kind, stale), stale, f["quote"],
        f["source_url"], f["source_title"], f["as_of"], f.get("added", ""), f.get("note", ""), **fx)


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
    figs = [replace(f, unreadable=bool(f.fx_problem) or _field_issue(f.field, f.parse_value, sanity, today))
            for f in figs]
    newest_saved = sorted(figs, key=lambda f: f.added, reverse=True)  # the tie-break for _order
    row = dict(fields)
    chosen: dict[str, OutsideFigure] = {}
    for target in FILLABLE:
        if getattr(listing, target) is not None:
            continue  # the listing's own value always wins
        for fig in sorted((f for f in newest_saved if f.target == target and not f.unreadable), key=_order):
            row[fig.field] = fig.parse_value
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
    if fig.fx_problem:
        return f"{CANT_READ}. {fig.fx_problem} It was not used."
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
