"""Read listings from a CSV. Bad values are flagged, rows are never dropped."""

import csv
import datetime
import re
from pathlib import Path
from typing import TYPE_CHECKING

from .models import FIELDS, REQUIRED_FIELDS, Issue, Listing

if TYPE_CHECKING:
    from .config import Sanity


class IngestError(Exception):
    """CSV can't be used at all."""


class EmptyCSVError(IngestError):
    pass


class MissingColumnsError(IngestError):
    pass


TEXT_FIELDS = ("name", "industry", "reason_for_sale")
NUMBER_FIELDS = ("asking_price", "revenue", "sde", "years_in_business")


# Shorthand suffixes seen in listings: 250k, 1.2M, 1.2MM, 1B, 1.2 million
SUFFIXES = {
    "k": 1e3, "m": 1e6, "mm": 1e6, "b": 1e9,
    "thousand": 1e3, "million": 1e6, "billion": 1e9,
}


def _to_number(raw: str) -> float | None:
    # Accept "$1,200,000", " 1200000 ", "$1.2M", "250k", "1.2 million".
    # None if not a number.
    text = raw.strip().replace("$", "").replace(",", "").replace(" ", "")
    scale = 1.0
    lower = text.lower()
    for suffix in sorted(SUFFIXES, key=len, reverse=True):  # "mm" before "m"
        if lower.endswith(suffix) and len(lower) > len(suffix):
            scale = SUFFIXES[suffix]
            text = text[: -len(suffix)]
            break
    try:
        value = float(text) * scale
    except ValueError:
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None  # reject nan / inf
    return value


to_number = _to_number  # public name for other modules


def _parse_number(listing: Listing, field: str, raw: str) -> None:
    if not raw.strip():
        listing.issues.append(Issue(field, raw, "missing"))
        return
    value = _to_number(raw)
    if value is None:
        listing.issues.append(Issue(field, raw, "not a number"))
        return
    # sde may be negative (a losing business); the others may not
    if field == "asking_price" and value <= 0:
        listing.issues.append(Issue(field, raw, "must be above 0"))
        return
    if field in ("revenue", "years_in_business") and value < 0:
        listing.issues.append(Issue(field, raw, "cannot be negative"))
        return
    setattr(listing, field, value)


def _parse_pct(listing: Listing, raw: str) -> None:
    # Optional. "10%", "10" and "0.10" all mean 10% of asking price.
    text = raw.strip()
    if not text:
        return  # blank means no seller financing
    has_sign = text.endswith("%")
    value = _to_number(text.rstrip("%"))
    if value is None:
        listing.issues.append(Issue("seller_financing_pct", raw, "not a number"))
        return
    if has_sign or value > 1:
        value /= 100
    if not 0 <= value <= 1:
        listing.issues.append(
            Issue("seller_financing_pct", raw, "must be between 0% and 100%")
        )
        return
    listing.seller_financing_pct = value


YEAR = re.compile(r"[0-9]{4}")  # a founding year is exactly four ASCII digits


def read_year(text: str) -> int | None:
    """The one reading of a founding year, shared with the quote check."""
    text = text.strip()
    return int(text) if YEAR.fullmatch(text) else None


def _parse_year(listing: Listing, raw: str, sanity: "Sanity", this_year: int) -> None:
    # Optional founding year, a whole year between the config limit and this year.
    text = raw.strip()
    if not text:
        return
    year = read_year(text)
    if year is None:
        listing.issues.append(Issue("established_year", raw, "not a 4-digit year"))
        return
    if year < sanity.min_established_year:
        listing.issues.append(
            Issue("established_year", raw, f"must be {sanity.min_established_year} or later"))
    elif year > this_year:
        listing.issues.append(Issue("established_year", raw, "is in the future"))
    else:
        listing.established_year = year


def parse_row(
    row_number: int,
    row: dict[str, str],
    sanity: "Sanity | None" = None,
    today: str | None = None,
) -> Listing:
    """Parse one row. With sanity (the config limits), a valid established_year gives
    years_in_business when that is blank or invalid; today is an ISO date (default: now)."""
    raw = {f: (row.get(f) or "") for f in FIELDS}
    listing = Listing(row=row_number, raw=raw)
    for field in TEXT_FIELDS:
        text = raw[field].strip()
        if text:
            setattr(listing, field, text)
        else:
            listing.issues.append(Issue(field, raw[field], "missing"))
    for field in NUMBER_FIELDS:
        _parse_number(listing, field, raw[field])
    _parse_pct(listing, raw["seller_financing_pct"])
    if sanity is not None:
        today = today or datetime.date.today().isoformat()
        this_year = datetime.date.fromisoformat(today).year
        _parse_year(listing, raw["established_year"], sanity, this_year)
        if listing.established_year is not None and listing.years_in_business is None:
            # a stated years_in_business always wins; otherwise the year gives it
            listing.years_in_business = float(this_year - listing.established_year)
            listing.years_derived = True
            # a missing flag goes; a stated but unreadable value stays flagged (and not complete)
            year = listing.established_year
            listing.issues = [
                Issue(i.field, i.raw, f"{i.message}; used established year {year}")
                if i.field == "years_in_business" and i.message != "missing" else i
                for i in listing.issues
                if not (i.field == "years_in_business" and i.message == "missing")
            ]
    # list issues in CSV column order
    listing.issues.sort(key=lambda i: FIELDS.index(i.field))
    return listing


def read_listings(
    path: str | Path, sanity: "Sanity | None" = None, today: str | None = None
) -> list[Listing]:
    """Parse every data row. Raises IngestError if the file is unusable."""
    path = Path(path)
    # utf-8-sig drops the BOM that Excel adds
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise EmptyCSVError(f"{path} is empty")
        columns = [h.strip().lower() for h in header]
        missing = [c for c in REQUIRED_FIELDS if c not in columns]
        if missing:
            raise MissingColumnsError(
                f"{path} is missing columns: {', '.join(missing)}"
            )
        listings = []
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue  # blank line, not a listing
            cells = dict(zip(columns, row))
            # reader.line_num is the line this row ended on
            listings.append(parse_row(reader.line_num, cells, sanity, today))
    if not listings:
        raise EmptyCSVError(f"{path} has a header but no listings")
    return listings
