"""Can I afford this deal? Pure money math: no I/O, no scoring.

Highest price the earnings support under SBA 7(a) rules (10% down, 10-year bank loan, DSCR at
least the SBA minimum, the bank's rate by loan size), the buyer's cash limits, and the lender's
view of SDE once the buyer's add-backs are sorted by how lenders usually treat them.
Screening only. Every rule number comes from config.toml ([sba], [loan_rate], [addbacks]).
"""

import math
from dataclasses import dataclass

from .config import Config
from .formulas import annual_debt_service, bank_rate, monthly_payment

# Prices and cash limits round DOWN to this step (Chairman's rule for the "Can you afford it?"
# panel, 2026-12-08); a display rule, not a lending rule.
PRICE_STEP = 1_000


@dataclass(frozen=True)
class PriceLimits:
    earnings: float | None  # highest price the earnings support (None: not worked out)
    cap: float  # highest price the SBA loan limit allows
    rate: float | None  # the bank rate on the loan at that price
    note: str  # why `earnings` is None, else ""


@dataclass(frozen=True)
class CashLimits:
    at_min_down: float  # highest price the cash covers at the SBA minimum down payment
    with_standby_note: float  # same, if the seller carries the allowed share on full standby


@dataclass(frozen=True)
class Highest:
    price: float | None
    limit: str  # "earnings", "cash" or "cap": what stops a higher price


@dataclass(frozen=True)
class AddBack:
    label: str
    amount: float
    category: str  # a key of cfg.addbacks.categories


@dataclass(frozen=True)
class LenderView:
    applied: bool  # False: the rows were not used (none, SDE blank, or more than the SDE)
    lender_sde: float | None  # SDE less what lenders usually reject
    strict_sde: float | None  # SDE less what lenders reject and what needs proof
    rejected_total: float
    needs_proof_total: float
    rejected_categories: tuple[str, ...]  # category keys, in the order the rows list them
    flag: str


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _round_down(x: float) -> float:
    # round() first so 1,499,999.9999999998 (float noise on an exact thousand) does not drop a step
    return float(math.floor(round(x, 6) / PRICE_STEP) * PRICE_STEP)


def _cap(cfg: Config) -> float:
    return _round_down(cfg.sba.max_loan / (1 - cfg.sba.min_equity_injection))


def _debt_service(loan: float, cfg: Config) -> float:
    rate = bank_rate(loan, cfg.loan_rate)
    return annual_debt_service(monthly_payment(loan, rate, cfg.sba.max_term_years_business))


def _passes(price: float, cash_flow: float, cfg: Config) -> bool:
    debt = _debt_service(price * (1 - cfg.sba.min_equity_injection), cfg)
    return debt > 0 and cash_flow / debt >= cfg.sba.min_dscr


def _bands(cfg: Config) -> list[tuple[float, float, float]]:
    """(loan above, loan up to and including, bank rate) for each rate tier."""
    lr = cfg.loan_rate
    if lr.mode == "fixed":
        return [(0.0, math.inf, lr.fixed_rate)]
    bands, prev = [], 0.0
    for tier in lr.tiers:
        bands.append((prev, tier.up_to, lr.prime_rate + tier.spread))
        prev = tier.up_to
    return bands


def price_limits(cash_flow: float | None, cfg: Config) -> PriceLimits:
    """Highest price whose 90% bank loan the cash flow still carries, and the SBA loan-limit price."""
    cap = _cap(cfg)
    if cash_flow is None or cash_flow <= 0:
        return PriceLimits(None, cap, None, "Needs cash flow (SDE) to work out.")
    share = 1 - cfg.sba.min_equity_injection  # the bank's share of the price
    best = 0.0
    for lo, hi, rate in _bands(cfg):
        # in this tier the debt service is linear in the loan, so the biggest loan the DSCR allows is exact
        per_dollar = annual_debt_service(monthly_payment(1.0, rate, cfg.sba.max_term_years_business))
        loan = min(cash_flow / (cfg.sba.min_dscr * per_dollar), hi, cfg.sba.max_loan)
        price = min(_round_down(loan / share), cap)
        if price * share <= lo:
            continue  # rounding put the loan in the tier below, which has its own turn
        if not _passes(price, cash_flow, cfg):
            price -= PRICE_STEP  # float noise right on the limit
            if price <= 0 or not _passes(price, cash_flow, cfg):
                continue
        best = max(best, price)
    if best <= 0:
        return PriceLimits(None, cap, None, "The earnings are too small to carry a loan.")
    return PriceLimits(best, cap, bank_rate(best * share, cfg.loan_rate), "")


def cash_limits(cash: float, cfg: Config) -> CashLimits:
    """Highest price the buyer's cash covers: at the minimum down payment, and with the seller note
    on full standby covering the allowed share of that down payment."""
    down = cfg.sba.min_equity_injection
    return CashLimits(_round_down(cash / down), _round_down(cash / (down * (1 - cfg.sba.max_limited_equity_share))))


def highest(limits: PriceLimits, cash: CashLimits | None) -> Highest:
    """The lowest of the earnings, cash and loan-limit prices. A tie goes to earnings, then cash,
    except that earnings at the loan limit are shown as the loan limit (the earnings were cut to it)."""
    if limits.earnings is None:
        return Highest(None, "earnings")
    options = [("earnings", limits.earnings)]
    if cash is not None:
        options.append(("cash", cash.at_min_down))
    options.append(("cap", limits.cap))
    name, price = min(options, key=lambda o: o[1])  # min keeps the first of equal prices
    if name == "earnings" and limits.earnings >= limits.cap:
        name = "cap"
    return Highest(price, name)


def lender_view(sde: float | None, rows: list[AddBack], cfg: Config) -> LenderView:
    """SDE as a lender would count it: the buyer's rejected add-backs come out, and the strict view
    also drops the ones that need proof. Rows that cannot fit inside the SDE are kept but not applied."""
    if not rows:
        return LenderView(False, None, None, 0.0, 0.0, (), "")
    total = sum(r.amount for r in rows)
    if sde is None:
        return LenderView(False, None, None, 0.0, 0.0, (), "Your add-backs need the listing's SDE; it is blank now.")
    if total > sde:
        flag = f"Your add-backs ({_money(total)}) are more than the listing's SDE now ({_money(sde)}); check them."
        return LenderView(False, None, None, 0.0, 0.0, (), flag)
    rejected = needs_proof = 0.0
    rejected_categories: list[str] = []
    for r in rows:
        cat = cfg.addbacks.categories.get(r.category)
        treatment = cat.treatment if cat else "needs_proof"  # a category no longer in the config is not trusted
        if treatment == "rejected":
            rejected += r.amount
            if r.category not in rejected_categories:
                rejected_categories.append(r.category)
        elif treatment == "needs_proof":
            needs_proof += r.amount
    return LenderView(True, max(0.0, sde - rejected), max(0.0, sde - rejected - needs_proof), rejected, needs_proof,
                      tuple(rejected_categories), "")
