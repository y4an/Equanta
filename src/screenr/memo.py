"""One-page memo per listing."""

import re

from .config import Config
from .models import ScoreResult
from .portfolio import STATUSES, safe_url
from .research import BRAND_NOTE, TOPICS, needs_brand_note, run_label, shown_run
from .report import DISCLAIMER, assumptions_line, md, money, ratio

# Hidden first line in every memo, so cleanup knows the file is ours
MEMO_MARKER = "<!-- screenr-memo -->"

# Matches memo files this tool writes, e.g. 03-sample-co-c.md
MEMO_NAME = re.compile(r"^\d{2,}-[a-z0-9-]*\.md$")


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60].rstrip("-") or "listing"


def memo_filename(rank: int, result: ScoreResult) -> str:
    # rank prefix keeps names unique and sorted
    return f"{rank:02d}-{slug(result.listing.label)}.md"


def _source_line(url: str) -> list[str]:
    if not url:
        return []
    # only a checked http(s) link becomes clickable
    shown = f"<{url}>" if safe_url(url) else f"{md(url)} (not a valid link)"
    return [f"Source: {shown}", ""]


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
    # a "Listing says" column appears only when we kept the source text
    if l.quotes:
        rows = ["| Field | Value | Check | Listing says |", "|---|---|---|---|"]
    else:
        rows = ["| Field | Value | Check |", "|---|---|---|"]
    for field, value in shown.items():
        issue = issues.get(field)
        if issue:
            raw = f'"{md(issue.raw)}"' if issue.raw.strip() else "(blank)"
            row = f"| {field} | {raw} | ⚠ {issue.message} |"
        else:
            row = f"| {field} | {md(value)} | ok |"
        if l.quotes:
            quote = l.quotes.get(field, "")
            row += f' "{md(quote)}" |' if quote else " |"
        rows.append(row)
    return rows


def _metric_rows(result: ScoreResult, cfg: Config) -> list[str]:
    m = result.metrics

    def note(key: str, formula: str) -> str:
        return f"n/a: {m.notes[key]}" if key in m.notes else formula

    rate = "n/a" if m.annual_rate is None else f"{m.annual_rate:.2%}"
    dscr_how = (
        "cash_flow_for_debt / (bank + seller note debt service)"
        if cfg.seller_note.include_in_dscr
        else "cash_flow_for_debt / bank debt service"
    )
    sn = cfg.seller_note
    rows = ["| Metric | Value | How |", "|---|---:|---|"]
    rows += [
        f"| Multiple | {ratio(m.multiple, 'x')} | {note('multiple', 'asking_price / sde')} |",
        f"| Price to revenue | {ratio(m.price_to_revenue)} | {note('price_to_revenue', 'asking_price / revenue')} |",
        f"| Manager salary | {money(m.manager_salary)} | {m.manager_salary_how} |",
        f"| Cash flow for debt | {money(m.cash_flow_for_debt)} | {note('cash_flow_for_debt', 'sde - manager_salary')} |",
        f"| Seller financing | {money(m.seller_financing)} | seller_financing_pct x asking_price |",
        f"| Bank loan | {money(m.loan)} | {note('loan', 'asking_price x (1 - down_payment) - seller_financing')} |",
        f"| Bank rate | {rate} | from [loan_rate] in config |",
        f"| Bank monthly payment | {money(m.monthly_payment)} | amortized over the term |",
        f"| Bank debt service / yr | {money(m.annual_debt_service)} | monthly payment x 12 |",
        f"| Seller note debt service / yr | {money(m.seller_annual_debt_service)} | "
        f"{sn.annual_rate:.2%} over {sn.term_years:g} yrs, starts after {sn.standby_years:g} yr standby |",
        f"| DSCR | {ratio(m.dscr)} | {note('dscr', dscr_how)} |",
        f"| DSCR, bank only | {ratio(m.dscr_bank_only)} | during seller note standby |",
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


def _status_lines(l) -> list[str]:
    # your own status and note; only saved listings have one
    if not l.status:
        return []
    since = f" (since {md(l.status_changed)})" if l.status_changed else ""
    lines = [f"Your status: **{STATUSES.get(l.status, md(l.status))}**{since}  "]
    if l.note:
        lines.append(f"Your note: {md(l.note)}")
    return [*lines, ""]


def _research_lines(l) -> list[str]:
    shown = shown_run(l.research or {})
    if not shown:
        return []
    depth, run = shown
    lines = ["", "## Research", "", f"{run_label(depth, run)}, {md(run['date'])}  "]
    if run.get("brand"):
        lines.append(f"Brand researched: {md(run['brand'])}")
    lines.append("")
    by_topic = sorted(run["findings"], key=lambda f: TOPICS.index(f["topic"]))
    for f in by_topic:
        lines.append(f"- **{f['topic'].capitalize()}:** {md(f['text'])}")
        # the link is raw inside <>: safe_url already bars < > and spaces,
        # and markdown ignores backslash escapes in an autolink
        lines += [f"  - {md(s['title'])}: <{s['url']}>" for s in f["sources"]]
    if needs_brand_note(run):
        lines.append(f"- {BRAND_NOTE}")
    lines += ["", "_Background research, not part of the score._"]
    return lines


def render_memo(rank: int, count: int, result: ScoreResult, cfg: Config) -> str:
    l = result.listing
    lines = [
        MEMO_MARKER,
        f"# {md(l.label)}",
        "",
        f"Rank {rank} of {count} · Score **{result.total:.1f}** / 100 · {md(l.where)}",
        "",
        f"> {DISCLAIMER}",
        "",
        *_source_line(l.source_url),
        *_status_lines(l),
        "## Inputs",
        "",
        *_input_rows(result),
        "",
        "## Metrics",
        "",
        f"Assumptions: {assumptions_line(cfg)}",
        "",
        *_metric_rows(result, cfg),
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
    lines += _research_lines(l)
    lines += ["", "---", "", DISCLAIMER, ""]
    return "\n".join(lines)
