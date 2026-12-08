"""Dashboard (the signed-in front page): your shortlist first, what changed, what to check next.

The public front page for signed-out visitors is views/marketing.py; this one is the user's own
portfolio. Every number is read from the scored results or the config. Nothing is invented: with an
empty portfolio the page gives one next step.
"""

import datetime
import re
from urllib.parse import urlsplit
from ...changes import nice_date
from ...config import Config
from ...glance import glance
from ...models import ScoreResult, friendly, gloss, pct_text
from ...portfolio import ACTIVE_STAGES, NDA_NUDGE_STAGES, STATUSES, safe_url
from ...report import assumptions_line
from ...verdict import CALL, MOVE, verdict
from .common import (NEXT_STEP_LABEL, NEXT_STEP_PATH, _day, badge_chip, count_words, due_tag, e, fill, flag_count, headline,
                     is_open,
                     is_active, listing_id, next_step, plural, recent_badges, score_text, sentence_case, verdict_chip)
from .layout import page

ELLIPSIS = "…"
NOT_ADVICE = "Screening only, not financial advice."


# --- the Briefing sentence -----------------------------------------------------

def _is_new(r: ScoreResult, today: str, cfg: Config) -> bool:
    return any(b.kind == "new" for b in recent_badges(r, today, cfg))


def sentence(results: list[ScoreResult], cfg: Config, today: str) -> tuple[str, str]:
    """('Two new this week.', 'One worth a call.')"""
    new = sum(1 for r in results if _is_new(r, today, cfg))
    k = sum(1 for r in results
            if is_active(r) and not r.has_data_issues and verdict(r, cfg).label in (MOVE, CALL))
    first = "Nothing new this week." if new == 0 else f"{sentence_case(count_words(new))} new this week."
    second = "None worth a call yet." if k == 0 else f"{sentence_case(count_words(k))} worth a call."
    return first, second


def _long_date(today: str) -> str:
    try:
        d = datetime.date.fromisoformat(today)
    except ValueError:
        d = datetime.date.today()
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _name(r: ScoreResult, cfg: Config) -> str:
    """The full listing name, so two listings never read alike. A long one is cut in the middle, so its
    tail (a "(copy 2)", a place, a year) stays visible and two names with one start still differ."""
    name, limit = r.listing.label, cfg.online.name_max_chars
    if len(name) <= limit:
        return name
    room = limit - len(ELLIPSIS)
    tail = re.search(r"\s*\([^()]*\)$", name)  # a closing "(copy 2)" is kept whole when it fits
    keep = len(tail.group()) if tail and len(tail.group()) <= room // 2 else room // 2
    return name[: room - keep].rstrip(" ,;:-|") + ELLIPSIS + name[len(name) - keep:]


def _names(names: list[str], cfg: Config) -> str:
    """A few names in a row, then how many more (a long list is a wall of text)."""
    limit = cfg.online.lead_names_max
    more = len(names) - limit
    return ", ".join(names[:limit]) + (f" and {more} more" if more > 0 else "")


def _lead(results: list[ScoreResult], cfg: Config, today: str, screening: bool = True) -> str:
    if not results:
        return next_step(screening)
    groups = {"new": [], "down": [], "up": [], "changed": [], "gone": []}
    for r in results:
        for b in recent_badges(r, today, cfg):
            extra = f" ({b.text.removeprefix('Price ')})" if b.kind in ("down", "up") else ""
            groups[b.kind].append(_name(r, cfg) + extra)
    titles = {"new": "New", "down": "Price down", "up": "Price up", "changed": "Changed", "gone": "No longer listed"}
    parts = [f"{titles[k]}: {_names(names, cfg)}." for k, names in groups.items() if names]
    return " ".join(parts) or f"Nothing new or changed in the last {cfg.recent_days} days."


# --- the window: new and changed ---------------------------------------------------

def _window(results: list[ScoreResult], cfg: Config, today: str, shortlist: list[ScoreResult]) -> str:
    """Changes in the last few days. Price moves and gone listings come before plain new ones, and the strip
    stops at the shortlist's size with a link to the rest, so a big import is not a wall. When every change
    is a plain new listing, the shortlist above already shows those, so the strip leaves them out."""
    news = [(r, recent_badges(r, today, cfg)) for r in results]
    news = [(r, bs) for r, bs in news if bs]
    if all(b.kind == "new" for _, bs in news for b in bs):
        listed = {id(r) for r in shortlist}
        news = [(r, bs) for r, bs in news if id(r) not in listed]
    news.sort(key=lambda rb: all(b.kind == "new" for b in rb[1]))  # stable: rank order inside each group
    items = []
    for r, bs in news[:cfg.online.shortlist_size]:
        gone = " is-gone" if r.listing.gone else ""
        chips = "".join(badge_chip(b, cfg) for b in bs)
        if not r.listing.gone:
            chips += verdict_chip(verdict(r, cfg).label)
        score = score_text(headline(r), r.capped or r.full_capped)
        items.append(
            f'<li><a class="item{gone}" href="/listing/{listing_id(r)}"><div>'
            f'<div class="item__name">{e(r.listing.label)}</div><div class="item__sub">{chips}</div></div>'
            f'<div class="item__end"><span class="item__score">{score}</span></div></a></li>'
        )
    if not items:  # nothing changed: no strip at all
        return ""
    rest = len(news) - len(items)
    more = (f'<p class="win__more small"><a class="link link--tap" href="/portfolio">'
            f'and {rest} more new or changed. See all in your portfolio</a></p>') if rest > 0 else ""
    return (
        '<section class="section dash-changes" aria-label="New and changed"><div class="wrap">'
        '<div class="win" role="group" aria-label="New and changed">'
        f'<div class="win__bar"><b>New and changed</b><span>last {cfg.recent_days} days</span></div>'
        f'<ul class="items">{"".join(items)}</ul>{more}</div></div></section>'
    )


# --- shortlist and to do ---------------------------------------------------------------

def _stop(text: str) -> str:
    return text if text.endswith((".", "!", "?", ")")) else text + "."


def _rank_card(n: int, r: ScoreResult, cfg: Config, today: str) -> str:
    v = verdict(r, cfg)
    two = r.full_total is not None
    big = headline(r)
    capped = r.full_capped if two else r.capped
    label = "Full picture" if two else "On paper"
    industry = f"{e(r.listing.industry)} · " if r.listing.industry else ""
    news = "".join(badge_chip(b, cfg) for b in recent_badges(r, today, cfg))
    paper = f'<span class="small muted num rank__paper">On paper {score_text(r.total, r.capped)}</span>' if two else "<span></span>"
    return (
        f'<a class="rank" href="/listing/{listing_id(r)}">'
        f'<span class="rank__n" aria-hidden="true">{n}</span>'
        f'<div class="rank__main"><h3>{e(r.listing.label)}</h3><div class="meta">{verdict_chip(v.label)}{news}'
        f'<span class="small muted">{industry}{plural(flag_count(r), "red flag")}</span></div></div>'
        f'<div class="rank__score"><b>{score_text(big, capped)}</b><span>{label}</span></div>'
        f'<div class="rank__bars"><div class="meter" role="img" aria-label="{label} {big:.1f} out of 100">'
        f'<i class="{fill(big)}"></i></div>{paper}</div></a>'
    )


def _todo_items(shortlist: list[ScoreResult], active: list[ScoreResult], cfg: Config) -> list[tuple[ScoreResult, str]]:
    items = []
    for r in shortlist:
        _, checking = glance(r, cfg)
        if checking:
            items.append((r, _stop(friendly(checking[0].text))))
    for r in active:
        if r.listing.status in NDA_NUDGE_STAGES and not (r.listing.research or {}).get("deep"):
            items.append((r, f"{STATUSES[r.listing.status]}, no deep dive yet. "
                             "Ask Claude to research this listing before you go further."))
    return items


def _todo(items: list[tuple[ScoreResult, str]], counts: str, cfg: Config, hero_has_button: bool = False) -> str:
    """The To do box. Its empty state offers the next-step button only when the head above does not already show it."""
    if items:
        lis = "".join(
            '<li><span class="ico"><svg class="i" aria-hidden="true"><use href="#i-alert"/></svg></span><div>'
            f'<p><b>{e(r.listing.label)}:</b> {e(gloss(text))}</p>'
            f'<a class="link link--tap small" href="/listing/{listing_id(r)}">Open {e(_name(r, cfg))}</a>'
            "</div></li>"
            for r, text in items
        )
        body = f"<ul>{lis}</ul>"
        tag = plural(len(items), "open check")
    else:
        button = ("" if hero_has_button else
                  f'<p class="todo__act"><a class="btn btn--secondary" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a></p>')
        body = f'<p class="todo__empty muted">Nothing to check yet.</p>{button}'
        tag = "no open checks"
    return (
        '<aside class="todo" aria-labelledby="todo-h">'
        f'<div class="todo__head"><h3 id="todo-h">To do</h3><span class="tag">{tag}</span></div>'
        f"{body}{counts}</aside>"
    )


# --- next up: what is due, and the active deals by stage ----------------------------

def _next_up(results: list[ScoreResult], cfg: Config, today: str) -> str:
    """The Next up panel. The server lists every next step due up to a day past the window (it cannot know the
    visitor's own date). Only open deals (New through In diligence) are listed: a Bought or Passed deal is
    over, so its leftover next step is not "due". app.js then marks Overdue or Due today and hides what is past the window by the
    visitor's local date. Without JavaScript the list shows as the server drew it, oldest due date first."""
    soon = cfg.pipeline.due_soon_days
    now = _day(today) or datetime.date.today()
    last = (now + datetime.timedelta(days=soon + 1)).isoformat()
    due = sorted(((r.listing.next_action_due, i, r) for i, r in enumerate(results) if is_active(r) and is_open(r.listing)
                  and _day(r.listing.next_action_due) and r.listing.next_action_due <= last),
                 key=lambda t: t[:2])
    items = "".join(
        f'<li data-day="{e(day)}"><a class="item" href="/listing/{listing_id(r)}"><div>'
        f'<div class="item__name">{e(_name(r, cfg))}</div>'
        f'<div class="item__sub"><span>{e(r.listing.next_action) if r.listing.next_action else "No action written"}</span>'
        f'{due_tag(day, today)}</div></div>'
        f'<div class="item__end"><span class="chip chip--src">{e(STATUSES.get(r.listing.status, ""))}</span></div></a></li>'
        for day, _, r in due)
    counts = {k: 0 for k in ACTIVE_STAGES}
    for r in results:
        if is_active(r) and (r.listing.status or "new") in counts:
            counts[r.listing.status or "new"] += 1
    row = "".join(f'<li><b>{n}</b><span>{e(STATUSES[k])}</span></li>' for k, n in counts.items())
    empty = ('<div class="nextup__empty" data-nextup-empty{hidden}><p>Nothing is due in the next '
             f'{plural(soon, "day")}. Set a next step on any listing to see it here.</p>'
             '<p><a class="btn btn--secondary" href="/portfolio">Open your portfolio</a></p></div>')
    return (
        '<section class="section dash-next" aria-labelledby="next-h"><div class="wrap">'
        f'<div class="win" data-nextup data-soon-days="{soon}">'
        f'<div class="win__bar"><h2 id="next-h">Next up</h2><span>due in {plural(soon, "day")}, or overdue</span></div>'
        + (f'<ul class="items" data-nextup-list>{items}</ul>' if items else "")
        + empty.replace("{hidden}", " hidden" if items else "")
        + f'<ul class="stagecounts" aria-label="Active deals by stage">{row}</ul>'
        '</div></div></section>'
    )


# --- waiting for Claude: pages sent from the browser, not yet screened ------------------

ASK_CLAUDE = 'In Claude on your Mac, ask: "Screen my Equanta queue."'
UNTITLED = "Untitled page"


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _queue_row(item: dict, cfg: Config, csrf: str) -> str:
    """One queued page: its title (escaped, cut), date, link host, Open and Remove. Never the page text."""
    title = str(item.get("title") or "").strip()
    limit = cfg.online.name_max_chars
    if len(title) > limit:
        title = title[: limit - len(ELLIPSIS)].rstrip() + ELLIPSIS
    url = str(item.get("url") or "")
    ok = safe_url(url)
    saved = str(item.get("saved_at") or "")
    sub = "".join(f"<span>{e(t)}</span>" for t in (nice_date(saved) if saved else "", _host(url) if ok else "") if t)
    open_link = (f'<a class="link link--tap" href="{e(url)}" target="_blank" rel="noopener noreferrer">Open</a>'
                 if ok else "")
    return (
        '<li class="qrow"><div class="qrow__main">'
        f'<div class="item__name">{e(title or UNTITLED)}</div><div class="item__sub">{sub}</div></div>'
        f'<div class="qrow__act">{open_link}'
        f'<form class="qrow__form" method="post" action="/queue/{int(item["id"])}/remove">'
        f'<input type="hidden" name="csrf" value="{e(csrf)}">'
        '<button class="btn btn--line qrow__btn" type="submit">Remove</button></form></div></li>'
    )


def _queue(queue: list[dict], cfg: Config, csrf: str) -> str:
    """The Waiting for Claude panel, drawn only when something is waiting."""
    if not queue:
        return ""
    rows = "".join(_queue_row(i, cfg, csrf) for i in queue)
    return (
        '<section class="section dash-queue" aria-labelledby="queue-h"><div class="wrap">'
        '<div class="win">'
        f'<div class="win__bar"><h2 id="queue-h">{plural(len(queue), "page")} waiting for Claude</h2></div>'
        f'<p class="qwait__line">{e(ASK_CLAUDE)}</p>'
        f'<ul class="items">{rows}</ul>'
        '</div></div></section>'
    )


# --- assumptions ------------------------------------------------

def _caption(cfg: Config) -> str:
    """The memo's assumptions line in plain words: loan cover (DSCR) is named once, then the threshold
    is said as a flag line, so the words do not repeat."""
    line = assumptions_line(cfg)
    if cfg.loan_rate.prime_checked:  # the tile writes the date as "26 Nov 2026"; so does the caption
        iso = str(cfg.loan_rate.prime_checked)
        line = line.replace(f"(checked {iso})", f"(checked {nice_date(iso)})")
    tail = f", DSCR threshold {cfg.assumptions.dscr_threshold:g}"
    if line.endswith(tail):  # if report.py words the line differently, show it as it is
        line = line[: -len(tail)] + f"; flagged below {cfg.assumptions.dscr_threshold:g}×"
    return gloss(line)


def _assumptions(cfg: Config) -> str:
    a, lr = cfg.assumptions, cfg.loan_rate
    if lr.mode == "fixed":
        rate = (f"{lr.fixed_rate * 100:.2f}", "%", "bank rate, fixed")
    else:
        checked = f"last checked {nice_date(str(lr.prime_checked))}" if lr.prime_checked else "check date not set"
        rate = (f"{lr.prime_rate * 100:.2f}", "%", f"prime rate, {checked}")
    cells = [
        (pct_text(a.down_payment)[:-1], "%", "paid down in cash"),
        (f"{a.term_years:g}", "years", "loan term"),
        (f"{a.dscr_threshold:g}", "×", "loan cover; below this is a red flag"),
        rate,
    ]
    big = "".join(f"<div><b>{n}<small>{u}</small></b><span>{e(t)}</span></div>" for n, u, t in cells)
    return f"""<section class="section" id="assumptions" aria-labelledby="as-h">
  <div class="wrap">
    <div class="section__head"><h2 id="as-h">Assumptions in use. <span class="muted">Every score uses these.</span></h2><a class="link link--tap" href="/settings#assumptions">Review all assumptions</a></div>
    <div class="big4">{big}</div>
    <p class="small muted assume-line">{e(_caption(cfg))}.</p>
  </div>
</section>"""



# --- the page ---------------------------------------------------------------------------------

def _actions(count: int) -> str:
    """The four quick actions. An empty portfolio has nothing to open or download: its one step is the
    card below the head, so the head has no buttons."""
    if not count:
        return ""
    return ('<a class="btn" href="/portfolio">View full portfolio</a>'
            '<a class="btn btn--secondary" href="/portfolio.csv">Download CSV</a>'
            '<a class="btn btn--secondary" href="/settings#connect">Connect your Mac</a>'
            '<a class="btn btn--secondary" href="/settings">Settings</a>')


def _empty(screening: bool) -> str:
    return (
        '<section class="section dash-empty" aria-labelledby="empty-h"><div class="wrap">'
        '<div class="card"><h2 id="empty-h">Add your first listing.</h2>'
        f'<p class="lead">{e(next_step(screening))} It shows up here, ranked, as soon as it is saved.</p>'
        f'<div class="btn-row"><a class="btn" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a></div>'
        "</div></div></section>"
    )


def _no_shortlist(hero_has_button: bool) -> str:
    """Every saved listing is marked no longer listed. The next-step button sits here only when the head
    above does not already show it."""
    button = ("" if hero_has_button
              else f'<div class="btn-row"><a class="btn" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a></div>')
    return ('<section class="section" id="shortlist" aria-labelledby="short-h"><div class="wrap">'
            '<h2 id="short-h">Your shortlist.</h2>'
            '<div class="short__empty"><p>Nothing to shortlist: every saved listing is marked no longer listed.</p>'
            f'{button}</div></div></section>')


def render(results: list[ScoreResult], cfg: Config, today: str, *, nonce: str, csrf: str,
           account: str, tag: str = "", screening: bool = True, queue: list[dict] | None = None) -> str:
    """The dashboard. `results` are ranked (best first, clean rows before rows with data issues), as
    Actions.results() returns them."""
    active = [r for r in results if is_active(r)]
    size = cfg.online.shortlist_size
    shortlist = active[:size]
    clean = sum(1 for r in results if not r.has_data_issues)
    first, second = sentence(results, cfg, today)
    heading = f"{first} {second}" if results else "Nothing saved yet."
    lead = f'<p class="lead dash__lead">{e(_lead(results, cfg, today, screening))}</p>' if results else ""

    actions = f'<div class="btn-row dash__actions">{_actions(len(results))}</div>' if results else ""
    head = f"""<section class="dash ground-blue on-blue" aria-labelledby="dash-h">
  <div class="wrap">
    <p class="dash__notice"><span class="live" aria-hidden="true"></span>Your dashboard. {e(_long_date(today))}.</p>
    <h1 class="dash__h" id="dash-h">{e(heading)}</h1>
    {lead}
    {actions}
    <p class="small muted dash__note">{NOT_ADVICE}</p>
  </div>
</section>"""

    counts = (f'<div class="counts"><div><b>{len(results)}</b><span>saved</span></div>'
              f'<div><b>{clean}</b><span>clean</span></div>'
              f'<div><b>{len(results) - clean}</b><span>need data</span></div></div>')

    if shortlist:
        items = _todo_items(shortlist, active, cfg)
        cards = "".join(_rank_card(i, r, cfg, today) for i, r in enumerate(shortlist, 1))
        main = f"""<section class="section" id="shortlist" aria-labelledby="short-h">
  <div class="wrap">
    <div class="section__head"><h2 id="short-h">Your shortlist. <span class="muted">Top {size} in ranked order.</span></h2><a class="link link--tap" href="/portfolio">See all {len(results)} ranked</a></div>
    <div class="short">
      <div>{cards}</div>
      {_todo(items, counts, cfg, NEXT_STEP_PATH in actions)}
    </div>
  </div>
</section>"""
    elif results:
        main = _no_shortlist(NEXT_STEP_PATH in actions)
    else:
        main = _empty(screening)

    about = ('<section class="dash-about"><div class="wrap">'
             '<p class="small muted">New to Equanta, or sharing it? <a class="link link--tap" href="/about">About Equanta</a> '
             "is the public front page.</p></div></section>")

    body = f"""{head}
{_queue(queue or [], cfg, csrf)}
{_next_up(results, cfg, today) if results else ""}
{main}
{_window(results, cfg, today, shortlist)}
{_assumptions(cfg) if results else ""}
{about}"""
    return page("Your dashboard", "home", body, nonce=nonce, csrf=csrf, account=account, tag=tag)
