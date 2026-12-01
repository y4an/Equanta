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

from .config import Config, DossierLimits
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
# lines to ask or check, not claims about the world: a point there needs no label or source
PLAIN_KEYS = ("questions", "gaps")
# how far a point can be trusted, best first
LABELS = ("reported", "derived", "estimate", "benchmark", "assumption")
LABEL_WORDS = {"reported": "Reported", "derived": "Our maths", "estimate": "Estimate",
               "benchmark": "Benchmark", "assumption": "Assumption"}
# a point with one of these labels is our own working: it shows its working instead of a source
NEEDS_NOTE = ("derived", "assumption")

HEADER = "Desk research from public sources. Not verified with the seller."
MEANING_HEADING = "What it means for you"

TOP_KEYS = ("date", "researchers", "brand", "verdict", "sections", "tables")
INPUT_TOP_KEYS = tuple(k for k in TOP_KEYS if k != "date")
VERDICT_KEYS = ("answer", "summary", "price_note", "deciders")
SECTION_PARTS = ("key", "title", "points", "buyer_meaning")
POINT_KEYS = ("text", "label", "sources", "note")
TABLE_KEYS = ("title", "columns", "rows", "sources", "section")
SOURCE_KEYS = ("title", "url")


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
        self.chars += len(s)
        if self.chars > self.limit:
            raise PortfolioError(f"the dossier holds more than {self.limit} characters of text "
                                 "(dossier.max_total_chars)")
        return s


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
        if _personal(url):
            raise PortfolioError(f"{what}: {PERSONAL}")
        title = t.text(s.get("title"), f"{what}: a source title", r.source_title_max_chars,
                       "source_title_max_chars", required=False) or url
        out.append({"title": title, "url": url})
    return out


def _point(p, key: str, cfg: Config, t: _Tally) -> dict:
    d = cfg.dossier
    where = f"a {key} point"
    p = _need_dict(p, where)
    _unknown(p, POINT_KEYS, where)
    text = t.text(p.get("text"), f"{where}'s text", d.point_max_chars, "point_max_chars")
    label = _one_line(str(p.get("label") or "")).lower()
    note = t.text(p.get("note"), f"{where}'s note", d.line_max_chars, "line_max_chars", required=False)
    if not label and key in PLAIN_KEYS:
        return {"text": text, "label": "", "sources": _sources(p.get("sources"), where, cfg, t, required=False),
                **({"note": note} if note else {})}
    if label not in LABELS:
        raise PortfolioError(f"{where} needs a label, one of: {', '.join(LABELS)}")
    if label in NEEDS_NOTE and not note:
        raise PortfolioError(f"{where} is {label}: add a note with the working, "
                             "e.g. \"revenue 33.5m less EBITDA loss 1.7m\".")
    sources = _sources(p.get("sources"), where, cfg, t, required=label not in NEEDS_NOTE)
    out = {"text": text, "label": label, "sources": sources}
    if note:
        out["note"] = note
    return out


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
            "points": [_point(p, key, cfg, t) for p in points],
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
        row = _need_list(row, f"{where}: a row")
        if len(row) != len(cols):
            raise PortfolioError(f"{where}: every row needs {len(cols)} cells, one per column")
        cells.append([t.text(c, f"{where}: a cell", d.cell_max_chars, "cell_max_chars", required=False)
                      for c in row])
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


def clean_saved(saved: dict, cfg: Config) -> None:
    """Hold an already-saved dossier to the limits a new one meets (used for an uploaded portfolio)."""
    clean({k: v for k, v in saved.items() if k != "date"}, cfg)


def check_dossier(obj) -> None:
    """Check the shape of a listing's saved dossier. Missing is fine. A saved file may be hand-edited."""
    if obj == {}:
        return
    bad = PortfolioError("portfolio file has an unexpected dossier")

    def text(v) -> bool:
        return isinstance(v, str)

    def sources_ok(v) -> bool:
        return isinstance(v, list) and all(
            isinstance(s, dict) and text(s.get("title")) and text(s.get("url")) and safe_url(s["url"]) for s in v)

    def point_ok(p, key) -> bool:
        if not (isinstance(p, dict) and text(p.get("text")) and text(p.get("note", "")) and sources_ok(p.get("sources"))):
            return False
        label = p.get("label")
        if label == "":
            return key in PLAIN_KEYS
        return label in LABELS and (label in NEEDS_NOTE or bool(p["sources"]))

    def section_ok(s) -> bool:
        return (isinstance(s, dict) and s.get("key") in SECTION_KEYS and text(s.get("title"))
                and isinstance(s.get("points"), list) and bool(s["points"])
                and all(point_ok(p, s["key"]) for p in s["points"])
                and isinstance(s.get("buyer_meaning"), list) and bool(s["buyer_meaning"])
                and all(text(m) for m in s["buyer_meaning"]))

    def table_ok(tb, keys) -> bool:
        return (isinstance(tb, dict) and text(tb.get("title"))
                and isinstance(tb.get("columns"), list) and bool(tb["columns"]) and all(text(c) for c in tb["columns"])
                and isinstance(tb.get("rows"), list)
                and all(isinstance(r, list) and len(r) == len(tb["columns"]) and all(text(c) for c in r)
                        for r in tb["rows"])
                and sources_ok(tb.get("sources"))
                and tb.get("section", "") in ("", *keys))

    v = obj.get("verdict") if isinstance(obj, dict) else None
    if not (
        isinstance(obj, dict)
        and set(obj) <= set(TOP_KEYS)
        and text(obj.get("date"))
        and isinstance(obj.get("researchers"), int) and not isinstance(obj.get("researchers"), bool)
        and text(obj.get("brand", ""))
        and isinstance(v, dict) and set(v) <= set(VERDICT_KEYS)
        and v.get("answer") in ANSWERS and text(v.get("summary")) and text(v.get("price_note"))
        and isinstance(v.get("deciders"), list) and v["deciders"] and all(text(x) for x in v["deciders"])
        and isinstance(obj.get("sections"), list) and obj["sections"]
        and all(section_ok(s) for s in obj["sections"])
        and isinstance(obj.get("tables", []), list)
    ):
        raise bad
    keys = {s["key"] for s in obj["sections"]}
    if len(keys) != len(obj["sections"]) or not all(table_ok(tb, keys) for tb in obj.get("tables", [])):
        raise bad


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
