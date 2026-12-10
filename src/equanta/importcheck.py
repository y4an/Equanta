"""A stricter check for a portfolio uploaded to the online store.

portfolio.validate is kept easy on purpose, because a local file may have
been edited by hand. An upload is data from outside, so it must also use only
keys Equanta writes, hold only finite numbers and safe links, stay inside the
same length limits as everything else, and not repeat a live link.
Messages are fixed text: they never repeat anything from the document.
"""

import datetime
import math

from .config import Config
from .criteria import criteria_to_dict, parse_criteria
from .links import norm_url
from .models import FIELDS, OUTSIDE_FIELDS
from .portfolio import (
    PortfolioError, _addback_row, _one_line, _queue_text, _queue_title, checked_link, clean_due,
    clean_next_action, safe_url,
)
from . import dossier as dossier_mod
from .outside import STORED_KEYS as OUTSIDE_KEYS, clean_saved, filed_link, label as outside_label
from .ratings import RATED_FACTORS, _clean as _clean_rating, _evidence_pool
from .research import DEPTHS, _clean as _clean_findings, check_researchers

# The same limit as the /api/listings/<id> routes: IDs of up to this many digits.
MAX_ID_DIGITS = 18

UNKNOWN_KEY = "The portfolio has data Equanta doesn't use, so it can't be uploaded."
BAD_TEXT = "The portfolio has text that can't be saved (a null character or a broken character)."
NOT_FINITE = "The portfolio has a number that isn't valid."
UNSAFE_LINK = "A listing link isn't a safe http or https link."
ID_TOO_BIG = "A listing ID or next_id is too large."
NEXT_ID = "next_id must be above every listing ID."
DUPLICATE_LINK = "Two listings have the same link."
TOO_LONG_OR_BAD_FIGURE = "An outside figure is not allowed (its source, kind, value or quote, or too many)."
BAD_DOSSIER = "A buyer's dossier is not allowed (its sources, labels, size or text, or personal data)."
BAD_ADDBACKS = "A listing's add-backs are not allowed (a category, a label, too many rows, or text it can't hold)."
BAD_PIPELINE = "A listing's next action, due date or stage history is not allowed (text, a date, or too many entries)."
BAD_CRITERIA = ("What you're looking for is not allowed (a figure that is not a number, not above 0 or too big, "
                "or industries that are too many, too long or not as saved).")
BAD_QUEUE = "A queued page is not allowed (its link, title, text, date or number, or too many pages)."
TOO_LONG = "A note, rating reason, finding or source title is longer than allowed."

# the keys each part of portfolio.json may hold: what portfolio.py, research.py and ratings.py write
TOP_KEYS = {"version", "next_id", "listings", "archived", "profile", "queue"}
LISTING_KEYS = {"id", "added", "source_url", "fields", "quotes", "status", "note", "status_changed",
                "next_action", "next_action_due", "status_history",
                "removed", "history", "gone", "last_checked", "research", "ratings", "outside", "dossier", "addbacks"}
PROFILE_KEYS = {"cash", "criteria"}
QUEUE_KEYS = {"next_id", "items"}
QUEUE_ITEM_KEYS = {"id", "url", "title", "text", "saved_at"}
ADDBACKS_KEYS = {"rows", "as_of", "saved"}
ADDBACK_ROW_KEYS = {"label", "amount", "category"}
HISTORY_KEYS = {"date", "changes", "quotes"}
STAGE_KEYS = {"status", "date"}
RUN_KEYS = {"date", "researchers", "brand", "findings"}
FINDING_KEYS = {"topic", "text", "signal", "sources"}
SOURCE_KEYS = {"title", "url"}
RATING_KEYS = {"score", "reason", "date", "evidence"}


def _only(obj: dict, allowed) -> None:
    if not set(obj) <= set(allowed):
        raise PortfolioError(UNKNOWN_KEY)


def _check_dossier_keys(d: dict) -> None:
    # the keys dossier.py writes, at every level (portfolio.validate has already checked the shape)
    if not d:
        return
    m = dossier_mod
    _only(d, m.TOP_KEYS)
    _only(d["verdict"], m.VERDICT_KEYS)
    for s in d["sections"]:
        _only(s, m.SECTION_PARTS)
        for p in s["points"]:
            _only(p, m.POINT_KEYS)
            for src in p["sources"]:
                _only(src, m.SOURCE_KEYS)
    for tb in d.get("tables", []):
        _only(tb, m.TABLE_KEYS)
        for src in tb["sources"]:
            _only(src, m.SOURCE_KEYS)


def _check_keys(doc: dict) -> None:
    _only(doc, TOP_KEYS)
    _only(doc.get("profile", {}), PROFILE_KEYS)
    _only(doc.get("queue", {}), QUEUE_KEYS)
    for page in doc.get("queue", {}).get("items", []):
        _only(page, QUEUE_ITEM_KEYS)
    for e in doc["listings"] + doc.get("archived", []):
        _only(e, LISTING_KEYS)
        _only(e.get("fields", {}), FIELDS)
        _only(e.get("quotes", {}), FIELDS)
        for h in e.get("status_history", []):
            _only(h, STAGE_KEYS)
        for h in e.get("history", []):
            _only(h, HISTORY_KEYS)
            _only(h.get("changes", {}), FIELDS)
            _only(h.get("quotes", {}), FIELDS)
        _only(e.get("research", {}), DEPTHS)
        for run in e.get("research", {}).values():
            _only(run, RUN_KEYS)
            for f in run.get("findings", []):
                _only(f, FINDING_KEYS)
                for s in f.get("sources", []):
                    _only(s, SOURCE_KEYS)
        for fig in e.get("outside", []):
            _only(fig, OUTSIDE_KEYS)
        _check_dossier_keys(e.get("dossier", {}))
        _only(e.get("addbacks", {}), ADDBACKS_KEYS)
        for row in e.get("addbacks", {}).get("rows", []):
            _only(row, ADDBACK_ROW_KEYS)
        _only(e.get("ratings", {}), RATED_FACTORS)
        for r in e.get("ratings", {}).values():
            _only(r, RATING_KEYS)


def _bad_text(text: str) -> bool:
    if "\x00" in text:
        return True
    try:
        text.encode("utf-8")  # a lone surrogate can't be written
    except UnicodeEncodeError:
        return True
    return False


def _walk(doc: dict):
    # every key and value, without recursion; only known keys are left by now
    stack: list = [doc]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        else:
            yield item


def _check_text(doc: dict) -> None:
    if any(isinstance(x, str) and _bad_text(x) for x in _walk(doc)):
        raise PortfolioError(BAD_TEXT)


def _check_numbers(doc: dict) -> None:
    if any(isinstance(x, float) and not math.isfinite(x) for x in _walk(doc)):  # NaN or infinity
        raise PortfolioError(NOT_FINITE)


def _check_ids(doc: dict) -> None:
    ids = [e["id"] for e in doc["listings"] + doc.get("archived", [])]
    # the last 18-digit number is the top, so an add can never reach a 19-digit ID
    top = 10 ** (MAX_ID_DIGITS - 1)
    if any(i > top for i in ids) or doc["next_id"] > top:
        raise PortfolioError(ID_TOO_BIG)
    if ids and doc["next_id"] <= max(ids):
        raise PortfolioError(NEXT_ID)


def _check_links(doc: dict) -> None:
    seen = set()
    for e in doc["listings"] + doc.get("archived", []):
        url = e.get("source_url", "")
        if url and not safe_url(url):
            raise PortfolioError(UNSAFE_LINK)
    for e in doc["listings"]:
        url = e.get("source_url", "")
        if url:
            key = norm_url(url)
            if key in seen:
                raise PortfolioError(DUPLICATE_LINK)
            seen.add(key)


def _check_lengths(doc: dict, cfg: Config) -> None:
    for e in doc["listings"] + doc.get("archived", []):
        if len(e.get("note", "")) > cfg.note_max_chars:
            raise PortfolioError(TOO_LONG)
        if len(e.get("next_action", "")) > cfg.pipeline.next_action_max_chars:
            raise PortfolioError(TOO_LONG)
        for r in e.get("ratings", {}).values():
            if len(r["reason"]) > cfg.factors.reason_max_chars:
                raise PortfolioError(TOO_LONG)
        for run in e.get("research", {}).values():
            for f in run["findings"]:
                if len(f["text"]) > cfg.research.finding_max_chars:
                    raise PortfolioError(TOO_LONG)
                if any(len(s["title"]) > cfg.research.source_title_max_chars for s in f["sources"]):
                    raise PortfolioError(TOO_LONG)


def _check_saved_limits(doc: dict, cfg: Config) -> None:
    # the limits save_research and save_ratings hold new data to, applied to the whole document
    for e in doc["listings"] + doc.get("archived", []):
        for run in e.get("research", {}).values():
            check_researchers(run["researchers"], cfg.research)
            _clean_findings(run["findings"], cfg.research)
        pool = _evidence_pool(e)
        for name, rating in e.get("ratings", {}).items():
            _clean_rating(name, rating, pool, cfg)


def _bad_figure(entry: dict, n: int, figure, cfg: Config) -> str:
    # names the listing and figure so the user can fix it; only the ID and a known field name are
    # shown, never text from the document
    field = figure.get("field") if isinstance(figure, dict) else None
    what = f"its {outside_label(field)} figure" if field in OUTSIDE_FIELDS else "one of its figures"
    if isinstance(figure, dict) and filed_link(figure.get("source_url"), cfg):
        # a Companies House filed-document link: only Equanta's own code may save a figure from there
        return (f"Listing #{entry['id']}: outside figure {n} ({what}) links to a Companies House filing, and "
                "figures from there are saved only by Equanta's own code, so an uploaded one is not allowed. "
                "Remove it, then upload (UK filed figures stay on the Mac).")
    return (f"Listing #{entry['id']}: outside figure {n} ({what}) is not allowed with the current settings. "
            "If it is in another currency, its quote must show the amount with a currency no other supported "
            "currency shares (e.g. \"Revenue €33.5M\"). Save it again with a fresh quote, or remove it, then upload.")


def _check_outside(doc: dict, cfg: Config) -> None:
    # Refuse the whole upload and name the figure, rather than skip it: a skipped figure would quietly
    # be missing from the online copy. Nothing is changed in the local portfolio.
    today = datetime.date.today().isoformat()
    for e in doc["listings"] + doc.get("archived", []):
        figures = e.get("outside", [])
        if not isinstance(figures, list) or len(figures) > cfg.outside.max_figures:
            raise PortfolioError(TOO_LONG_OR_BAD_FIGURE)
        for n, f in enumerate(figures, 1):
            try:
                clean_saved([f], cfg, today)
            except PortfolioError:
                raise PortfolioError(_bad_figure(e, n, f, cfg)) from None


def _check_dossiers(doc: dict, cfg: Config) -> None:
    for e in doc["listings"] + doc.get("archived", []):
        if e.get("dossier"):
            try:
                dossier_mod.clean_saved(e["dossier"], cfg)
            except PortfolioError:
                raise PortfolioError(BAD_DOSSIER) from None  # fixed text: never repeat the document


def _is_date(text: str) -> bool:
    # a saved date is YYYY-MM-DD, or blank
    if text == "":
        return True
    try:
        return len(text) == 10 and datetime.date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


def _check_addbacks(doc: dict, cfg: Config) -> None:
    # the limits set_addbacks holds new rows to, applied to every saved one (the total against the SDE is
    # not re-checked: the SDE can move after a save, and scoring then leaves the rows unused)
    for e in doc["listings"] + doc.get("archived", []):
        saved = e.get("addbacks", {})
        rows, as_of, when = saved.get("rows", []), saved.get("as_of", ""), saved.get("saved", "")
        try:
            # the cleaners a save uses; a saved row they would change (a line break, a control character,
            # a label too long) is not clean
            clean = [_addback_row(n, r, cfg) for n, r in enumerate(rows, 1)]
            # an amount past the largest figure Equanta believes (sanity.max_scaled_amount) is a typo
            ok = (len(rows) <= cfg.addbacks.max_rows and clean == rows and _one_line(as_of) == as_of
                  and all(r["amount"] <= cfg.sanity.max_scaled_amount for r in rows)
                  and len(as_of) <= cfg.addbacks.max_label_chars and _is_date(when))
        except PortfolioError:
            ok = False
        if not ok:
            raise PortfolioError(BAD_ADDBACKS)


def _check_pipeline(doc: dict, cfg: Config) -> None:
    # the limits set_status holds a new next action, due date and stage history to
    p = cfg.pipeline
    for e in doc["listings"] + doc.get("archived", []):
        action, due = e.get("next_action", ""), e.get("next_action_due", "")
        try:
            ok = (clean_next_action(action, p.next_action_max_chars) == action
                  and clean_due(due, p.due_min_year, p.due_max_year) == due
                  and len(e.get("status_history", [])) <= p.status_history_max)
        except PortfolioError:
            ok = False
        if not ok:
            raise PortfolioError(BAD_PIPELINE)


def _check_queue(doc: dict, cfg: Config) -> None:
    # the limits queue_add holds a new page to, applied to every waiting page; a page it would change
    # (a control character, a line break in the title, text or link too long) is not clean
    q, waiting = cfg.queue, doc.get("queue", {}).get("items", [])
    top = 10 ** (MAX_ID_DIGITS - 1)
    seen = set()
    ok = len(waiting) <= q.items_max and doc.get("queue", {}).get("next_id", 1) <= top
    for page in waiting:
        if not ok:
            break
        url, title, text = page["url"], page.get("title", ""), page["text"]
        try:
            ok = (page["id"] <= top and checked_link(url) == url and len(url) <= q.url_max_chars
                  and _queue_title(title, q.title_max_chars) == title
                  and text != "" and _queue_text(text) == text and len(text) <= q.text_max_chars
                  and _is_date(page.get("saved_at", "")) and norm_url(url) not in seen)
        except PortfolioError:
            ok = False
        seen.add(norm_url(url))
    if not ok:
        raise PortfolioError(BAD_QUEUE)


def _check_criteria(doc: dict, cfg: Config) -> None:
    # what the buyer is looking for must be clean: every figure inside its limits, industries in the form
    # criteria.py saves them (a hand-built or older upload is refused, not repaired)
    raw = doc.get("profile", {}).get("criteria")
    if raw is None:
        return
    try:
        clean = criteria_to_dict(parse_criteria(raw, cfg))
    except ValueError:
        raise PortfolioError(BAD_CRITERIA) from None
    if clean != raw:
        raise PortfolioError(BAD_CRITERIA)


def check_import(doc: dict, cfg: Config) -> dict:
    """Refuse an uploaded portfolio that is not strictly clean. Call after portfolio.validate."""
    _check_keys(doc)
    _check_text(doc)
    _check_numbers(doc)
    _check_ids(doc)
    _check_links(doc)
    _check_lengths(doc, cfg)
    _check_saved_limits(doc, cfg)
    _check_outside(doc, cfg)
    _check_dossiers(doc, cfg)
    _check_addbacks(doc, cfg)
    _check_pipeline(doc, cfg)
    _check_queue(doc, cfg)
    _check_criteria(doc, cfg)
    return doc
