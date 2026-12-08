"""The ranked portfolio as CSV text, for a spreadsheet.

Pure: scored results in, text out. The caller passes results already in rank
order (score_all), and this keeps that order. Nothing here ranks or scores.
"""

import csv
import io

from .config import Config
from .models import ScoreResult
from .portfolio import STATUSES
from .verdict import verdict

COLUMNS = (
    "rank", "id", "name", "verdict", "full_picture", "on_paper", "data_issues",
    "asking_price", "revenue", "sde", "industry", "years_in_business", "multiple",
    "price_to_revenue", "dscr", "cash_return", "max_price_earnings", "lender_view_sde", "red_flags", "status", "gone", "note", "next_action", "next_action_due", "link",
    "date_added", "figures_from", "dossier",
)

# Excel needs this at the start of a UTF-8 file to show non-ASCII text right.
BOM = "\ufeff"

# A spreadsheet reads a cell starting with one of these as a formula.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")


def guard(text: str) -> str:
    """Text from a listing or a user, made safe to open in a spreadsheet.
    Leading spaces do not hide a formula start, so the text is checked both ways."""
    if text.startswith(FORMULA_START) or text.lstrip().startswith(FORMULA_START):
        return "'" + text
    return text


def _num(x: float | None, places: int | None = None) -> str:
    # a plain number, no $ or commas; n/a is an empty cell. `places` rounds it (None = raw).
    # These come from our own math, never from anyone's text, so they are not guarded:
    # a negative stays a number.
    if x is None:
        return ""
    if places is not None:
        x = round(x, places)
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def figures_from(r: ScoreResult) -> str:
    """Where each outside-filled number came from, e.g. "revenue: Estimate 2024 · ZoomInfo"; blank if none."""
    return "; ".join(f"{f.target}: {f.chip}" for f in r.listing.outside_used.values())


def dossier_cell(r: ScoreResult) -> str:
    """The dossier's verdict answer and date, e.g. "turnaround_only 2026-12-01"; blank if none."""
    d = r.listing.dossier
    return f"{d['verdict']['answer']} {d['date']}" if d else ""


def _row(rank: int, r: ScoreResult, cfg: Config) -> list[str]:
    l, m = r.listing, r.metrics
    sc, ra = cfg.export.score_decimals, cfg.export.ratio_decimals
    return [
        str(rank), str(l.row), guard(l.label), guard(verdict(r, cfg).label),
        _num(r.full_total, sc), _num(r.total, sc), "yes" if r.has_data_issues else "no",
        _num(l.asking_price), _num(l.revenue), _num(l.sde), guard(l.industry or ""),
        _num(l.years_in_business), _num(m.multiple, ra), _num(m.price_to_revenue, ra), _num(m.dscr, ra),
        _num(m.cash_return, ra), _num(r.limits.earnings if r.limits else None),
        _num(r.lender.lender_sde if r.lender and r.lender.applied else None), str(len(r.flags)), guard(STATUSES.get(l.status, "")),
        "yes" if l.gone else "no",
        guard(l.note), guard(l.next_action), guard(l.next_action_due), guard(l.source_url), guard(l.added), guard(figures_from(r)),
        guard(dossier_cell(r)),
    ]


def ranked_csv(results: list[ScoreResult], cfg: Config) -> str:
    """The CSV text, without a byte order mark; files and downloads add it with `BOM`."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for rank, r in enumerate(results, 1):
        writer.writerow(_row(rank, r, cfg))
    return out.getvalue()
