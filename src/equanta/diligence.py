"""Diligence to plan for: checks a buyer will probably need to arrange or pay for.

Display only. This reads a finished ScoreResult and writes nothing back, so it can never move a
score, rank, verdict or red flag. Every sentence rests on what the listing states; a missing
input skips that check and is never guessed.
"""

from dataclasses import dataclass

from .config import HOURS_IN_WEEK, Config
from .ingest import to_number
from .models import DILIGENCE_FIELDS, ScoreResult
from .scoring import industry_for, margin_limit, margin_suspect, sde_share

HEADING = "Diligence to plan for"
INTRO = ("Checks a buyer will probably need to arrange or pay for, based only on what the listing states. "
         "Display only; it never changes a score.")
# Source: Equanta's buyer-pain research (2026-12-07), pain 12: costs that land after closing
CHECKLIST = ("After closing, budget for: a manager to replace the owner's work, rent that may rise to market, "
             "repairs the seller put off, and transfer fees or taxes. This list is general, not specific to this listing.")

# Optional listing fields. They are read from the listing's own text (listing.raw), never parsed
# into Listing fields, so a bad value cannot add a data issue or move a score.
LEASE_FIELD, HOURS_FIELD = DILIGENCE_FIELDS
MISSING_NAMES = {LEASE_FIELD: "lease term", HOURS_FIELD: "owner's weekly hours"}


@dataclass(frozen=True)
class Trigger:
    key: str  # "qoe", "lease" or "owner"
    title: str
    text: str


@dataclass(frozen=True)
class Diligence:
    items: tuple[Trigger, ...]  # the warnings that fire, in reading order
    not_stated: str  # one line naming what the listing left out; blank when nothing is missing
    checklist: str  # general closing costs; always shown


def _money(x: float) -> str:
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x):,.0f}"


def _read(result: ScoreResult, field: str) -> tuple[float | None, bool]:
    """(the number the listing states in an optional field, whether the listing wrote something unusable).

    Blank is (None, False). Text, a negative number, or hours above a week is (None, True): never guessed.
    """
    raw = result.listing.raw.get(field)
    if not isinstance(raw, str) or not raw.strip():
        return None, False
    value = to_number(raw)
    if value is None or value < 0:
        return None, True
    if field == HOURS_FIELD and not 0 < value <= HOURS_IN_WEEK:
        return None, True  # no hours, or more than a week has
    return value, False


def _stated(result: ScoreResult, field: str) -> float | None:
    return _read(result, field)[0]


def _qoe_reasons(result: ScoreResult, cfg: Config) -> list[str]:
    l, reasons = result.listing, []
    threshold = cfg.sba.qoe_price_threshold
    if l.asking_price is not None and l.asking_price >= threshold:
        reasons.append(f"the price ({_money(l.asking_price)}) is at or above {_money(threshold)}, where SBA (US Small Business Administration) lenders ask "
                       "for one (the real estate part of a price does not count)")
    if margin_suspect(l, cfg) is not None:
        ind = industry_for(l, cfg)
        limit, _ = margin_limit(ind, cfg)
        kind = " for this industry" if ind is not None and ind.sde_margin_typical is not None else ""
        reasons.append(f"the listed cash flow (SDE) is {sde_share(l):.0%} of revenue, "
                       f"above the {limit:.0%} limit{kind}")
    lender = result.lender
    if lender is not None and lender.applied and lender.rejected_total > 0:
        reasons.append(f"{_money(lender.rejected_total)} of the add-backs you entered are ones lenders often reject")
    return reasons


def _qoe(result: ScoreResult, cfg: Config) -> Trigger | None:
    reasons = _qoe_reasons(result, cfg)
    if not reasons:
        return None
    return Trigger("qoe", "Quality of earnings (QoE) review likely needed",
                   "A QoE review is when an accountant checks the seller's profit figures against tax returns and "
                   f"bank statements. Likely here because: {'; '.join(reasons)}.")


def _lease(result: ScoreResult, cfg: Config) -> Trigger | None:
    years, term = _stated(result, LEASE_FIELD), cfg.assumptions.term_years
    if not result.metrics.loan:
        return None  # no bank loan is modelled, so there is no loan for the lease to cover
    if years is None or years >= term * cfg.diligence.lease_cover_ratio:
        return None  # equal does not fire
    return Trigger("lease", "Lease shorter than the loan",
                   f"The listing says {years:g} years are left on the lease, and the loan Equanta models runs {term:g} years. "
                   "Lenders usually want the lease to last at least as long as the loan, and landlords can be slow to "
                   "agree to more time. Renewal options are not counted unless the listing counts them in that figure. "
                   "Ask for the lease and its options before you go further.")


def _owner(result: ScoreResult, cfg: Config) -> Trigger | None:
    hours = _stated(result, HOURS_FIELD)
    if hours is None or hours < cfg.diligence.owner_hours_min:
        return None
    text = (f"The listing says the owner works {hours:g} hours a week in the business. Cash flow (SDE) counts the "
            "owner's pay as profit, but a manager you hire would have to be paid from it.")
    salary, sde = result.metrics.manager_salary, result.listing.sde
    if salary is not None and sde is not None:
        # formulas.compute_metrics works dscr and cash_return from sde minus this salary
        text += (f" Equanta assumes {_money(salary)} a year, which leaves {_money(sde - salary)} of the listed {_money(sde)}. "
                 "Loan cover (DSCR) and cash return already use the lower figure, so no score changes.")
    text += " If you plan to run it yourself, this does not apply, but you would be working those hours."
    return Trigger("owner", "Replacing the owner will cost money", text)


def _not_stated(result: ScoreResult) -> str:
    blank, unusable = [], []
    for field, name in MISSING_NAMES.items():
        value, bad = _read(result, field)
        if value is None:
            (unusable if bad else blank).append(name)
    if not blank and not unusable:
        return ""
    lines = []
    if unusable:
        lines.append(f"Not stated as a usable number in the listing, so not checked: {', '.join(unusable)}.")
    if blank:
        lines.append(f"Not stated in the listing, so not checked: {', '.join(blank)}.")
    both = "both" if len(blank) + len(unusable) == len(MISSING_NAMES) else "it"
    return f"{' '.join(lines)} Ask the broker for {both}."


def diligence(result: ScoreResult, cfg: Config) -> Diligence:
    """The diligence to plan for on one scored listing. Pure: reads the result, changes nothing."""
    items = tuple(t for t in (_qoe(result, cfg), _lease(result, cfg), _owner(result, cfg)) if t is not None)
    return Diligence(items, _not_stated(result), CHECKLIST)
