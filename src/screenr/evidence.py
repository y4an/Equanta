"""Check that each number came from the listing's own words.

Used when a listing is added from a web page by an AI. Every number must
come with the exact text it was copied from, and that text must contain
the same number. This stops misread, rounded, converted or invented values.
"""

import math
import re

from .ingest import _to_number

NUMBER_FIELDS = ("asking_price", "revenue", "sde", "years_in_business", "seller_financing_pct")

# An amount as written in a listing: $1,100,000  1.1M  $380K  2.4 million  10%
AMOUNT = re.compile(
    r"\$?\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:mm|thousand|million|billion|k|m|b)\b)?\s?%?",
    re.IGNORECASE,
)


def _pct(text: str) -> float | None:
    # same reading as ingest: "10%", "10" and "0.10" all mean 10%
    text = text.strip()
    value = _to_number(text.rstrip("%"))
    if value is None:
        return None
    return value / 100 if text.endswith("%") or value > 1 else value


def _read(field: str, text: str) -> float | None:
    return _pct(text) if field == "seller_financing_pct" else _to_number(text)


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def check_quotes(fields: dict[str, str], quotes: dict[str, str]) -> list[str]:
    """Return one problem per number that its quote doesn't back up."""
    problems = []
    for field in NUMBER_FIELDS:
        value_text = (fields.get(field) or "").strip()
        if not value_text:
            continue  # missing is fine; it gets flagged
        value = _read(field, value_text)
        if value is None:
            continue  # not a number; ingest flags it
        quote = (quotes.get(field) or "").strip()
        if not quote:
            problems.append(
                f"{field}: no quote. Give the exact listing text this number came from, "
                "or leave the field blank."
            )
            continue
        found = [_read(field, m.group()) for m in AMOUNT.finditer(quote)]
        if not any(f is not None and _same(f, value) for f in found):
            problems.append(
                f'{field}: "{value_text}" does not appear in the quote "{quote}". '
                "Copy the number exactly as the listing states it. Don't convert or "
                "compute it; if the listing doesn't state it, leave the field blank."
            )
    return problems
