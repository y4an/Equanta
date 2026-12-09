"""One-page memo per listing."""

import datetime
import re

from .changes import badge_text, history_lines, nice_date
from .config import Config
from .models import OLD_FIGURE, ScoreResult, pct_text
from .outside import display_warning, label as outside_label, why_not_used
from .portfolio import STATUSES, safe_url
from .research import BRAND_NOTE, TOPICS, needs_brand_note, run_label, shown_run
from .dossier import (ANSWERS, DESK_VIEW, HEADER as DOSSIER_HEADER, LABEL_WORDS, MEANING_HEADING, NOT_ADVICE,
                      one_line_summary, ordered_sections, source_title, tables_for, verdict_link)
from .diligence import HEADING as DILIGENCE_HEADING, INTRO as DILIGENCE_INTRO, diligence
from .glance import glance
from .haircut import EXPLAIN as HAIRCUT_EXPLAIN, HEADING as HAIRCUT_HEADING, cells, haircut_table, headers
from .ratings import footnote
from .afford_text import COLUMNS, TITLE as AFFORD_TITLE, afford
from .sba import lender_match_line, sba_footer, sba_notes
from .outreach import EXPLAIN as OUTREACH_EXPLAIN, HEADING as OUTREACH_HEADING, call_script, first_message, offered
from .seller_email import EXPLAIN as ASK_EXPLAIN, HEADING as ASK_HEADING, email_body
from .stress import stress_cell, stress_sentence
from .verdict import verdict, verdict_sources
from .report import DISCLAIMER, assumptions_line, md, money, ratio

# Hidden first line in every memo, so cleanup knows the file is ours
MEMO_MARKER = "<!-- equanta-memo -->"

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


def _years_text(l) -> str:
    # derived years say where they came from
    if l.years_in_business is None:
        return ""
    text = f"{l.years_in_business:g}"
    return f"{text} ({l.years_source})" if l.years_source else text


def _input_rows(result: ScoreResult) -> list[str]:
    l = result.listing
    issues = {i.field: i for i in l.issues}
    shown = {
        "name": l.name or "",
        "asking_price": money(l.asking_price) if l.asking_price is not None else "",
        "revenue": money(l.revenue) if l.revenue is not None else "",
        "sde": money(l.sde) if l.sde is not None else "",
        "industry": l.industry or "",
        "years_in_business": _years_text(l),
        "reason_for_sale": l.reason_for_sale or "",
        "seller_financing_pct": (
            pct_text(l.seller_financing_pct) if l.seller_financing_pct is not None else "none"
        ),
        "established_year": str(l.established_year) if l.established_year is not None else "",
    }
    if "established_year" not in issues and l.established_year is None:
        del shown["established_year"]  # optional: a row only when the listing gave one
    # a "Listing says" column appears only when we kept the source text
    if l.quotes:
        rows = ["| Field | Value | Check | Listing says |", "|---|---|---|---|"]
    else:
        rows = ["| Field | Value | Check |", "|---|---|---|"]
    by_row = {}
    for fig in l.outside_used.values():
        by_row[fig.target] = by_row[fig.field] = fig
    for field, value in shown.items():
        issue = issues.get(field)
        if field in by_row:  # filled from outside: say where it came from, with its source text
            fig = by_row[field]
            row = f"| {field} | {md(value)} | ◇ outside: {md(fig.chip)} |"
            quote = fig.quote
            if l.quotes:
                row += f' "{md(quote)}" |' if quote else " |"
            rows.append(row)
            continue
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
        f"| Earnings cushion (SDE cushion) | {stress_cell(m)} | "
        f"{note('sde_cushion', f'(sde - breakeven_sde) / sde; breakeven_sde = {cfg.assumptions.dscr_threshold:g} x debt service + manager salary')} |",
        f"| Cash return / yr | {'n/a' if m.cash_return is None else f'{m.cash_return:.0%}'} | "
        f"{note('cash_return', '(cash_flow_for_debt - bank - seller note debt service) / down payment')} |",
    ]
    return rows


def _stress_line(result: ScoreResult, cfg: Config) -> list[str]:
    # plain-words line under the metrics table (SDE cushion, display only)
    s = stress_sentence(result.metrics, cfg)
    return ["", f"{s} (SDE cushion; display only, not scored)"] if s else []


def _haircut_lines(result: ScoreResult, cfg: Config) -> list[str]:
    # the SDE haircut table (display only, not scored)
    t = haircut_table(result, cfg)
    lines = ["", f"## {HAIRCUT_HEADING}", "", HAIRCUT_EXPLAIN, ""]
    if not t.rows:
        return lines + [f"n/a: {t.reason}"]
    lines += [f"| {' | '.join(headers(cfg))} |", "|---|---:|---:|---:|---:|---|"]
    lines += [f"| {' | '.join(cells(r))} |" for r in t.rows]
    return lines + (["", f"{t.debt_note}."] if t.debt_note else [])


def _seller_lines(result: ScoreResult) -> list[str]:
    # the same email text the website copies, as a quote
    body = [("> " + md(x) + "  ") if x else ">" for x in email_body(result).split("\n")]
    return ["", f"## {ASK_HEADING}", "", ASK_EXPLAIN, "", *body]


def _outreach_lines(result: ScoreResult, cfg: Config) -> list[str]:
    # the first message as a quote and the call script as a list; left out when the deal is over
    if not offered(result.listing):
        return []
    body = [("> " + md(x) + "  ") if x else ">" for x in first_message(result, cfg).split("\n")]
    script = [f"{i}. {md(a.text)}  \n   Why: {md(a.why)}" for i, a in enumerate(call_script(result, cfg), 1)]
    return ["", f"## {OUTREACH_HEADING}", "", OUTREACH_EXPLAIN, "", "**First message**", "", *body,
            "", "**Call script**", "", *script]


def _sba_lines(result: ScoreResult, cfg: Config) -> list[str]:
    # display only: plain checks against SBA 7(a) rules, never scored
    marks = {"ok": "✓ ", "check": "! ", "info": ""}
    lines = ["", "## SBA 7(a) notes", "",
             "If you finance this with an SBA 7(a) loan. Display only; it never changes a score.", ""]
    lines += [f"- {marks[n.kind]}{md(n.text)}" for n in sba_notes(result, cfg)]
    before, name, url, after = lender_match_line(cfg)
    return [*lines, "", f"_{md(sba_footer(cfg))}_", "", f"{md(before)} [{md(name)}]({url}) {md(after)}"]


def _diligence_lines(result: ScoreResult, cfg: Config) -> list[str]:
    # display only: checks to arrange before closing, never scored and never a red flag
    d = diligence(result, cfg)
    lines = ["", f"## {DILIGENCE_HEADING}", "", DILIGENCE_INTRO, ""]
    lines += [f"- **{md(t.title)}.** {md(t.text)}" for t in d.items]
    if d.items:
        lines.append("")
    if d.not_stated:
        lines += [f"_{md(d.not_stated)}_", ""]
    return [*lines, md(d.checklist)]


def _afford_lines(result: ScoreResult, cfg: Config) -> list[str]:
    # "Can you afford it?": display only. A memo is a file people share, so it never holds the buyer's cash.
    a = afford(result, cfg)
    if a is None:
        return []
    lines = ["", f"## {AFFORD_TITLE}", "", md(a.lede), "", f"**{md(a.headline)}**"]
    lines += [f"{md(x)}" for x in (a.caution, a.limited, a.assumes, a.ask, *a.cash) if x]
    lines += ["", *[f"- {md(n)}" for n in a.notes]]
    if a.rows:
        lines += ["", f"| {' | '.join(COLUMNS)} |", "|---|---:|---|---|"]
        lines += [f"| {md(x.label)} | {x.amount} | {x.treatment} | {md(x.proof)} |" for x in a.rows]
        lines += ["", md(a.totals or a.flag), "", md(a.owner_note)]
    if a.estimate:
        lines += ["", md(a.estimate)]
    return [*lines, "", f"_{md(a.footer)}_"]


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


def _factor_rows(result: ScoreResult, numbers: dict[str, int]) -> list[str]:
    rows = ["| Factor | Rating | Sub-score | Weight | Points |", "|---|---|---:|---:|---:|"]
    for p in result.factors:
        why = md(p.raw)
        if p.urls:
            why += f" ({md(p.note)}) " + " ".join(f"[{_number(numbers, u)}]" for u in p.urls)
        elif p.note and p.note != p.raw:
            why += f" ({md(p.note)})"
        rows.append(f"| {p.name} | {why.strip()} | {p.score:.1f} | {p.weight:.0%} | {p.points:.1f} |")
    if result.full_capped:
        rows.append(f"| Sum of factors | | | | {result.full_raw_total:.1f} |")
        rows.append(f"| **Full picture (capped)** | {md(result.cap_reason)} | | | **{result.full_total:.1f}** |")
    else:
        rows.append(f"| **Full picture** | | | | **{result.full_total:.1f}** |")
    return rows


def _number(numbers: dict[str, int], url: str) -> int:
    # one number per link across the memo, in order of first use
    return footnote(numbers, url)


def _glance_lines(result: ScoreResult, cfg: Config, numbers: dict[str, int]) -> list[str]:
    favour, checking = glance(result, cfg)

    def items(points, mark, empty):
        if not points:
            return [f"- {empty}"]
        return [f"- {mark} {md(p.text)}" + "".join(f" [{_number(numbers, u)}]" for u in p.urls)
                for p in points]

    return [
        "## At a glance", "",
        "**Working in its favour**", "",
        *items(favour, "✓", "Nothing stands out yet."), "",
        "**Worth checking**", "",
        *items(checking, "!", "Nothing found by screening. That does not mean there is nothing."), "",
    ]


def _sources_lines(numbers: dict[str, int]) -> list[str]:
    # safe_url bars < > and spaces, so the raw link is safe inside <>
    shown = [(n, u) for u, n in numbers.items() if safe_url(u)]
    if not shown:
        return []
    return ["**Sources**", "", *[f"{n}. <{u}>" for n, u in shown], ""]


def _headline(result: ScoreResult) -> str:
    def one(name, total, raw, capped):
        return f"{name} **{total:.1f}**" + (f" (capped from {raw:.1f})" if capped else "")

    if result.full_total is None:
        return one("Score", result.total, result.raw_total, result.capped) + " / 100"
    return (one("Full picture", result.full_total, result.full_raw_total, result.full_capped)
            + " · " + one("On paper", result.total, result.raw_total, result.capped))


def _status_lines(l) -> list[str]:
    # your own status and note; only saved listings have one
    if not l.status:
        return []
    since = f" (since {md(l.status_changed)})" if l.status_changed else ""
    lines = [f"Your stage: **{STATUSES.get(l.status, md(l.status))}**{since}  "]
    if l.next_action or l.next_action_due:
        if l.next_action:
            due = f" (due {md(l.next_action_due)})" if l.next_action_due else ""
            lines.append(f"Your next step: {md(l.next_action)}{due}  ")
        else:
            lines.append(f"Your next step is due: {md(l.next_action_due)}  ")
    if l.note:
        lines.append(f"Your note: {md(l.note)}")
    return [*lines, ""]


SIGNAL_MARKS = {"good": "✓ ", "concern": "! "}  # like the page; info gets none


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
        lines.append(f"- {SIGNAL_MARKS.get(f.get('signal'), '')}**{f['topic'].capitalize()}:** {md(f['text'])}")
        # the link is raw inside <>: safe_url already bars < > and spaces,
        # and markdown ignores backslash escapes in an autolink
        lines += [f"  - {md(s['title'])}: <{s['url']}>" for s in f["sources"]]
    if needs_brand_note(run):
        lines.append(f"- {BRAND_NOTE}")
    lines += ["", "_Background research. It never changes On paper; ratings drawn from it shape Full picture._"]
    return lines


def _dossier_sources(sources) -> list[str]:
    # the link is raw inside <>: safe_url already bars < > and spaces
    return [f"{md(source_title(s))}: <{s['url']}>" for s in sources]


def _dossier_table(tb: dict) -> list[str]:
    cols = [md(c) for c in [*tb["columns"], "Basis", "Source"]]
    lines = ["", f"**{md(tb['title'])}**", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in tb["rows"]:
        basis = LABEL_WORDS[row["label"]] + (f" ({md(row['note'])})" if row.get("note") else "")
        links = "; ".join(_dossier_sources(row["sources"]))
        lines.append("| " + " | ".join([*(md(c) for c in row["cells"]), basis, links]) + " |")
    if tb["sources"]:
        lines += ["", "Sources: " + "; ".join(_dossier_sources(tb["sources"]))]
    return lines


def _dossier_lines(l, verdict_label: str) -> list[str]:
    # the saved buyer's dossier: the verdict first, then every section in a fixed order
    d = l.dossier
    if not d:
        return []
    v = d["verdict"]
    meta = [f"Saved {md(nice_date(d['date']))}", one_line_summary(d)]
    if d.get("brand"):
        meta.append(f"Brand researched: {md(d['brand'])}")
    lines = ["", "## Buyer's dossier", "", DOSSIER_HEADER, "", " · ".join(meta), "",
             f"**{DESK_VIEW}: {ANSWERS[v['answer']]}.** {md(v['summary'])}", "",
             verdict_link(verdict_label), "",
             f"**Price:** {md(v['price_note'])}", "", "**The things that decide it:**", ""]
    lines += [f"{i}. {md(x)}" for i, x in enumerate(v["deciders"], 1)]
    lines += ["", NOT_ADVICE]
    for s in ordered_sections(d):
        lines += ["", f"### {md(s['title'])}", ""]
        for p in s["points"]:
            tag = f"[{LABEL_WORDS[p['label']]}] " if p["label"] else ""
            lines.append(f"- {tag}{md(p['text'])}")
            if p.get("note"):
                lines.append(f"  - Working: {md(p['note'])}")
            lines += [f"  - {x}" for x in _dossier_sources(p["sources"])]
        for tb in tables_for(d, s["key"]):
            lines += _dossier_table(tb)
        lines += ["", f"**{MEANING_HEADING}:**", ""] + [f"- {md(m)}" for m in s["buyer_meaning"]]
    for tb in tables_for(d, None):
        lines += _dossier_table(tb)
    lines += ["", "_Desk research. It never changes a score; ratings and outside figures do._"]
    return lines


OUTSIDE_INTRO = ("Figures found outside the listing, each labelled by how far it can be trusted. "
                 "A figure the listing states itself always wins; an outside one only fills a blank.")


def _outside_lines(result: ScoreResult, cfg: Config) -> list[str]:
    # every saved outside figure with its source text, kind, date and whether it was used
    figs = result.listing.outside
    if not figs:
        return []
    lines = ["", "## Outside figures", "", OUTSIDE_INTRO, ""]
    for f in figs:
        counted = f"counted as {f.eff_kind}" + (f" because it is an {OLD_FIGURE}" if f.stale and f.eff_kind != f.kind else "")
        use = (f"filled the blank in {md(outside_label(f.target))}; {counted}, "
               f"weight {cfg.outside.weight(f.eff_kind):.0%}" if f.used
               else why_not_used(f))
        lines.append(f"- **{md(outside_label(f.field))}: {md(f.shown_value)}** · {md(f.chip)} · as of {md(f.as_of)} · {use}")
        lines.append(f'  - Quote: "{md(f.quote)}"')
        if f.converted:
            lines.append(f"  - Converted by Equanta, not by the source: {md(f.fx_note)}. {f.counted_sentence}")
        if f.note:
            lines.append(f"  - Arithmetic: {md(f.note)}")
        warning = display_warning(f, cfg)
        if warning:
            lines.append(f"  - Check: {md(warning)}")
        lines.append(f"  - Source: <{f.source_url}>" if safe_url(f.source_url)
                     else f"  - Source: {md(f.source_url)} (not a valid link)")
    if result.listing.weak_outside:
        lines += ["", f"_An estimate or benchmark is not checked accounts: the listing stays in the data-issues group, "
                  f"and if price, revenue or SDE rests on one, both scores stop at {cfg.outside.estimate_cap:g}._"]
    return lines


def _change_badges(l, cfg: Config, today: str) -> list[str]:
    # header line, e.g. "Changes: New, Price down 12%"; only saved listings have any
    text = badge_text(l, today, cfg.recent_days)
    return [f"Changes: {text}", ""] if text else []


def _changes_lines(l) -> list[str]:
    # every history entry in plain words, then when it was last checked
    lines = history_lines(l)
    if not lines:
        return []
    checked = [f"Last checked {nice_date(l.last_checked)}."] if l.last_checked else []
    return ["", "## Changes", "", *[f"- {md(x)}" for x in [*lines, *checked]]]


def render_memo(rank: int, count: int, result: ScoreResult, cfg: Config, today: str = "") -> str:
    today = today or datetime.date.today().isoformat()
    l = result.listing
    numbers: dict[str, int] = {}
    vd = verdict(result, cfg)
    vsrc = "".join(f" [{_number(numbers, u)}{' ' + n if n else ''}]" for n, u in verdict_sources(result, cfg))
    glance_part = _glance_lines(result, cfg, numbers)
    factor_part = ["", "## Full picture", "",
                   "On paper plus how the business suits a hands-off, low-risk buyer, "
                   "rated from cited evidence.", "",
                   *_factor_rows(result, numbers)] if result.factors else []
    lines = [
        MEMO_MARKER,
        f"# {md(l.label)}",
        "",
        f"Rank {rank} of {count} · {_headline(result)} · {md(l.where)}",
        "",
        f"**Verdict: {vd.label}**, {vd.meaning}. {md(vd.reason)}{vsrc}",
        "",
        f"> {DISCLAIMER}",
        "",
        *_source_line(l.source_url),
        *_status_lines(l),
        *_change_badges(l, cfg, today),
        *glance_part,
        *_sources_lines(numbers),
        "## Inputs",
        "",
        *_input_rows(result),
        "",
        "## Metrics",
        "",
        f"Assumptions: {assumptions_line(cfg)}",
        "",
        *_metric_rows(result, cfg),
        *_stress_line(result, cfg),
        *_haircut_lines(result, cfg),
        "",
        "## Score breakdown" if not result.factors else "## Score breakdown: On paper",
        "",
        *_score_rows(result),
        *factor_part,
        *_sba_lines(result, cfg),
        *_afford_lines(result, cfg),
        "",
        "## Red flags to verify",
        "",
    ]
    shown = result.shown_flags
    if shown:
        lines += [f"- {md(f)}" for f in shown]
    else:
        lines.append("- None found by screening. That does not mean there are none.")
    lines += _diligence_lines(result, cfg)
    lines += _outside_lines(result, cfg)
    lines += _seller_lines(result)
    lines += _outreach_lines(result, cfg)
    lines += _changes_lines(l)
    lines += _research_lines(l)
    lines += _dossier_lines(l, vd.label)
    lines += ["", "---", "", DISCLAIMER, ""]
    return "\n".join(lines)
