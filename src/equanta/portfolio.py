"""Saved listings (the portfolio), kept in one private JSON file.

We store the raw listing text, never computed numbers. Every read parses
and scores again, so a config change rescores everything.
"""

import contextlib
import datetime
import fcntl
import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from collections.abc import Iterator
from pathlib import Path

from .afford import AddBack
from .changes import MONEY_FIELDS, short
from .criteria import KEYS as CRITERIA_KEYS, Criteria, criteria_to_dict, parse_criteria, read_criteria
from .ingest import parse_row, to_number
from .links import clean_link, same_link
from .models import DILIGENCE_FIELDS, FIELDS, Listing

VERSION = 1
FILE_NAME = "portfolio.json"

# your own stage per listing, in deal order: stored key -> what we show
STATUSES = {
    "new": "New", "contacted": "Contacted", "nda": "Under NDA", "cim": "CIM received",
    "loi": "LOI sent", "diligence": "In diligence", "closed": "Bought", "passed": "Passed",
}
# the stages a deal is still moving through (the dashboard counts these); Bought and Passed are over
ACTIVE_STAGES = ("new", "contacted", "nda", "cim", "loi", "diligence")
# the stages that get the "no deep dive yet" nudge: a buyer past the NDA is deep in a deal
NDA_NUDGE_STAGES = ("nda", "cim", "loi", "diligence")
# other ways to type a stage (besides its key and its label)
STATUS_ALIASES = {"loi": "loi", "bought": "closed", "diligence": "diligence", "cim": "cim", "nda": "nda"}


class PortfolioError(Exception):
    """The portfolio can't be read or the change isn't allowed."""


class DuplicateError(PortfolioError):
    """The listing is already saved."""


# A link we can show safely: http(s), no spaces or angle brackets.
SAFE_URL = re.compile(r"^https?://[^\s<>\x00-\x1f\x7f]+$", re.IGNORECASE)


def safe_url(url: str) -> bool:
    return bool(SAFE_URL.fullmatch(url))


def checked_link(url: str) -> str:
    """The link to save or match: stripped and cleaned of tracking. Refused
    if it isn't a safe http(s) link, as typed and again after cleaning."""
    url = url.strip()
    if not url:
        return ""
    if not safe_url(url) or not safe_url(clean_link(url)):
        raise PortfolioError(
            "source link must start with http:// or https:// and have no spaces or < >"
        )
    return clean_link(url)


DATE_SHAPE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def empty() -> dict:
    return {"version": VERSION, "next_id": 1, "listings": []}


def _is_id(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def _text_map(v) -> bool:
    # field name -> text, using only known field names
    return (
        isinstance(v, dict)
        and set(v) <= set(FIELDS)
        and all(isinstance(x, str) for x in v.values())
    )


def _history_ok(v) -> bool:
    # [{"date": text, "changes": {field: [old text, new text]},
    #   "quotes": {field: old quote}}]; quotes is only on a clear, and optional
    return isinstance(v, list) and all(
        isinstance(h, dict)
        and isinstance(h.get("date"), str)
        and _text_map(h.get("quotes", {}))
        and isinstance(h.get("changes"), dict)
        and set(h["changes"]) <= set(FIELDS)
        and all(
            isinstance(c, list) and len(c) == 2 and all(isinstance(x, str) for x in c)
            for c in h["changes"].values()
        )
        for h in v
    )


def _number_ok(v, top: float) -> bool:
    # a plain finite number above 0 and at most top (a hand-edited file may hold anything)
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v) and 0 < v <= top
    except OverflowError:  # an integer too big for a float
        return False


def _addbacks_ok(v) -> bool:
    # {"rows": [{"label", "amount", "category"}], "as_of": text, "saved": text}
    return (
        isinstance(v, dict)
        and set(v) <= {"rows", "as_of", "saved"}
        and isinstance(v.get("rows"), list)
        and isinstance(v.get("as_of", ""), str)
        and isinstance(v.get("saved", ""), str)
        and all(
            isinstance(r, dict)
            and set(r) == {"label", "amount", "category"}
            and isinstance(r["label"], str)
            and isinstance(r["category"], str)
            and _number_ok(r["amount"], math.inf)
            for r in v["rows"]
        )
    )


def _real_date(v) -> bool:
    # YYYY-MM-DD and a real calendar day
    if not (isinstance(v, str) and DATE_SHAPE.fullmatch(v)):
        return False
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _next_ok(e: dict) -> bool:
    # the next action is text; its due date is blank or a real date
    due = e.get("next_action_due", "")
    return isinstance(e.get("next_action", ""), str) and (due == "" or _real_date(due))


def _stage_history_ok(v) -> bool:
    # [{"status": stage key, "date": YYYY-MM-DD or blank}]
    return isinstance(v, list) and all(
        isinstance(h, dict)
        and set(h) == {"status", "date"}
        and isinstance(h["status"], str)
        and h["status"] in STATUSES
        and (h["date"] == "" or _real_date(h["date"]))
        for h in v
    )


def _profile_ok(v, max_cash: float) -> bool:
    # the criteria only need their shape here; their limits hold when saved and on read (get_criteria)
    return (isinstance(v, dict) and set(v) <= {"cash", "criteria"}
            and ("cash" not in v or _number_ok(v["cash"], max_cash))
            and ("criteria" not in v or (isinstance(v["criteria"], dict) and set(v["criteria"]) <= set(CRITERIA_KEYS))))


def _queue_ok(v) -> bool:
    # {"next_id": n, "items": [{"id", "url", "text", and optional "title", "saved_at"}]}: the shape only.
    # The caps (queue.*) hold when a page is saved, never on read, so a saved queue is always readable.
    if not (isinstance(v, dict) and _is_id(v.get("next_id")) and isinstance(v.get("items"), list)):
        return False
    ids = []
    for item in v["items"]:
        if not (
            isinstance(item, dict)
            and _is_id(item.get("id"))
            and isinstance(item.get("url"), str)
            and isinstance(item.get("text"), str)
            and isinstance(item.get("title", ""), str)
            and isinstance(item.get("saved_at", ""), str)
        ):
            return False
        ids.append(item["id"])
    return len(ids) == len(set(ids)) and (not ids or v["next_id"] > max(ids))


def _check_shape(data, cfg=None) -> None:
    # The file may have been edited by hand; check before trusting it.
    bad = PortfolioError("portfolio file has an unexpected layout")
    if not (
        isinstance(data, dict)
        and data.get("version") == VERSION
        and _is_id(data.get("next_id"))
        and isinstance(data.get("listings"), list)
    ):
        raise bad
    ids = []
    archived = data.get("archived", [])
    if not isinstance(archived, list):
        raise bad
    # with no settings given, the cash is only checked to be a plain positive number
    if not _profile_ok(data.get("profile", {}), cfg.afford.max_cash if cfg is not None else math.inf):
        raise bad
    if "queue" in data and not _queue_ok(data["queue"]):
        raise bad
    for e in data["listings"] + archived:
        if not (
            isinstance(e, dict)
            and _is_id(e.get("id"))
            and _text_map(e.get("fields"))
            and _text_map(e.get("quotes", {}))
            and isinstance(e.get("source_url", ""), str)
            and isinstance(e.get("added", ""), str)
            and isinstance(e.get("status", "new"), str)
            and e.get("status", "new") in STATUSES
            and isinstance(e.get("note", ""), str)
            and isinstance(e.get("status_changed", ""), str)
            and _next_ok(e)
            and _stage_history_ok(e.get("status_history", []))
            and isinstance(e.get("removed", ""), str)
            and _history_ok(e.get("history", []))
            and isinstance(e.get("gone", ""), str)
            and isinstance(e.get("last_checked", ""), str)
            and _addbacks_ok(e.get("addbacks", {"rows": []}))
        ):
            raise bad
        from .research import check_research  # research imports this module

        check_research(e.get("research", {}))
        from .ratings import check_ratings

        check_ratings(e.get("ratings", {}))
        from .outside import check_outside

        check_outside(e.get("outside", []))
        from .dossier import check_dossier

        check_dossier(e.get("dossier", {}), cfg)
        ids.append(e["id"])
    if any(not isinstance(e.get("removed"), str) for e in archived):
        raise bad  # an archived entry must say when it was removed
    if len(ids) != len(set(ids)):
        raise PortfolioError("portfolio file has the same listing ID twice")
    if ids and data["next_id"] <= max(ids):
        raise PortfolioError("portfolio file's next_id is not above every listing ID")


def validate(data: object, cfg=None) -> dict:
    """Check the portfolio layout and return it. Raises PortfolioError. cfg is the active config: a
    saved dossier is held to the same rules as when it was saved (else the shipped config's)."""
    _check_shape(data, cfg)
    return data  # type: ignore[return-value]


def load(path: str | Path, cfg=None) -> dict:
    """Read the portfolio. A missing file is an empty portfolio. cfg: see validate."""
    path = Path(path)
    if not path.exists():
        return empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        # never overwrite a file we can't read; the user may fix it by hand
        raise PortfolioError(f"{path} is not valid JSON ({e}). Fix or move it.") from None
    return validate(data, cfg)


def _make_folder(folder: Path) -> None:
    # A folder we create is private. An existing one is left as it is.
    if not folder.exists():
        folder.mkdir(mode=0o700, parents=True)
        os.chmod(folder, 0o700)  # mkdir's mode is reduced by umask


def is_private(folder: str | Path) -> bool:
    """True if no other user can read or enter the folder."""
    return (Path(folder).stat().st_mode & 0o077) == 0


@contextlib.contextmanager
def locked(folder: str | Path) -> Iterator[None]:
    """Hold an exclusive lock so two runs can't overwrite each other's change."""
    folder = Path(folder)
    _make_folder(folder)
    fd = os.open(folder / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def save(path: str | Path, data: dict) -> None:
    """Write atomically, readable only by you."""
    path = Path(path)
    _make_folder(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".portfolio-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)  # all or nothing
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _same(a: dict[str, str], b: dict[str, str]) -> bool:
    # equal apart from spacing and letter case
    def norm(v: str) -> str:
        return " ".join(v.split()).casefold()
    return all(norm(a.get(f, "")) == norm(b.get(f, "")) for f in FIELDS)


def _stored(fields: dict[str, str]) -> dict[str, str]:
    """The fields as saved: the optional diligence fields only when filled, so a file with none of them
    keeps the key set older versions read."""
    return {f: v for f, v in fields.items() if f not in DILIGENCE_FIELDS or v.strip()}


def _clean(values: dict[str, str], what: str) -> dict[str, str]:
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise PortfolioError(f"unknown field in {what}: {short(', '.join(unknown), 200)}")
    return {k: str(v) for k, v in values.items()}


def _check_duplicate(data: dict, source_url: str, fields: dict[str, str]) -> None:
    # same link or same fields as a live listing
    for e in data["listings"]:
        if source_url and e.get("source_url") and same_link(e["source_url"], source_url):
            raise DuplicateError(f"{source_url} is already in the portfolio as #{e['id']}")
        if _same(e["fields"], fields):
            raise DuplicateError(f"the same listing is already in the portfolio as #{e['id']}")


def add(
    data: dict,
    fields: dict[str, str],
    source_url: str = "",
    quotes: dict[str, str] | None = None,
    today: str = "",
) -> dict:
    """Add one listing. Missing fields are stored blank (flagged on scoring)."""
    given = _clean(fields, "fields")
    entry_fields = _stored({f: given.get(f, "") for f in FIELDS})
    quotes = _clean(quotes or {}, "quotes")
    source_url = checked_link(source_url)  # no tracking parameters, no plain #anchor
    _check_duplicate(data, source_url, entry_fields)
    entry = {
        "id": data["next_id"],
        "added": today,
        "source_url": source_url,
        "fields": entry_fields,
        "quotes": quotes,
    }
    data["listings"].append(entry)
    data["next_id"] += 1  # ids are never reused
    return entry


@dataclass
class Update:
    """What a re-added link changed on a saved listing."""

    entry: dict
    changes: dict[str, list[str]]  # field -> [old text, new text]; empty if none
    previous_check: str  # when it was last looked at before now
    was_gone: bool


def find_by_url(data: dict, source_url: str) -> dict | None:
    """The saved listing for a link, ignoring tracking parameters on either
    side (older saved links may still have them)."""
    source_url = checked_link(source_url)  # an unsafe link is refused, never matched
    if not source_url:
        return None
    return next((e for e in data["listings"]
                 if e.get("source_url") and same_link(e["source_url"], source_url)), None)


def update(
    data: dict,
    entry: dict,
    fields: dict[str, str],
    quotes: dict[str, str] | None = None,
    today: str = "",
) -> Update:
    """Update a saved listing with newly read fields and quotes.

    Only fields given (not blank) are replaced; the rest keep their saved
    value and quote.
    Status, stage history, next action and due date, note, research and ratings stay. Fields whose text changed (apart
    from spacing and case) go into history; if none did, there is no entry.
    """
    given = {k: v for k, v in _clean(fields, "fields").items() if v.strip()}
    old = entry["fields"]
    # a blank or missing value keeps the saved one (and its quote)
    new_fields = {f: given.get(f, old.get(f, "")) for f in FIELDS}
    new_quotes = {k: v for k, v in entry.get("quotes", {}).items() if k not in given}
    new_quotes.update(_clean(quotes or {}, "quotes"))
    for other in data["listings"]:
        if other is not entry and _same(other["fields"], new_fields):
            raise DuplicateError(f"the same listing is already in the portfolio as #{other['id']}")

    def norm(v: str) -> str:
        return " ".join(v.split()).casefold()

    def same_money(f: str) -> bool:
        # "$500,000" and "$500k" are the same number: formatting only
        a, b = to_number(old.get(f, "")), to_number(new_fields[f])
        return f in MONEY_FIELDS and a is not None and a == b

    changes = {f: [old.get(f, ""), new_fields[f]] for f in FIELDS
               if norm(old.get(f, "")) != norm(new_fields[f]) and not same_money(f)}
    result = Update(entry, changes, entry.get("last_checked") or entry.get("added", ""),
                    bool(entry.get("gone")))
    entry["fields"] = _stored(new_fields)
    entry["quotes"] = new_quotes
    if changes:
        entry.setdefault("history", []).append({"date": today, "changes": changes})
    entry["last_checked"] = today
    entry.pop("gone", None)  # it's back
    return result


def save_listing(
    data: dict,
    fields: dict[str, str],
    source_url: str = "",
    quotes: dict[str, str] | None = None,
    today: str = "",
) -> tuple[dict, Update | None]:
    """Add a listing, or update it if its link is already saved.

    Returns the entry, and the Update if it was already there.
    """
    saved = find_by_url(data, source_url)
    if saved is None:
        return add(data, fields, source_url=source_url, quotes=quotes, today=today), None
    return saved, update(data, saved, fields, quotes, today=today)


@dataclass
class Cleared:
    """What a clear did to a saved listing."""

    entry: dict
    name: str  # its name before the clear
    changes: dict[str, list[str]]  # field -> [old text, ""]; empty if nothing was cleared
    already_blank: list[str]  # asked for, but there was nothing in them


def _field_name(text: str) -> str:
    # "Asking-Price" and "asking_price" both mean asking_price
    return text.strip().casefold().replace("-", "_")


def clear_fields(data: dict, listing_id: int, fields: list[str], today: str = "") -> Cleared:
    """Blank one or more fields on a saved listing, on purpose.

    A blank in a re-add keeps the saved value, so this is the way to empty
    one. The old text goes into history (old -> blank), and the field's quote
    moves there with it. Nothing else changes: status, note, research, ratings, the
    gone mark and the last-checked date stay. A field that is already blank
    is not a change; if nothing changes the listing is left untouched, so
    the caller should not save.
    """
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    if not fields:
        raise PortfolioError(f"give at least one field to clear: {', '.join(FIELDS)}")
    names = list(dict.fromkeys(_field_name(f) for f in fields))  # no repeats
    unknown = [f for f in fields if _field_name(f) not in FIELDS]
    if unknown:
        raise PortfolioError(
            f"unknown field: {short(', '.join(unknown), 200)}. Use: {', '.join(FIELDS)}")
    old = {f: entry["fields"].get(f, "") for f in FIELDS}
    changes = {f: [old[f], ""] for f in names if old[f].strip()}
    blank = [f for f in names if f not in changes]
    result = Cleared(entry, old["name"], changes, blank)
    if not changes:
        return result
    new_fields = {f: "" if f in changes else old[f] for f in FIELDS}
    for other in data["listings"]:
        if other is not entry and _same(other["fields"], new_fields):
            raise DuplicateError(
                f"clearing that would make #{listing_id} the same as #{other['id']}, "
                "which is already in the portfolio")
    entry["fields"] = _stored(new_fields)
    old_quotes = entry.get("quotes", {})
    entry["quotes"] = {k: v for k, v in old_quotes.items() if k not in changes}
    record = {"date": today, "changes": changes}
    kept = {k: old_quotes[k] for k in changes if k in old_quotes}  # moved, not lost
    if kept:
        record["quotes"] = kept
    entry.setdefault("history", []).append(record)
    return result


def mark_gone(data: dict, listing_id: int, gone: bool, today: str) -> dict:
    """Mark a listing no longer listed (with the date), or undo it."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    if gone:
        if not entry.get("gone"):
            entry["gone"] = today
        entry["last_checked"] = today
    else:
        entry.pop("gone", None)
    return entry


def remove(data: dict, listing_id: int, today: str = "") -> dict:
    """Archive a listing (nothing is lost). Undo with restore()."""
    for i, e in enumerate(data["listings"]):
        if e["id"] == listing_id:
            entry = data["listings"].pop(i)
            entry["removed"] = today
            data.setdefault("archived", []).append(entry)
            return entry
    raise PortfolioError(f"no listing #{listing_id} in the portfolio")


def restore(data: dict, listing_id: int) -> dict:
    """Move an archived listing back, with its old ID."""
    archived = data.get("archived", [])
    for i, e in enumerate(archived):
        if e["id"] == listing_id:
            _check_duplicate(data, e.get("source_url", ""), e["fields"])
            entry = archived.pop(i)
            entry.pop("removed", None)
            data["listings"].append(entry)
            data["listings"].sort(key=lambda x: x["id"])
            return entry
    raise PortfolioError(f"no removed listing #{listing_id} to restore")


def _status_key(text: str) -> str:
    # "Under NDA", "under-nda", "CIM received", "bought" and "nda" all name a stage
    words = " ".join(text.casefold().replace("-", " ").replace("_", " ").split())
    if words in STATUSES:
        return words
    for key, label in STATUSES.items():
        if words == label.casefold():
            return key
    if words in STATUS_ALIASES:
        return STATUS_ALIASES[words]
    raise PortfolioError(f'unknown status "{short(text, 40)}". Use one of: {", ".join(STATUSES)}')


def _one_line(text: str) -> str:
    # one line, no control characters
    return " ".join(re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", text).split())


def _clean_note(note: str, max_note: int) -> str:
    note = _one_line(note)
    if len(note) > max_note:
        raise PortfolioError(
            f"note is {len(note)} characters; the limit is {max_note} (portfolio.note_max_chars)"
        )
    return note


def clean_next_action(text, max_chars: int) -> str:
    """The next action as saved: one line, no control characters, within the limit. Blank clears it."""
    if not isinstance(text, str):
        raise PortfolioError("the next action must be text")
    text = _one_line(text)
    if len(text) > max_chars:
        raise PortfolioError(f"next action is {len(text)} characters; the limit is {max_chars} "
                             "(pipeline.next_action_max_chars)")
    return text


def clean_due(text, min_year: int, max_year: int) -> str:
    """A due date as saved: YYYY-MM-DD, a real calendar day, in the allowed years. Blank clears it."""
    if not isinstance(text, str):
        raise PortfolioError("the due date must be text like 2026-12-31")
    if not text.strip():
        return ""
    shown = short(text, 40)  # not stripped: " 2026-12-20" is refused, like any other text that is not a date
    if not DATE_SHAPE.fullmatch(text):
        raise PortfolioError(f'due date "{shown}" must be written YYYY-MM-DD, like 2026-12-31')
    try:
        day = datetime.date.fromisoformat(text)
    except ValueError:
        raise PortfolioError(f'due date "{shown}" is not a real calendar day') from None
    if not min_year <= day.year <= max_year:
        raise PortfolioError(f"due date year must be between {min_year} and {max_year}")
    return text


def set_status(
    data: dict,
    listing_id: int,
    status: str | None = None,
    note: str | None = None,
    today: str = "",
    *,
    max_note: int,
    next_action: str | None = None,
    due: str | None = None,
    pipeline=None,
) -> dict:
    """Set your stage, note, next action and/or its due date on a listing. None leaves that part as it is;
    "" empties a note, a next action or a due date.

    This never changes the score or the rank; it's only for you. The note
    limit applies here, when a note is written; a hand-edited file is
    still escaped everywhere it's shown. pipeline (the [pipeline] settings) is needed for a next action
    or a due date, and caps the stage history; without it the history is not capped.
    A stage change adds {"status", "date"} to status_history; saying the same stage again adds nothing.
    Nothing is changed unless every part is allowed.
    """
    if status is None and note is None and next_action is None and due is None:
        raise PortfolioError("give a status or a note to change (or a next action or a due date)")
    if (next_action is not None or due is not None) and pipeline is None:
        raise ValueError("pipeline settings are needed to set a next action or a due date")
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    key = _status_key(status) if status is not None else None
    clean = _clean_note(note, max_note) if note is not None else None
    action = clean_next_action(next_action, pipeline.next_action_max_chars) if next_action is not None else None
    day = clean_due(due, pipeline.due_min_year, pipeline.due_max_year) if due is not None else None
    if key is not None and key != entry.get("status", "new"):
        entry["status"] = key
        entry["status_changed"] = today
        history = entry.setdefault("status_history", [])
        history.append({"status": key, "date": today})
        if pipeline is not None and len(history) > pipeline.status_history_max:
            del history[: len(history) - pipeline.status_history_max]  # oldest dropped
    entry.setdefault("status", "new")
    if clean is not None:
        entry["note"] = clean
    if action is not None:
        entry["next_action"] = action
    if day is not None:
        entry["next_action_due"] = day
    return entry


def clear_next_action(data: dict, listing_id: int) -> dict:
    """Empty both the next action and its due date. Nothing else changes."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    entry["next_action"] = ""
    entry["next_action_due"] = ""
    return entry


# --- the buyer's own figures: add-backs per listing, and the cash they can put in ---

# a plain number: digits, or digits in comma groups of three, then an optional decimal part
_PLAIN_AMOUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")


def plain_amount(v) -> float | None:
    """The amount if v is a plain positive number (a number, or text like "12500" or "12,500.50"), else None.
    No $, k, e, minus sign or spaces inside: a money string is never guessed at."""
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            x = float(v)
        elif isinstance(v, str) and _PLAIN_AMOUNT.fullmatch(v.strip()):
            x = float(v.strip().replace(",", ""))
        else:
            return None
    except OverflowError:
        return None
    return x if math.isfinite(x) and x > 0 else None


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _addback_row(n: int, row, cfg) -> dict:
    # one add-back row as stored; a refusal names the row (1 is the first)
    if not isinstance(row, dict):
        raise PortfolioError(f"row {n}: each add-back needs a label, an amount and a category")
    unknown = sorted(str(k) for k in set(row) - {"label", "amount", "category"})
    if unknown:
        raise PortfolioError(f"row {n}: unknown key {short(', '.join(unknown), 100)}; "
                             "use label, amount and category")
    keys = cfg.addbacks.categories
    if row.get("category") not in keys:
        raise PortfolioError(f"row {n}: category must be one of: {', '.join(keys)}")
    label = row.get("label")
    label = _one_line(label) if isinstance(label, str) else ""
    if not label:
        raise PortfolioError(f"row {n}: label is empty; say what the add-back is")
    if len(label) > cfg.addbacks.max_label_chars:
        raise PortfolioError(f"row {n}: label is {len(label)} characters; the limit is "
                             f"{cfg.addbacks.max_label_chars} (addbacks.max_label_chars)")
    amount = plain_amount(row.get("amount"))
    if amount is None:
        raise PortfolioError(f"row {n}: amount must be a plain number above 0, like 12500 or 12,500.50 "
                             "(no $, k, minus sign or other letters)")
    return {"label": label, "amount": int(amount) if amount.is_integer() and amount < 2**53 else amount,
            "category": row["category"]}


def set_addbacks(data: dict, listing_id: int, rows, as_of: str, cfg, today: str) -> dict:
    """Save the buyer's add-backs on a listing, replacing any saved before. The buyer typed them, so they
    carry no quote; pages show them as "You entered". Refused (nothing saved) if a row is not allowed, or if
    the rows add up to more than the listing's SDE, as an add-back is part of the SDE. Returns what is saved."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    if not isinstance(rows, list) or not rows:
        raise PortfolioError("give at least one add-back (rows with a label, an amount and a category); "
                             "to remove them, clear them")
    if len(rows) > cfg.addbacks.max_rows:
        raise PortfolioError(f"{len(rows)} add-back rows; the limit is {cfg.addbacks.max_rows} (addbacks.max_rows)")
    clean = [_addback_row(n, r, cfg) for n, r in enumerate(rows, 1)]
    if not isinstance(as_of, str):
        raise PortfolioError("as of must be text")
    as_of = _one_line(as_of)
    if len(as_of) > cfg.addbacks.max_label_chars:  # the same limit as a label
        raise PortfolioError(f"as of is {len(as_of)} characters; the limit is {cfg.addbacks.max_label_chars} "
                             "(addbacks.max_label_chars)")
    # the SDE the score uses: the listing's own, or one filled from an outside figure
    sde = to_listings({"listings": [entry]}, cfg.sanity, today, cfg.outside)[0].sde
    if sde is None or sde <= 0:
        raise PortfolioError(f"#{listing_id} has no SDE yet, so its add-backs can't be checked against it. "
                             "Add the SDE first")
    total = sum(float(r["amount"]) for r in clean)  # the same sum afford.lender_view tests
    if total > sde:
        raise PortfolioError(f"the add-backs add up to {_money(total)}, more than the listing's SDE of "
                             f"{_money(sde)}; an add-back is part of the SDE")
    entry["addbacks"] = {"rows": clean, "as_of": as_of, "saved": today}
    return entry["addbacks"]


def clear_addbacks(data: dict, listing_id: int) -> None:
    """Remove a listing's saved add-backs. Nothing saved is not an error."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    entry.pop("addbacks", None)


def set_cash(data: dict, amount: float | None, max_cash: float) -> None:
    """Save the cash the buyer can put in (None removes it; max_cash is afford.max_cash). It lives in the
    buyer's own document only."""
    if amount is None:
        profile = data.get("profile")
        if isinstance(profile, dict):
            profile.pop("cash", None)
            if not profile:
                data.pop("profile")  # back to the shape of an older file
        return
    if not _number_ok(amount, max_cash):
        raise PortfolioError(f"cash must be a number above 0 and at most {_money(max_cash)}")
    data.setdefault("profile", {})["cash"] = amount


def get_cash(data: dict, max_cash: float) -> float | None:
    cash = data.get("profile", {}).get("cash")
    return cash if _number_ok(cash, max_cash) else None


def set_criteria(data: dict, c: Criteria | None, cfg) -> None:
    """Save what the buyer is looking for (None or empty removes it). It lives in the buyer's own document
    only, next to the cash, and is display only. Refused if a figure is not allowed."""
    if c is None or c.empty():
        profile = data.get("profile")
        if isinstance(profile, dict):
            profile.pop("criteria", None)
            if not profile:
                data.pop("profile")  # back to the shape of an older file
        return
    try:
        clean = parse_criteria(criteria_to_dict(c), cfg)  # a hand-built Criteria is checked too
    except ValueError as e:
        raise PortfolioError(str(e)) from None
    data.setdefault("profile", {})["criteria"] = criteria_to_dict(clean)


def get_criteria(data: dict, cfg) -> Criteria | None:
    """What the buyer is looking for, or None. A saved part that is not valid is ignored."""
    return read_criteria(data.get("profile", {}).get("criteria"), cfg)


# --- the queue: pages saved from the browser for Claude to screen later ---

QUEUE_FULL = ('The queue is full ({n} pages waiting). In Claude on your Mac, ask: "Screen my Equanta queue." '
              "Or remove some on your dashboard.")


class QueueFull(PortfolioError):
    """The queue holds the most pages it may."""


@dataclass
class QueueResult:
    """What queue_add did."""

    entry: dict  # the saved page, with its text
    replaced: bool  # the link was already waiting, so its saved copy was updated in place
    truncated: bool  # the text was cut at queue.text_max_chars
    saved_as: int | None  # the ID of the saved listing with this link, if there is one


# control characters except newline and tab, and lone surrogates (a file can't hold them)
_QUEUE_BAD_CHARS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
_QUEUE_SPACES = re.compile(" {2,}")
_QUEUE_BLANK_LINES = re.compile("\n{3,}")
_SURROGATES = re.compile("[\ud800-\udfff]")


def _queue_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _QUEUE_BAD_CHARS.sub("", text)
    return _QUEUE_BLANK_LINES.sub("\n\n", _QUEUE_SPACES.sub(" ", text)).strip()


def _queue_title(title: str, max_chars: int) -> str:
    # one line, no lone surrogates, then cut
    return _one_line(_SURROGATES.sub("", title))[:max_chars].strip()


def _queue_items(data: dict) -> list[dict]:
    queue = data.get("queue")
    return queue["items"] if isinstance(queue, dict) and isinstance(queue.get("items"), list) else []


def queue_add(data: dict, url: str, title: str, text: str, today: str, cfg) -> QueueResult:
    """Save a page for Claude to screen. cfg is the [queue] settings. The same link (ignoring tracking) replaces
    the saved copy in place, keeping its ID and place, even when the queue is full; a new link when the queue
    is full is refused (QueueFull). Nothing is changed unless the page is accepted."""
    if not all(isinstance(x, str) for x in (url, title, text)):
        raise PortfolioError("the page link, title and text must be text")
    if not url.strip():
        raise PortfolioError("the page link is missing")
    if _SURROGATES.search(url):  # a lone surrogate can't be written to the file: a bad link like any other
        raise PortfolioError("source link must start with http:// or https:// and have no spaces or < >")
    link = checked_link(url)
    if len(link) > cfg.url_max_chars:
        raise PortfolioError(f"the page link is too long (the limit is {cfg.url_max_chars} characters)")
    clean = _queue_text(text)
    if not clean:
        raise PortfolioError("there is no page text to save")
    truncated = len(clean) > cfg.text_max_chars
    clean = clean[: cfg.text_max_chars].rstrip()
    page = {"url": link, "title": _queue_title(title, cfg.title_max_chars), "text": clean, "saved_at": today}
    saved = next((e["id"] for e in data["listings"]
                  if e.get("source_url") and same_link(e["source_url"], link)), None)
    waiting = _queue_items(data)
    for i, item in enumerate(waiting):
        if same_link(item["url"], link):
            waiting[i] = {"id": item["id"], **page}  # same ID and place
            return QueueResult(waiting[i], True, truncated, saved)
    if len(waiting) >= cfg.items_max:
        raise QueueFull(QUEUE_FULL.format(n=len(waiting)))
    queue = data.setdefault("queue", {"next_id": 1, "items": []})
    entry = {"id": queue["next_id"], **page}
    queue["items"].append(entry)
    queue["next_id"] += 1  # IDs are never reused while pages are waiting
    return QueueResult(entry, False, truncated, saved)


def queue_summaries(data: dict) -> list[dict]:
    """Every waiting page, oldest first, without its text: id, url, title, saved_at and chars (length of the text)."""
    return [{"id": i["id"], "url": i["url"], "title": i.get("title", ""), "saved_at": i.get("saved_at", ""),
             "chars": len(i["text"])} for i in _queue_items(data)]


def queue_item(data: dict, item_id: int) -> dict:
    """One waiting page with its text (a copy), or PortfolioError."""
    for i in _queue_items(data):
        if i["id"] == item_id:
            return {"id": i["id"], "url": i["url"], "title": i.get("title", ""),
                    "saved_at": i.get("saved_at", ""), "chars": len(i["text"]), "text": i["text"]}
    raise PortfolioError(f"No queued page with ID {item_id}.")


def queue_remove(data: dict, item_id: int) -> bool:
    """Take a page out of the queue. False if it was not there (so a second remove does no harm).
    The queue key stays once made, with its next_id, so an ID is never used twice."""
    waiting = _queue_items(data)
    for n, i in enumerate(waiting):
        if i["id"] == item_id:
            del waiting[n]
            return True
    return False


def to_listings(data: dict, sanity=None, today: str | None = None, outside=None) -> list[Listing]:
    """Parse every saved listing the same way as a CSV row (see ingest.parse_row).
    With outside (the [outside] settings and a sanity), saved outside figures fill its blank fields."""
    from .outside import apply  # outside imports this module

    out = []
    for e in data["listings"]:
        listing = parse_row(e["id"], e["fields"], sanity, today)
        if outside is not None and sanity is not None and e.get("outside"):
            listing = apply(e["fields"], e["outside"], listing, sanity, today, outside)
        listing.origin = f"portfolio #{e['id']}"
        listing.source_url = e.get("source_url", "")
        listing.quotes = dict(e.get("quotes", {}))
        listing.status = e.get("status", "new")
        listing.note = e.get("note", "")
        listing.status_changed = e.get("status_changed", "")
        listing.next_action = e.get("next_action", "")
        listing.next_action_due = e.get("next_action_due", "")
        listing.status_history = [dict(h) for h in e.get("status_history", [])]
        listing.research = dict(e.get("research", {}))
        listing.ratings = dict(e.get("ratings", {}))
        listing.dossier = dict(e.get("dossier", {}))
        saved = e.get("addbacks", {})
        listing.addbacks = [AddBack(r["label"], float(r["amount"]), r["category"]) for r in saved.get("rows", [])]
        listing.addbacks_as_of = saved.get("as_of", "")
        listing.added = e.get("added", "")
        listing.history = list(e.get("history", []))
        listing.gone = e.get("gone", "")
        listing.last_checked = e.get("last_checked", "")
        out.append(listing)
    return out
