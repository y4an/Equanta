"""Plain-words SBA 7(a) notes for one listing (display only, never scored)."""

from dataclasses import dataclass

from .config import Config
from .models import ScoreResult


@dataclass(frozen=True)
class SbaNote:
    kind: str  # "ok", "check" or "info"
    text: str


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _months(n: int) -> str:
    return f"{n} month" + ("" if n == 1 else "s")


def _years(n: float) -> str:
    return f"{n:g}-year"


def sba_footer(cfg: Config) -> str:
    s = cfg.sba
    when = f"{s.effective.day} {s.effective:%b %Y}"
    return f"Rules as of SOP {s.sop} (effective {when}). Confirm with your lender."


def _down_payment(cfg: Config) -> SbaNote:
    have, need = cfg.assumptions.down_payment, cfg.sba.min_equity_injection
    base = f"SBA wants at least {need:.0%} of the total project cost in cash, which can be more than the price"
    if have >= need:
        return SbaNote("ok", f"Your down payment of {have:.0%} meets the {need:.0%} minimum. {base}.")
    return SbaNote("check", f"Your down payment of {have:.0%} is below the {need:.0%} minimum. {base}, "
                            "and an outside buyer can't have it reduced.")


def _dscr(r: ScoreResult, cfg: Config) -> SbaNote:
    m, need = r.metrics, cfg.sba.min_dscr
    tail = "SBA looks at past earnings, not projections, and counts all the loan payments for the purchase."
    if m.dscr is None:
        if m.notes.get("dscr") == "no debt":
            return SbaNote("info", f"No loan is modelled, so there is no DSCR to check against SBA's {need:g} minimum.")
        return SbaNote("info", f"DSCR can't be checked against SBA's {need:g} minimum because it can't be worked out here.")
    if m.dscr >= need:
        return SbaNote("ok", f"DSCR {m.dscr:.2f} meets the {need:g} minimum SBA uses for buying a business (historical). {tail}")
    return SbaNote("check", f"DSCR {m.dscr:.2f} is below the {need:g} minimum SBA uses for buying a business (historical). {tail}")


def _price_notes(r: ScoreResult, cfg: Config) -> list[SbaNote]:
    price, s = r.listing.asking_price, cfg.sba
    if price is None:
        return [SbaNote("info", "The price is missing, so the quality of earnings and appraisal rules can't be checked.")]
    qoe, ap = s.qoe_price_threshold, s.appraisal_price_threshold
    land = " If the price includes real estate, that part doesn't count toward this."
    out = []
    if price >= qoe:
        out.append(SbaNote("check", f"A quality of earnings report will be required (price of {_money(qoe)} or more)." + land))
    else:
        out.append(SbaNote("ok", f"SBA doesn't require a quality of earnings report below {_money(qoe)}."))
    if price > ap:
        out.append(SbaNote("check", f"An independent appraisal will be required (price above {_money(ap)})." + land))
    else:
        out.append(SbaNote("ok", f"At {_money(ap)} or less the lender may do its own valuation instead of an independent appraisal."))
    return out


def _term(cfg: Config) -> SbaNote:
    have, cap = cfg.assumptions.term_years, cfg.sba.max_term_years_business
    if have <= cap:
        return SbaNote("ok", f"The {_years(have)} loan term is within SBA's {_years(cap)} limit for buying a business.")
    return SbaNote("check", f"The {_years(have)} loan term is over SBA's {_years(cap)} limit for buying a business "
                            "(only a real estate part can run longer).")


def sba_notes(r: ScoreResult, cfg: Config) -> list[SbaNote]:
    """The checks for this listing, in reading order. The footer line is separate (sba_footer)."""
    s = cfg.sba
    return [
        _down_payment(cfg),
        _dscr(r, cfg),
        *_price_notes(r, cfg),
        SbaNote("info", f"The seller can't stay on as an employee; consulting is capped at {_months(s.seller_consultant_max_months)}."),
        SbaNote("info", "A seller note counts toward your down payment only if it takes no payments for the life of the SBA loan."),
        _term(cfg),
    ]
