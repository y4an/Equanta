"""The buyer's dossier: desk research Claude saves next to a listing.

Claude does the research; Equanta only checks, stores and shows it. A dossier
is display only: it never changes a score, a rank or a red flag (ratings and
outside figures do that, as before). Text comes from web pages, so it is
cleaned here and escaped wherever it is shown.

Shape (what is saved):
  date, researchers, brand (optional)
  verdict:  answer, summary, price_note, deciders
  sections: key, title, points, buyer_meaning
            a point is text, label, sources [{title, url}], note (optional)
  tables:   title, columns, rows, sources, section (optional: where it shows)
"""

import datetime
import functools
import re
from pathlib import Path

from .config import HOME_CURRENCY, Config, ConfigError, load_config
from .outside import PERSONAL, _personal
from .portfolio import PortfolioError, safe_url
from .research import _one_line, check_researchers

ANSWERS = {
    "buy": "Would buy",
    "buy_if": "Would buy, if the conditions hold",
    "turnaround_only": "Only as a turnaround",
    "pass": "Would pass",
}
SECTION_KEYS = ("country", "competitors", "market", "valuation", "risks", "questions", "gaps")
SECTION_TITLES = {
    "country": "Country: tax, law and costs",
    "competitors": "Competitors and growth",
    "market": "Market",
    "valuation": "Valuation and deal",
    "risks": "Risk register",
    "questions": "Questions for the seller",
    "gaps": "Not found or unverified",
}
# lines to ask or check, not claims about the world: a point there needs no label or source,
# unless it holds a number
PLAIN_KEYS = ("questions", "gaps")
# how far a point can be trusted, best first
LABELS = ("reported", "derived", "estimate", "benchmark", "assumption")
LABEL_WORDS = {"reported": "Reported", "derived": "Our maths", "estimate": "Estimate",
               "benchmark": "Benchmark", "assumption": "Assumption"}
# a point with one of these labels is our own working: it shows its working instead of a source
NEEDS_NOTE = ("derived", "assumption")

# what the verdict card is called, so it never reads as Equanta's own advice
DESK_VIEW = "Desk research view"
NOT_ADVICE = "Screening only, not financial advice."
SEE_DOSSIER = "See the buyer's dossier above."
# what a section's points are called, for its toggle ("Show 7 questions"); the rest are findings
POINT_NOUNS = {"questions": ("question", "questions"), "gaps": ("gap", "gaps"), "risks": ("risk", "risks")}
# the section that opens by default: the seller questions are what to do next
OPEN_KEY = "questions"

HEADER = "Desk research from public sources. Not verified with the seller."
MEANING_HEADING = "What it means for you"

TOP_KEYS = ("date", "researchers", "brand", "verdict", "sections", "tables")
INPUT_TOP_KEYS = tuple(k for k in TOP_KEYS if k != "date")
VERDICT_KEYS = ("answer", "summary", "price_note", "deciders")
SECTION_PARTS = ("key", "title", "points", "buyer_meaning")
POINT_KEYS = ("text", "label", "sources", "note")
TABLE_KEYS = ("title", "columns", "rows", "sources", "section")
SOURCE_KEYS = ("title", "url")
ROW_KEYS = ("cells", "label", "sources", "note")
# a number in a question or gap is a claim too, so it needs a label and a source like any other point,
# with two exceptions: a plain year, and the number in a law or rule name ("Prop 65", "Rule 10b-5").
# The year range, the law words and the digit limit are in [dossier].
SCALE = r"(?:%|percent\b|pct\b|thousand\b|million\b|billion\b|mm\b|[kmb]\b)"
NUMBER = re.compile(rf"(?P<cur>[$€£¥]\s?)?(?P<digits>\d+(?:[.,]\d+)*)(?P<unit>\s?{SCALE})?", re.IGNORECASE)
UNIT_NEXT = re.compile(rf"\s?{SCALE}", re.IGNORECASE)
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _unknown(obj: dict, allowed, what: str) -> None:
    extra = sorted(set(obj) - set(allowed))
    if extra:
        raise PortfolioError(f"{what} has unknown parts: {', '.join(map(str, extra))[:200]}. "
                             f"Use: {', '.join(allowed)}")


def _need_dict(v, what: str) -> dict:
    if not isinstance(v, dict):
        raise PortfolioError(f"{what} must be an object")
    return v


def _need_list(v, what: str) -> list:
    if not isinstance(v, list):
        raise PortfolioError(f"{what} must be a list")
    return v


class _Tally:
    """Counts the text of one dossier and turns away personal data."""

    def __init__(self, limit: int):
        self.limit, self.chars = limit, 0

    def text(self, v, what: str, max_chars: int, key: str, *, required: bool = True) -> str:
        if v is None:
            v = ""
        if not isinstance(v, str):
            raise PortfolioError(f"{what} must be text")
        s = _one_line(v)
        if required and not s:
            raise PortfolioError(f"{what} is empty")
        if len(s) > max_chars:
            raise PortfolioError(f"{what} is {len(s)} characters; the limit is {max_chars} (dossier.{key})")
        if _personal(s):
            raise PortfolioError(f"{what}: {PERSONAL}")
        self.add(len(s))
        return s

    def add(self, n: int) -> None:
        self.chars += n
        if self.chars > self.limit:
            raise PortfolioError(f"the dossier holds more than {self.limit} characters of text and links "
                                 "(dossier.max_total_chars)")


def _sources(raw, what: str, cfg: Config, t: _Tally, *, required: bool) -> list[dict]:
    r = cfg.research
    if raw is None:
        raw = []
    raw = _need_list(raw, f"{what}: sources")
    if required and not raw:
        raise PortfolioError(f"{what}: needs at least one source (title and http or https link)")
    if len(raw) > r.max_sources_per_finding:
        raise PortfolioError(f"{what}: {len(raw)} sources; the limit is {r.max_sources_per_finding} "
                             "(research.max_sources_per_finding)")
    out = []
    for s in raw:
        s = _need_dict(s, f"{what}: a source")
        _unknown(s, SOURCE_KEYS, f"{what}: a source")
        url = str(s.get("url", "")).strip()
        if not safe_url(url):
            raise PortfolioError(f"{what}: source link must start with http:// or https:// and have no spaces or < >")
        if len(url) > cfg.dossier.url_max_chars:
            raise PortfolioError(f"{what}: a source link is {len(url)} characters; the limit is "
                                 f"{cfg.dossier.url_max_chars} (dossier.url_max_chars)")
        if _personal(url):
            raise PortfolioError(f"{what}: {PERSONAL}")
        t.add(len(url))
        # no title is saved as no title (a link is not a title); it shows as the link, and counts once
        title = t.text(s.get("title"), f"{what}: a source title", r.source_title_max_chars,
                       "source_title_max_chars", required=False)
        out.append({"title": title, "url": url})
    return out


def _backing(p: dict, where: str, cfg: Config, t: _Tally, *, plain_ok: bool) -> dict:
    """The label, sources and note of a point or a table row. plain_ok: it may have none of them."""
    d = cfg.dossier
    label = _one_line(str(p.get("label") or "")).lower()
    note = t.text(p.get("note"), f"{where}'s note", d.line_max_chars, "line_max_chars", required=False)
    if not label and plain_ok:
        return {"label": "", "sources": _sources(p.get("sources"), where, cfg, t, required=False),
                **({"note": note} if note else {})}
    if label not in LABELS:
        raise PortfolioError(f"{where} needs a label, one of: {', '.join(LABELS)}")
    if label in NEEDS_NOTE and not note:
        raise PortfolioError(f"{where} is {label}: add a note with the working, "
                             "e.g. \"revenue 33.5m less EBITDA loss 1.7m\".")
    out = {"label": label, "sources": _sources(p.get("sources"), where, cfg, t, required=label not in NEEDS_NOTE)}
    if note:
        out["note"] = note
    return out


@functools.lru_cache(maxsize=None)
def _law_pattern(words: tuple, digits: int) -> re.Pattern:
    # a law word (as written, capitalised), then a short number, with at most one dash link and a
    # letter before it ("10b-5")
    num = rf"\d{{1,{digits}}}(?:[a-z](?=-\d))?"
    return re.compile(rf"\b(?:{'|'.join(map(re.escape, words))})\s+{num}(?:-{num})?(?![\d]|[.,]\d)")


MONTHS = ("january february march april may june july august september october november december "
          "jan feb mar apr jun jul aug sep sept oct nov dec").split()
MARKS_AFTER_YEAR = ".,;:?!)"  # a mark right after a year ends it
FOLLOW_WORD = re.compile(r"\s+([A-Za-z]+)(?![A-Za-z0-9/%\-])")
WORD_AFTER = re.compile(r"\s*(%|/|[A-Za-z]+)")


def _unit_follows(text: str, end: int, cfg: Config) -> bool:
    """After a law number: does a unit, a currency word or a currency code come next? ("Rule 5 USD")"""
    m = WORD_AFTER.match(text, end)
    if not m:
        return False
    word = m.group(1)
    fx = cfg.outside.fx
    codes = set(fx.currencies if fx else ()) | {HOME_CURRENCY}
    return (word in ("%", "/") or word.lower() in cfg.dossier.unit_words or word.upper() in codes
            or (len(word) == 3 and word.isupper()))


def _plain_year(text: str, m: re.Match, cfg: Config) -> bool:
    """A year in a question or gap, in a known shape only: straight after a month or a lead word, and
    followed by text end, a mark, or a space and one of the follow words (anything else is an amount)."""
    d = cfg.dossier
    digits = m.group("digits")
    if not (digits.isascii() and digits.isdigit() and len(digits) == len(str(d.year_last))
            and d.year_first <= int(digits) <= d.year_last):
        return False
    if m.group("cur") or m.group("unit"):
        return False
    lead = re.search(r"([A-Za-z]+)\s$", text[:m.start()])  # one space or tab before the year
    if not lead or lead.group(1).lower() not in MONTHS + list(d.year_lead_words):
        return False
    rest = text[m.end():]
    if not rest or rest[0] in MARKS_AFTER_YEAR or not rest.strip():
        return True
    word = FOLLOW_WORD.match(rest)  # a space, then a whole word
    return bool(word) and word.group(1).lower() in d.year_follow_words


def number_needing_label(text: str, cfg: Config) -> str | None:
    """The first number in a question or gap that needs a label and a source, as written; else None."""
    d = cfg.dossier
    # a law or rule name keeps its number, unless a unit, a currency or a percent follows it
    for m in _law_pattern(d.law_words, d.law_number_max_digits).finditer(text):
        if not (UNIT_NEXT.match(text, m.end()) or _unit_follows(text, m.end(), cfg)):
            text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]
    for m in NUMBER.finditer(text):
        if not _plain_year(text, m, cfg):
            return m.group(0)
    return None


def _first_words(text: str, count: int) -> str:
    words = text.split()
    return " ".join(words[:count]) + (" ..." if len(words) > count else "")


def _point(p, key: str, cfg: Config, t: _Tally, n: int) -> dict:
    where = f"a {key} point"
    p = _need_dict(p, where)
    _unknown(p, POINT_KEYS, where)
    text = t.text(p.get("text"), f"{where}'s text", cfg.dossier.point_max_chars, "point_max_chars")
    plain = key in PLAIN_KEYS
    number = number_needing_label(text, cfg) if plain and not p.get("label") else None
    if number:
        first = _first_words(text, cfg.dossier.point_words)
        raise PortfolioError(f'{where} {n} ("{first}") holds a number ("{number}"), so it needs '
                             f"a label ({', '.join(LABELS)}) and a source "
                             "(or, for derived and assumption, a note with the working)")
    return {"text": text, **_backing(p, where, cfg, t, plain_ok=plain)}


def _section(s, cfg: Config, t: _Tally) -> dict:
    d = cfg.dossier
    s = _need_dict(s, "a dossier section")
    _unknown(s, SECTION_PARTS, "a dossier section")
    key = _one_line(str(s.get("key") or "")).lower()
    if key not in SECTION_KEYS:
        raise PortfolioError(f"a section's key must be one of: {', '.join(SECTION_KEYS)}")
    title = t.text(s.get("title"), f"the {key} title", d.cell_max_chars, "cell_max_chars",
                   required=False) or SECTION_TITLES[key]
    points = _need_list(s.get("points"), f"the {key} points")
    if not points:
        raise PortfolioError(f"the {key} section needs at least one point")
    if len(points) > d.max_points_per_section:
        raise PortfolioError(f"the {key} section has {len(points)} points; the limit is "
                             f"{d.max_points_per_section} (dossier.max_points_per_section)")
    meaning = _need_list(s.get("buyer_meaning"), f"the {key} buyer_meaning")
    if not 1 <= len(meaning) <= d.max_meaning_lines:
        raise PortfolioError(f"the {key} section needs 1 to {d.max_meaning_lines} lines of buyer_meaning "
                             "(dossier.max_meaning_lines)")
    return {"key": key, "title": title,
            "points": [_point(p, key, cfg, t, i) for i, p in enumerate(points, 1)],
            "buyer_meaning": [t.text(m, f"a {key} buyer_meaning line", d.line_max_chars, "line_max_chars")
                              for m in meaning]}


def _table(tb, keys: set[str], cfg: Config, t: _Tally) -> dict:
    d = cfg.dossier
    tb = _need_dict(tb, "a dossier table")
    _unknown(tb, TABLE_KEYS, "a dossier table")
    title = t.text(tb.get("title"), "a table title", d.cell_max_chars, "cell_max_chars")
    where = f'the table "{title[:40]}"'
    cols = _need_list(tb.get("columns"), f"{where}: columns")
    if not 1 <= len(cols) <= d.max_columns:
        raise PortfolioError(f"{where} needs 1 to {d.max_columns} columns (dossier.max_columns)")
    rows = _need_list(tb.get("rows"), f"{where}: rows")
    if not 1 <= len(rows) <= d.max_rows_per_table:
        raise PortfolioError(f"{where} needs 1 to {d.max_rows_per_table} rows (dossier.max_rows_per_table)")
    cells = []
    for row in rows:
        row = _need_dict(row, f"{where}: a row")
        _unknown(row, ROW_KEYS, f"{where}: a row")
        row_cells = _need_list(row.get("cells"), f"{where}: a row's cells")
        if len(row_cells) != len(cols):
            raise PortfolioError(f"{where}: every row needs {len(cols)} cells, one per column")
        cells.append({"cells": [t.text(c, f"{where}: a cell", d.cell_max_chars, "cell_max_chars", required=False)
                                for c in row_cells],
                      **_backing(row, f"{where}: a row", cfg, t, plain_ok=False)})
    out = {"title": title,
           "columns": [t.text(c, f"{where}: a column name", d.cell_max_chars, "cell_max_chars") for c in cols],
           "rows": cells, "sources": _sources(tb.get("sources"), where, cfg, t, required=False)}
    section = tb.get("section")
    if section not in (None, ""):
        section = _one_line(str(section)).lower()
        if section not in keys:
            raise PortfolioError(f"{where}: its section must be one of the sections in this dossier "
                                 f"({', '.join(sorted(keys)) or 'none'})")
        out["section"] = section
    return out


def clean(dossier, cfg: Config) -> dict:
    """A new dossier from Claude: cleaned, and held to the config limits. Returns it without a date."""
    d = cfg.dossier
    dossier = _need_dict(dossier, "the dossier")
    _unknown(dossier, INPUT_TOP_KEYS, "the dossier")
    t = _Tally(d.max_total_chars)
    check_researchers(dossier.get("researchers"), cfg.research)
    v = _need_dict(dossier.get("verdict"), "the verdict")
    _unknown(v, VERDICT_KEYS, "the verdict")
    answer = _one_line(str(v.get("answer") or "")).lower()
    if answer not in ANSWERS:
        raise PortfolioError(f"the verdict's answer must be one of: {', '.join(ANSWERS)}")
    deciders = _need_list(v.get("deciders"), "the verdict's deciders")
    if not 1 <= len(deciders) <= d.max_deciders:
        raise PortfolioError(f"the verdict needs 1 to {d.max_deciders} deciders (dossier.max_deciders)")
    verdict = {
        "answer": answer,
        "summary": t.text(v.get("summary"), "the verdict's summary", d.line_max_chars, "line_max_chars"),
        "price_note": t.text(v.get("price_note"), "the verdict's price_note", d.line_max_chars, "line_max_chars"),
        "deciders": [t.text(x, "a decider", d.line_max_chars, "line_max_chars") for x in deciders],
    }
    raw_sections = _need_list(dossier.get("sections"), "the sections")
    if not raw_sections:
        raise PortfolioError("the dossier needs at least one section")
    sections = [_section(s, cfg, t) for s in raw_sections]
    seen = [s["key"] for s in sections]
    if len(seen) != len(set(seen)):
        raise PortfolioError("each section key may be used once")
    sections.sort(key=lambda s: SECTION_KEYS.index(s["key"]))
    raw_tables = dossier.get("tables")
    if raw_tables is None:
        raw_tables = []
    raw_tables = _need_list(raw_tables, "the tables")
    if len(raw_tables) > d.max_tables:
        raise PortfolioError(f"{len(raw_tables)} tables; the limit is {d.max_tables} (dossier.max_tables)")
    tables = [_table(tb, set(seen), cfg, t) for tb in raw_tables]
    out = {"researchers": dossier["researchers"], "verdict": verdict, "sections": sections, "tables": tables}
    brand = t.text(dossier.get("brand"), "the brand", cfg.research.source_title_max_chars,
                   "source_title_max_chars", required=False)
    if brand:
        out["brand"] = brand
    return out


def set_dossier(data: dict, listing_id: int, dossier, today: str, cfg: Config) -> dict:
    """Save a dossier on a listing, replacing the earlier one. Returns what was saved."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    saved = {"date": today, **clean(dossier, cfg)}
    entry["dossier"] = saved
    return saved


def _date_ok(v) -> bool:
    if not (isinstance(v, str) and DATE.fullmatch(v)):  # fromisoformat alone also takes "20261201"
        return False
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def clean_saved(saved: dict, cfg: Config) -> None:
    """Hold an already-saved dossier to the limits a new one meets (used for an uploaded portfolio).
    What is stored is what would have been saved: a dossier that cleaning would change is refused."""
    if not _date_ok(saved.get("date")):
        raise PortfolioError("the dossier's date must be a date like 2026-12-01")
    raw = {k: v for k, v in saved.items() if k != "date"}
    if clean(raw, cfg) != raw:
        raise PortfolioError("the dossier is not in the form Equanta saves it in")


SHIPPED_CONFIG = Path(__file__).resolve().parents[2] / "config.toml"


@functools.lru_cache(maxsize=None)
def _shipped_config() -> Config | None:
    """The shipped config.toml, read once (read only); None when that file can't be read."""
    try:
        return load_config(SHIPPED_CONFIG)
    except (ConfigError, OSError):
        return None


def check_dossier(obj, cfg: Config | None = None) -> None:
    """Check the shape of a listing's saved dossier. Missing is fine. A saved file may be hand-edited,
    so every part is type-checked before it is compared or measured: a wrong type is "unreadable",
    never a crash. An unlabelled question or gap may hold no number that needs a label, so a loaded
    file is held to the save rule with the same config as the save: the active config, else the
    shipped one, else (no config at all) the strictest rule: no digit."""
    if obj == {}:
        return
    cfg = cfg or _shipped_config()
    bad = PortfolioError("portfolio file has an unexpected dossier")

    def text(v) -> bool:
        return isinstance(v, str)

    def one_of(v, allowed) -> bool:
        return isinstance(v, str) and v in allowed

    def full_list(v, each) -> bool:
        return isinstance(v, list) and bool(v) and all(each(x) for x in v)

    def sources_ok(v) -> bool:
        return isinstance(v, list) and all(
            isinstance(s, dict) and text(s.get("title")) and text(s.get("url")) and safe_url(s["url"]) for s in v)

    def backing_ok(p, plain_ok: bool) -> bool:
        # label, sources and note of a point or a row
        if not (text(p.get("note", "")) and sources_ok(p.get("sources"))):
            return False
        label = p.get("label")
        if label == "":
            return plain_ok
        return one_of(label, LABELS) and (bool(p["sources"]) if label not in NEEDS_NOTE else bool(p.get("note")))

    def point_ok(p, key) -> bool:
        if not (isinstance(p, dict) and set(p) <= set(POINT_KEYS) and text(p.get("text"))):
            return False
        # a number needs a label, so only a plain point without one may be unlabelled
        if cfg is None:
            plain_ok = key in PLAIN_KEYS and not re.search(r"\d", p["text"])
        else:
            plain_ok = key in PLAIN_KEYS and number_needing_label(p["text"], cfg) is None
        return backing_ok(p, plain_ok)

    def section_ok(s) -> bool:
        return (isinstance(s, dict) and one_of(s.get("key"), SECTION_KEYS) and text(s.get("title"))
                and full_list(s.get("points"), lambda p: point_ok(p, s["key"]))
                and full_list(s.get("buyer_meaning"), text))

    def table_ok(tb, keys) -> bool:
        if not (isinstance(tb, dict) and text(tb.get("title")) and full_list(tb.get("columns"), text)
                and sources_ok(tb.get("sources")) and isinstance(tb.get("rows"), list)):
            return False
        n = len(tb["columns"])
        return (all(isinstance(r, dict) and set(r) <= set(ROW_KEYS) and isinstance(r.get("cells"), list)
                    and len(r["cells"]) == n and all(text(c) for c in r["cells"]) and backing_ok(r, False)
                    for r in tb["rows"])
                and tb.get("section", "") in ("", *keys))

    if not isinstance(obj, dict):
        raise bad
    v = obj.get("verdict")
    if not (
        set(obj) <= set(TOP_KEYS)
        and _date_ok(obj.get("date"))
        and isinstance(obj.get("researchers"), int) and not isinstance(obj.get("researchers"), bool)
        and text(obj.get("brand", ""))
        and isinstance(v, dict) and set(v) <= set(VERDICT_KEYS)
        and one_of(v.get("answer"), ANSWERS) and text(v.get("summary")) and text(v.get("price_note"))
        and full_list(v.get("deciders"), text)
        and full_list(obj.get("sections"), section_ok)
        and isinstance(obj.get("tables", []), list)
    ):
        raise bad
    keys = {s["key"] for s in obj["sections"]}
    if len(keys) != len(obj["sections"]) or not all(table_ok(tb, keys) for tb in obj.get("tables", [])):
        raise bad


def source_title(source: dict) -> str:
    """What to show for a source: its title, or its link when it was saved without one."""
    return source["title"] or source["url"]


def verdict_link(label: str) -> str:
    """The line that ties the dossier's view to Equanta's own verdict on the page."""
    return f"Equanta's screening verdict above is {label}."


def toggle_text(key: str, n: int) -> str:
    """e.g. "Show 7 questions" or "Show 12 findings"."""
    one, many = POINT_NOUNS.get(key, ("finding", "findings"))
    return f"Show {n} {one if n == 1 else many}"


def ordered_sections(dossier: dict) -> list[dict]:
    return sorted(dossier.get("sections", []), key=lambda s: SECTION_KEYS.index(s["key"]))


def tables_for(dossier: dict, key: str | None) -> list[dict]:
    """The tables shown inside one section; key None gives the ones with no section."""
    return [tb for tb in dossier.get("tables", []) if (tb.get("section") or None) == key]


def summary(dossier: dict) -> tuple[int, int, int]:
    """(points, unique source links, tables) in a dossier."""
    points = [p for s in dossier.get("sections", []) for p in s["points"]]
    urls = {s["url"] for p in points for s in p["sources"]}
    urls |= {s["url"] for tb in dossier.get("tables", []) for s in tb["sources"]}
    return len(points), len(urls), len(dossier.get("tables", []))


def one_line_summary(dossier: dict) -> str:
    """e.g. "7 sections, 52 points, 31 sources, 3 tables"."""
    points, urls, tables = summary(dossier)
    n = len(dossier.get("sections", []))
    parts = [(n, "section"), (points, "point"), (urls, "source"), (tables, "table")]
    return ", ".join(f"{c} {w}{'' if c == 1 else 's'}" for c, w in parts)
