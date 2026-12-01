"""Ranked shortlist as a markdown table."""

import datetime
import re

from .changes import badge_text
from .config import Config
from .models import FIELD_NAMES, ScoreResult, pct_text
from .outside import weak_flag
from .portfolio import STATUSES
from .ratings import RATED_FACTORS, rated_count
from .verdict import verdict

DISCLAIMER = (
    "Screening only. Verify tax returns, bank statements, and quality of "
    "earnings with a lawyer and accountant before any purchase."
)


OUTSIDE_MARK = "◇"
OUTSIDE_MEANING = "uses outside figures (found outside the listing, each labelled by how far it can be trusted)"


def md(text: str) -> str:
    # Listing text is untrusted. Keep it on one line, and escape the
    # characters that could break a table cell or make a link or HTML.
    text = re.sub(r"[\r\n\u2028\u2029\x85]+", " ", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return re.sub(r"([\\`\[\]<>|])", r"\\\1", text)


def money(x: float | None) -> str:
    if x is None:
        return "n/a"
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x):,.0f}"


def ratio(x: float | None, suffix: str = "") -> str:
    return "n/a" if x is None else f"{x:.2f}{suffix}"


def dscr_text(r: ScoreResult) -> str:
    if r.metrics.dscr is None and r.metrics.notes.get("dscr") == "no debt":
        return "no debt"
    return ratio(r.metrics.dscr)


def score_summary(r: ScoreResult) -> str:
    """One line with the score(s): Full picture and On paper for a saved
    listing, a single Score for a CSV row."""
    cap = " (capped)"
    if r.full_total is None:
        return f"Score {r.total:.1f}{cap if r.capped else ''}"
    n = rated_count(r.listing)
    return (f"Full picture {r.full_total:.1f}{cap if r.full_capped else ''} "
            f"(On paper {r.total:.1f}{cap if r.capped else ''}), {n} of {len(RATED_FACTORS)} rated")


def assumptions_line(cfg: Config) -> str:
    a, lr, ms, sn = cfg.assumptions, cfg.loan_rate, cfg.manager_salary, cfg.seller_note
    if lr.mode == "fixed":
        rate = f"{lr.fixed_rate:.2%} bank rate"
    else:
        checked = f" (checked {lr.prime_checked})" if lr.prime_checked else ""
        rate = f"bank rate prime {lr.prime_rate:.2%}{checked} + spread by loan size"
    if ms.mode == "fixed":
        salary = f"{money(ms.fixed)} manager salary"
    else:
        salary = (
            f"manager salary {pct_text(ms.pct_of_revenue)} of revenue "
            f"({money(ms.min)}-{money(ms.max)})"
        )
    note = (
        f"seller note {sn.annual_rate:.2%} over {sn.term_years:g} yrs"
        f"{' counted in DSCR' if sn.include_in_dscr else ' not counted in DSCR'}"
    )
    return (
        f"{pct_text(a.down_payment)} down, {rate}, {a.term_years:g}-year term, "
        f"{salary}, {note}, DSCR threshold {a.dscr_threshold:g}"
    )


def _researched(l) -> str:
    research = l.research or {}
    return "deep" if research.get("deep") else ("quick" if research.get("quick") else "")


def ranked_table(
    results: list[ScoreResult],
    cfg: Config,
    source: str = "",
    memo_names: list[str] | None = None,
    ids: list[int] | None = None,
    show_status: bool = False,
    today: str = "",
) -> str:
    today = today or datetime.date.today().isoformat()
    lines = ["# Equanta shortlist", ""]
    if source:
        lines.append(f"Source: `{source}`  ")
    lines += [f"Assumptions: {assumptions_line(cfg)}", ""]
    id_head, id_rule = ("ID | ", "---:|") if ids else ("", "")
    st_head, st_rule = (" Status | Research | Change |", "---|---|---|") if show_status else ("", "")
    two = any(r.full_total is not None for r in results)
    sc_head, sc_rule = ("Full picture | On paper", "---:|---:") if two else ("Score", "---:")
    sc_head, sc_rule = sc_head + " | Verdict", sc_rule + "|---"
    lines += [
        f"| Rank | {id_head}Listing | {sc_head} | Multiple | Price/Revenue | DSCR | Red flags | Data |{st_head}",
        f"|---:|{id_rule}---|{sc_rule}|---:|---:|---:|---:|:---:|{st_rule}",
    ]
    for i, r in enumerate(results, 1):
        m = r.metrics
        name = md(r.listing.label)
        if memo_names:
            name = f"[{name.replace(']', '')}]({memo_names[i - 1]})"
        score = f"{r.total:.1f}{'*' if r.capped else ''}"
        if two:
            full = "n/a" if r.full_total is None else f"{r.full_total:.1f}{'*' if r.full_capped else ''}"
            score = f"{full} | {score}"
        score += f" | {verdict(r, cfg).label}"
        lines.append(
            f"| {i} | {f'#{ids[i - 1]} | ' if ids else ''}{name} | {score} | "
            f"{ratio(m.multiple, 'x')} | "
            f"{ratio(m.price_to_revenue)} | {dscr_text(r)} | {len(r.red_flags)} | "
            f"{'⚠' if r.has_data_issues else ''}{OUTSIDE_MARK if r.uses_outside else ''} |"
            + (f" {STATUSES.get(r.listing.status, '')} | {_researched(r.listing)} | "
               f"{badge_text(r.listing, today, cfg.recent_days)} |" if show_status else "")
        )

    if any((r.capped or r.full_capped) and r.cap_kind != "outside" for r in results):
        lines += ["", "\\* Score capped: SDE is over the configured share of revenue, "
                  "so multiple and DSCR may be inflated."]
    if any((r.capped or r.full_capped) and r.cap_kind == "outside" for r in results):
        lines += ["", "\\* Score capped: price, revenue or SDE rests on an outside estimate or benchmark."]
    if any(r.uses_outside for r in results):
        lines += ["", f"{OUTSIDE_MARK} = {OUTSIDE_MEANING}"]

    messy = [(i, r) for i, r in enumerate(results, 1) if r.has_data_issues]
    if messy:
        lines += ["", "⚠ = missing or invalid data"
                  + (", or an outside estimate" if any(r.listing.weak_outside for r in results) else "")
                  + ". These rows rank below clean rows.", ""]
        lines.append("## Data issues")
        for i, r in messy:
            lines += ["", f"**{i}. {md(r.listing.label)}** ({md(r.listing.where)})"]
            for issue in r.listing.issues:
                raw = f': "{md(issue.raw)}"' if issue.raw.strip() else ""
                lines.append(f"- {FIELD_NAMES.get(issue.field, issue.field)} {issue.message}{raw}")
            lines += [f"- {md(weak_flag(f))}" for f in r.listing.weak_outside]

    lines += ["", f"_{DISCLAIMER}_", ""]
    return "\n".join(lines)
