"""Home: what changed this week, the shortlist, what to check next.

Every number is read from the scored results or the config. Nothing is
invented: with an empty portfolio the page says what to do next.
"""

import datetime
import re

from ...changes import nice_date
from ...config import Config
from ...glance import glance
from ...models import FIELDS, ScoreResult, pct_text
from ...page import FIELD_NAMES, METRIC_NAMES, short_name
from ...report import assumptions_line, dscr_text, money, ratio
from ...verdict import CALL, MOVE, verdict
from .common import (badge_chip, count_words, e, fill, flag_count, headline, is_active, listing_id,
                     next_step, plural, recent_badges, score_text, sentence_case, verdict_chip)
from .layout import page

FORMULA = "payment = L × r ÷ (1 − (1 + r)^−n)"  # the standard loan payment formula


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
            groups[b.kind].append(short_name(r.listing.label) + extra)
    titles = {"new": "New", "down": "Price down", "up": "Price up", "changed": "Changed", "gone": "No longer listed"}
    parts = [f"{titles[k]}: {_names(names, cfg)}." for k, names in groups.items() if names]
    return " ".join(parts) or f"Nothing new or changed in the last {cfg.recent_days} days."


def _rate_fact(cfg: Config) -> tuple[str, str]:
    lr = cfg.loan_rate
    if lr.mode == "fixed":
        return "bank rate, fixed", f"{lr.fixed_rate:.2%}"
    checked = f", checked {nice_date(str(lr.prime_checked))}" if lr.prime_checked else ""
    return f"prime{checked}", f"{lr.prime_rate:.2%}"


# --- the window: new and changed ---------------------------------------------------

def _window(results: list[ScoreResult], cfg: Config, today: str) -> str:
    items = []
    for r in results:
        bs = recent_badges(r, today, cfg)
        if not bs:
            continue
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
    if items:
        inner = f'<ul class="items">{"".join(items)}</ul>'
    else:
        msg = "Nothing saved yet." if not results else "Nothing new or changed."
        inner = f'<p class="win__empty muted">{msg}</p>'
    return (
        '<div class="win on-blue-win" data-enter-win role="group" aria-label="New and changed">'
        f'<div class="win__bar"><b>New and changed</b><span>last {cfg.recent_days} days</span></div>{inner}</div>'
    )


# --- shortlist and to do ---------------------------------------------------------------

def _stop(text: str) -> str:
    return text if text.endswith((".", "!", "?", ")")) else text + "."


def _rank_card(n: int, r: ScoreResult, cfg: Config) -> str:
    v = verdict(r, cfg)
    two = r.full_total is not None
    big = headline(r)
    capped = r.full_capped if two else r.capped
    label = "Full picture" if two else "On paper"
    industry = f"{e(r.listing.industry)} · " if r.listing.industry else ""
    paper = f'<span class="small muted num">On paper {score_text(r.total, r.capped)}</span>' if two else "<span></span>"
    return (
        f'<a class="rank" href="/listing/{listing_id(r)}">'
        f'<span class="rank__n" aria-hidden="true">{n}</span>'
        f'<div class="rank__main"><h3>{e(r.listing.label)}</h3><div class="meta">{verdict_chip(v.label)}'
        f'<span class="small muted">{industry}{plural(flag_count(r), "red flag")}</span></div></div>'
        f'<div class="rank__score"><b>{score_text(big, capped)}</b><span>{label}</span></div>'
        f'<div class="rank__bars"><div class="meter" role="img" aria-label="{label} {big:.1f} out of 100">'
        f'<i class="{fill(big)}"></i></div>{paper}</div></a>'
    )


_FIELD_WORD = re.compile(r"\b(" + "|".join(FIELDS) + r")\b")


_METRIC_LEAD = re.compile(r"^(" + "|".join(METRIC_NAMES) + r"):")


def friendly(text: str) -> str:
    """A flag's text in plain words: field names (years_in_business -> years in business)
    and a leading metric name (price_to_revenue: -> Price to revenue:)."""
    def plain(m: re.Match) -> str:
        label = FIELD_NAMES[m.group(1)]
        return label if label.isupper() else label.lower()  # SDE stays in capitals
    text = _METRIC_LEAD.sub(lambda m: METRIC_NAMES[m.group(1)] + ":", text)
    return _FIELD_WORD.sub(plain, text)


def _todo_items(shortlist: list[ScoreResult], active: list[ScoreResult], cfg: Config) -> list[tuple[ScoreResult, str]]:
    items = []
    for r in shortlist:
        _, checking = glance(r, cfg)
        if checking:
            items.append((r, _stop(friendly(checking[0].text))))
    for r in active:
        if r.listing.status == "nda" and not (r.listing.research or {}).get("deep"):
            items.append((r, "Under NDA, no deep dive yet. Ask Claude to research this listing before you go further."))
    return items


def _todo(items: list[tuple[ScoreResult, str]], counts: str) -> str:
    if items:
        lis = "".join(
            '<li><span class="ico"><svg class="i" aria-hidden="true"><use href="#i-alert"/></svg></span><div>'
            f'<p><b>{e(r.listing.label)}:</b> {e(text)}</p>'
            f'<a class="link link--tap small" href="/listing/{listing_id(r)}">Open {e(short_name(r.listing.label))}</a>'
            "</div></li>"
            for r, text in items
        )
        body = f"<ul>{lis}</ul>"
        tag = plural(len(items), "open check")
    else:
        body = '<p class="todo__empty muted">Nothing to check yet.</p>'
        tag = "no open checks"
    return (
        '<aside class="todo" aria-labelledby="todo-h">'
        f'<div class="todo__head"><h3 id="todo-h">To do</h3><span class="tag">{tag}</span></div>'
        f"{body}{counts}</aside>"
    )


# --- "how a listing gets its number": the top listing's own numbers ------------------

def _tag(r: ScoreResult, step: int) -> str:
    return f'<div class="panel__tag"><span>{e(r.listing.label)}</span><span>Step {step} of 3</span></div>'


def _quote_html(quote: str, raw: str) -> str:
    # the figure as written in the listing is marked inside its quote
    raw = (raw or "").strip()
    if raw and raw in quote:
        a, b = quote.split(raw, 1)
        return f"{e(a)}<mark>{e(raw)}</mark>{e(b)}"
    return e(quote)


def _panel_read(r: ScoreResult) -> str:
    l = r.listing
    values = {"asking_price": l.asking_price, "revenue": l.revenue, "sde": l.sde}
    rows = []
    for field, value in values.items():
        shown = money(value)
        quote = l.quotes.get(field)
        if quote:
            left = f"“{_quote_html(quote, l.raw.get(field, ''))}”"
            right = (f'{shown} <span class="ok"><svg class="i" aria-hidden="true"><use href="#i-check"/></svg>'
                     "quote found</span>")
        else:
            left = e(FIELD_NAMES[field])
            right = f'{shown} <span class="muted small">no quote saved</span>'
        rows.append(f'<div class="rowline"><span>{left}</span><b>{right}</b></div>')
    note = ("A figure with no matching quote is refused, never guessed." if l.quotes
            else "This listing was saved without quotes, so its figures are as typed.")
    return (f'<div class="panel" role="img" aria-label="Three figures, each beside the quote it was read from">'
            f'{_tag(r, 1)}{"".join(rows)}<p class="formula">{note}</p></div>')


def _panel_sums(r: ScoreResult, cfg: Config) -> str:
    m, lr, a = r.metrics, cfg.loan_rate, cfg.assumptions
    if m.annual_rate is None:
        rate_label, rate = "Rate", "n/a"
    elif lr.mode == "fixed":
        rate_label, rate = "Rate, fixed", f"{m.annual_rate:.2%}"
    else:
        rate_label, rate = f"Rate: prime {lr.prime_rate:.2%} + {m.annual_rate - lr.prime_rate:.2%}", f"{m.annual_rate:.2%}"
    manager = f"Cash flow less {money(m.manager_salary)} manager" if m.manager_salary is not None else "Cash flow after a manager"
    rows = [
        ("Price ÷ cash flow", ratio(m.multiple, "×"), ""),
        (f"Loan after {pct_text(a.down_payment)} down{' and the seller note' if m.seller_financing else ''}",
         money(m.loan), ""),
    ]
    if m.seller_financing:
        rows.append((f"Seller note, {pct_text(r.listing.seller_financing_pct)} of price", money(m.seller_financing), ""))
    rows += [
        (rate_label, rate, ""),
        ("Loan payments a year", "no debt" if dscr_text(r) == "no debt" else money(m.total_debt_service), ""),
        (manager, money(m.cash_flow_for_debt), ""),
        ("<strong>Loan cover (DSCR)</strong>", dscr_text(r), " is-key"),
    ]
    lines = "".join(
        f'<div class="rowline{key}"><span>{label if key else e(label)}</span><b>{e(value)}</b></div>'
        for label, value, key in rows
    )
    return (f'<div class="panel" role="img" aria-label="The sums for {e(r.listing.label)}">'
            f'{_tag(r, 2)}{lines}<p class="formula">{FORMULA}</p></div>')


def _panel_score(r: ScoreResult) -> str:
    rows = "".join(
        f'<div class="sc3"><span>{e(p.name)}</span><span class="meter"><i class="{fill(p.score)}"></i></span>'
        f'<b>{p.points:.1f}</b></div>'
        for p in r.parts
    )
    cap = f'<p class="formula">{e(r.cap_reason)}</p>' if r.capped else ""
    return (f'<div class="panel" role="img" aria-label="{e(r.listing.label)} on paper: {r.total:.1f} out of 100">'
            f'{_tag(r, 3)}{rows}<div class="sc3 tot"><span>On paper</span><span></span><b>{r.total:.1f}</b></div>{cap}</div>')


def _moment(r: ScoreResult, cfg: Config) -> str:
    panels = [_panel_read(r), _panel_sums(r, cfg), _panel_score(r)]
    penalty = cfg.scoring.risk_flag_penalty
    steps = (
        ("01", "It reads the listing.",
         "A figure read from a page is saved with its quote, and one with no matching quote is refused. A listing typed in by hand has no quote."),
        ("02", "It does the sums.",
         "Price, loan payments and a replacement manager's pay come from your assumptions, never the seller's."),
        ("03", "It scores the parts.",
         f"Each part is scored 0 to 100, weighted and added up. Each red flag takes {penalty:g} points off the flags part."),
    )
    articles = "".join(
        f'<article class="step{" is-first" if i == 0 else ""}"><span class="step__n">{n}</span><h3>{h}</h3>'
        f'<p class="lead">{p}</p>{panels[i]}</article>'
        for i, (n, h, p) in enumerate(steps)
    )
    return f"""<section class="pin" data-pin aria-labelledby="pin-h">
  <div class="pin__stage">
    <div class="wrap">
      <h2 id="pin-h">How a listing gets its number. <span class="muted">Three steps, every time.</span></h2>
      <div class="grid pin__grid">
        <div class="pin__steps">
          {articles}
          <div class="pin__prog" aria-hidden="true"><i></i><i></i><i></i></div>
        </div>
        <div class="pin__frame" aria-hidden="true">{"".join(panels)}</div>
      </div>
    </div>
  </div>
</section>"""


# --- assumptions and the closing statement ------------------------------------------------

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
    <p class="small muted assume-line">{e(assumptions_line(cfg))}.</p>
  </div>
</section>"""


def _statement(total: int, shortlisted: int) -> str:
    if total == 0:
        heading = "Nothing saved yet."
    else:
        short = "None" if shortlisted == 0 else sentence_case(count_words(shortlisted))
        heading = f"{sentence_case(count_words(total))} saved. {short} shortlisted."
    return f"""<section class="statement ground-dark on-dark" aria-labelledby="st-h">
  <div class="wrap">
    <h2 id="st-h" data-letters data-hl="shortlisted">{e(heading)}</h2>
    <p class="lead">A score tells you which listing to read first, not whether to buy it. Verify before you spend.</p>
  </div>
</section>"""


# --- the page ---------------------------------------------------------------------------------

def render(results: list[ScoreResult], cfg: Config, today: str, *, nonce: str, csrf: str,
           account: str, tag: str = "", screening: bool = True) -> str:
    """Home. `results` are ranked (best first), as Actions.results() returns them."""
    active = [r for r in results if is_active(r)]
    size = cfg.online.shortlist_size
    shortlist = active[:size]
    clean = sum(1 for r in results if not r.has_data_issues)
    first, second = sentence(results, cfg, today)
    rate_dt, rate_dd = _rate_fact(cfg)

    top = shortlist[0] if shortlist else (results[0] if results else None)
    if results:
        buttons = (f'<a class="btn" href="/portfolio">See all {len(results)} ranked</a>'
                   f'<a class="btn btn--secondary" href="/listing/{listing_id(top)}">Open {e(short_name(top.listing.label))}</a>')
    else:
        buttons = ('<a class="btn" href="/settings">Connect the extension</a>' if screening
                   else '<a class="btn" href="/settings">Connect your Mac</a>')

    counts = (f'<div class="counts"><div><b>{len(results)}</b><span>saved</span></div>'
              f'<div><b>{clean}</b><span>clean</span></div>'
              f'<div><b>{len(results) - clean}</b><span>need data</span></div></div>')

    if shortlist:
        cards = "".join(_rank_card(i, r, cfg) for i, r in enumerate(shortlist, 1))
        left = f"<div>{cards}</div>"
    elif results:
        left = '<div class="short__empty"><p>Nothing to shortlist: every saved listing is marked no longer listed.</p></div>'
    else:
        left = f'<div class="short__empty"><p>Nothing saved yet. {e(next_step(screening))}</p></div>'

    body = f"""<section class="hero ground-blue on-blue" data-enter aria-labelledby="hero-h">
  <div class="wrap">
    <p class="hero__notice fade"><span class="live" aria-hidden="true"></span>{e(_long_date(today))}. Changes from the last {cfg.recent_days} days.</p>
    <h1 class="hero__h" id="hero-h" data-split>{e(first)}<br class="lb"> <span class="ul">{e(second)}</span></h1>
    <div class="grid hero__row">
      <div class="hero__copy">
        <p class="lead fade">{e(_lead(results, cfg, today, screening))}</p>
        <div class="btn-row fade">{buttons}</div>
        <dl class="hero__facts fade">
          <div><dt>businesses saved</dt><dd>{len(results)}</dd></div>
          <div><dt>screened clean</dt><dd>{clean}</dd></div>
          <div><dt>need better data</dt><dd>{len(results) - clean}</dd></div>
          <div><dt>{e(rate_dt)}</dt><dd>{rate_dd}</dd></div>
        </dl>
      </div>
      <div class="hero__win">{_window(results, cfg, today)}</div>
    </div>
  </div>
</section>

<section class="section" id="shortlist" aria-labelledby="short-h">
  <div class="wrap">
    <div class="section__head"><h2 id="short-h">Your shortlist. <span class="muted">Top {size} in ranked order.</span></h2><a class="link link--tap" href="/portfolio">See all {len(results)} ranked</a></div>
    <div class="short">
      {left}
      {_todo(_todo_items(shortlist, active, cfg), counts)}
    </div>
  </div>
</section>

{_moment(top, cfg) if top else ""}
{_assumptions(cfg)}
{_statement(len(results), len(shortlist))}"""
    return page("What changed in your saved businesses", "home", body,
                nonce=nonce, csrf=csrf, account=account, tag=tag)
