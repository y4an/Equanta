"""Listing: one saved business, from verdict to the Remove button.

Pure function, data in and HTML out. Everything shown is read from the
scored result: no sample numbers, no invented research. A section with no
data says so, or is left out (the price line needs two saved prices).
"""

import datetime
import re
from decimal import Decimal
from urllib.parse import urlsplit

from ...afford_text import COLUMNS as AFFORD_COLUMNS, TITLE as AFFORD_TITLE, WEB, afford
from ...changes import nice_date, pieces
from ...config import Config
from ...dossier import (ANSWERS, DESK_VIEW, HEADER as DOSSIER_HEADER, LABEL_WORDS, MEANING_HEADING, NOT_ADVICE,
                        OPEN_KEY, SEE_DOSSIER, one_line_summary, ordered_sections, source_title, tables_for,
                        toggle_text, verdict_link)
from ...diligence import HEADING as DILIGENCE_HEADING, INTRO as DILIGENCE_INTRO, diligence
from ...glance import glance
from ...haircut import EXPLAIN as HAIRCUT_EXPLAIN, HEADING as HAIRCUT_HEADING, cells, haircut_table, headers
from ...ingest import to_number
from ...models import DILIGENCE_FIELDS, FIELDS, OLD_FIGURE, SCORED_FIELDS, Issue, ScoreResult, friendly, gloss, pct_text
from ...outside import display_warning, label as outside_label, why_not_used
from ...page import FIELD_NAMES
from ...portfolio import STATUSES, safe_url
from ...ratings import NOT_RATED, footnote
from ...report import dscr_text, money
from ...scoring import DEBT
from ...sba import lender_match_line, sba_footer, sba_notes
from ...research import BACKGROUND, BRAND_NOTE, TOPICS, needs_brand_note, run_label, shown_run
from ...outreach import (EXPLAIN as OUTREACH_EXPLAIN, FOLLOW_UP, HEADING as OUTREACH_HEADING, call_script, first_message,
                         mailto_href, offered, script_text)
from ...seller_email import EXPLAIN as ASK_EXPLAIN, HEADING as ASK_HEADING, email_body
from ...stress import cushion_pct, stress_cell, stress_sentence
from ...verdict import verdict, verdict_sources
from .common import (badge_chip, due_tag, due_text, e, exact, icon, is_open, notice as notice_html, plural, recent_badges,
                     score_text, sentence_case, stage_days, status_label, verdict_key)
from .fit import CASH_UNREADABLE, card as fit_card
from .layout import page

# The chart is drawn in these units and scaled by CSS.
CHART_W, CHART_H, CHART_PAD = 320, 120, 10
# A gauge label this far (%) from the left edge is written rightwards, so it stays inside the card.
GAUGE_FLIP = 50

CAP_GUARD = "The cap is Equanta's guard against an inflated SDE."
OUTSIDE_CAP_GUARD = "The cap is Equanta's guard against leaning on an outside figure nobody has checked."
OUTSIDE_MARK = "◇"
OUTSIDE_CHIP = f"{OUTSIDE_MARK} Uses outside figures"
OUTSIDE_NOTE = ("Found outside the listing, each labelled by how far it can be trusted. A figure the listing "
                "states itself always wins; an outside one only fills a blank.")
NO_FLAGS = "No red flags found by screening. That does not mean there are none."
NO_RESEARCH = "No research yet. Ask Claude to research this listing."


def _link(url: str, text: str, css: str = "link link--tap") -> str:
    return f'<a class="{css}" href="{e(url)}" rel="noopener noreferrer" target="_blank">{e(text)}</a>'


def _shown_url(url: str) -> str:
    # the link without its scheme, as text
    parts = urlsplit(url)
    return (parts.netloc + parts.path + (f"?{parts.query}" if parts.query else "")) or url


def _refs(urls, numbers: dict[str, int]) -> str:
    # numbered source links; one number per link across the page
    marks = []
    for u in urls:
        if not safe_url(u):
            continue
        n = footnote(numbers, u)
        marks.append(f'<a href="{e(u)}" title="{e(u)}" aria-label="Source {n}" rel="noopener noreferrer" target="_blank">{n}</a>')
    return f' <sup class="src">{" ".join(marks)}</sup>' if marks else ""


# --- header: where it ranks, verdict, scores -------------------------------------

def _label_line(rank: int, total: int, r: ScoreResult) -> str:
    l = r.listing
    bits = [f"Ranked {rank} of {total}"]
    if l.industry:
        bits.append(e(l.industry))
    if l.added:
        bits.append(f"First saved {e(nice_date(l.added))}")
    return " · ".join(bits)


def _gone_bar(r: ScoreResult) -> str:
    if not r.listing.gone:
        return ""
    since = nice_date(r.listing.gone)
    return (f'<p class="gonebar fade" role="status">{icon("alert")}<span><b>No longer listed</b> since {e(since)}. '
            "The numbers below are the last ones saved.</span></p>")


def _verdict_sources(r: ScoreResult, cfg: Config, numbers: dict[str, int]) -> str:
    marks = []
    for name, u in verdict_sources(r, cfg):
        n = footnote(numbers, u)
        text = f"{n} {e(name)}" if name else str(n)
        marks.append(f'<a href="{e(u)}" rel="noopener noreferrer" target="_blank">{text}</a>')
    if not marks:
        return ' <span class="vsrc">No sources yet.</span>' if r.factors else ""
    return f' <span class="vsrc">Sources: {" ".join(marks)}</span>'


def _verdict(r: ScoreResult, cfg: Config, numbers: dict[str, int]) -> str:
    v = verdict(r, cfg)
    why = v.meaning if v.reason == v.meaning else f"{v.meaning}. {v.reason}"
    why = why if why.endswith((".", "!", "?")) else why + "."
    why = sentence_case(why)  # the meaning is written to follow the label, so it starts in lower case
    return (f'<p class="verdict verdict--{verdict_key(v.label)} fade">{e(v.label)}</p>'
            f'<p class="verdict__why small muted fade">{e(gloss(why))}{_verdict_sources(r, cfg, numbers)}</p>')


def _big(label: str, total: float, capped: bool, raw: float | None) -> str:
    was = f'<small class="was">{raw:.1f} before the cap</small>' if capped and raw is not None else ""
    return f'<div><b>{score_text(total, capped)}</b><span>{label}</span>{was}</div>'


def _scores(r: ScoreResult) -> str:
    two = r.full_total is not None
    boxes = ""
    if two:
        boxes += _big("Full picture", r.full_total, r.full_capped, r.full_raw_total)
    boxes += _big("On paper", r.total, r.capped, r.raw_total)
    note = ""
    if r.capped or r.full_capped:
        note = (f'<p class="capnote small muted fade">* {e(gloss(friendly(r.cap_reason)))}. '
                f"{e(gloss(OUTSIDE_CAP_GUARD if r.cap_kind == 'outside' else CAP_GUARD))}</p>")
    label = (f"Full picture {r.full_total:.1f} and On paper {r.total:.1f}" if two else f"On paper {r.total:.1f}") \
        + " on a scale of 0 to 100"
    pts = ""
    bars = ""
    if two:
        pts += (f'<span class="pt pt--full {exact(r.full_total)}">Full picture <b>{r.full_total:.1f}</b></span>')
        bars += f'<i class="bar__full {exact(r.full_total)}"></i>'
    pts += f'<span class="pt pt--paper {exact(r.total)}">On paper <b>{r.total:.1f}</b></span>'
    bars = f'<i class="bar__paper {exact(r.total)}"></i>' + bars
    line = (f'<div class="line100 fade" role="img" aria-label="{e(label)}">{pts}'
            f'<div class="bar">{bars}</div>'
            '<span class="tk tk--0">0</span><span class="tk tk--50">50</span><span class="tk tk--100">100</span></div>')
    return f'<div class="bigscores fade">{boxes}</div>{note}{line}'


def _now_line(r: ScoreResult, today: str) -> str:
    """Where the deal stands: the stage, how long it has been there, and the next step with its due date."""
    l = r.listing
    days = stage_days(l, today)
    stage = f"<b>{e(STATUSES.get(l.status, STATUSES['new']))}</b>"
    if days is not None:
        stage += " · " + ("Moved to this stage today" if days == 0 else f"In this stage for about {plural(days, 'day')}")
    if l.next_action or l.next_action_due:
        text = e(l.next_action) if l.next_action else "No action written"
        if is_open(l):
            step = f"Next step: {text} {due_tag(l.next_action_due, today)}"
        else:  # a Bought or Passed deal: the saved step as plain text, never overdue
            when = due_text(l.next_action_due, today)
            step = f"Next step: {text}" + (f" (due {e(when)})" if when else "")
    else:
        step = "No next step set yet."
    return f'<p class="pipe__now"><span>{stage}</span><span>{step}</span></p>'


def _controls(r: ScoreResult, cfg: Config, csrf: str, today: str = "", form: dict | None = None,
              error: str = "") -> str:
    l = r.listing
    pid = l.row
    p = cfg.pipeline
    posted = form or {}  # what was typed when a save was refused: shown again, so nothing is lost
    current = posted.get("status") if posted.get("status") in STATUSES else (l.status if l.status in STATUSES else "new")
    opts = "".join(f'<option value="{e(k)}"{" selected" if k == current else ""}>{e(v)}</option>'
                   for k, v in STATUSES.items())
    note = posted["note"] if "note" in posted else l.note
    action = posted["next_action"] if "next_action" in posted else l.next_action
    due = posted["next_action_due"] if "next_action_due" in posted else l.next_action_due
    original = ""
    if l.source_url and safe_url(l.source_url):
        original = (f'<a class="btn btn--secondary" href="{e(l.source_url)}" rel="noopener noreferrer" '
                    f'target="_blank">Open original listing{icon("go", "go")}</a>')
    clear = ""
    if l.next_action or l.next_action_due:
        clear = '<button class="btn btn--secondary" type="submit" name="clear_next" value="1">Clear next step</button>'
    alert = f'<p class="afford__flag pipe__flag" role="alert">{icon("alert")}<span>{e(error)}</span></p>' if error else ""
    return f"""<form class="controls fade" id="pipeline" method="post" action="/listing/{int(pid)}/status#pipeline">
      <input type="hidden" name="csrf" value="{e(csrf)}">
      {_now_line(r, today)}
      {alert}
      <div class="field"><label for="st">Your stage</label><select class="sel" id="st" name="status">{opts}</select></div>
      <div class="field"><label for="na">Next step</label><input class="txt" type="text" id="na" name="next_action" maxlength="{p.next_action_max_chars}" autocomplete="off" placeholder="For example: call the broker about the lease" value="{e(action)}"></div>
      <div class="field"><label for="nd">Due date</label><input class="txt" type="date" id="nd" name="next_action_due" min="{p.due_min_year:04d}-01-01" max="{p.due_max_year:04d}-12-31" value="{e(due)}"></div>
      <div class="field"><label for="nt">Your note</label><textarea class="txt" id="nt" name="note" rows="2" maxlength="{cfg.note_max_chars}">{e(note)}</textarea></div>
      <div class="btn-row"><button class="btn" type="submit">Save stage, next step and note</button>{clear}{original}</div>
      <p class="savednote">Your stage, next step and note are yours. They never change a score.</p>
    </form>"""


# --- at a glance, red flags -----------------------------------------------------------

def _glance(r: ScoreResult, cfg: Config, numbers: dict[str, int]) -> str:
    favour, checking = glance(r, cfg)

    def items(points, mark: str, empty: str) -> str:
        if not points:
            return f'<p class="gbox__empty">{e(empty)}</p>'
        lis = "".join(
            f'<li><span class="ic">{icon(mark)}</span><span>{e(gloss(p.text))}{_refs(p.urls, numbers)}</span></li>'
            for p in points)
        return f"<ul>{lis}</ul>"

    return f"""<div class="glance">
        <section class="gbox gbox--good" aria-labelledby="g1"><h2 id="g1">Working in its favour</h2>{items(favour, "check", "Nothing stands out yet.")}</section>
        <section class="gbox gbox--check on-dark" aria-labelledby="g2"><h2 id="g2">Worth checking</h2>{items(checking, "alert", "Nothing found by screening. That does not mean there is nothing.")}</section>
      </div>"""


def _flags(r: ScoreResult) -> str:
    flags = r.shown_flags
    if not flags:
        return f'<section class="flagbox flagbox--none" aria-labelledby="rf"><h2 id="rf">Red flags</h2><p class="muted">{NO_FLAGS}</p></section>'
    lis = "".join(f'<li>{icon("alert")}<span>{e(gloss(f))}</span></li>' for f in flags)
    return (f'<section class="flagbox" aria-labelledby="rf"><h2 id="rf">Red flags <span class="tag">{plural(len(flags), "flag")}</span></h2>'
            f'<p class="small">Check each one with the seller before going further.</p><ul>{lis}</ul></section>')


def _diligence(r: ScoreResult, cfg: Config) -> str:
    # display only: checks a buyer will need to arrange, never scored and never a red flag
    d = diligence(r, cfg)
    lis = "".join(f'<li class="diligence__item"><b>{e(gloss(t.title))}.</b> <span>{e(gloss(t.text))}</span></li>' for t in d.items)
    return (f'<section class="card mt-24 diligence" aria-labelledby="dd"><h2 id="dd">{e(DILIGENCE_HEADING)}</h2>'
            f'<p class="small muted">{e(gloss(DILIGENCE_INTRO))}</p>'
            + (f'<ul class="diligence__list small">{lis}</ul>' if lis else "")
            + (f'<p class="small muted">{e(gloss(d.not_stated))}</p>' if d.not_stated else "")
            + f'<p class="small muted">{e(gloss(d.checklist))}</p></section>')


def _haircut(r: ScoreResult, cfg: Config) -> str:
    # SDE cut by each step; display only
    t = haircut_table(r, cfg)
    lead = f'<h2 id="hc">{e(HAIRCUT_HEADING)}</h2><p class="measure">{e(HAIRCUT_EXPLAIN)}</p>'
    if not t.rows:
        body = f'<p class="small muted mt-12">n/a: {e(gloss(friendly(t.reason)))}.</p>'
    else:
        head = "".join(
            f'<th scope="col" class="r">{e(h)}</th>' if i else f'<th scope="col">{e(h)}</th>'
            for i, h in enumerate(headers(cfg)))
        rows = "".join(
            "<tr>" + "".join(f'<td class="num">{e(c)}</td>' if i else f"<td>{e(c)}</td>"
                             for i, c in enumerate(cells(row))) + "</tr>"
            for row in t.rows)
        body = ('<div class="tblwrap mt-12" tabindex="0" role="region" aria-label="Earnings cut table, scrolls sideways">'
                f'<table class="tbl"><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'
                + (f'<p class="small muted mt-12">{e(gloss(t.debt_note))}.</p>' if t.debt_note else '')
                + '<p class="small muted mt-12">Display only; it never changes a score.</p>')
    return f'<section class="card mt-24" aria-labelledby="hc">{lead}{body}</section>'


def _questions(r: ScoreResult) -> str:
    # a plain email from the red flags; the copy button in app.js reads the element it names
    return (f'<section class="card mt-24" aria-labelledby="sq"><h2 id="sq">{e(ASK_HEADING)}</h2>'
            f'<p class="measure">{e(ASK_EXPLAIN)}</p>'
            f'<pre id="seller-email" class="emailbox">{e(gloss(email_body(r)))}</pre>'
            '<div class="btn-row mt-12"><button class="btn btn--secondary" type="button" data-copy="seller-email">'
            f'{icon("copy")}Copy as email</button></div></section>')


def _contacted(r: ScoreResult, cfg: Config, csrf: str, today: str) -> str:
    # its own small form, outside the pipeline form; the status route keeps whatever is not sent
    l = r.listing
    if l.status not in ("", "new"):
        return ""
    extra = ""
    if not l.next_action:  # a follow-up step, unless the buyer already set one
        extra = f'<input type="hidden" name="next_action" value="{e(FOLLOW_UP)}">'
        if not l.next_action_due:
            try:
                due = datetime.date.fromisoformat(today) + datetime.timedelta(days=cfg.outreach.follow_up_days)
                extra += f'<input type="hidden" name="next_action_due" value="{due.isoformat()}">'
            except ValueError:
                pass
    return (f'<form class="contacted mt-24" method="post" action="/listing/{int(l.row)}/status#pipeline">'
            f'<input type="hidden" name="csrf" value="{e(csrf)}"><input type="hidden" name="status" value="contacted">'
            f'{extra}<div class="btn-row"><button class="btn" type="submit">Mark as Contacted</button></div>'
            '<p class="small muted mt-12">Saves your stage as Contacted. It does not send anything.</p></form>')


def _outreach(r: ScoreResult, cfg: Config, csrf: str, today: str) -> str:
    # a short first message and a call script; the copy buttons in app.js read the elements they name
    if not offered(r.listing):
        return ""
    href = mailto_href(r, cfg)
    mail = (f'<a class="btn btn--secondary" href="{e(href)}">{icon("go", "go")}Open in your email app</a>'
            if href else "")
    items = "".join(f'<li>{e(a.text)}<span class="why small muted">Why: {e(a.why)}</span></li>'
                    for a in call_script(r, cfg))
    return (f'<section class="card mt-24" aria-labelledby="bk"><h2 id="bk">{e(OUTREACH_HEADING)}</h2>'
            '<h3 class="afford__h">First message</h3>'
            f'<pre id="broker-message" class="emailbox">{e(first_message(r, cfg))}</pre>'
            '<div class="btn-row mt-12"><button class="btn btn--secondary" type="button" data-copy="broker-message">'
            f'{icon("copy")}Copy message</button>{mail}</div>'
            '<h3 class="afford__h mt-24">Call script</h3>'
            f'<ol class="script">{items}</ol>'
            f'<pre id="broker-script" hidden>{e(script_text(r, cfg))}</pre>'
            '<div class="btn-row mt-12"><button class="btn btn--secondary" type="button" data-copy="broker-script">'
            f'{icon("copy")}Copy script</button></div>'
            f'{_contacted(r, cfg, csrf, today)}'
            f'<p class="small muted mt-12">{e(OUTREACH_EXPLAIN)}</p></section>')


def _sba(r: ScoreResult, cfg: Config) -> str:
    # display only: plain checks against SBA 7(a) rules, never scored
    marks = {"ok": ("notes__item--ok", icon("check")), "check": ("notes__item--check", icon("alert")),
             "info": ("notes__item--info", "")}
    # one mark column for every item, so the text lines up; an info note gets a plain dot from the CSS
    lis = "".join(f'<li class="notes__item {marks[n.kind][0]}"><span class="notes__mark">{marks[n.kind][1]}</span>'
                  f'<span>{e(gloss(n.text))}</span></li>' for n in sba_notes(r, cfg))
    before, name, url, after = lender_match_line(cfg)
    lender = f'{e(before)} {_link(url, name)} {e(after)}'
    return (f'<section class="card mt-24" aria-labelledby="sba"><h2 id="sba">SBA 7(a) notes</h2>'
            f'<p class="small muted">If you finance this with an SBA 7(a) loan. Display only; it never changes a score.</p>'
            f'<ul class="notes small">{lis}</ul><p class="small muted">{e(gloss(sba_footer(cfg)))}</p>'
            f'<p class="small muted">{lender}</p></section>')


# --- can you afford it? ------------------------------------------------------------------

ROW_FIELDS = ("label", "amount", "category")  # the three inputs of one add-back row
ABOUT_ADDBACKS = ("Enter the add-backs the seller or broker counts in the SDE. Lenders usually accept some, want "
                  "proof for others and reject a few. The Full picture score uses the earnings a lender would "
                  "count; On paper never changes.")
YOU_ENTERED = "You entered these figures. Equanta has not checked them."
FORM_NOTE = "Saving replaces the rows saved before. Leave a row empty to skip it."
KIND_PICK = "Choose a kind"


def exact_amount(x: float) -> str:
    """An amount as plain digits for the form: never a rounded value or an exponent (1234567.5, not 1.23457e+06),
    so posting the form back saves the same figure."""
    text = format(Decimal(str(x)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def addback_rows(r: ScoreResult, cfg: Config) -> list[tuple[str, str, str]]:
    """The form's rows when nothing was just posted: the saved ones, then empty ones (up to the row limit)."""
    saved = [(a.label, exact_amount(a.amount), a.category) for a in r.listing.addbacks]
    blanks = max(0, min(cfg.addbacks.form_blank_rows, cfg.addbacks.max_rows - len(saved)))
    return saved + [("", "", "")] * blanks


def _table_rows(rows) -> str:
    out = []
    for x in rows:
        src = (f' <a class="link link--tap" href="{e(x.source)}" rel="noopener noreferrer" target="_blank" '
               f'aria-label="Source for {e(x.label)}">Source</a>') if x.source else ""
        # each cell names itself (data-label) so the row can stack on a phone
        out.append(f'<tr><th scope="row">{e(x.label)}</th>'
                   f'<td class="num" data-label="{e(AFFORD_COLUMNS[1])}">{e(x.amount)}</td>'
                   f'<td data-label="{e(AFFORD_COLUMNS[2])}">{e(x.treatment)}</td>'
                   f'<td data-label="{e(AFFORD_COLUMNS[3])}"><span>{e(x.proof)}{src}</span></td></tr>')
    return "".join(out)


def _form_row(i: int, row: tuple[str, str, str], cfg: Config) -> str:
    label, amount, cat = row
    opts = f'<option value=""{" selected" if cat not in cfg.addbacks.categories else ""}>{KIND_PICK}</option>' + "".join(
        f'<option value="{e(k)}"{" selected" if k == cat else ""}>{e(c.label)}</option>'
        for k, c in cfg.addbacks.categories.items())
    return (f'<div class="abrow"><span class="abrow__n">Row {i}</span>'
            f'<div class="field"><label for="ab-l{i}">Add-back</label><input class="txt" id="ab-l{i}" name="label_{i}" '
            f'type="text" maxlength="{cfg.addbacks.max_label_chars}" autocomplete="off" value="{e(label)}"></div>'
            f'<div class="field"><label for="ab-a{i}">Amount (dollars)</label><input class="txt" id="ab-a{i}" name="amount_{i}" '
            f'type="text" inputmode="decimal" autocomplete="off" value="{e(amount)}"></div>'
            f'<div class="field"><label for="ab-c{i}">Kind</label><select class="sel" id="ab-c{i}" name="category_{i}">{opts}</select></div>'
            "</div>")


def _addback_form(r: ScoreResult, cfg: Config, csrf: str, form_rows) -> str:
    l = r.listing
    rows = form_rows if form_rows is not None else addback_rows(r, cfg)
    body = "".join(_form_row(i, row, cfg) for i, row in enumerate(rows, 1))
    as_of = (f'<div class="field"><label for="ab-asof">Where the figures came from (optional)</label>'
             f'<input class="txt" id="ab-asof" name="as_of" type="text" maxlength="{cfg.addbacks.max_label_chars}" '
             f'autocomplete="off" value="{e(l.addbacks_as_of)}"></div>')
    clear = ""
    if l.addbacks:
        clear = (f'<form class="abclear" method="post" action="/listing/{int(l.row)}/addbacks/clear#afford">'
                 f'<input type="hidden" name="csrf" value="{e(csrf)}">'
                 '<button class="btn btn--secondary" type="submit">Clear add-backs</button></form>')
    form = (f'<form class="abform" method="post" action="/listing/{int(l.row)}/addbacks#afford">'
            f'<input type="hidden" name="csrf" value="{e(csrf)}">{body}{as_of}'
            f'<div class="btn-row"><button class="btn" type="submit">Save add-backs</button></div>'
            f'<p class="savednote">{e(FORM_NOTE)}</p></form>{clear}')
    # with rows already saved the form stays folded so the panel is short; no rows, or a refused save: open
    opened = "" if l.addbacks and form_rows is None else " open"
    return (f'<details class="abedit"{opened}><summary>Edit add-backs<span class="chev">{icon("chev")}</span></summary>'
            f'{form}</details>')


def _afford(r: ScoreResult, cfg: Config, csrf: str, cash: float | None, form_rows=None, error: str = "",
            cash_unreadable: bool = False) -> str:
    # display only: the highest price the earnings (and the buyer's cash) support under SBA 7(a) rules
    a = afford(r, cfg, cash, WEB)
    if a is None:
        return ""
    lines = [f'<p class="measure">{e(a.lede)}</p>', f'<p class="afford__price">{e(a.headline)}</p>']
    if a.caution:
        lines.append(f'<p class="measure">{e(gloss(a.caution))}</p>')
    if a.limited:
        lines.append(f'<p class="measure">{e(a.limited)}</p>')
    lines.append(f'<p class="measure">{e(a.assumes)}</p>')
    if a.ask:
        lines.append(f'<p class="measure">{e(a.ask)}</p>')
    if cash_unreadable:  # not "add your cash": the saved cash could not be read just now
        lines.append(f'<p class="measure afford__flag" role="alert">{icon("alert")}<span>{e(CASH_UNREADABLE)}</span></p>')
    else:
        lines += [f'<p class="measure">{e(c)}</p>' for c in a.cash]
    notes = "".join(f'<li class="notes__item notes__item--info"><span class="notes__mark"></span><span>{e(n)}</span></li>'
                    for n in a.notes)
    out = [f'<h2 id="afford">{e(AFFORD_TITLE)}</h2>', *lines, f'<ul class="notes small">{notes}</ul>',
           '<h3 class="afford__h">Add-backs</h3>', f'<p class="small muted measure">{e(gloss(ABOUT_ADDBACKS))}</p>']
    if a.rows:
        head = "".join(f'<th scope="col"{" class=" + chr(34) + "r" + chr(34) if i == 1 else ""}>{e(c)}</th>'
                       for i, c in enumerate(AFFORD_COLUMNS))
        as_of = f" (as of {e(a.as_of)})" if a.as_of else ""
        out.append(f'<p class="small muted">{e(YOU_ENTERED)}{as_of}</p>')
        out.append('<div class="tblwrap" tabindex="0" role="region" aria-label="Add-backs table, scrolls sideways">'
                   f'<table class="tbl tbl--stack"><thead><tr>{head}</tr></thead><tbody>{_table_rows(a.rows)}</tbody></table></div>')
        if a.totals:
            out.append(f'<p class="measure mt-12"><strong>{e(a.totals)}</strong></p>')
        out.append(f'<p class="small muted">{e(a.owner_note)}</p>')
    if a.flag:
        out.append(f'<p class="measure afford__flag" role="status">{icon("alert")}<span>{e(gloss(a.flag))}</span></p>')
    if a.estimate:
        out.append(f'<p class="small muted">{e(gloss(a.estimate))}</p>')
    if error:
        out.append(f'<p class="measure afford__flag" role="alert">{icon("alert")}<span>{e(error)}</span></p>')
    out.append(_addback_form(r, cfg, csrf, form_rows))
    out.append(f'<p class="small muted mt-12">{e(a.footer)}</p>')
    return f'<section class="card mt-24 afford" aria-labelledby="afford">{"".join(out)}</section>'


# --- accordions -------------------------------------------------------------------------

def _acc(title: str, tag: str, body: str) -> str:
    return (f'<details class="acc" data-auto open><summary>{e(title)}<span class="tag">{e(tag)}</span>'
            f'<span class="chev">{icon("chev")}</span></summary><div class="acc__body">{body}</div></details>')


def _field_value(r: ScoreResult, field: str) -> str:
    l = r.listing
    v = {"name": l.name, "asking_price": money(l.asking_price) if l.asking_price is not None else None,
         "revenue": money(l.revenue) if l.revenue is not None else None,
         "sde": money(l.sde) if l.sde is not None else None, "industry": l.industry,
         "years_in_business": _years_value(l),
         "reason_for_sale": l.reason_for_sale,
         "seller_financing_pct": pct_text(l.seller_financing_pct) if l.seller_financing_pct is not None else None,
         "established_year": str(l.established_year) if l.established_year is not None else None}[field]
    return v or ""


def _years_value(l) -> str | None:
    # a worked-out figure says where it came from
    if l.years_in_business is None:
        return None
    text = f"{l.years_in_business:g}"
    return f"{text} ({l.years_source})" if l.years_source else text


def _quote_rows(r: ScoreResult) -> tuple[str, int]:
    l = r.listing
    issues: dict[str, Issue] = {i.field: i for i in l.issues}
    from_outside = {}
    for fig in l.outside_used.values():
        from_outside[fig.target] = from_outside[fig.field] = fig
    rows, flagged = [], 0
    for field in FIELDS:
        if field in DILIGENCE_FIELDS:
            continue  # read by the diligence section only; no row here
        if field == "established_year" and field not in issues and l.established_year is None:
            continue  # optional: a row only when the listing gave one
        if field in from_outside:  # filled from outside: say where it came from
            fig = from_outside[field]
            num = ' class="num"' if field in ("asking_price", "revenue", "sde", "years_in_business", "established_year") else ""
            rows.append(f'<tr><td>{e(gloss(FIELD_NAMES[field]))}</td>'
                        f'<td{num}>{e(_field_value(r, field))} <span class="chip chip--data">{e(OUTSIDE_MARK)} {e(fig.chip)}</span></td>'
                        f'<td><q>{e(fig.quote)}</q> <span class="muted">An outside figure, not from the listing.</span></td></tr>')
            continue
        label = e(gloss(FIELD_NAMES[field]))
        quote = l.quotes.get(field, "")
        num = ' class="num"' if field in ("asking_price", "revenue", "sde", "years_in_business", "seller_financing_pct", "established_year") else ""
        issue = issues.get(field)
        if issue:
            flagged += field != "established_year"  # optional: not one of the 8 counted fields
            what = "Missing" if issue.message == "missing" else "Unreadable"
            shown = f' <span class="muted">"{e(issue.raw)}"</span>' if issue.raw.strip() else ""
            value = f'<span class="chip chip--flag">{what}</span>{shown}'
            counts = "Not used." if field == "established_year" else "Counts against data completeness."
            note = f'<span class="muted">{e(issue.message.capitalize())}. {counts}</span>'
            quote_cell = f'<q>{e(quote)}</q> {note}' if quote else note
        elif field == "seller_financing_pct" and l.seller_financing_pct is None:
            value = "Not stated"
            quote_cell = f'<q>{e(quote)}</q>' if quote else '<span class="muted">Left blank on the listing; counts as valid.</span>'
        else:
            value = e(_field_value(r, field))
            none = "Worked out from the established year." if l.years_derived and field == "years_in_business" else "No quote saved."
            quote_cell = f"<q>{e(quote)}</q>" if quote else f'<span class="muted">{none}</span>'
        rows.append(f"<tr><td>{label}</td><td{num}>{value}</td><td>{quote_cell}</td></tr>")
    return "".join(rows), flagged


def _numbers(r: ScoreResult) -> str:
    rows, flagged = _quote_rows(r)
    tag = f"{len(SCORED_FIELDS)} fields" + (f", {flagged} flagged" if flagged else "")
    table = ('<table class="quotes"><thead><tr><th>Field</th><th>Value</th><th>Quote from the listing</th></tr></thead>'
             f"<tbody>{rows}</tbody></table>")
    return _acc("Numbers and quotes", tag, table)


def _outside(r: ScoreResult, cfg: Config) -> str:
    # every saved outside figure: its chip, source text, link and whether it filled a blank
    figs = r.listing.outside
    if not figs:
        return ""
    items = []
    for f in figs:
        counted = f"Counted as {f.eff_kind}" + (f" because it is an {OLD_FIGURE}" if f.stale and f.eff_kind != f.kind else "")
        use = (f"Filled the blank in {outside_label(f.target)}. {counted}, weight {cfg.outside.weight(f.eff_kind):.0%}."
               if f.used else why_not_used(f))
        link = _link(f.source_url, f.source_title) if safe_url(f.source_url) else ""
        note = f'<p class="small muted">Arithmetic: {e(f.note)}</p>' if f.note else ""
        if f.converted:
            note = f'<p class="small muted">Converted by Equanta, not by the source: {e(f.fx_note)}. {e(f.counted_sentence)}</p>' + note
        warning = display_warning(f, cfg)
        if warning:
            note += f'<p class="small"><b>{e(warning)}</b></p>'
        items.append(f'<div class="find"><div class="find__head"><span class="chip chip--src">{e(outside_label(f.field))}: {e(f.shown_value)}</span>'
                     f'<span class="chip chip--data">{e(OUTSIDE_MARK)} {e(f.chip)}</span></div>'
                     f'<p><q>{e(f.quote)}</q></p>{note}<p class="small muted">As of {e(f.as_of)}. {e(use)}</p>'
                     f'<div class="find__links">{link}</div></div>')
    weak = ""
    if r.listing.weak_outside:
        weak = (f'<p class="small muted mt-12">An estimate or benchmark is not checked accounts: the listing stays in the '
                f"data-issues group, and if price, revenue or cash flow (SDE) rests on one, both scores stop at "
                f"{cfg.outside.estimate_cap:g}.</p>")
    body = f'<p class="small muted">{e(gloss(OUTSIDE_NOTE))}</p>{"".join(items)}{weak}'
    return _acc("Outside figures", plural(len(figs), "figure"), body)


def _stack(parts, total: float, label: str) -> str:
    # each segment's width is the running total rounded to a tenth, less the last one,
    # so the pieces add up to the bar's end and match the table to the nearest tenth
    segs, done = [], 0.0
    running = 0.0
    for p in parts:
        running += p.points
        width = round(running * 10) / 10 - done
        done += width
        segs.append(f'<i class="{exact(max(width, 0))}" title="{e(p.name)}: {p.points:.1f}"></i>')
    return (f'<div class="stack" role="img" aria-label="{e(label)} {total:.1f} out of 100, in {len(parts)} parts">'
            f'{"".join(segs)}</div>')


def _plain(text: str) -> str:
    # a part's own words, with field names and jargon in plain words
    return gloss(friendly(text))


# "2.81x" in a part's words is written "2.81×", the sign the rest of the page uses (same digits, so the
# table keeps the exact figure, like its "Covers the loan 1.54×" line)
_TIMES = re.compile(r"(\d(?:\.\d+)?)x(?![A-Za-z])")


def _times(text: str) -> str:
    return _TIMES.sub(r"\1×", text)


def _part_raw(p, sources: bool) -> str:
    # the debt part's raw value is the bare ratio (1.54); say what it is.
    # A rated factor's reason is Claude's own text, shown as it is.
    if sources:
        return p.raw
    if p.name == DEBT and p.raw != "n/a":
        return f"Covers the loan {p.raw}× (DSCR)"
    return _times(friendly(p.raw))


def _part_rows(parts, numbers: dict[str, int], sources: bool) -> str:
    rows = []
    for p in parts:
        raw = _part_raw(p, sources)
        if sources and p.urls:
            why = f'{e(raw)}{_refs(p.urls, numbers)}'
        elif sources and p.raw == p.note:  # not rated yet
            why = f"Unrated, counted as {p.score:g}"
        else:
            note = f" ({p.note if sources else _times(friendly(p.note))})" if p.note and p.note != p.raw else ""
            why = e(raw + note if sources else gloss(raw + note))  # one pass, so brackets never nest
        rows.append(f'<tr><th scope="row"><span class="key"></span>{e(p.name)}<span class="why">{why}</span></th>'
                    f'<td class="num">{p.weight:.0%}</td><td class="num">{p.score:.1f}</td>'
                    f'<td class="num">{p.points:.1f}</td></tr>')
    return "".join(rows)


def _score_table(parts, head: tuple[str, str], total_label: str, total: float, raw_total: float, capped: bool,
                 reason: str, numbers: dict[str, int], sources: bool) -> str:
    body = _part_rows(parts, numbers, sources)
    if capped:
        body += f'<tr class="sum"><th scope="row">Sum of parts</th><td></td><td></td><td class="num">{raw_total:.1f}</td></tr>'
        body += (f'<tr class="tot"><th scope="row">{total_label}, capped<span class="why">{e(gloss(friendly(reason)))}</span></th>'
                 f'<td></td><td></td><td class="num">{total:.1f}</td></tr>')
    else:
        body += f'<tr class="tot"><th scope="row">{total_label}</th><td></td><td></td><td class="num">{total:.1f}</td></tr>'
    return (f'<table class="sc"><thead><tr><th>{head[0]}</th><th>Weight</th><th>{head[1]}</th><th>Points</th></tr></thead>'
            f"<tbody>{body}</tbody></table>")


def _why(r: ScoreResult, cfg: Config, numbers: dict[str, int]) -> str:
    out = ['<p class="subh mt-0">On paper: the listing\'s own numbers</p>',
           _stack(r.parts, r.raw_total, "On paper before the cap" if r.capped else "On paper"),
           _score_table(r.parts, ("Part", "Part score"), "On paper", r.total, r.raw_total, r.capped,
                        r.cap_reason, numbers, False)]
    tag = f"{r.total:.1f}"
    if r.factors:
        out += ['<p class="subh">Full picture: On paper plus how the business fits a hands-off, low-risk buyer</p>',
                _stack(r.factors, r.full_raw_total, "Full picture before the cap" if r.full_capped else "Full picture"),
                _score_table(r.factors, ("Part", "Rating"), "Full picture", r.full_total, r.full_raw_total,
                             r.full_capped, r.cap_reason, numbers, True),
                f'<p class="small muted mt-12">Ratings come from Claude and each cites its evidence. '
                f'An unrated factor counts as {cfg.factors.unrated_score:g}.</p>']
        tag = f"{r.full_total:.1f} and {r.total:.1f}"
    return _acc("Why this score", tag, "".join(out))


def _research(r: ScoreResult, numbers: dict[str, int]) -> str:
    shown = shown_run(r.listing.research or {})
    if not shown:
        if r.listing.dossier:  # the dossier is the research, so never say there is none
            return _acc("Research", "in the dossier", f'<p class="muted">{e(SEE_DOSSIER)}</p>')
        return _acc("Research", "none yet", f'<p class="muted">{NO_RESEARCH}</p>')
    depth, run = shown
    finds = []
    for f in sorted(run["findings"], key=lambda f: TOPICS.index(f["topic"])):
        signal = {"good": '<span class="chip chip--data">In its favour</span>',
                  "concern": '<span class="chip chip--data">Worth checking</span>'}.get(f.get("signal", "info"), "")
        links = "".join(
            _link(s["url"], s["title"]) for s in f["sources"] if safe_url(s["url"]))
        finds.append(f'<div class="find"><div class="find__head"><span class="chip chip--src">{e(f["topic"].capitalize())}</span>{signal}</div>'
                     f'<p>{e(f["text"])}</p><div class="find__links">{links}</div></div>')
    meta = f'<p class="small muted">{e(run_label(depth, run))}, {e(nice_date(run["date"]))}</p>'
    brand = f'<p class="small muted mt-12">{e(BRAND_NOTE)}</p>' if needs_brand_note(run) else ""
    body = f'{meta}{"".join(finds)}{brand}<p class="small muted mt-12">{e(BACKGROUND)}</p>'
    return _acc("Research", plural(len(run["findings"]), "finding"), body)


# --- the buyer's dossier ----------------------------------------------------------------------

# the class for each label and answer, written out so the stylesheet check can see them
LABEL_CLASS = {"reported": "dlabel--reported", "derived": "dlabel--derived", "estimate": "dlabel--estimate",
               "benchmark": "dlabel--benchmark", "assumption": "dlabel--assumption"}
ANSWER_CLASS = {"buy": "dverdict--buy", "buy_if": "dverdict--buy_if",
                "turnaround_only": "dverdict--turnaround_only", "pass": "dverdict--pass"}


def _dossier_links(sources) -> str:
    links = "".join(_link(s["url"], source_title(s)) for s in sources if safe_url(s["url"]))
    return f'<div class="find__links">{links}</div>' if links else ""


def _dossier_table(tb: dict) -> str:
    # a row's label is a small chip (its working is the chip's hover text and a line under the table);
    # its sources are numbered links, listed in full under the table
    numbers: dict[str, int] = {}
    titles: dict[str, str] = {}

    def refs(sources) -> str:
        marks = []
        for s in sources:
            if not safe_url(s["url"]):
                continue
            n = numbers.setdefault(s["url"], len(numbers) + 1)
            titles[s["url"]] = source_title(s)
            marks.append(f'<a href="{e(s["url"])}" title="{e(titles[s["url"]])}" aria-label="Source {n}: '
                         f'{e(titles[s["url"]])}" rel="noopener noreferrer" target="_blank">[{n}]</a>')
        return " ".join(marks)

    head = "".join(f'<th scope="col">{e(c)}</th>' for c in [*tb["columns"], "Basis", "Source"])
    rows = "".join(
        "<tr>" + "".join(f"<td>{e(c)}</td>" for c in row["cells"])
        + f'<td><span class="chip chip--src dlabel {LABEL_CLASS[row["label"]]}"'
        + (f' title="{e(row["note"])}"' if row.get("note") else "")
        + f'>{e(LABEL_WORDS[row["label"]])}</span></td><td class="dsrc">{refs(row["sources"])}</td></tr>'
        for row in tb["rows"])
    refs(tb["sources"])  # a table-level source is listed too
    working = "; ".join(f"{row['cells'][0]}: {row['note']}" for row in tb["rows"] if row.get("note"))
    work_html = f'<p class="small muted mt-12">Working: {e(working)}</p>' if working else ""
    listed = "".join(
        f'<li><a href="{e(u)}" rel="noopener noreferrer" target="_blank">{e(title)}</a></li>'
        for u, title in titles.items())
    list_html = f'<ol class="dsources small">{listed}</ol>' if listed else ""
    return (f'<div class="dtable"><p class="subh">{e(tb["title"])}</p>'
            f'<div class="tblwrap" tabindex="0" role="region" aria-label="{e(tb["title"])}, scrolls sideways">'
            f'<table class="tbl dtbl"><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'
            f'{work_html}{list_html}</div>')


def _dossier_point(p: dict) -> str:
    chip = (f'<span class="chip chip--src dlabel {LABEL_CLASS[p["label"]]}">{e(LABEL_WORDS[p["label"]])}</span>'
            if p["label"] else "")
    work = f'<p class="small muted">Working: {e(p["note"])}</p>' if p.get("note") else ""
    return (f'<li class="find">{chip}<p>{e(p["text"])}</p>{work}{_dossier_links(p["sources"])}</li>')


def _dossier_section(s: dict, tables: list[dict]) -> str:
    meaning = "".join(f"<li>{e(m)}</li>" for m in s["buyer_meaning"])
    points = "".join(_dossier_point(p) for p in s["points"])
    opened = " open" if s["key"] == OPEN_KEY else ""
    return (f'<div class="dsec"><h3>{e(s["title"])}</h3>'
            f'<div class="dmean"><p class="label">{e(MEANING_HEADING)}</p><ul>{meaning}</ul></div>'
            f'<details class="dtog"{opened}><summary>{e(toggle_text(s["key"], len(s["points"])))}'
            f'<span class="chev">{icon("chev")}</span></summary>'
            f'<div class="dtog__body"><ul class="dpoints">{points}</ul>'
            f'{"".join(_dossier_table(tb) for tb in tables)}</div></details></div>')


def _dossier(r: ScoreResult, cfg: Config) -> str:
    # saved by Claude from public sources; display only, never scored. Verdict first, sections folded.
    d = r.listing.dossier
    if not d:
        return ""
    v = d["verdict"]
    meta = [f"Saved {e(nice_date(d['date']))}", e(one_line_summary(d))]
    if d.get("brand"):
        meta.append(f"Brand researched: {e(d['brand'])}")
    deciders = "".join(f"<li>{e(x)}</li>" for x in v["deciders"])
    card = (f'<div class="dverdict {ANSWER_CLASS[v["answer"]]}">'
            f'<p class="label">{e(DESK_VIEW)}</p>'
            f'<p class="dverdict__ans">{e(ANSWERS[v["answer"]])}</p>'
            f'<p class="small muted">{e(verdict_link(verdict(r, cfg).label))}</p>'
            f'<p class="dverdict__sum">{e(v["summary"])}</p>'
            f'<p class="dverdict__price"><b>Price.</b> {e(v["price_note"])}</p>'
            f'<p class="label mt-12">The things that decide it</p><ol class="dverdict__list">{deciders}</ol></div>'
            f'<p class="small muted mt-8">{e(NOT_ADVICE)}</p>')
    sections = "".join(_dossier_section(s, tables_for(d, s["key"])) for s in ordered_sections(d))
    loose = "".join(_dossier_table(tb) for tb in tables_for(d, None))
    return (f'<section class="card mt-24 dossier" aria-labelledby="bd"><h2 id="bd">Buyer\'s dossier</h2>'
            f'<p class="measure">{e(DOSSIER_HEADER)}</p>'
            f'<p class="small muted">{" · ".join(meta)}</p>{card}{sections}{loose}'
            '<p class="small muted mt-12">Display only; it never changes a score, a rank or a red flag. '
            'Ratings and outside figures do.</p></section>')


# --- changes and the price line ------------------------------------------------------

def _price_points(r: ScoreResult) -> list[tuple[str, float]]:
    """(date, price) from the saved history: the first asking price, then each
    change. Only prices that parse; never filled in."""
    l = r.listing
    pts: list[tuple[str, float]] = []
    for h in l.history:
        old_new = h["changes"].get("asking_price")
        if not old_new:
            continue
        old, new = to_number(old_new[0] or ""), to_number(old_new[1] or "")
        if new is None or new <= 0:
            continue
        if not pts:
            if old is None or old <= 0:
                continue
            pts.append((l.added or h["date"], old))
        pts.append((h["date"], new))
    return pts if len(pts) >= 2 else []


def _x(dates: list[str], i: int) -> float:
    n = len(dates)
    try:
        days = [datetime.date.fromisoformat(d).toordinal() for d in dates]
        if all(a < b for a, b in zip(days, days[1:])):
            return (days[i] - days[0]) / (days[-1] - days[0])
    except ValueError:
        pass
    return i / (n - 1)  # dates unusable or on one day: evenly spaced


def _price_chart(r: ScoreResult) -> str:
    pts = _price_points(r)
    if not pts:
        return ""
    dates = [d for d, _ in pts]
    prices = [p for _, p in pts]
    lo, hi = min(prices), max(prices)
    inner_w, inner_h = CHART_W - 2 * CHART_PAD, CHART_H - 2 * CHART_PAD
    xy = []
    for i, p in enumerate(prices):
        x = CHART_PAD + inner_w * _x(dates, i)
        y = CHART_PAD + inner_h * (0.5 if hi == lo else 1 - (p - lo) / (hi - lo))
        xy.append((x, y))
    path = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in xy)
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5"/>' for x, y in xy)
    steps = "".join(f"<li><span>{e(nice_date(d))}</span><b class=\"num\">{money(p)}</b></li>" for d, p in pts)
    label = "Asking price: " + ", then ".join(f"{money(p)} on {nice_date(d)}" for d, p in pts)
    return (f'<figure class="pricechart"><svg class="chart" viewBox="0 0 {CHART_W} {CHART_H}" role="img" '
            f'aria-label="{e(label)}"><path d="{path}"/>{dots}</svg>'
            f'<figcaption class="small muted">Asking price from the saved checks.</figcaption>'
            f'<ol class="pricelist">{steps}</ol></figure>')


def _changes(r: ScoreResult) -> str:
    l = r.listing
    rows = []
    if l.added:
        rows.append(f"<dt>{e(nice_date(l.added))}</dt><dd>First saved.</dd>")
    for h in l.history:
        rows.append(f"<dt>{e(nice_date(h['date']))}</dt><dd>{e(gloss('; '.join(pieces(h['changes']))))}</dd>")
    if l.gone:
        rows.append(f"<dt>{e(nice_date(l.gone))}</dt><dd>No longer listed.</dd>")
    n = len(rows)
    body = (f'<dl class="hist">{"".join(rows)}</dl>' if rows
            else '<p class="muted">No changes recorded yet.</p>')
    return _acc("Changes", plural(n, "entry", "entries"), _price_chart(r) + body)


# --- remove ----------------------------------------------------------------------------------

def _remove(r: ScoreResult, cfg: Config, csrf: str) -> str:
    l = r.listing
    return f"""<div class="actions">
        <button class="btn btn--danger" type="button" data-confirm="rm">{icon("trash")}Remove</button>
      </div>
      <form class="confirm" id="rm" data-confirm-seconds="{cfg.app.confirm_seconds}" method="post" action="/listing/{int(l.row)}/remove">
        <input type="hidden" name="csrf" value="{e(csrf)}">
        <p><strong>Remove {e(l.label)}?</strong> It leaves the ranking. You can undo it from the Removed list on Portfolio.</p>
        <div class="btn-row"><button class="btn btn--danger" type="submit" data-yes>Yes, remove</button><button class="btn btn--secondary" type="button" data-no>Keep it</button></div>
      </form>"""


# --- the side column -----------------------------------------------------------------------------

def _flip(pos: float) -> str:
    return " mk--l" if pos < GAUGE_FLIP else ""


def _gauge(r: ScoreResult) -> str:
    m, sde = r.metrics, r.listing.sde
    if m.sde_cushion is None or m.breakeven_sde is None or not sde or sde <= 0:
        return ""
    top = max(sde, m.breakeven_sde)
    short = m.sde_cushion < 0
    return (f'<div class="gauge{" gauge--short" if short else ""}" role="img" aria-label="Cash flow is {money(sde)}. '
            f'Break-even is {money(m.breakeven_sde)}, a cushion of {'-' if short else ''}{cushion_pct(m.sde_cushion)}.">'
            f'<span class="mk{_flip(m.breakeven_sde / top * 100)} {exact(m.breakeven_sde / top * 100)}">Break-even {money(m.breakeven_sde)}</span>'
            f'<div class="rail"></div>'
            f'<i class="cush__listed {exact(sde / top * 100)}"></i><i class="cush__break {exact(m.breakeven_sde / top * 100)}"></i>'
            '<span class="ax">$0</span>'
            f'<span class="mk mk--b{_flip(sde / top * 100)} {exact(sde / top * 100)}">Listed {money(sde)}</span></div>')


def _cushion(r: ScoreResult, cfg: Config) -> str:
    m = r.metrics
    s = stress_sentence(m, cfg)
    if not s:
        cell = stress_cell(m)
        s = "No debt, so there is no loan payment to cover." if cell == "no debt" else \
            f"Not worked out: {_plain(m.notes.get('sde_cushion', 'an input is missing'))}."
    gauge = _gauge(r)
    facts = ""
    if gauge and m.total_debt_service is not None and m.manager_salary is not None:
        facts = (f'<p class="small muted mt-8">Loan payments are {money(m.total_debt_service)} a year; '
                 f'a replacement manager costs {money(m.manager_salary)}. Loan cover (DSCR) {e(dscr_text(r))}.</p>')
    return (f'<section class="card" aria-labelledby="sx"><h2 id="sx">Earnings cushion</h2>'
            f'<p class="measure">{e(gloss(s))} Display only; it never changes a score.</p>{gauge}{facts}</section>')


def _evidence(r: ScoreResult, cfg: Config) -> str:
    if not r.factors:
        return ""
    rated = [p for p in r.factors if p.urls]
    unrated = [p for p in r.factors if not p.urls and p.note == NOT_RATED]
    lis = []
    for p in rated:
        links = "".join(_link(u, _shown_url(u)) for u in p.urls if safe_url(u))
        lis.append(f'<li class="find"><span><b>{e(p.name)}: {p.score:g}.</b> {e(p.raw)}</span>{links}</li>')
    body = f'<ul class="small">{"".join(lis)}</ul>' if lis else '<p class="small muted">No factor has been rated yet.</p>'
    if unrated:
        names = ", ".join(p.name for p in unrated)
        body += (f'<p class="small muted mt-12">Not rated yet: {e(names)}. '
                 f'Each counts as {cfg.factors.unrated_score:g} until rated.</p>')
    return f'<section class="card" aria-labelledby="sz"><h2 id="sz">Evidence for the ratings</h2>{body}</section>'


# --- the page -------------------------------------------------------------------------------------------

def render(rank: int, total: int, result: ScoreResult, cfg: Config, today: str, *, notice: str = "",
           nonce: str, csrf: str, account: str, tag: str = "", cash: float | None = None,
           form_rows=None, form_error: str = "", stage_form: dict | None = None, stage_error: str = "",
           fit=None, fit_unreadable: bool = False, cash_unreadable: bool = False) -> str:
    """One listing. `rank` of `total` is its place in the ranked list. `fit` is how it fits what the buyer is
    looking for (criteria.Fit); None when nothing is saved, and the card then invites the buyer to say."""
    r, l = result, result.listing
    numbers: dict[str, int] = {}  # source links, numbered in the order they first appear
    status = status_label(r)
    row = ([f'<span class="chip chip--src">{e(status)}</span>'] if status and l.status != "new" else [])
    row += [badge_chip(b, cfg) for b in recent_badges(r, today, cfg)]
    if r.uses_outside:
        row.append(f'<span class="chip chip--data">{e(OUTSIDE_CHIP)}</span>')
    chips_row = f'<div class="chips-row fade">{"".join(row)}</div>' if row else ""
    verdict_html = _verdict(r, cfg, numbers)
    glance_html = _glance(r, cfg, numbers)
    body = f"""<section class="phead" data-enter aria-labelledby="l-h">
  <div class="wrap">
    {notice_html(notice)}
    <a class="back fade" href="/portfolio">{icon("chev")}Portfolio</a>
    {_gone_bar(r)}
    <p class="label fade mb-8">{_label_line(rank, total, r)}</p>
    {chips_row}
    <h1 class="h1-page" id="l-h" data-split>{e(l.label)}</h1>
    {verdict_html}
    {_scores(r)}
    {_controls(r, cfg, csrf, today, stage_form, stage_error)}
  </div>
</section>

<section class="section pt-0">
  <div class="wrap cols">
    <div>
      {glance_html}
      {_dossier(r, cfg)}
      {_flags(r)}
      {fit_card(fit, fit_unreadable)}
      {_diligence(r, cfg)}
      {_haircut(r, cfg)}
      {_outreach(r, cfg, csrf, today)}
      {_questions(r)}
      {_sba(r, cfg)}
      {_afford(r, cfg, csrf, cash, form_rows, form_error, cash_unreadable)}
      {_numbers(r)}
      {_why(r, cfg, numbers)}
      {_research(r, numbers)}
      {_outside(r, cfg)}
      {_changes(r)}
    </div>
    <aside class="side" aria-label="Earnings cushion and evidence">
      {_cushion(r, cfg)}
      {_evidence(r, cfg)}
    </aside>
  </div>
  <div class="wrap">
    {_remove(r, cfg, csrf)}
  </div>
</section>"""
    return page(l.label, "portfolio", body, nonce=nonce, csrf=csrf, account=account, tag=tag)
