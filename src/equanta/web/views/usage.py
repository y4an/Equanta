"""Usage: the owner's page of site-wide counts. Numbers only, never who or what.

Pure function. Only owners reach it (the server checks), and it holds no listing text, names, emails or
addresses: the counts are per day and per kind, from a fixed list.
"""

from ...config import Config
from ..counters import KINDS, LABELS, Summary
from .common import e, plural
from .layout import page


def _cell(n: int) -> str:
    return f'<td class="num">{n:,}</td>'


def _months(s: Summary) -> str:
    rows = "".join(f'<tr><th scope="row">{e(LABELS[k])}</th>{_cell(s.this_month[k])}{_cell(s.last_month[k])}</tr>'
                   for k in KINDS)
    return (f'<div class="tblwrap" tabindex="0" role="region" aria-label="Counts by month, scrolls sideways"><table class="tbl"><thead><tr><th scope="col">What</th>'
            f'<th scope="col" class="r">{e(s.this_label)} (so far)</th><th scope="col" class="r">{e(s.last_label)}</th>'
            f'</tr></thead><tbody>{rows}</tbody></table></div>')


def _days(s: Summary) -> str:
    head = "".join(f'<th scope="col" class="r">{e(LABELS[k])}</th>' for k in KINDS)
    rows = "".join(f'<tr><th scope="row">{e(day)}</th>{"".join(_cell(counts[k]) for k in KINDS)}</tr>'
                   for day, counts in s.days)
    return (f'<div class="tblwrap" tabindex="0" role="region" aria-label="Counts by day, scrolls sideways"><table class="tbl tbl--days"><thead><tr><th scope="col">Day (UTC)</th>{head}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def render(summary: Summary | None, cfg: Config, *, nonce: str, csrf: str, account: str, tag: str = "") -> str:
    """Usage. `summary` is None when the counts could not be read."""
    if summary is None:
        inner = ('<p class="lead" role="alert">The counts can\'t be read right now. Nothing is lost: '
                 'counting carries on. Try again in a moment.</p>')
    else:
        cap = cfg.online.monthly_screens_max
        inner = f"""<h2 id="m-h">Month by month.</h2>
      <p class="lead">{plural(summary.this_month["screen"], "screen")} run this month across the whole site. Each person can run up to {cap:,} a month, and the count below is all people together.</p>
      {_months(summary)}
      <h2 id="d-h" class="mt-24">Last {cfg.usage.recent_days} days.</h2>
      <p class="lead">One row a day, newest first. Days run on UTC.</p>
      {_days(summary)}
      <p class="small muted mt-16">Counts only: no listing text, names, emails, addresses or account ids are stored. Rows older than {plural(cfg.usage.keep_months, "month")} are deleted.</p>
      <p class="small muted mt-8">The server errors above are only a count. The hosting provider's logs are the full record of what went wrong.</p>"""
    body = f"""<section class="phead" data-enter aria-labelledby="u-h">
  <div class="wrap">
    <span class="label fade">Settings</span>
    <h1 class="h1-page" id="u-h" data-split>How the site is used.</h1>
    <p class="lead fade mt-24">Site-wide counts for the owner. <a class="link" href="/settings">Back to Settings</a></p>
  </div>
</section>

<section class="section pt-0">
  <div class="wrap">
    {inner}
  </div>
</section>"""
    return page("How the site is used", "settings", body, nonce=nonce, csrf=csrf, account=account, tag=tag)
