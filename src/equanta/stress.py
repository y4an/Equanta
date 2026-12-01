"""Plain words for the earnings stress test (display only)."""

from .config import Config
from .models import Metrics


def _money(x: float) -> str:
    return f"${abs(x):,.0f}"


def cushion_pct(x: float) -> str:
    """A cushion as a whole percent, without its sign. A gap too small to show as 1% says so,
    never "0%" (which reads as no gap at all)."""
    text = f"{abs(x):.0%}"
    return "less than 1%" if text == "0%" and x != 0 else text


def stress_sentence(m: Metrics, cfg: Config, joined: bool = False) -> str | None:
    """One plain sentence, or None when there is no cushion to report.
    joined=True is the short form that follows the DSCR sentence, which has
    already named the threshold, so it is not repeated."""
    if m.sde_cushion is None or m.breakeven_sde is None:
        return None
    pct = cushion_pct(m.sde_cushion)
    if joined:
        if m.sde_cushion < 0:
            return f"Earnings would need to rise {pct} to reach that."
        return f"Earnings can fall {pct} before dropping below that."
    t = cfg.assumptions.dscr_threshold
    to = f" (to {_money(m.breakeven_sde)})"
    if m.sde_cushion < 0:
        return f"Earnings would need to rise {pct}{to} to cover the loan payments {t:g}×."
    return f"Earnings can fall {pct}{to} before the loan payments are no longer covered {t:g}×."


def stress_cell(m: Metrics) -> str:
    # value for tables: the cushion, or why there is none
    if m.sde_cushion is not None:
        if f"{abs(m.sde_cushion):.0%}" == "0%" and m.sde_cushion != 0:
            return "<1%" if m.sde_cushion > 0 else "-<1%"
        return f"{m.sde_cushion:.0%}"
    return "no debt" if m.notes.get("sde_cushion") == "no debt" else "n/a"
