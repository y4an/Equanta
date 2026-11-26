"""One-page memo per listing."""

import re

from .config import Config
from .models import ScoreResult
from .report import DISCLAIMER, assumptions_line, md, money, ratio

# Matches memo files this tool writes, e.g. 03-sample-co-c.md
MEMO_NAME = re.compile(r"^\d{2,}-[a-z0-9-]*\.md$")


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60].rstrip("-") or "listing"


def memo_filename(rank: int, result: ScoreResult) -> str:
    # rank prefix keeps names unique and sorted
    return f"{rank:02d}-{slug(result.listing.label)}.md"


def _input_rows(result: ScoreResult) -> list[str]:
    l = result.listing
    issues = {i.field: i for i in l.issues}
    shown = {
        "name": l.name or "",
        "asking_price": money(l.asking_price) if l.asking_price is not None else "",
        "revenue": money(l.revenue) if l.revenue is not None else "",
        "sde": money(l.sde) if l.sde is not None else "",
        "industry": l.industry or "",
        "years_in_business": f"{l.years_in_business:g}" if l.years_in_business is not None else "",
        "reason_for_sale": l.reason_for_sale or "",
        "seller_financing_pct": (
            f"{l.seller_financing_pct:.0%}" if l.seller_financing_pct is not None else "none"
        ),
    }
    rows = ["| Field | Value | Check |", "|---|---|---|"]
    for field, value in shown.items():
        issue = issues.get(field)
        if issue:
            raw = f'"{md(issue.raw)}"' if issue.raw.strip() else "(blank)"
            rows.append(f"| {field} | {raw} | ⚠ {issue.message} |")
        else:
            rows.append(f"| {field} | {md(value)} | ok |")
    return rows


def _metric_rows(result: ScoreResult) -> list[str]:
    m = result.metrics

    def note(key: str, formula: str) -> str:
        return f"n/a: {m.notes[key]}" if key in m.notes else formula

    rows = ["| Metric | Value | How |", "|---|---:|---|"]
    rows += [
        f"| Multiple | {ratio(m.multiple, 'x')} | {note('multiple', 'asking_price / sde')} |",
        f"| Price to revenue | {ratio(m.price_to_revenue)} | {note('price_to_revenue', 'asking_price / revenue')} |",
        f"| Cash flow for debt | {money(m.cash_flow_for_debt)} | {note('cash_flow_for_debt', 'sde - manager_salary')} |",
        f"| Seller financing | {money(m.seller_financing)} | seller_financing_pct x asking_price |",
        f"| Bank loan | {money(m.loan)} | {note('loan', 'asking_price x (1 - down_payment) - seller_financing')} |",
        f"| Monthly payment | {money(m.monthly_payment)} | amortized over the term |",
        f"| Annual debt service | {money(m.annual_debt_service)} | monthly_payment x 12 |",
        f"| DSCR | {ratio(m.dscr)} | {note('dscr', 'cash_flow_for_debt / annual_debt_service')} |",
    ]
    return rows


def _score_rows(result: ScoreResult) -> list[str]:
    rows = ["| Part | Input | Sub-score | Weight | Points |", "|---|---|---:|---:|---:|"]
    for p in result.parts:
        inp = md(p.raw) + (f" ({md(p.note)})" if p.note else "")
        rows.append(f"| {p.name} | {inp} | {p.score:.1f} | {p.weight:.0%} | {p.points:.1f} |")
    if result.capped:
        rows.append(f"| Sum of parts | | | | {result.raw_total:.1f} |")
        rows.append(f"| **Total (capped)** | {md(result.cap_reason)} | | | **{result.total:.1f}** |")
    else:
        rows.append(f"| **Total** | | | | **{result.total:.1f}** |")
    return rows


def render_memo(rank: int, count: int, result: ScoreResult, cfg: Config) -> str:
    l = result.listing
    lines = [
        f"# {md(l.label)}",
        "",
        f"Rank {rank} of {count} · Score **{result.total:.1f}** / 100 · CSV line {l.row}",
        "",
        f"> {DISCLAIMER}",
        "",
        "## Inputs",
        "",
        *_input_rows(result),
        "",
        "## Metrics",
        "",
        f"Assumptions: {assumptions_line(cfg)}",
        "",
        *_metric_rows(result),
        "",
        "## Score breakdown",
        "",
        *_score_rows(result),
        "",
        "## Red flags to verify",
        "",
    ]
    if result.red_flags or result.capped:
        if result.capped:
            lines.append(f"- {result.cap_reason}")
        lines += [f"- {md(f)}" for f in result.red_flags]
    else:
        lines.append("- None found by screening. That does not mean there are none.")
    lines += ["", "---", "", DISCLAIMER, ""]
    return "\n".join(lines)
