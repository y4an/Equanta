"""Plain words for the earnings stress test (display only)."""

from .config import Config
from .models import Metrics


def _money(x: float) -> str:
    return f"${abs(x):,.0f}"


def stress_sentence(m: Metrics, cfg: Config, with_dollars: bool = True) -> str | None:
    """One plain sentence, or None when there is no cushion to report."""
    if m.sde_cushion is None or m.breakeven_sde is None:
        return None
    t = cfg.assumptions.dscr_threshold
    pct = f"{abs(m.sde_cushion):.0%}"
    to = f" (to {_money(m.breakeven_sde)})" if with_dollars else ""
    if m.sde_cushion < 0:
        return f"Earnings would need to rise {pct}{to} to cover the loan payments {t:g}×."
    return f"Earnings can fall {pct}{to} before the loan payments are no longer covered {t:g}×."


def stress_cell(m: Metrics) -> str:
    # value for tables: the cushion, or why there is none
    if m.sde_cushion is not None:
        return f"{m.sde_cushion:.0%}"
    return "no debt" if m.notes.get("sde_cushion") == "no debt" else "n/a"
