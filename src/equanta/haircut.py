"""If earnings are lower: the deal with SDE cut by each haircut step. Display only.

Uses the same formulas as the main numbers. The manager salary and the debt
payments stay as they are; only SDE moves. Never scored, never a red flag.
"""

from dataclasses import dataclass

from . import formulas
from .config import Config
from .models import ScoreResult
from .report import money, ratio

HEADING = "If earnings are lower (add-back haircut)"
EXPLAIN = ("Sellers often add back costs a new owner will still pay. "
           "This shows what happens if earnings come in lower.")


@dataclass(frozen=True)
class HaircutRow:
    cut: float  # fraction taken off SDE; 0 is the listing as it stands
    sde: float
    cash_flow: float  # cash flow for debt: sde - manager salary
    dscr: float | None
    dscr_note: str  # "no debt", "n/a" or "" when dscr is a number
    cash_return: float | None
    holds: bool | None  # dscr at or above the threshold; None when there is no dscr


@dataclass(frozen=True)
class Haircut:
    rows: list[HaircutRow]
    reason: str  # why there are no rows
    debt_note: str = ""  # one line under the table when DSCR and cash return are n/a


def haircut_table(result: ScoreResult, cfg: Config) -> Haircut:
    """The listing as it stands, then one row per configured cut."""
    m, l = result.metrics, result.listing
    if l.sde is None or l.sde <= 0:
        return Haircut([], m.notes.get("sde_cushion", "sde is zero or negative"))
    threshold = cfg.assumptions.dscr_threshold
    no_debt = m.notes.get("dscr") == "no debt"
    all_debt = None
    if m.annual_debt_service is not None:
        all_debt = m.annual_debt_service + m.seller_annual_debt_service
    rows = []
    for cut in (0.0, *cfg.stress.haircuts):
        sde = l.sde * (1 - cut)
        cash_flow = formulas.cash_flow_for_debt(sde, m.manager_salary)
        d, note, holds = None, "n/a", None
        if no_debt:
            note = "no debt"
        elif m.total_debt_service is not None:
            d = formulas.dscr(cash_flow, m.total_debt_service)
            note, holds = "", d >= threshold
        ret = None
        if all_debt is not None and l.asking_price is not None:
            cash = formulas.cash_in(l.asking_price, cfg.assumptions.down_payment, all_debt)
            ret = formulas.cash_return(cash_flow, all_debt, cash)
        rows.append(HaircutRow(cut, sde, cash_flow, d, note, ret, holds))
    # debt service unknown: say why DSCR and cash return show n/a (same words as the stress test)
    note = ""
    if m.total_debt_service is None:
        note = f"DSCR and cash return are n/a: {m.notes.get('sde_cushion', 'needs debt service, see above')}"
    return Haircut(rows, "", note)


def label(row: HaircutRow) -> str:
    return "As listed" if row.cut == 0 else f"{row.cut:.0%}"


def cells(row: HaircutRow) -> list[str]:
    """The row as table text: cut, SDE, cash flow, DSCR, cash return, holds."""
    held = row.dscr_note if row.holds is None else ("yes" if row.holds else "no")
    return [label(row), money(row.sde), money(row.cash_flow),
            row.dscr_note if row.dscr is None else ratio(row.dscr),
            "n/a" if row.cash_return is None else f"{row.cash_return:.0%}", held]


def headers(cfg: Config) -> list[str]:
    t = cfg.assumptions.dscr_threshold
    return ["Earnings cut", "Earnings (SDE)", "Cash flow for debt", "Loan cover (DSCR)",
            "Cash return / yr", f"Covers loan payments {t:g}×?"]
