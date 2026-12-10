"""Portfolio: every saved business on one 0 to 100 scale, then a ranked list.

The rows come in exactly the order `results` has; this page never re-ranks
(the buttons in app.js only reorder what is already on the page).
"""

import math

from ...changes import badges, nice_date
from ...config import ChartSettings, Config
from ...models import ScoreResult
from ...outside import label as outside_label
from ...portfolio import STATUSES
from ...report import dscr_text, ratio
from ...verdict import CALL, MOVE, PASS, WATCH, verdict
from .common import (NEXT_STEP_LABEL, NEXT_STEP_PATH, badge_chip, due_tag, e, fill, flag_count, icon, is_open, listing_id, next_step,
                     plural, score_text, status_label, verdict_chip, verdict_key)
from .fit import badge as fit_badge, STATUS_KEY
from .layout import page

SCALE_MIN, SCALE_MAX = 0, 100  # scores always run 0 to 100; the chart axis zooms inside that
# Plain words first; the usual abbreviation sits in the hover text of the column headers.
MULTIPLE, PRICE_SALES, LOAN_COVER = "Price ÷ earnings", "Price ÷ sales", "Loan cover"
MULTIPLE_HEAD = f'<abbr title="Multiple: asking price ÷ SDE (the owner\'s yearly earnings)">{MULTIPLE}</abbr>'
PRICE_SALES_HEAD = f'<abbr title="P/R: asking price ÷ yearly revenue">{PRICE_SALES}</abbr>'
LOAN_COVER_HEAD = f'<abbr title="DSCR: how many times earnings cover the yearly loan payments">{LOAN_COVER}</abbr>'
OUTSIDE_MARK = "◇"
CHIPS = (("all", "All"), ("move", MOVE), ("call", CALL), ("watch", WATCH), ("pass", PASS), ("data", "Needs better data"))


def _two(results: list[ScoreResult]) -> bool:
    return any(r.full_total is not None for r in results)


def _attr(x: float | None) -> str:
    return "" if x is None else f"{x:.1f}"


def axis(values: list[float], chart: ChartSettings) -> tuple[int, int, int]:
    """The chart's axis as whole numbers (low, high, tick step).

    It zooms to the scores plus `zoom_pad` each side, is never narrower than `min_span`,
    and never leaves 0 to 100. With no scores it is the whole scale.
    """
    if not values:
        lo, hi = SCALE_MIN, SCALE_MAX
    else:
        lo, hi = min(values) - chart.zoom_pad, max(values) + chart.zoom_pad
        if hi - lo < chart.min_span:
            mid = (lo + hi) / 2
            lo, hi = mid - chart.min_span / 2, mid + chart.min_span / 2
        if lo < SCALE_MIN:  # slide it back inside the scale, keeping its width
            lo, hi = SCALE_MIN, hi - lo + SCALE_MIN
        if hi > SCALE_MAX:
            lo, hi = lo - (hi - SCALE_MAX), SCALE_MAX
        lo, hi = max(SCALE_MIN, math.floor(lo)), min(SCALE_MAX, math.ceil(hi))
    span = hi - lo
    # a 1-2-5 step with fewer than `tick_target` intervals, so at most that many ticks
    step = next(m * 10 ** k for k in range(3) for m in (1, 2, 5) if span / (m * 10 ** k) < chart.tick_target)
    return lo, hi, step


def _range_note(values: list[float], lo: int, hi: int) -> str:
    if not values:
        return "No scores to show yet."
    if len(values) == 1:
        spread = f"The score is {values[0]:.1f}."
    else:
        spread = f"Across all {len(values)} businesses: lowest {min(values):.1f}, highest {max(values):.1f}."
    if (lo, hi) == (SCALE_MIN, SCALE_MAX):
        return f"<b>Full scale: {SCALE_MIN} to {SCALE_MAX}.</b> {spread}"
    return (f"<b>Zoomed in: {lo} to {hi}.</b> This makes small differences show; the full scale runs "
            f"{SCALE_MIN} to {SCALE_MAX}. {spread}")


def _crow(rank: int, r: ScoreResult, cfg: Config, two: bool, extra: bool) -> str:
    """One chart row: rank, name, a dot on the zoomed axis, the score and the verdict."""
    i = listing_id(r)
    name = e(r.listing.label)
    dash = r.has_data_issues
    scores = ""
    if two:
        scores += (f'<span class="crow__score s-full"><span class="vh">Full picture </span>'
                   f'{score_text(r.full_total, r.full_capped)}</span>')
    scores += (f'<span class="crow__score s-paper"><span class="vh">On paper </span>'
               f'{score_text(r.total, r.capped)}</span>')
    cls = "crow" + (" is-dash" if dash else "")
    note = '<span class="vh">Needs better data, so the score may still move.</span>' if dash else ""
    return (f'<li class="{cls}" data-id="{i}" data-rank="{rank}" data-full="{_attr(r.full_total)}" '
            f'data-paper="{_attr(r.total)}" data-dash="{'yes' if dash else 'no'}"{" data-extra" if extra else ""}>'
            f'<span class="crow__rank"><span class="vh">Number </span>{rank}</span>'
            f'<a class="crow__name" href="/listing/{i}" title="{name}">{name}</a>'
            f'<span class="crow__track" aria-hidden="true"><i class="crow__dot"></i></span>'
            f'{scores}<span class="crow__verdict">{e(verdict(r, cfg).label)}</span>{note}</li>')


def _chart(results: list[ScoreResult], two: bool, cfg: Config, ranks: dict[int, int] | None = None) -> str:
    """The score chart: one row per business, in the list's order, on an axis zoomed to the scores.
    `ranks` maps a listing's ID to its place in the whole ranked list, when only some of the list is drawn."""
    chart = cfg.chart
    modes = ("full", "paper") if two else ("paper",)
    shown = modes[0]
    pick = {"full": lambda r: r.full_total, "paper": lambda r: r.total}
    # Same order as the list below by default. `results` is already in rank order, which is
    # what the Full picture view shows; the On paper view keeps clean rows first, then sorts
    # each group by On paper (app.js does the same when the buttons are used).
    ranked = [((ranks or {}).get(r.listing.row, i), r) for i, r in enumerate(results, 1)]
    if shown == "paper":
        ranked.sort(key=lambda t: (t[1].has_data_issues, -t[1].total, t[0]))
    more = len(results) > chart.visible_rows
    parts, split = [], False
    for place, (rank, r) in enumerate(ranked, 1):
        hidden = more and place > chart.visible_rows
        if r.has_data_issues and not split:  # a divider before the first dashed row, as in the list
            split = True
            parts.append(f'<li class="scorechart__divider"{" data-extra" if hidden else ""}>'
                         "Needs better data: the score may still move.</li>")
        parts.append(_crow(rank, r, cfg, two, hidden))
    rows = "".join(parts)
    axes, info = {}, ""
    mode_words = {"full": "Full picture score. Same order as the list below.",
                  "paper": "Ranked by On paper score. # is the business's number in the list below."}
    for m in modes:
        values = [v for v in (pick[m](r) for r in results) if v is not None]
        lo, hi, step = axis(values, chart)
        axes[m] = f"{lo} {hi} {step}"
        label = "Full picture" if m == "full" else "On paper"
        info += (f'<div class="scorechart__info" data-info="{m}"{"" if m == shown else " hidden"}>'
                 f'<p class="scorechart__mode">{mode_words[m]}</p>'
                 f'<p class="scorechart__range">{_range_note(values, lo, hi)}</p></div>')
    seg = (
        '<div class="seg" role="group" aria-label="Score shown in the chart">'
        '<button type="button" data-mode="full" aria-pressed="true">Full picture</button>'
        '<button type="button" data-mode="paper" aria-pressed="false">On paper</button></div>'
        if two else ""
    )
    messy = sum(1 for r in results if r.has_data_issues)
    note = ""
    if messy:
        note = (f'<p class="scorechart__note"><i class="crow__key" aria-hidden="true"></i>'
                f'{plural(messy, "business", "businesses")} with a dashed dot '
                f'need{"s" if messy == 1 else ""} better data, so the score may still move.</p>')
    button = ""
    if more:
        button = (f'<button class="btn btn--secondary scorechart__more" type="button" data-more aria-expanded="false" '
                  f'aria-controls="scorechart-list" data-all="Show all {len(results)}" '
                  f'data-top="Show top {chart.visible_rows}">Show all {len(results)}</button>')
    attrs = " ".join(f'data-axis-{m}="{v}"' for m, v in axes.items())
    return f"""<div class="scorechart" data-scorechart data-two="{'yes' if two else 'no'}" data-show="{shown}" {attrs}>
      <div class="scorechart__ctl fade">
        {seg}
        <div class="scorechart__infos" aria-live="polite">{info}</div>
      </div>
      <div class="scorechart__axis" aria-hidden="true"><span class="scorechart__ticks" data-ticks></span></div>
      <ul class="scorechart__list" id="scorechart-list" aria-label="Businesses by score">{rows}</ul>
      <div class="scorechart__axis" aria-hidden="true"><span class="scorechart__ticks" data-ticks></span></div>
      <div class="scorechart__foot">{button}{note}</div>
    </div>"""


def _row(rank: int, r: ScoreResult, cfg: Config, today: str, fit=None) -> str:
    l, m = r.listing, r.metrics
    v = verdict(r, cfg)
    i = listing_id(r)
    n_flags = flag_count(r)
    status = status_label(r)
    status_chip = f'<span class="chip chip--src">{e(status)}</span>' if status else ""
    inline = f'<span class="chip chip--src status-inline">{e(status)}</span>' if status else ""
    chips = "".join(badge_chip(b, cfg) for b in badges(l, today, cfg.recent_days))
    # one chip for each number filled from outside, with its kind and source
    # the long source name is cut here; the full chip text stays in the hover title
    cut = cfg.outside.chip_title_max_chars
    chips += "".join(f'<span class="chip chip--data" title="Found outside the listing: {e(f.chip)}">{OUTSIDE_MARK} '
                     f'{e(outside_label(f.target))}: {e(f.short_chip(cut))}</span>' for f in l.outside_used.values())
    chips += fit_badge(fit)  # nothing with no criteria saved
    if is_open(l):  # a Bought or Passed deal shows no due tag
        chips += due_tag(l.next_action_due, today)  # app.js says Overdue or Due today from the visitor's own date
    industry = f"<span>{e(l.industry)}</span>" if l.industry else ""
    full = r.full_total

    def score(css: str, label: str, value: float | None, capped: bool, ink: bool) -> str:
        meter = f'<i class="{fill(value)}"></i>' if value is not None else ""
        return (f'<span class="{css} row__score"><span class="lbl">{label}</span>'
                f'<span class="num">{score_text(value, capped)}</span>'
                f'<span class="meter{" meter--ink" if ink else ""}">{meter}</span></span>')

    def num(css: str, label: str, value: str, red: bool = False) -> str:
        cls = " na" if value == "n/a" else (" is-red" if red else "")
        return f'<span class="n {css}{cls}"><span class="lbl">{label}</span>{e(value)}</span>'

    dscr_nodebt = dscr_text(r) == "no debt"
    attrs = {
        "id": i, "rank": rank, "name": l.label, "full": _attr(full), "paper": _attr(r.total),
        "verdict": verdict_key(v.label), "vlabel": v.label, "status": l.status if status else "",
        "industry": (l.industry or "").strip().casefold(), "flags": n_flags,
        "clean": "no" if r.has_data_issues else "yes", "outside": "yes" if r.uses_outside else "no",
        "multiple": _attr(m.multiple), "dscr": "nodebt" if dscr_nodebt else _attr(m.dscr),
        "capfull": "yes" if r.full_capped else "no", "cappaper": "yes" if r.capped else "no",
    }
    if fit is not None and fit.checks:
        attrs["fit"] = STATUS_KEY[fit.status]
    data = " ".join(f'data-{k}="{e(val)}"' for k, val in attrs.items())
    cls = "row" + (" is-warn" if r.has_data_issues else "") + (" is-gone" if l.gone else "")
    return f"""<a class="{cls}" href="/listing/{i}" {data}>
  <span class="row__rank">{rank}</span>
  <span class="row__main"><span class="row__name">{e(l.label)}</span><span class="row__sub">{industry}{inline}{chips}</span></span>
  <span class="c-status">{status_chip}</span>
  <span class="scores">
    {score("c-full", "Full picture", full, r.full_capped, False)}
    {score("c-paper", "On paper", r.total, r.capped, True)}
  </span>
  <span class="c-verdict">{verdict_chip(v.label)}</span>
  <span class="nums">
    {num("c-mult", MULTIPLE, ratio(m.multiple, "×"))}
    {num("c-pr", PRICE_SALES, ratio(m.price_to_revenue))}
    {num("c-dscr", LOAN_COVER, dscr_text(r))}
    {num("c-flags", "Red flags", plural(n_flags, "flag"), red=n_flags > 0)}
  </span>
</a>"""


def _filters(results: list[ScoreResult], two: bool) -> str:
    chips = "".join(
        f'<button class="fchip" type="button" data-v="{key}" aria-pressed="{"true" if key == "all" else "false"}">{e(label)}</button>'
        for key, label in CHIPS
    )
    status = ""
    if any(status_label(r) for r in results):
        opts = "".join(f'<option value="{k}">{e(v)}</option>' for k, v in STATUSES.items())
        status = f'<div class="field"><label for="f-status">Stage</label><select class="sel" id="f-status"><option value="all">All stages</option>{opts}</select></div>'
    seen: dict[str, str] = {}
    for r in results:
        name = (r.listing.industry or "").strip()
        if name:
            seen.setdefault(name.casefold(), name)
    industries = "".join(f'<option value="{e(k)}">{e(seen[k])}</option>' for k in sorted(seen))
    industry = ""
    if seen:
        industry = f'<div class="field"><label for="f-industry">Industry</label><select class="sel" id="f-industry"><option value="all">All industries</option>{industries}</select></div>'
    sorts = [("rank", "Ranked order")] + ([("full", "Full picture")] if two else []) + [
        ("paper", "On paper"), ("multiple", f"{MULTIPLE}, lowest first"),
        ("dscr", f"{LOAN_COVER}, highest first"), ("flags", "Red flags, fewest first")]
    sort_opts = "".join(f'<option value="{k}">{e(v)}</option>' for k, v in sorts)
    return f"""<div class="filters">
      <div class="chips" role="group" aria-label="Filter by verdict">{chips}</div>
      <div class="selects">
        {status}
        {industry}
        <div class="field"><label for="f-sort">Sort by</label><select class="sel" id="f-sort">{sort_opts}</select></div>
      </div>
    </div>"""


def _fitbar(fits: dict, hiding: bool, n_miss: int, n_shown: int, n_all: int, hrefs: tuple[str, str]) -> str:
    """The filter line for what the buyer is looking for. Nothing without saved criteria."""
    if not fits:
        return ""
    if hiding:
        return (f'<p class="fitbar" role="status">Hiding the {n_miss} that {"misses" if n_miss == 1 else "miss"}: showing {n_shown} of {n_all}. '
                f'<a class="btn btn--secondary" href="{e(hrefs[1])}">Show all</a></p>')
    return (f'<p class="fitbar"><a class="btn btn--secondary" href="{e(hrefs[0])}">Hide the {n_miss} that {"misses" if n_miss == 1 else "miss"}</a></p>')


def _none_fit(show_all: str) -> str:
    return (f'<div class="empty"><h3>Every listing misses something you want.</h3><p class="muted">Each saved listing misses at least one part '
            f'of what you\'re looking for. <a class="link" href="{e(show_all)}">Show all</a></p></div>')


def _removed(removed: list[tuple[int, str, str]], csrf: str) -> str:
    if not removed:
        return ""
    items = "".join(
        f'<li><span class="removed__name">{e(name)}</span><span class="small muted">Removed {e(nice_date(when))}</span>'
        f'<form method="post" action="/listing/{int(pid)}/restore"><input type="hidden" name="csrf" value="{e(csrf)}">'
        '<button class="btn btn--secondary" type="submit">Undo</button></form></li>'
        for pid, name, when in removed
    )
    return f"""<section class="removed" aria-labelledby="rm-h">
  <div class="wrap">
    <h2 id="rm-h">Removed</h2>
    <p class="muted">Removing keeps everything. Undo brings a listing back with its old ID.</p>
    <ul class="removed__list">{items}</ul>
  </div>
</section>"""


def _toast(undo: tuple[int, str] | None, csrf: str) -> str:
    # shown right after a listing is removed; without JavaScript it simply shows
    if not undo:
        return ""
    pid, name = undo
    return (f'<div class="toast" id="toast" role="status"><span class="toast__msg">{e(name)} removed.</span>'
            f'<form method="post" action="/listing/{int(pid)}/restore"><input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<button class="btn btn--secondary" type="submit">{icon("check")}Undo</button></form>'
            f'<button class="toast__x" type="button" data-dismiss aria-label="Dismiss">{icon("x")}</button></div>')


def render(results: list[ScoreResult], removed: list[tuple[int, str, str]], cfg: Config, today: str, *,
           nonce: str, csrf: str, account: str, tag: str = "", undo: tuple[int, str] | None = None,
           screening: bool = True, fits: dict | None = None, hide_misses: bool = False,
           fit_hrefs: tuple[str, str] = ("", "")) -> str:
    """Portfolio. `results` are in rank order; `removed` is (id, name, date) of archived listings.
    `undo` is (id, name) of a listing just removed: the Undo toast shows for it.
    `fits` maps a listing's ID to how it fits what the buyer is looking for (None: nothing saved, so no badges
    and no filter). `hide_misses` leaves out the listings with a known miss; `fit_hrefs` is the (hide, all) link pair."""
    two = _two(results)
    fits = fits or {}
    n_all = len(results)
    n_miss = sum(1 for f in fits.values() if f.status == "misses")  # the known misses; fits and unclear stay
    ranks = {r.listing.row: i for i, r in enumerate(results, 1)}  # places in the whole list, even when filtered
    show = [r for r in results if not (hide_misses and fits) or (r.listing.row in fits and fits[r.listing.row].status != "misses")]
    if results:
        n = len(show)
        heading = f"{plural(n_all, 'business', 'businesses')}, ranked by how well they screen."
        scale = _chart(show, two, cfg, ranks) if show else ""
        rows = []
        warned = False
        for r in show:
            if r.has_data_issues and not warned:
                warned = True
                rows.append('<div class="rows__divider">Needs better data: the listing is missing or has unreadable '
                            "fields, or rests on an estimate, so its score may still move.</div>")
            rows.append(_row(ranks[r.listing.row], r, cfg, today, fits.get(r.listing.row)))
        legend = ""
        if any((r.capped or r.full_capped) and r.cap_kind != "outside" for r in results):
            legend = (f"* Capped at {cfg.scoring.suspect_sde_cap:g}: the listing's margin looks inflated, so both scores "
                      "stop there. ")
        if any((r.capped or r.full_capped) and r.cap_kind == "outside" for r in results):
            legend += (f"* Capped at {cfg.outside.estimate_cap:g}: price, revenue or cash flow rests on an outside estimate "
                       "or benchmark, so both scores stop there. ")
        legend += "Rows marked ⚠ have data problems and sit after the clean ones."
        if any(r.uses_outside for r in results):
            legend += f" {OUTSIDE_MARK} marks a number found outside the listing; its chip says where from."
        if fits:
            legend += " ✓ Fits, ✗ Misses and ? not stated show how a listing fits what you're looking for."
        head = f"""<p class="count" aria-live="polite">Showing {n} of {n}</p>
    <div class="rows__head" aria-hidden="true"><span>#</span><span>Business</span><span class="c-status">Stage</span><span>Full picture</span><span>On paper</span><span>Verdict</span><span class="r">{MULTIPLE_HEAD}</span><span class="r c-pr">{PRICE_SALES_HEAD}</span><span class="r">{LOAN_COVER_HEAD}</span><span class="r">Flags</span></div>
    <div class="rows rows__list">{"".join(rows)}</div>
    <div class="empty" hidden><h3>Nothing matches those filters.</h3><p class="muted">Try All, or clear the stage and industry.</p></div>"""
        if not show:  # misses hidden and none are left: no chart, filters or rows, just the way back
            head = _none_fit(fit_hrefs[1])
        listing = f"""<section aria-labelledby="list-h">
  <div class="wrap">
    <h2 class="vh" id="list-h">The ranked list</h2>
    <p class="csvbar"><a class="btn btn--secondary" href="/portfolio.csv">{icon("dl")}Download CSV</a></p>
    {_fitbar(fits, hide_misses, n_miss, n, n_all, fit_hrefs)}
    {_filters(show, two) if show else ""}
    {head}
    <p class="small muted rows__note">{e(legend)}</p>
  </div>
</section>"""
    else:
        heading = "Nothing saved yet."
        scale = ""
        # the one step sits in a card under the head, as on the empty dashboard: the same blue button
        listing = f"""<section class="section dash-empty" aria-labelledby="empty-h"><div class="wrap">
  <div class="card"><h2 id="empty-h">Add your first listing.</h2>
  <p class="lead">{e(next_step(screening))} It shows up here, ranked, as soon as it is saved.</p>
  <div class="btn-row"><a class="btn" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a></div>
  </div></div>
</section>"""
    body = f"""<section class="ground-blue on-blue phead" data-enter aria-labelledby="p-h">
  <div class="wrap">
    <span class="label fade">Portfolio</span>
    <h1 class="h1-page h1-xl" id="p-h" data-split>{e(heading)}</h1>
    {scale}
  </div>
</section>

{listing}
{_removed(removed, csrf)}
{_toast(undo, csrf)}"""
    return page("Your businesses ranked on a 0 to 100 scale", "portfolio", body,
                nonce=nonce, csrf=csrf, account=account, tag=tag)
