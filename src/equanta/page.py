"""The portfolio as one self-contained web page.

No scripts, no outside fonts or files: it opens offline and can't load
anything. All listing text is escaped, since it may come from web pages.
"""

import datetime
import math
import re
import os
import tempfile
from pathlib import Path
from html import escape
from urllib.parse import quote

from .afford_text import FILE, LOCAL, TITLE as AFFORD_TITLE, afford
from .changes import badges, history_lines
from .config import Config
from .diligence import HEADING as DILIGENCE_HEADING, INTRO as DILIGENCE_INTRO, diligence
from .models import FIELD_NAMES, ScoreResult
from .portfolio import ACTIVE_STAGES, STATUSES, safe_url
from .research import BACKGROUND, BRAND_NOTE, TOPICS, needs_brand_note, run_label, shown_run
from .dossier import (ANSWERS, DESK_VIEW, HEADER as DOSSIER_HEADER, LABEL_WORDS, MEANING_HEADING, NOT_ADVICE,
                      OPEN_KEY, SEE_DOSSIER, one_line_summary, ordered_sections, source_title, tables_for,
                      toggle_text, verdict_link)
from .glance import glance
from .verdict import MOVE, CALL, WATCH, verdict, verdict_sources
from .ratings import RATED_FACTORS, footnote, rated_count
from .stress import stress_cell, stress_sentence
from .outside import display_warning, label as outside_label, why_not_used
from .report import DISCLAIMER, OUTSIDE_MARK, assumptions_line, dscr_text, money, ratio

LANE_GAP = 7.5  # % of the scale two marks need between them to share a lane
MAX_LANES = 5
TIP_CHARS = 30  # longest name in the hover label on the scale
TIP_EDGE = 15  # % from either end where the label lines up with the edge instead of centring


def write_page(path: Path, html: str) -> None:
    """Write the page all at once, so a crash never leaves half a page."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".page-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(html)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def e(text: object) -> str:
    return escape(str(text), quote=True)


def _date(iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(iso)
    except ValueError:
        return e(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def _plural(n: int, word: str, many: str = "") -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


MARK_SVG = (
    '<svg class="mark" viewBox="0 0 30 30" aria-hidden="true">'
    + "".join(
        f'<rect x="{1 + 10 * (i % 3)}" y="{1 + 10 * (i // 3)}" width="8" height="8" rx="1"'
        f'{" class=kept" if i == 4 else ""}/>'
        for i in range(9)
    )
    + "</svg>"
)

FAVICON = (
    "data:image/svg+xml,"
    "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 30 30'%3E"
    "%3Crect width='30' height='30' rx='6' fill='%2317302A'/%3E"
    "%3Crect x='11' y='11' width='8' height='8' rx='1' fill='%23C99A45'/%3E%3C/svg%3E"
)


# --- the scale at the top ---------------------------------------------------

def short_name(name: str) -> str:
    """The headline before any | or - separator, cut at a word if too long."""
    head = re.split(r"\s+[|–—-]\s+|\|", name, maxsplit=1)[0].strip() or name.strip()
    if len(head) <= TIP_CHARS:
        return head
    cut = head[: TIP_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut + "…"


def _big(r: ScoreResult) -> float:
    # the headline score: Full picture for a saved listing, else On paper
    return r.full_total if r.full_total is not None else r.total


def _scores_text(r: ScoreResult) -> str:
    if r.full_total is None:
        return f"Score {r.total:.1f}{' (capped)' if r.capped else ''}"
    return (f"Full picture {r.full_total:.1f}{' (capped)' if r.full_capped else ''} · "
            f"On paper {r.total:.1f}")


def _scale(results: list[ScoreResult]) -> str:
    # place each business on 0-100; nearby marks move to another lane
    lanes: list[float] = []
    marks = []
    stems = []
    order = sorted(range(len(results)), key=lambda i: _big(results[i]))
    placed = {}
    for i in order:
        pos = max(0.0, min(100.0, _big(results[i])))
        lane = next((k for k, last in enumerate(lanes) if pos - last >= LANE_GAP), None)
        if lane is None:
            if len(lanes) < MAX_LANES:
                lanes.append(pos)
                lane = len(lanes) - 1
            else:
                lane = min(range(len(lanes)), key=lambda k: lanes[k])
        lanes[lane] = pos
        placed[i] = (pos, lane)
    for i, r in enumerate(results):
        pos, lane = placed[i]
        rank = i + 1
        kind = "issue" if r.has_data_issues else ("lead" if rank == 1 else "")
        label = f"Rank {rank}: {r.listing.label}, {_scores_text(r)}"
        side = " at-start" if pos < TIP_EDGE else (" at-end" if pos > 100 - TIP_EDGE else "")
        place = f"--x:{pos:.2f}%;--lane:{lane}"
        # the stem is its own element, so only the circle can be hovered or clicked
        stems.append(f'<span class="stem" style="{place}"></span>')
        marks.append(
            f'<a class="pin {kind}{side}" href="#listing-{rank}" style="{place}" '
            f'aria-label="{e(label)}"><span class="n">{rank}</span>'
            f'<span class="tip" aria-hidden="true"><b>{e(short_name(r.listing.label))}</b>'
            f'{e(_scores_text(r))}</span></a>'
        )
    lanes_used = max(1, len(lanes))
    ticks = "".join(f'<span class="tick" style="--x:{t}%">{t}</span>' for t in (0, 25, 50, 75, 100))
    return (
        f'<figure class="scale" style="--lanes:{lanes_used}">'
        f'<div class="track">{"".join(stems)}{"".join(marks)}<div class="rule"></div>{ticks}</div>'
        '<figcaption>Every saved business on one 0–100 scale. Select a number to jump to it. '
        'Hollow marks have missing or invalid data.</figcaption></figure>'
    )


# --- one listing --------------------------------------------------------------

def _parts(r: ScoreResult) -> str:
    bar = "".join(
        f'<span class="seg s{k}" style="--w:{p.points:.2f}%" title="{e(p.name)}: {p.points:.1f} points"></span>'
        for k, p in enumerate(r.parts)
    )
    rows = "".join(
        f'<tr><th scope="row"><i class="key s{k}"></i>{e(p.name)}</th>'
        f'<td>{e(p.raw)}{f" <small>({e(p.note)})</small>" if p.note else ""}</td>'
        f'<td class="num opt">{p.score:.0f}</td><td class="num opt">{p.weight:.0%}</td>'
        f'<td class="num">{p.points:.1f}</td></tr>'
        for k, p in enumerate(r.parts)
    )
    total = (
        f'<tr class="sum"><th scope="row">Total, capped</th><td>{e(r.cap_reason)}</td><td class="opt"></td><td class="opt"></td>'
        f'<td class="num">{r.total:.1f}</td></tr>'
        if r.capped
        else f'<tr class="sum"><th scope="row">Total</th><td></td><td class="opt"></td><td class="opt"></td><td class="num">{r.total:.1f}</td></tr>'
    )
    return (
        f'<div class="bar" role="img" aria-label="Score made of {len(r.parts)} parts">{bar}</div>'
        '<table class="parts"><thead><tr><th scope="col">Part</th><th scope="col">Input</th>'
        '<th scope="col" class="num opt">Sub-score</th><th scope="col" class="num opt">Weight</th>'
        f'<th scope="col" class="num">Points</th></tr></thead><tbody>{rows}{total}</tbody></table>'
    )


def _refs(urls, numbers: dict[str, int]) -> str:
    # numbered source links; one number per link across the listing
    marks = []
    for u in urls:
        if not safe_url(u):
            continue
        n = footnote(numbers, u)
        marks.append(f'<a href="{e(u)}" rel="noopener noreferrer" target="_blank">{n}</a>')
    return f' <sup class="src">{" ".join(marks)}</sup>' if marks else ""


def _factors(r: ScoreResult, numbers: dict[str, int]) -> str:
    if not r.factors:
        return ""
    rows = []
    for p in r.factors:
        if p.urls:
            why = f"{e(p.raw)} <small>({e(p.note)})</small>{_refs(p.urls, numbers)}"
        elif p.raw == p.note:  # not rated yet
            why = f'<span class="quiet">{e(p.raw)}</span>'
        else:
            why = e(p.raw) + (f" <small>({e(p.note)})</small>" if p.note else "")
        rows.append(f'<tr><th scope="row">{e(p.name)}</th><td>{why}</td>'
                    f'<td class="num opt">{p.score:.0f}</td><td class="num opt">{p.weight:.0%}</td>'
                    f'<td class="num">{p.points:.1f}</td></tr>')
    label = "Full picture, capped" if r.full_capped else "Full picture"
    reason = e(r.cap_reason) if r.full_capped else ""
    rows.append(f'<tr class="sum"><th scope="row">{label}</th><td>{reason}</td><td class="opt"></td>'
                f'<td class="opt"></td><td class="num">{r.full_total:.1f}</td></tr>')
    return (
        '<h4 class="sub">Full picture</h4>'
        '<p class="quiet small">On paper plus how well it suits a hands-off, low-risk buyer, '
        'rated from cited evidence.</p>'
        '<table class="parts"><thead><tr><th scope="col">Factor</th><th scope="col">Rating</th>'
        '<th scope="col" class="num opt">Sub-score</th><th scope="col" class="num opt">Weight</th>'
        f'<th scope="col" class="num">Points</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
    )


VERDICT_CLASS = {MOVE: "move", CALL: "call", WATCH: "watch"}  # anything else is "pass"


def _verdict_class(label: str) -> str:
    return VERDICT_CLASS.get(label, "pass")


def _verdict_sources(r: ScoreResult, cfg: Config, numbers: dict[str, int]) -> str:
    # numbered links to what the verdict rests on; same numbers as the footnotes
    marks = []
    for name, u in verdict_sources(r, cfg):
        n = footnote(numbers, u)
        text = f"{n} {e(name)}" if name else str(n)
        marks.append(f'<a href="{e(u)}" rel="noopener noreferrer" target="_blank">{text}</a>')
    if not marks:
        return ' <span class="quiet vsrc">no sources yet</span>' if r.factors else ""
    return f' <span class="vsrc">Sources: {" ".join(marks)}</span>'


def _glance(r: ScoreResult, cfg: Config, numbers: dict[str, int]) -> str:
    favour, checking = glance(r, cfg)
    v = verdict(r, cfg)
    vsrc = _verdict_sources(r, cfg, numbers)

    def items(points, empty):
        if not points:
            return f'<p class="quiet">{empty}</p>'
        return "<ul>" + "".join(f"<li>{e(p.text)}{_refs(p.urls, numbers)}</li>" for p in points) + "</ul>"

    return (
        f'<p class="verdict-line {_verdict_class(v.label)}"><b>{e(v.label)}</b>: {e(v.meaning)}. {e(v.reason)}{vsrc}</p>'
        '<section class="glance">'
        f'<div class="good"><h4>Working in its favour</h4>{items(favour, "Nothing stands out yet.")}</div>'
        f'<div class="bad"><h4>Worth checking</h4>'
        f'{items(checking, "Nothing found by screening. That does not mean there is nothing.")}</div>'
        '</section>'
    )


def _stress(r: ScoreResult, cfg: Config) -> str:
    m = r.metrics
    s = stress_sentence(m, cfg)
    if not s:
        # no debt or n/a: the same words as the memo's table
        cell = stress_cell(m)
        s = cell if cell == "no debt" else f"{cell}: {m.notes.get('sde_cushion', 'not worked out')}"
    return f'<h4>Earnings cushion</h4><p>{e(s)} <small class="quiet">(SDE cushion; not scored)</small></p>'


def _afford(r: ScoreResult, cfg: Config, cash: float | None, where: str) -> str:
    # "Can you afford it?": display only. The buyer's cash shows only on the page served on this Mac.
    a = afford(r, cfg, cash, where)
    if a is None:
        return ""
    lines = [a.lede, a.headline, a.caution, a.limited, a.assumes, a.ask, *a.cash, *a.notes]
    out = [f"<h4>{e(AFFORD_TITLE)}</h4>", "".join(f"<p>{e(x)}</p>" for x in lines if x)]
    if a.rows:
        items = "".join(f"<li>{e(x.label)}: {e(x.amount)}, lenders usually {e(x.treatment)}"
                        f"{(' (' + e(x.proof) + ')') if x.proof else ''}</li>" for x in a.rows)
        out.append(f'<ul class="flags">{items}</ul><p>{e(a.totals or a.flag)}</p><p class="quiet">{e(a.owner_note)}</p>')
    if a.estimate:
        out.append(f'<p class="quiet">{e(a.estimate)}</p>')
    return "".join(out) + f'<p class="quiet">{e(a.footer)}</p>'


def _flags(r: ScoreResult) -> str:
    flags = r.shown_flags
    if not flags:
        return '<p class="quiet">No red flags found by screening. That does not mean there are none.</p>'
    return '<ul class="flags">' + "".join(f"<li>{e(f)}</li>" for f in flags) + "</ul>"


def _diligence(r: ScoreResult, cfg: Config) -> str:
    # display only: checks to arrange before closing, never scored and never a red flag
    d = diligence(r, cfg)
    items = "".join(f"<li><b>{e(t.title)}.</b> {e(t.text)}</li>" for t in d.items)
    return (f'<h4>{e(DILIGENCE_HEADING)}</h4><p class="quiet">{e(DILIGENCE_INTRO)}</p>'
            + (f'<ul class="dd-list">{items}</ul>' if items else "")
            + (f'<p class="quiet">{e(d.not_stated)}</p>' if d.not_stated else "")
            + f'<p class="quiet">{e(d.checklist)}</p>')


def _quotes(r: ScoreResult) -> str:
    q = r.listing.quotes
    if not q:
        return ""
    items = "".join(
        f"<div><dt>{e(FIELD_NAMES.get(field, field))}</dt><dd>“{e(text)}”</dd></div>"
        for field, text in q.items()
    )
    return f'<h4>What the listing says</h4><dl class="quotes">{items}</dl>'


def _outside(r: ScoreResult, cfg: Config) -> str:
    # figures found outside the listing, each with its kind, source and source text
    figs = r.listing.outside
    if not figs:
        return ""
    items = "".join(
        f"<div><dt>{e(outside_label(f.field))}: {e(f.shown_value)}</dt>"
        f"<dd><b>{e(OUTSIDE_MARK)} {e(f.chip)}</b>. As of {e(f.as_of)}. "
        f"{'Filled a blank.' if f.used else e(why_not_used(f))} “{e(f.quote)}”"
        + (f" Converted by Equanta, not by the source: {e(f.fx_note)}. {e(f.counted_sentence)}" if f.converted else "")
        + (f" Arithmetic: {e(f.note)}." if f.note else "")
        + (f' <b>{e(display_warning(f, cfg))}</b>' if display_warning(f, cfg) else "")
        + (f' <a href="{e(f.source_url)}" rel="noopener noreferrer" target="_blank">Source</a>' if safe_url(f.source_url) else "")
        + "</dd></div>"
        for f in figs
    )
    return f'<h4>Outside figures</h4><dl class="quotes">{items}</dl>'


def _outside_chips(r: ScoreResult) -> str:
    return "".join(f'<span class="status" title="Found outside the listing">{e(OUTSIDE_MARK)} {e(outside_label(f.target))}: {e(f.chip)}</span>'
                   for f in r.listing.outside_used.values())


def _meta(r: ScoreResult) -> str:
    l = r.listing
    bits = []
    if l.industry:
        bits.append(e(l.industry))
    if l.years_in_business is not None and math.isfinite(l.years_in_business):
        bits.append(_plural(int(l.years_in_business), "year") if l.years_in_business == int(l.years_in_business)
                    else f"{l.years_in_business:g} years")
    if l.asking_price is not None:
        bits.append(f"{money(l.asking_price)} asking")
    if l.revenue is not None:
        bits.append(f"{money(l.revenue)} revenue")
    return ", ".join(bits)


def _status(l) -> str:
    # "new" is the default, so it shows nothing
    if not l.status or l.status == "new" or l.status not in STATUSES:
        return ""
    since = f" since {_date(l.status_changed)}" if l.status_changed else ""
    return (f'<span class="status {l.status}" title="Your stage{since}">'
            f'{e(STATUSES[l.status])}</span>')


def _due(l, today: str) -> str:
    # the next step's due date; Overdue is judged on this Mac's own date (`today`)
    due = l.next_action_due
    if (l.status or "new") not in ACTIVE_STAGES:
        return ""  # a Bought or Passed deal is over: no due tag, never overdue
    try:
        day = datetime.date.fromisoformat(due)
        now = datetime.date.fromisoformat(today)
    except ValueError:
        return ""
    if len(due) != 10:
        return ""
    text = f"{day.day} {day.strftime('%b')}" + ("" if day.year == now.year else f" {day.year}")
    late = day < now
    return (f'<span class="chg due{" overdue" if late else ""}" title="Your next step">'
            f'{"Overdue, was due" if late else "Due"} {e(text)}</span>')


def _research(l, pid: int | None, numbers: dict[str, int]) -> str:
    # Claude's sourced research; background only, never part of the score
    if not l.status:
        return ""  # a CSV row: no portfolio, no research
    shown = shown_run(l.research or {})
    if not shown:
        if pid is None:
            return ""
        if l.dossier:  # the dossier is the research, so never say there is none
            return f'<section class="research"><h4>Research</h4><p class="quiet">{e(SEE_DOSSIER)}</p></section>'
        return ('<section class="research"><h4>Research</h4>'
                '<p class="quiet">No research yet. Ask Claude to research this listing.</p></section>')
    depth, run = shown
    rows = []
    for f in sorted(run["findings"], key=lambda f: TOPICS.index(f["topic"])):
        marks = []
        for src in f["sources"]:
            n = footnote(numbers, src["url"])
            marks.append(f'<a href="{e(src["url"])}" title="{e(src["title"])}" '
                         f'rel="noopener noreferrer" target="_blank">{n}</a>')
        signal = f.get("signal", "info")
        mark = {"good": '<i class="sig good" title="In its favour">✓</i>',
                "concern": '<i class="sig bad" title="Worth checking">!</i>'}.get(signal, "")
        rows.append(f'<div><dt>{e(f["topic"].capitalize())}</dt>'
                    f'<dd>{mark}{e(f["text"])} <sup class="src">{" ".join(marks)}</sup></dd></div>')
    brand = f'<p class="quiet">{e(BRAND_NOTE)}</p>' if needs_brand_note(run) else ""
    return (
        '<section class="research"><h4>Research</h4>'
        f'<p class="rmeta">{e(run_label(depth, run))}, {_date(run["date"])}</p>'
        f'<dl class="findings">{"".join(rows)}</dl>{brand}'
        f'<p class="quiet small">{e(BACKGROUND)}</p></section>'
    )


def _dossier_links(sources) -> str:
    return "".join(f'<a href="{e(s["url"])}" rel="noopener noreferrer" target="_blank">{e(source_title(s))}</a> '
                   for s in sources)


def _dossier_table(tb: dict) -> str:
    head = "".join(f'<th scope="col">{e(c)}</th>' for c in [*tb["columns"], "Basis", "Source"])
    rows = "".join(
        "<tr>" + "".join(f"<td>{e(c)}</td>" for c in row["cells"])
        + f'<td><span class="dchip">{e(LABEL_WORDS[row["label"]])}</span>'
        + (f' <span class="quiet small">{e(row["note"])}</span>' if row.get("note") else "")
        + f"</td><td>{_dossier_links(row['sources'])}</td></tr>"
        for row in tb["rows"])
    links = f'<p class="quiet small">Sources: {_dossier_links(tb["sources"])}</p>' if tb["sources"] else ""
    return (f'<div class="dtable"><h5>{e(tb["title"])}</h5><div class="dscroll">'
            f'<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>{links}</div>')


def _dossier(l, verdict_label: str) -> str:
    # the saved buyer's dossier: the verdict first, every section folded; display only
    d = l.dossier
    if not d:
        return ""
    v = d["verdict"]
    deciders = "".join(f"<li>{e(x)}</li>" for x in v["deciders"])
    meta = [f"Saved {_date(d['date'])}", e(one_line_summary(d))]
    if d.get("brand"):
        meta.append(f"Brand researched: {e(d['brand'])}")
    parts = []
    for s in ordered_sections(d):
        pts = []
        for p in s["points"]:
            chip = f'<span class="dchip">{e(LABEL_WORDS[p["label"]])}</span> ' if p["label"] else ""
            work = f'<span class="quiet small"> Working: {e(p["note"])}</span>' if p.get("note") else ""
            links = f' <span class="quiet small">{_dossier_links(p["sources"])}</span>' if p["sources"] else ""
            pts.append(f"<li>{chip}{e(p['text'])}{work}{links}</li>")
        tables = "".join(_dossier_table(tb) for tb in tables_for(d, s["key"]))
        meaning = "".join(f"<li>{e(m)}</li>" for m in s["buyer_meaning"])
        parts.append(f'<div class="dsec"><h5>{e(s["title"])}</h5>'
                     f'<p class="meaning"><b>{e(MEANING_HEADING)}</b></p><ul>{meaning}</ul>'
                     f'<details{" open" if s["key"] == OPEN_KEY else ""}>'
                     f'<summary>{e(toggle_text(s["key"], len(s["points"])))}</summary><ul>{"".join(pts)}</ul>'
                     f'{tables}</details></div>')
    loose = "".join(_dossier_table(tb) for tb in tables_for(d, None))
    return (
        '<section class="research dossier"><h4>Buyer\'s dossier</h4>'
        f'<p class="quiet">{e(DOSSIER_HEADER)}</p>'
        f'<p class="rmeta">{" · ".join(meta)}</p>'
        f'<p><b>{e(DESK_VIEW)}: {e(ANSWERS[v["answer"]])}.</b> {e(v["summary"])}</p>'
        f'<p class="quiet small">{e(verdict_link(verdict_label))}</p>'
        f'<p><b>Price:</b> {e(v["price_note"])}</p><p><b>The things that decide it:</b></p><ol>{deciders}</ol>'
        f'<p class="quiet small">{e(NOT_ADVICE)}</p>'
        f'{"".join(parts)}{loose}'
        '<p class="quiet small">Desk research. It never changes a score; ratings and outside figures do.</p></section>'
    )


def _note(l) -> str:
    out = ""
    if l.next_action:
        out += f'<h4>Your next step</h4><p class="note">{e(l.next_action)}</p>'
    if l.note:
        out += f'<h4>Your note</h4><p class="note">{e(l.note)}</p>'
    return out


def _badges(l, today: str, cfg: Config) -> str:
    # New, Price down 12%, Changed, No longer listed
    return "".join(f'<span class="chg {b.kind}">{e(b.text)}</span>'
                   for b in badges(l, today, cfg.recent_days))


def _changes(l) -> str:
    lines = history_lines(l)
    if not lines:
        return ""
    return ('<h4>Changes</h4><ul class="chglist">'
            + "".join(f"<li>{e(x)}</li>" for x in lines) + "</ul>")


def _row(rank: int, r: ScoreResult, memo: str | None, pid: int | None, cfg: Config,
         app: bool = False, today: str = "", cash: float | None = None) -> str:
    l, m = r.listing, r.metrics
    numbers: dict[str, int] = {}  # source links, numbered in the order they first appear
    glance_html = _glance(r, cfg, numbers)
    vd = verdict(r, cfg)
    factors_html = _factors(r, numbers)
    research_html = _dossier(l, vd.label) + _research(l, pid, numbers)
    n_flags = len(r.flags)
    links = []
    if memo:
        links.append(f'<a href="./{e(quote(memo))}">Open the full memo</a>')
    if l.source_url and safe_url(l.source_url):
        links.append(f'<a href="{e(l.source_url)}" rel="noopener noreferrer" target="_blank">View the original listing</a>')
    if pid is not None:
        links.append(f'<span class="pid">Portfolio ID {pid}. Track it with <code>equanta status {pid} contacted</code>, '
                     f'or remove it with <code>equanta remove {pid}</code></span>')
    if app and pid is not None:  # only on the page served by `equanta open`
        links.append(f'<button type="button" class="rm" data-id="{int(pid)}" data-name="{e(l.label)}">Remove</button>')
    if r.full_total is None:
        score_note = '<small class="capped">capped</small>' if r.capped else ""
    else:
        n = rated_count(l)
        score_note = (
            ('<small class="capped">capped</small>' if r.full_capped else "")
            + f'<small class="paper">On paper {r.total:.1f}</small>'
            + (f'<small class="paper">{n} of {len(RATED_FACTORS)} rated</small>' if n < len(RATED_FACTORS) else "")
        )
    return f"""
<li class="listing{' has-issues' if r.has_data_issues else ''}{' lead' if rank == 1 and not r.has_data_issues else ''}{' is-passed' if l.status == 'passed' else ''}{' is-gone' if l.gone else ''}" id="listing-{rank}">
  <details>
    <summary>
      <span class="rank">{rank}</span>
      <span class="who"><span class="name">{e(l.label)}</span>{_status(l)}{_due(l, today)}{_outside_chips(r)}{_badges(l, today, cfg)}{'<span class="researched">Researched</span>' if (l.research or {}).get('deep') else ''}<span class="meta">{_meta(r)}</span></span>
      <span class="score"><b>{_big(r):.1f}</b>{score_note}<small class="badge {_verdict_class(vd.label)}">{e(vd.label)}</small></span>
      <span class="fig"><span>Multiple</span><b>{ratio(m.multiple, '×')}</b></span>
      <span class="fig"><span>Price to revenue</span><b>{ratio(m.price_to_revenue)}</b></span>
      <span class="fig"><span>DSCR</span><b>{e(dscr_text(r))}</b></span>
      <span class="fig flagcount{' none' if not n_flags else ''}"><span>Red flags</span><b>{n_flags}</b></span>
    </summary>
    <div class="body">
      {glance_html}
      <section><h4>Why this score</h4>{'<h4 class="sub">On paper</h4>' if r.factors else ''}{_parts(r)}{factors_html}{research_html}</section>
      <section>{_note(l)}{_stress(r, cfg)}{_afford(r, cfg, cash, LOCAL if app else FILE)}{_changes(l)}<h4>Check before going further</h4>{_flags(r)}{_diligence(r, cfg)}{_quotes(r)}{_outside(r, cfg)}
        <p class="links">{''.join(links)}</p></section>
    </div>
  </details>
</li>"""


# --- page -----------------------------------------------------------------------

def render_page(
    results: list[ScoreResult],
    cfg: Config,
    memo_names: list[str] | None = None,
    ids: list[int] | None = None,
    today: str = "",
    app: dict | None = None,  # set only by `equanta open` (see app.py)
    cash: float | None = None,  # the buyer's cash; shown only on that page, never in a saved file
) -> str:
    today = today or datetime.date.today().isoformat()
    clean = [(i, r) for i, r in enumerate(results, 1) if not r.has_data_issues]
    messy = [(i, r) for i, r in enumerate(results, 1) if r.has_data_issues]

    def rows(items):
        return "".join(
            _row(i, r, memo_names[i - 1] if memo_names else None, ids[i - 1] if ids else None, cfg, bool(app), today, cash)
            for i, r in items
        )

    messy_block = ""
    if messy:
        messy_block = (
            '<section class="group"><h2>Needs better data</h2>'
            '<p class="lede">These have missing or invalid numbers, or rest on an estimate, so they rank below the rest. '
            "Fill in the gaps and they move up on their own.</p>"
            f'<ol class="listings">{rows(messy)}</ol></section>'
        )
    count = _plural(len(results), "business", "businesses")
    two = any(r.full_total is not None for r in results)
    score_head = "Full picture" if two else "Score"
    lede = (
        "A first filter, not a verdict. Each business gets two scores. <b>On paper</b> is how its own numbers "
        "hold up against a lender’s math and your settings. <b>Full picture</b> adds how well it suits a "
        "hands-off, low-risk buyer, rated from cited research. It’s screening only and not financial advice."
        if two else
        "A first filter, not a verdict. Each score shows how a listing’s own numbers hold up "
        "against a lender’s math and your settings. It’s screening only and not financial advice."
    )
    csp, extra_head, extra_body = "", "", ""
    if app:
        from .app import page_parts  # app imports this module

        csp, extra_head, extra_body = page_parts(app)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'{csp}">{extra_head}
<meta name="referrer" content="no-referrer">
<title>Equanta: {count}, ranked</title>
<link rel="icon" href="{FAVICON}">
<style>{CSS}</style>
</head>
<body>
<header class="top">
  <a class="brand" href="#top" id="top">{MARK_SVG}<span>Equanta</span></a>
  <span class="asof">Scored {_date(today)}</span>
</header>
<main>
  <section class="intro">
    <h1>{count}, ranked by how well they screen.</h1>
    <p class="lede">{lede}</p>
  </section>
  {_scale(results)}
  <section class="group">
    <h2>Ranked</h2>
    <div class="cols" aria-hidden="true"><span></span><span></span><span>{score_head}</span><span>Multiple</span><span>Price to revenue</span><span>DSCR</span><span>Red flags</span></div>
    <ol class="listings">{rows(clean) if clean else '<li class="quiet">Nothing has complete data yet.</li>'}</ol>
  </section>
  {messy_block}
  {extra_body}
</main>
<footer class="foot">
  <p class="disclaimer">{e(DISCLAIMER)}</p>
  <p><b>Assumptions used:</b> {e(assumptions_line(cfg))}. Change them in <code>config.toml</code>; every listing is rescored the next time you run <code>equanta report</code>.</p>
</footer>
</body>
</html>
"""


CSS = """
:root {
  --paper: #EEF2EC; --sheet: #F7F9F5; --ink: #17302A; --soft: #4D635B;
  --rule: #C9D3CB; --brass: #A87B2D; --brass-text: #7F5C1E;
  --sage: #2E6B4F; --ochre: #8C6210; --garnet: #A63446;
  --s0: #17302A; --s1: #3F6B5C; --s2: #A87B2D; --s3: #7F9A8E; --s4: #C9B48A;
  --display: Optima, Candara, "URW Classico", "Segoe UI", sans-serif;
  --text: "Avenir Next", Avenir, "Segoe UI", "Helvetica Neue", system-ui, sans-serif;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #102019; --sheet: #162A23; --ink: #E2EAE4; --soft: #9DB2A9;
    --rule: #2B4139; --brass: #D2A85A; --brass-text: #DDB56A;
    --sage: #74C29C; --ochre: #E0AE4F; --garnet: #EE8C9A;
    --s0: #E2EAE4; --s1: #74A893; --s2: #D2A85A; --s3: #4F6E62; --s4: #8A7A55;
  }
}
* { box-sizing: border-box; }
html { background: var(--paper); color: var(--ink); scroll-behavior: smooth; }
body {
  margin: 0; font: 400 17px/1.55 var(--text);
  font-variant-numeric: tabular-nums lining-nums;
  -webkit-font-smoothing: antialiased;
}
a { color: inherit; text-underline-offset: 3px; text-decoration-thickness: 1px; }
a:hover { color: var(--brass-text); }
:focus-visible { outline: 2px solid var(--brass); outline-offset: 3px; border-radius: 2px; }
code { font: inherit; font-weight: 600; }
.top, main, .foot { width: min(1120px, 100% - 40px); margin-inline: auto; }

/* header */
.top { display: flex; align-items: center; justify-content: space-between; padding: 28px 0 0; }
.brand { display: inline-flex; align-items: center; gap: 12px; text-decoration: none;
  font: 600 22px/1 var(--display); letter-spacing: .01em; }
.mark { width: 26px; height: 26px; }
.mark rect { fill: none; stroke: currentColor; stroke-width: 1.4; }
.mark rect.kept { fill: var(--brass); stroke: var(--brass); }
.asof { color: var(--soft); font-size: 15px; }

/* intro */
.intro { padding: 72px 0 8px; max-width: 760px; }
h1 { font: 500 clamp(36px, 5.6vw, 64px)/1.05 var(--display); letter-spacing: -.012em; margin: 0 0 22px; text-wrap: balance; }
.lede { color: var(--soft); max-width: 62ch; margin: 0; }

/* the scale: the one bold element */
/* vertical layout, all from these: lanes are --step apart, a circle's bottom sits --lift above the
   top of the rule, and the track is --head taller than its lanes (room for the biggest circle) */
.scale { margin: 64px 0 24px; padding: 0;
  --step: 40px; --rule-bottom: 30px; --rule-height: 2px; --lift: 10px; --head: 64px; }
.track { position: relative; height: calc(var(--lanes) * var(--step) + var(--head)); }
.rule { position: absolute; left: 0; right: 0; bottom: var(--rule-bottom); height: var(--rule-height); background: var(--ink); }
.rule::before { content: ""; position: absolute; inset: -6px 0 auto; height: 14px;
  background: repeating-linear-gradient(90deg, var(--ink) 0 1px, transparent 1px 10%); opacity: .35; }
.tick { position: absolute; bottom: 0; left: var(--x); transform: translateX(-50%); font-size: 13px; color: var(--soft); }
.tick:first-of-type { transform: none; }
.tick:last-of-type { transform: translateX(-100%); }
/* stems sit before the pins in the page, so every circle paints above every stem;
   each runs from the top of the rule up to the bottom of its own circle */
.stem { position: absolute; left: var(--x); bottom: calc(var(--rule-bottom) + var(--rule-height)); width: 1px;
  height: calc(var(--lift) + var(--lane) * var(--step)); transform: translateX(-50%);
  background: var(--ink); opacity: .45; pointer-events: none; }
/* the link is just the circle, standing on top of its stem; the number inside
   only draws, so growing it never changes the hit area */
.pin { position: absolute; left: var(--x);
  bottom: calc(var(--rule-bottom) + var(--rule-height) + var(--lift) + var(--lane) * var(--step));
  transform: translateX(-50%); text-decoration: none; display: block;
  width: 30px; height: 30px; border-radius: 50%; }
.pin .n { display: grid; place-items: center; width: 100%; height: 100%; border-radius: 50%;
  background: var(--ink); color: var(--paper); font: 600 14px/1 var(--text); transition: transform .15s ease;
  pointer-events: none; }
.pin.lead { width: 36px; height: 36px; }
.pin.lead .n { background: var(--brass-text); color: var(--paper); font-size: 16px; }
.pin.issue .n { background: var(--paper); color: var(--ink); box-shadow: inset 0 0 0 1.5px var(--ink); }
.pin:hover .n, .pin:focus-visible .n { transform: scale(1.12); }
.tip { position: absolute; bottom: calc(100% + 10px); left: 50%; transform: translate(-50%, 4px);
  display: flex; flex-direction: column; gap: 2px; padding: 8px 12px; border-radius: 6px;
  width: max-content; max-width: min(280px, calc(100vw - 48px));  /* wraps on a 320px phone, never scrolls the page sideways */
  background: var(--ink); color: var(--paper); font: 400 13px/1.3 var(--text);
  box-shadow: 0 6px 18px -8px rgba(23, 48, 42, .55);
  opacity: 0; visibility: hidden; pointer-events: none; transition: opacity .15s ease, transform .15s ease; z-index: 2; }
.tip b { font: 500 16px/1.2 var(--display); }
.at-start .tip { left: 0; transform: translate(-6px, 4px); }
.at-end .tip { left: auto; right: 0; transform: translate(6px, 4px); }
.pin:hover .tip, .pin:focus-visible .tip { opacity: 1; visibility: visible; transform: translate(-50%, 0); }
.at-start:hover .tip, .at-start:focus-visible .tip { transform: translate(-6px, 0); }
.at-end:hover .tip, .at-end:focus-visible .tip { transform: translate(6px, 0); }
.pin:hover, .pin:focus-visible { z-index: 3; }
.scale figcaption { color: var(--soft); font-size: 15px; margin-top: 18px; max-width: 70ch; }

/* groups */
.group { margin-top: 56px; }
h2 { font: 500 30px/1.2 var(--display); margin: 0 0 6px; }
.group .lede { margin-bottom: 10px; }
.listings { list-style: none; margin: 0; padding: 0; border-top: 2px solid var(--ink); }
.cols, summary {
  display: grid; align-items: baseline; column-gap: 20px;
  grid-template-columns: 44px minmax(0, 1fr) 96px 88px 88px 78px 78px;
}
.cols { padding: 22px 0 8px; color: var(--soft); font-size: 13px; }
.cols span { text-align: right; }

/* one listing */
.listing { border-bottom: 1px solid var(--rule); }
summary { list-style: none; cursor: pointer; padding: 22px 0; }
summary::-webkit-details-marker { display: none; }
summary:hover .name { text-decoration: underline; text-decoration-color: var(--brass); text-underline-offset: 5px; }
.rank { font: 500 26px/1 var(--display); color: var(--soft); }
.listing.lead .rank { color: var(--brass-text); }
.who { display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 10px; }
.name { font: 500 23px/1.25 var(--display); }
.pid { color: var(--soft); font-weight: 400; flex-basis: 100%; font-size: 14px; }
.status { display: inline-flex; align-items: center; gap: 7px; font: 500 14px/1 var(--text); color: var(--soft);
  position: relative; top: -2px; }
.status::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
.status.contacted { color: var(--sage); }
.status.nda { color: var(--brass-text); }
.status.nda::before { border-radius: 1px; transform: rotate(45deg); }
.status.cim { color: var(--brass-text); }
.status.cim::before { border-radius: 1px; }
.status.loi { color: var(--ochre); }
.status.loi::before { border-radius: 1px; transform: rotate(45deg); }
.status.diligence { color: var(--ochre); }
.status.diligence::before { background: none; box-shadow: inset 0 0 0 1.5px currentColor; }
.status.closed { color: var(--sage); }
.status.passed::before { background: none; box-shadow: inset 0 0 0 1.5px currentColor; }
.is-passed summary, .is-gone summary { opacity: .55; }
.is-passed summary:hover, .is-passed details[open] summary, .is-passed summary:focus-visible,
.is-gone summary:hover, .is-gone details[open] summary, .is-gone summary:focus-visible { opacity: 1; }
.chg { font: 500 13px/1 var(--text); color: var(--soft); border: 1px solid var(--rule); border-radius: 3px;
  padding: 3px 6px; position: relative; top: -2px; }
.chg.down { color: var(--sage); border-color: currentColor; }
.chg.up, .chg.gone { color: var(--garnet); border-color: currentColor; }
.chg.new { color: var(--brass-text); border-color: currentColor; }
.chg.due { color: var(--ink); border-color: currentColor; }
.chg.overdue { color: var(--garnet); font-weight: 600; }
.chglist { margin: 0 0 18px; padding-left: 18px; overflow-wrap: anywhere; }
.researched { font: 500 14px/1 var(--text); color: var(--soft); position: relative; top: -2px; }
.researched::before { content: ""; display: inline-block; width: 7px; height: 7px; margin-right: 6px;
  border: 1.5px solid var(--brass); border-radius: 1px; }
.research { margin-top: 32px; padding-top: 20px; border-top: 1px solid var(--rule); }
.research h4 { margin-bottom: 2px; }
.rmeta { margin: 0 0 12px; color: var(--soft); font-size: 14px; }
.findings { margin: 0 0 12px; }
.findings div { display: grid; grid-template-columns: 112px minmax(0, 1fr); gap: 12px; padding: 7px 0;
  border-bottom: 1px solid var(--rule); font-size: 15px; }
.findings dt { color: var(--soft); }
.findings dd { margin: 0; overflow-wrap: anywhere; }
.src { font-size: 11px; line-height: 0; white-space: nowrap; }
.src a { color: var(--brass-text); text-decoration: none; font-weight: 600; padding: 0 1px; }
.src a:hover { text-decoration: underline; }
.dossier ol, .dossier ul { margin: 0 0 12px; padding-left: 20px; overflow-wrap: anywhere; }
.dsec { margin-top: 18px; padding-top: 12px; border-top: 1px solid var(--rule); }
.dsec h5, .dtable h5 { margin: 0 0 4px; font: 600 16px/1.3 var(--text); }
.dsec summary { cursor: pointer; font-size: 15px; color: var(--soft); }
.dchip { display: inline-block; padding: 0 6px; border: 1px solid var(--rule); border-radius: 3px;
  font-size: 12px; color: var(--soft); }
.dscroll { overflow-x: auto; max-width: 100%; }
.dscroll table { border-collapse: collapse; font-size: 14px; }
.dscroll th, .dscroll td { padding: 6px 12px 6px 0; text-align: left; vertical-align: top;
  border-bottom: 1px solid var(--rule); }
.dscroll th { color: var(--soft); font-weight: 500; white-space: nowrap; }
.research .quiet { margin: 0 0 8px; font-size: 15px; }
.research .quiet.small { font-size: 13px; margin: 0; }
.note { margin: 0 0 22px; padding-left: 14px; border-left: 2px solid var(--brass); max-width: 60ch; overflow-wrap: anywhere; }
.meta { flex-basis: 100%; color: var(--soft); font-size: 15px; margin-top: 4px; }
.meta::first-letter { text-transform: uppercase; }
.score { text-align: right; }
.score b { font: 500 34px/1 var(--display); letter-spacing: -.01em; }
.capped { display: block; color: var(--garnet); font-size: 13px; margin-top: 4px; }
.paper { display: block; color: var(--soft); font-size: 13px; margin-top: 4px; }
.badge { display: block; margin-top: 6px; font: 600 12px/1.2 var(--text); letter-spacing: .02em; white-space: nowrap; }
.badge.move, .verdict-line.move b { color: var(--brass-text); }
.badge.call, .verdict-line.call b { color: var(--sage); }
.badge.watch, .verdict-line.watch b { color: var(--soft); }
.badge.pass, .verdict-line.pass b { color: var(--garnet); }
.verdict-line { grid-column: 1 / -1; margin: 0; padding: 14px 0 0; overflow-wrap: anywhere; }
.glance { grid-column: 1 / -1; display: grid; grid-template-columns: 1fr 1fr; gap: 40px;
  padding: 18px 0 22px; border-bottom: 1px solid var(--rule); }
.glance ul { list-style: none; margin: 0; padding: 0; }
.glance li { position: relative; padding: 0 0 10px 26px; overflow-wrap: anywhere; }
.glance li::before { position: absolute; left: 0; top: 0; font-weight: 700; width: 18px; text-align: center; }
.glance .good li::before { content: "✓"; color: var(--sage); }
.glance .bad li::before { content: "!"; color: var(--garnet); }
.glance .quiet { margin: 0; font-size: 15px; }
h4.sub { margin: 22px 0 10px; color: var(--soft); font-weight: 500; }
.body > section > h4.sub:first-of-type { margin-top: 0; }
.sig { font-style: normal; font-weight: 700; margin-right: 6px; }
.sig.good { color: var(--sage); } .sig.bad { color: var(--garnet); }
.quiet.small { font-size: 13px; margin: -6px 0 10px; }
.fig { text-align: right; }
/* labels stay readable by screen readers, hidden on wide screens */
.fig span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.fig b { font-weight: 500; font-size: 18px; }
.flagcount b { color: var(--garnet); font-weight: 600; }
.flagcount.none b { color: var(--sage); }
.has-issues .score b { color: var(--soft); }

details[open] summary { padding-bottom: 8px; }
.body > section { min-width: 0; }
.body { display: grid; grid-template-columns: 1.15fr 1fr; gap: 40px; padding: 8px 0 32px 64px; }
details[open] .body { animation: open .22s ease-out; }
@keyframes open { from { opacity: 0; transform: translateY(-4px); } }
h4 { font: 600 15px/1.3 var(--text); margin: 0 0 12px; }

.bar { display: flex; height: 10px; border-radius: 5px; overflow: hidden; background: var(--rule); margin-bottom: 14px; }
.seg { width: var(--w); }
.s0 { background: var(--s0); } .s1 { background: var(--s1); } .s2 { background: var(--s2); }
.s3 { background: var(--s3); } .s4 { background: var(--s4); }
.key { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 8px; }
.parts { width: 100%; border-collapse: collapse; font-size: 15px; }
.parts th, .parts td { text-align: left; padding: 6px 8px 6px 0; border-bottom: 1px solid var(--rule); vertical-align: baseline; }
.parts thead th { color: var(--soft); font-weight: 500; font-size: 13px; }
.parts .num { text-align: right; padding-right: 0; padding-left: 8px; white-space: nowrap; }
.parts tbody th { font-weight: 500; white-space: nowrap; }
.parts small { color: var(--soft); }
.parts .sum th, .parts .sum td { border-bottom: 0; font-weight: 600; padding-top: 10px; }

.flags { margin: 0 0 18px; padding: 0; list-style: none; }
.flags li { position: relative; padding: 0 0 10px 20px; }
.flags li::before { content: ""; position: absolute; left: 2px; top: .6em; width: 8px; height: 8px;
  background: var(--garnet); transform: rotate(45deg); }
.dd-list { margin: 0 0 18px; padding: 0; list-style: none; }
.dd-list li { position: relative; padding: 0 0 10px 20px; }
.dd-list li::before { content: ""; position: absolute; left: 2px; top: .6em; width: 8px; height: 8px;
  background: var(--soft); transform: rotate(45deg); }
.quotes { margin: 0 0 18px; }
.quotes div { padding: 6px 0; border-bottom: 1px solid var(--rule); }
.quotes dt { color: var(--soft); font-size: 13px; }
.quotes dd { margin: 0; font-style: italic; }
.links { display: flex; flex-wrap: wrap; gap: 8px 24px; margin: 0; }
.links a { font-weight: 600; }
.links code { font-weight: 600; color: var(--ink); }
.quiet { color: var(--soft); }

/* footer */
.foot { margin-top: 88px; padding: 32px 0 56px; border-top: 2px solid var(--ink); font-size: 15px; color: var(--soft); }
.foot p { max-width: 80ch; }
.disclaimer { color: var(--ink); font: 500 19px/1.45 var(--display); }

@media (max-width: 860px) {
  .cols { display: none; }
  summary { grid-template-columns: 32px repeat(4, minmax(0, 1fr)); column-gap: 12px; row-gap: 14px; }
  .rank { grid-area: 1 / 1; }
  .who { grid-area: 1 / 2 / 2 / 5; }
  .score { grid-area: 1 / 5; }
  .fig { grid-row: 2; text-align: left; }
  .fig span { position: static; width: auto; height: auto; overflow: visible; clip-path: none; white-space: normal;
    display: block; color: var(--soft); font-size: 12px; line-height: 1.3; }
  summary > :nth-child(4) { grid-column: 2; }
  summary > :nth-child(5) { grid-column: 3; }
  summary > :nth-child(6) { grid-column: 4; }
  summary > :nth-child(7) { grid-column: 5; text-align: right; }
  .body { grid-template-columns: 1fr; padding-left: 0; gap: 28px; }
  .intro { padding-top: 48px; }
  .scale { margin-top: 44px; }
  .pin { width: 24px; height: 24px; }
  .pin .n { font-size: 12px; }
  .pin.lead { width: 28px; height: 28px; }
  .pin.lead .n { font-size: 13px; }
  .parts .opt { display: none; }
  .parts tbody th { white-space: normal; }
  .findings div { grid-template-columns: 1fr; gap: 2px; }
  .glance { grid-template-columns: 1fr; gap: 18px; }
  .badge { white-space: normal; }
}
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  * { animation: none !important; transition: none !important; }
}
"""
