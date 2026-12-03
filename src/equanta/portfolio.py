"""Saved listings (the portfolio), kept in one private JSON file.

We store the raw listing text, never computed numbers. Every read parses
and scores again, so a config change rescores everything.
"""

import contextlib
import fcntl
import json
import os
import re
import tempfile
from dataclasses import dataclass
from collections.abc import Iterator
from pathlib import Path

from .changes import MONEY_FIELDS, short
from .ingest import parse_row, to_number
from .links import clean_link, same_link
from .models import FIELDS, Listing

VERSION = 1
FILE_NAME = "portfolio.json"

# your own status per listing: stored key -> what we show
STATUSES = {"new": "New", "contacted": "Contacted", "nda": "Under NDA", "passed": "Passed"}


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
            and isinstance(e.get("removed", ""), str)
            and _history_ok(e.get("history", []))
            and isinstance(e.get("gone", ""), str)
            and isinstance(e.get("last_checked", ""), str)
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
    entry_fields = {f: given.get(f, "") for f in FIELDS}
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
    Status, note, research and ratings stay. Fields whose text changed (apart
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
    entry["fields"] = new_fields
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
    entry["fields"] = new_fields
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
    # "Under NDA", "under-nda" and "nda" all mean nda
    key = "-".join(text.casefold().split()).removeprefix("under-")
    if key not in STATUSES:
        raise PortfolioError(f'unknown status "{text}". Use one of: {", ".join(STATUSES)}')
    return key


def _clean_note(note: str, max_note: int) -> str:
    # one line, no control characters
    note = re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", note)
    note = " ".join(note.split())
    if len(note) > max_note:
        raise PortfolioError(
            f"note is {len(note)} characters; the limit is {max_note} (portfolio.note_max_chars)"
        )
    return note


def set_status(
    data: dict,
    listing_id: int,
    status: str | None = None,
    note: str | None = None,
    today: str = "",
    *,
    max_note: int,
) -> dict:
    """Set your status and/or note on a listing. None leaves that part as it is.

    This never changes the score or the rank; it's only for you. The note
    limit applies here, when a note is written; a hand-edited file is
    still escaped everywhere it's shown.
    """
    if status is None and note is None:
        raise PortfolioError("give a status or a note to change")
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    key = _status_key(status) if status is not None else None
    clean = _clean_note(note, max_note) if note is not None else None
    if key is not None and key != entry.get("status", "new"):
        entry["status"] = key
        entry["status_changed"] = today
    entry.setdefault("status", "new")
    if clean is not None:
        entry["note"] = clean
    return entry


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
        listing.research = dict(e.get("research", {}))
        listing.ratings = dict(e.get("ratings", {}))
        listing.dossier = dict(e.get("dossier", {}))
        listing.added = e.get("added", "")
        listing.history = list(e.get("history", []))
        listing.gone = e.get("gone", "")
        listing.last_checked = e.get("last_checked", "")
        out.append(listing)
    return out
