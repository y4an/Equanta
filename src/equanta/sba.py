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


# the "Need a lender?" line: text before the link, the link's words, text after it
LENDER_BEFORE = "Need a lender?"
LENDER_NAME = "SBA Lender Match"
LENDER_AFTER = "(free, from SBA) sends your request to lenders who make these loans."


def lender_match_line(cfg: Config) -> tuple[str, str, str, str]:
    """The line under the SBA notes as (before, link text, link address, after). Display only."""
    return LENDER_BEFORE, LENDER_NAME, cfg.sba.lender_match_url, LENDER_AFTER


def _down_payment(cfg: Config) -> SbaNote:
    have, need = cfg.assumptions.down_payment, cfg.sba.min_equity_injection
    base = f"SBA wants at least {need:.0%} of the total project cost as equity, which can be more than the price"
    if have >= need:
        return SbaNote("info", f"Your down payment is {have:.0%} of the price. SBA wants at least {need:.0%} of the total "
                               "project cost (price plus working capital and fees) as equity, so check the full amount with your lender.")
    return SbaNote("check", f"Your down payment of {have:.0%} is below the {need:.0%} minimum. {base}, "
                            "and an outside buyer can't have it reduced.")


def _dscr(r: ScoreResult, cfg: Config) -> SbaNote:
    m, need = r.metrics, cfg.sba.min_dscr
    if m.dscr is None:
        if m.notes.get("dscr") == "no debt":
            return SbaNote("info", f"No loan is modelled, so there is no DSCR to check against SBA's {need:g} minimum.")
        return SbaNote("info", f"DSCR can't be checked against SBA's {need:g} minimum because it can't be worked out here.")
    text = (f"Equanta's DSCR here is {m.dscr:.2f} (SDE minus a manager's salary, over debt service). "
            f"SBA asks the lender for at least {need:g} when buying a business, worked out from the business's past "
            "earnings (EBITDA) after the lender's own adjustments, so the lender's figure can differ. "
            "SBA counts all the loan payments for the purchase, and a seller note counts too unless it takes no "
            "payments for the life of the SBA loan.")
    if not cfg.seller_note.include_in_dscr:
        text += " This DSCR leaves out the seller note's payments."
    return SbaNote("info", text)


def _price_notes(r: ScoreResult, cfg: Config) -> list[SbaNote]:
    price, s = r.listing.asking_price, cfg.sba
    if price is None:
        return [SbaNote("info", "The price is missing, so the quality of earnings and valuation rules can't be checked.")]
    qoe, ap = s.qoe_price_threshold, s.appraisal_price_threshold
    land = " If the price includes real estate, that part doesn't count toward this."
    out = []
    if price >= qoe:
        out.append(SbaNote("check", f"SBA requires a quality of earnings report when a new owner buys at {_money(qoe)} or more." + land))
    else:
        out.append(SbaNote("ok", f"SBA doesn't require a quality of earnings report below {_money(qoe)}."))
    if price > ap:
        out.append(SbaNote("check", f"SBA requires an independent business valuation above {_money(ap)}." + land))
    else:
        out.append(SbaNote("ok", f"At {_money(ap)} or less the lender may do its own valuation instead of an independent valuation."))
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
        SbaNote("info", "On a full sale to a new owner, the seller can't stay on as an owner, officer, director or employee; "
                        f"they may consult for up to {_months(s.seller_consultant_max_months)} in total. "
                        "A partial buyout follows different rules."),
        SbaNote("info", "A seller note counts toward SBA's required equity only if it takes no payments for the life of the "
                        "SBA loan, and then for no more than half of it. "
                        f"Equanta models a {cfg.seller_note.standby_years}-year standby, which doesn't qualify."),
        _term(cfg),
    ]
