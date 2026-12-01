"""Portfolio: every saved business on one 0 to 100 scale, then a ranked list.

The rows come in exactly the order `results` has; this page never re-ranks
(the buttons in app.js only reorder what is already on the page).
"""

from ...changes import badges, nice_date
from ...config import Config
from ...models import ScoreResult
from ...portfolio import STATUSES
from ...report import dscr_text, ratio
from ...verdict import CALL, MOVE, PASS, WATCH, verdict
from .common import (badge_chip, e, fill, flag_count, icon, listing_id, next_step, plural, score_text,
                     status_label, verdict_chip, verdict_key)
from .layout import page

SCALE_TICKS = (0, 25, 50, 75, 100)  # the scale is always 0 to 100
# Plain words first; the usual abbreviation sits in the hover text of the column headers.
MULTIPLE, PRICE_SALES, LOAN_COVER = "Price ÷ earnings", "Price ÷ sales", "Loan cover"
MULTIPLE_HEAD = f'<abbr title="Multiple: asking price ÷ SDE (the owner\'s yearly earnings)">{MULTIPLE}</abbr>'
PRICE_SALES_HEAD = f'<abbr title="P/R: asking price ÷ yearly revenue">{PRICE_SALES}</abbr>'
LOAN_COVER_HEAD = f'<abbr title="DSCR: how many times earnings cover the yearly loan payments">{LOAN_COVER}</abbr>'
CHIPS = (("all", "All"), ("move", MOVE), ("call", CALL), ("watch", WATCH), ("pass", PASS), ("data", "Needs better data"))


def _two(results: list[ScoreResult]) -> bool:
    return any(r.full_total is not None for r in results)


def _attr(x: float | None) -> str:
    return "" if x is None else f"{x:.1f}"


def _scale(results: list[ScoreResult], two: bool) -> str:
    markers = []
    for rank, r in enumerate(results, 1):
        i = listing_id(r)
        label = f"Rank {rank}, {r.listing.label}, "
        label += f"Full picture {r.full_total:.1f}, " if two and r.full_total is not None else ""
        label += f"On paper {r.total:.1f}" + (", capped" if r.capped or r.full_capped else "")
        markers.append(f'<li><a class="marker" href="/listing/{i}" data-id="{i}" aria-label="{e(label)}">{rank}</a></li>')
    seg = (
        '<div class="seg" role="group" aria-label="Score shown on the scale">'
        '<button type="button" data-mode="full" aria-pressed="true">Full picture</button>'
        '<button type="button" data-mode="paper" aria-pressed="false">On paper</button></div>'
        if two else ""
    )
    messy = sum(1 for r in results if r.has_data_issues)
    note = ""
    if messy:
        note = (f'<p class="scale__note">{plural(messy, "business", "businesses")} marked with a dashed disc '
                f'need{"s" if messy == 1 else ""} better data, so the score may still move.</p>')
    ticks = "".join(f"<span>{t}</span>" for t in SCALE_TICKS)
    return f"""<div class="scale" data-scale data-two="{'yes' if two else 'no'}" aria-label="The 0 to 100 scale">
      <div class="scale__ctl fade">
        {seg}
        <p class="readout" aria-live="polite"></p>
      </div>
      <div class="scale__stage"><ol class="scale__markers">{"".join(markers)}</ol></div>
      <div class="scale__track" aria-hidden="true"></div>
      <div class="scale__labels" aria-hidden="true">{ticks}</div>
      {note}
    </div>"""


def _row(rank: int, r: ScoreResult, cfg: Config, today: str) -> str:
    l, m = r.listing, r.metrics
    v = verdict(r, cfg)
    i = listing_id(r)
    n_flags = flag_count(r)
    status = status_label(r)
    status_chip = f'<span class="chip chip--src">{e(status)}</span>' if status else ""
    inline = f'<span class="chip chip--src status-inline">{e(status)}</span>' if status else ""
    chips = "".join(badge_chip(b, cfg) for b in badges(l, today, cfg.recent_days))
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
        "clean": "no" if r.has_data_issues else "yes",
        "multiple": _attr(m.multiple), "dscr": "nodebt" if dscr_nodebt else _attr(m.dscr),
        "capfull": "yes" if r.full_capped else "no", "cappaper": "yes" if r.capped else "no",
    }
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
        status = f'<div class="field"><label for="f-status">Status</label><select class="sel" id="f-status"><option value="all">All statuses</option>{opts}</select></div>'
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
           screening: bool = True) -> str:
    """Portfolio. `results` are in rank order; `removed` is (id, name, date) of archived listings.
    `undo` is (id, name) of a listing just removed: the Undo toast shows for it."""
    two = _two(results)
    if results:
        n = len(results)
        heading = f"{plural(n, 'business', 'businesses')}, ranked by how well they screen."
        scale = _scale(results, two)
        rows = []
        warned = False
        for rank, r in enumerate(results, 1):
            if r.has_data_issues and not warned:
                warned = True
                rows.append('<div class="rows__divider">Needs better data: the listing is missing or has unreadable '
                            "fields, so its score may still move.</div>")
            rows.append(_row(rank, r, cfg, today))
        legend = ""
        if any(r.capped or r.full_capped for r in results):
            legend = (f"* Capped at {cfg.scoring.suspect_sde_cap:g}: the listing's margin looks inflated, so both scores "
                      "stop there. ")
        legend += "Rows marked ⚠ have data problems and sit after the clean ones."
        listing = f"""<section aria-labelledby="list-h">
  <div class="wrap">
    <h2 class="vh" id="list-h">The ranked list</h2>
    <p class="csvbar"><a class="btn btn--secondary" href="/portfolio.csv">{icon("dl")}Download CSV</a></p>
    {_filters(results, two)}
    <p class="count" aria-live="polite">Showing {n} of {n}</p>
    <div class="rows__head" aria-hidden="true"><span>#</span><span>Business</span><span class="c-status">Status</span><span>Full picture</span><span>On paper</span><span>Verdict</span><span class="r">{MULTIPLE_HEAD}</span><span class="r c-pr">{PRICE_SALES_HEAD}</span><span class="r">{LOAN_COVER_HEAD}</span><span class="r">Flags</span></div>
    <div class="rows rows__list">{"".join(rows)}</div>
    <div class="empty" hidden><h3>Nothing matches those filters.</h3><p class="muted">Try All, or clear the status and industry.</p></div>
    <p class="small muted rows__note">{e(legend)}</p>
  </div>
</section>"""
    else:
        heading = "Nothing saved yet."
        scale = f'<p class="lead fade">{e(next_step(screening))}</p>'
        listing = ""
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
