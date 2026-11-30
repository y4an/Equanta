"""Deal math. Core formulas match the spec exactly.

Each formula returns None when it can't be computed, instead of raising.
compute_metrics() runs them all and records why a value is n/a.
"""

from .config import Config, LoanRate, ManagerSalary
from .models import Listing, Metrics, pct_text


def multiple(asking_price: float, sde: float) -> float | None:
    # asking_price / sde; no meaning when sde is zero or negative
    if sde <= 0:
        return None
    return asking_price / sde


def price_to_revenue(asking_price: float, revenue: float) -> float | None:
    # asking_price / revenue
    if revenue <= 0:
        return None
    return asking_price / revenue


def cash_flow_for_debt(sde: float, manager_salary: float) -> float:
    # sde - manager_salary
    return sde - manager_salary


def seller_financing(asking_price: float, seller_financing_pct: float) -> float:
    # seller note as a share of asking price
    return asking_price * seller_financing_pct


def loan(asking_price: float, down_payment: float, seller_note: float) -> float:
    # asking_price * (1 - down_payment) - seller_financing; can go negative
    return asking_price * (1 - down_payment) - seller_note


def monthly_payment(principal: float, annual_rate: float, term_years: float) -> float:
    # L * r / (1 - (1 + r)^(-n)), r = annual_rate / 12, n = term_years * 12
    n = term_years * 12
    if principal <= 0:
        return 0.0
    r = annual_rate / 12
    if r == 0:
        return principal / n  # no interest: straight split
    return principal * r / (1 - (1 + r) ** (-n))


def annual_debt_service(monthly: float) -> float:
    return monthly * 12


def dscr(cash_flow: float, debt_service: float) -> float | None:
    # cash_flow_for_debt / annual_debt_service; n/a with no debt
    if debt_service <= 0:
        return None
    return cash_flow / debt_service


def breakeven_sde(threshold: float, debt_service: float, manager_salary: float) -> float:
    # threshold x debt service + manager salary: the sde where dscr equals the threshold
    return threshold * debt_service + manager_salary


def sde_cushion(sde: float, breakeven: float) -> float | None:
    # (sde - breakeven_sde) / sde; no meaning when sde is zero or negative
    if sde <= 0:
        return None
    return (sde - breakeven) / sde


def cash_return(cash_flow: float, debt_service: float, equity: float) -> float | None:
    # cash left after all loan payments / cash put in; n/a with no cash in
    if equity <= 0:
        return None
    return (cash_flow - debt_service) / equity


def cash_in(asking_price: float, down_payment: float, total_debt: float) -> float:
    # the down payment; with no debt at all the whole price is paid in cash
    return asking_price * down_payment if total_debt else asking_price


def bank_rate(loan_amount: float, lr: LoanRate) -> float:
    # fixed rate, or prime + the spread for this loan size
    if lr.mode == "fixed":
        return lr.fixed_rate
    for tier in lr.tiers:
        if loan_amount <= tier.up_to:
            return lr.prime_rate + tier.spread
    return lr.prime_rate + lr.tiers[-1].spread  # config check makes this unreachable


def manager_salary(revenue: float | None, ms: ManagerSalary) -> tuple[float, str]:
    """Salary to replace the owner, and how it was picked."""
    if ms.mode == "fixed":
        return ms.fixed, "fixed"
    if revenue is None or revenue <= 0:
        return ms.fixed, "fixed (revenue unknown, can't scale)"
    raw = revenue * ms.pct_of_revenue
    salary = min(max(raw, ms.min), ms.max)
    if salary == ms.min and raw < ms.min:
        how = f"{pct_text(ms.pct_of_revenue)} of revenue, raised to floor"
    elif salary == ms.max and raw > ms.max:
        how = f"{pct_text(ms.pct_of_revenue)} of revenue, capped at max"
    else:
        how = f"{pct_text(ms.pct_of_revenue)} of revenue"
    return salary, how


def _missing(listing: Listing, *fields: str) -> str | None:
    # "missing sde" or "missing asking_price, revenue"; None if all there
    gone = [f for f in fields if getattr(listing, f) is None]
    return f"missing {', '.join(gone)}" if gone else None


def compute_metrics(listing: Listing, cfg: Config) -> Metrics:
    """Run every formula on one listing. Missing inputs give n/a."""
    a, note_cfg = cfg.assumptions, cfg.seller_note
    m = Metrics()
    price, sde, revenue = listing.asking_price, listing.sde, listing.revenue
    bad_pct = any(i.field == "seller_financing_pct" for i in listing.issues)

    # multiple
    if price is None or sde is None:
        m.notes["multiple"] = _missing(listing, "asking_price", "sde")
    elif sde == 0:
        m.notes["multiple"] = "sde is 0, cannot divide"
    elif sde < 0:
        m.notes["multiple"] = "sde is negative (business loses money)"
    else:
        m.multiple = multiple(price, sde)

    # price to revenue
    if price is None or revenue is None:
        m.notes["price_to_revenue"] = _missing(listing, "asking_price", "revenue")
    elif revenue <= 0:
        m.notes["price_to_revenue"] = "revenue is 0 or negative"
    else:
        m.price_to_revenue = price_to_revenue(price, revenue)

    # cash flow left for debt, after paying a manager
    m.manager_salary, m.manager_salary_how = manager_salary(revenue, cfg.manager_salary)
    if sde is None:
        m.notes["cash_flow_for_debt"] = "missing sde"
    else:
        m.cash_flow_for_debt = cash_flow_for_debt(sde, m.manager_salary)

    # bank loan, seller note, and payments
    if price is None:
        m.notes["loan"] = "missing asking_price"
    elif bad_pct:
        # don't guess the seller note; loan depends on it
        m.notes["loan"] = "seller_financing_pct is invalid"
    else:
        pct = listing.seller_financing_pct or 0.0  # blank means none
        m.seller_financing = seller_financing(price, pct)
        raw_loan = loan(price, a.down_payment, m.seller_financing)
        if raw_loan < 0:
            m.notes["loan"] = (
                f"down payment plus seller financing exceed price; "
                f"loan of {raw_loan:,.0f} set to 0"
            )
            raw_loan = 0.0
        m.loan = raw_loan
        m.annual_rate = bank_rate(m.loan, cfg.loan_rate)
        m.monthly_payment = monthly_payment(m.loan, m.annual_rate, a.term_years)
        m.annual_debt_service = annual_debt_service(m.monthly_payment)
        seller_monthly = monthly_payment(m.seller_financing, note_cfg.annual_rate, note_cfg.term_years)
        m.seller_annual_debt_service = annual_debt_service(seller_monthly)
        m.total_debt_service = m.annual_debt_service + (
            m.seller_annual_debt_service if note_cfg.include_in_dscr else 0.0
        )

    # dscr: all debt (if configured) and bank only
    if m.cash_flow_for_debt is None or m.total_debt_service is None:
        m.notes["dscr"] = "needs cash flow and debt service, see above"
    elif m.total_debt_service == 0:
        m.notes["dscr"] = "no debt"
    else:
        m.dscr = dscr(m.cash_flow_for_debt, m.total_debt_service)
    if m.cash_flow_for_debt is not None and m.annual_debt_service:
        m.dscr_bank_only = dscr(m.cash_flow_for_debt, m.annual_debt_service)

    # stress test: how far sde can fall before dscr hits the threshold.
    # The salary comes from revenue only, so it doesn't move with sde.
    if sde is None:
        m.notes["sde_cushion"] = "missing sde"
    elif sde <= 0:
        m.notes["sde_cushion"] = "sde is zero or negative"
    elif m.notes.get("dscr") == "no debt":
        m.notes["sde_cushion"] = "no debt"
    elif m.total_debt_service is None:
        m.notes["sde_cushion"] = "needs debt service, see above"
    else:
        m.breakeven_sde = breakeven_sde(a.dscr_threshold, m.total_debt_service, m.manager_salary)
        m.sde_cushion = sde_cushion(sde, m.breakeven_sde)

    # cash return on the down payment; the seller note counts as debt
    if m.cash_flow_for_debt is None or m.annual_debt_service is None:
        m.notes["cash_return"] = "needs cash flow and debt service, see above"
    else:
        all_debt = m.annual_debt_service + m.seller_annual_debt_service
        equity = cash_in(price, a.down_payment, all_debt)
        m.cash_return = cash_return(m.cash_flow_for_debt, all_debt, equity)
        if m.cash_return is None:
            m.notes["cash_return"] = "no money put in (price or down payment is 0), nothing to earn a return on"

    return m
