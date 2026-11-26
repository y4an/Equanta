"""Saved listings (the portfolio), kept in one private JSON file.

We store the raw listing text, never computed numbers. Every read parses
and scores again, so a config change rescores everything.
"""

import json
import os
import tempfile
from pathlib import Path

from .ingest import parse_row
from .models import FIELDS, Listing

VERSION = 1
FILE_NAME = "portfolio.json"


class PortfolioError(Exception):
    """The portfolio can't be read or the change isn't allowed."""


def empty() -> dict:
    return {"version": VERSION, "next_id": 1, "listings": []}


def _check_shape(data) -> None:
    ok = (
        isinstance(data, dict)
        and data.get("version") == VERSION
        and isinstance(data.get("next_id"), int)
        and isinstance(data.get("listings"), list)
        and all(
            isinstance(e, dict)
            and isinstance(e.get("id"), int)
            and isinstance(e.get("fields"), dict)
            and isinstance(e.get("quotes", {}), dict)
            for e in data["listings"]
        )
    )
    if not ok:
        raise PortfolioError("portfolio file has an unexpected layout")


def load(path: str | Path) -> dict:
    """Read the portfolio. A missing file is an empty portfolio."""
    path = Path(path)
    if not path.exists():
        return empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        # never overwrite a file we can't read; the user may fix it by hand
        raise PortfolioError(f"{path} is not valid JSON ({e}). Fix or move it.") from None
    _check_shape(data)
    return data


def save(path: str | Path, data: dict) -> None:
    """Write atomically, readable only by you."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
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


def _clean(values: dict[str, str], what: str) -> dict[str, str]:
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise PortfolioError(f"unknown field in {what}: {', '.join(unknown)}")
    return {k: str(v) for k, v in values.items()}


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
    source_url = source_url.strip()
    for e in data["listings"]:
        if source_url and e.get("source_url") == source_url:
            raise PortfolioError(f"{source_url} is already in the portfolio as #{e['id']}")
        if e["fields"] == entry_fields:
            raise PortfolioError(f"the same listing is already in the portfolio as #{e['id']}")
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


def remove(data: dict, listing_id: int) -> dict:
    for i, e in enumerate(data["listings"]):
        if e["id"] == listing_id:
            return data["listings"].pop(i)
    raise PortfolioError(f"no listing #{listing_id} in the portfolio")


def to_listings(data: dict) -> list[Listing]:
    """Parse every saved listing the same way as a CSV row."""
    out = []
    for e in data["listings"]:
        listing = parse_row(e["id"], e["fields"])
        listing.origin = f"portfolio #{e['id']}"
        listing.source_url = e.get("source_url", "")
        listing.quotes = dict(e.get("quotes", {}))
        out.append(listing)
    return out
