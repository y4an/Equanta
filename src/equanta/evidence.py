"""Check that each number came from the listing's own words.

Used when a listing is added from a web page by an AI. Every number must
come with the exact text it was copied from, and that text must contain
the same number (same sign, and a percent for percentages). This stops
misread, rounded, converted or invented values.

Known limit: a number can appear in the quote but mean something else
(for example the other figure in "$1.1M or best offer over 1.2M"). The
quote is shown in the memo so a person can check it. The same goes for a
founding year in a clause about something else ("Revenue in 2012: $400k"):
it is accepted, because refusing it would also refuse "Established 2012,
revenue $400k".
"""

import math
import re

from .ingest import YEAR, _to_number, read_year

NUMBER_FIELDS = ("asking_price", "revenue", "sde", "years_in_business", "seller_financing_pct",
                 "established_year", "lease_years_remaining", "owner_hours_per_week")
MAX_QUOTE = 500  # characters; a quote should be the one relevant line

# An amount as written in a listing: $1,100,000  1.1M  $380K  2.4 million  10%  -$5,000  ($5,000)
AMOUNT = re.compile(
    r"(?P<minus>[-−]\s?)?(?P<open>\(\s?)?"
    r"(?P<num>\$?\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:mm|thousand|million|billion|k|m|b)\b)?)"
    r"(?P<pct>\s?(?:%|percent\b|pct\b))?(?P<close>\s?\))?",
    re.IGNORECASE | re.ASCII,
)
LOSS_WORDS = re.compile(r"\b(loss|losses|negative|deficit)\b", re.IGNORECASE)


def _pct(text: str) -> float | None:
    # same reading as ingest: "10%", "10" and "0.10" all mean 10%
    text = text.strip()
    value = _to_number(text.rstrip("%"))
    if value is None:
        return None
    return value / 100 if text.endswith("%") or value > 1 else value


def _read(field: str, text: str) -> float | None:
    if field == "established_year":
        year = read_year(text)  # the same reading as ingest; ingest flags anything else
        return None if year is None else float(year)
    return _pct(text) if field == "seller_financing_pct" else _to_number(text)


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _candidates(field: str, quote: str) -> list[float]:
    """Every value the quote states for this field, with its sign."""
    out = []
    loss = bool(LOSS_WORDS.search(quote))
    for m in AMOUNT.finditer(quote):
        if field == "established_year":
            # only a bare four-digit year counts: not money, a percent, a bigger number,
            # or one glued to a letter or digit ("X2012")
            # the amount pattern takes a comma after the digits ("Since 1993, ..."): drop it here
            num = m.group("num").strip().rstrip(",")
            start = m.start("num") + len(m.group("num")) - len(m.group("num").lstrip())
            plain = not (m.group("minus") or m.group("pct") or m.group("open"))
            before = quote[start - 1] if start > 0 else ""
            if plain and YEAR.fullmatch(num) and not before.isalnum():
                out.append(float(num))
            continue
        if field == "seller_financing_pct":
            if not m.group("pct"):
                continue  # a percentage must be written as one
            v = _to_number(m.group("num"))
            v = None if v is None else v / 100
        else:
            v = _to_number(m.group("num"))
        if v is None:
            continue
        negative = bool(m.group("minus")) or bool(m.group("open") and m.group("close"))
        out.append(-v if negative else v)
        if loss and not negative:
            out.append(-v)  # "a loss of $300,000"
    return out


def check_quotes(fields: dict[str, str], quotes: dict[str, str]) -> list[str]:
    """Return one problem per number that its quote doesn't back up."""
    problems = []
    for field in NUMBER_FIELDS:
        value_text = (fields.get(field) or "").strip()
        if not value_text:
            continue  # missing is fine; it gets flagged
        if any(ch.isdigit() and not ch.isascii() for ch in value_text):
            problems.append(f"{field}: write the number with the digits 0-9.")
            continue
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
        if len(quote) > MAX_QUOTE:
            problems.append(f"{field}: quote too long. Quote only the line the number is on.")
            continue
        if not any(_same(c, value) for c in _candidates(field, quote)):
            shown = quote if len(quote) <= 200 else quote[:200] + "..."
            problems.append(
                f'{field}: "{value_text}" does not appear in the quote "{shown}". '
                "Copy the number exactly as the listing states it, with its sign"
                + (" and % sign" if field == "seller_financing_pct" else "")
                + ". Don't convert or compute it; if the listing doesn't state it, leave the field blank."
            )
    return problems
