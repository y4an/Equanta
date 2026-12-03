"""The signed-out page: what Equanta is, and the early-access form.

One full HTML document. The server sends a strict Content-Security-Policy
(no inline styles, scripts only from /static or with the nonce), so every
style lives in /static/mk-site.css and every script in /static/mk-*.js.

The product views shown here (the listing, the earnings cushion, the memo
cards, the score table, the settings) are drawn as live HTML from the made-up
sample listings in fixtures/, with a "Sample data" badge in each app bar.
Their figures are copy, not settings: tests/test_web_marketing.py checks them
against the real pipeline so they cannot drift from what the product shows.

The page works with JavaScript off: the forms post normally, every section
shows its finished state, and nothing waits for a script.
"""

from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from urllib.parse import urlparse

from ...config import Config, load_config
from ...glance import glance
from ...haircut import haircut_table
from ...report import DISCLAIMER, money, ratio
from ...scoring import industry_for, industry_name
from ...stress import stress_sentence
from ...verdict import verdict
from .common import chrome, e, mailto, verdict_key, with_code
from .layout import COPYRIGHT, DASHBOARD_PATH, MARK, NOT_AFFILIATED, STATEMENT, account_menu, footer_links, sheet_sign_out, sheet_usage
from .seo import ICON_LINKS

REPO_CONFIG = Path(__file__).resolve().parents[4] / "config.toml"  # the page's figures come from the shipped settings

DASHBOARD = "Dashboard"  # the signed-in front page's name in the app bar, as on the app's own pages
# Which hero the page opens with: "a" (the private-equity line) or "b" (the loan-first line). Only the
# headline and the lead differ; render(hero=...) shows the other one for a preview.
HERO = "b"
HEROES = {
    "a": ("Screen businesses for sale like a private-equity buyer.",
          "Built for first-time buyers. Equanta scores and ranks the listings you save, shows what's left after a "
          "manager and the loan are paid, and writes a memo of questions for the seller."),
    "b": ("Check whether a listing's earnings cover the loan, before you call the broker.",
          "Equanta takes off a manager's pay, adds the bank loan, and shows what happens if earnings come in {cut} lower. Every "
          "listing you save is scored, ranked and given a memo of questions for the seller."),  # {cut}: the what-if cut
}

DESCRIPTION = ("Equanta scores and ranks the businesses for sale you save, checks the price and the loan, and writes "
               "a memo of questions for the seller. Screening only, not financial advice.")
OG_DESCRIPTION = "A ranked shortlist and a memo of questions for every listing you save. Early-access requests are open."
OG_TITLE = HEROES[HERO][0].rstrip(".")  # the headline in use, without its full stop, is the share title
TITLE = f"Equanta · {OG_TITLE}"

ACTION = "Request early access"
DONE_HEAD = "You're on the list."
DONE_LINE = "We'll only email you about Equanta's early access and launch."
FORM_NOTE = "Early-access and launch emails only, with an unsubscribe link in every email."
PLACEHOLDER = "Your email address"
# the one small line right under each button (the Chrome words only when the site itself can screen)
REQUIRES_OFF = f"{STATEMENT} Today it needs a Mac and your own Claude account."
REQUIRES_ON = f"{STATEMENT} Works in Chrome or through Claude on your Mac."
# a signed-in visitor already has an account, so the sign-up form gives way to this
SIGNED_IN_LINE = "You're signed in, so there is nothing to sign up for here. Your dashboard is your home page."
BACK_TO_DASHBOARD = "Back to dashboard"

# The taste-skill deal for this page, kept in a comment at the top of <body>.
DEAL = ("software page (site-kind software). Deal: hero centred; house colours through start.mjs brand "
        "(white ground, black ink, the site's blue, red only for red flags); the site's own font stacks; "
        "radius sharp; nav-centre; footer-dark on the brand blue; close-word; rhythm surface-pairs (#math); "
        "buttons solid; the client's own mark. Moments: pinned-chapters (#where), liquid-type (#verdicts).")

# Runs before first paint: leaves no-JS mode, holds the hero's words for its entrance
# (motion off: they stand as written) and marks the moments loader.
BOOT = (
    "var d=document.documentElement;d.classList.remove('no-js');d.classList.add('js');"
    "d.classList.add('m-enter');setTimeout(function(){d.classList.add('m-enter-done')},700);"
    "d.classList.add('mo-js');setTimeout(function(){d.classList.add('mo-safe')},2500)"
)


# the bar's words, in page order; each goes to its section
NAV_WORDS = (("where", "Your shortlist"), ("lender", "How it checks"), ("verdicts", "The memo"), ("faq", "Questions"))


def _head(*, nonce: str, title: str, description: str, og_title: str, og_description: str) -> str:
    n = e(nonce)
    menu_css = '<link rel="stylesheet" href="/static/mk-usermenu.css">\n' if chrome().account else ""
    return f"""<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<meta name="page-type" content="software">
<meta name="site-kind" content="software">
<meta property="og:type" content="website">
<meta property="og:title" content="{e(og_title)}">
<meta property="og:description" content="{e(og_description)}">
<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/static/mk-site.css">
{menu_css}<script nonce="{n}">{BOOT}</script>
<link rel="modulepreload" href="/static/mk-moments.js" nonce="{n}">
<link rel="modulepreload" href="/static/mk-moment-lib.js" nonce="{n}">
</head>"""


def _nav(*, page: str) -> str:
    who = chrome()
    if who.account:  # signed in: the app's words and the account menu, not the sign-up bar
        return _nav_signed_in(who)
    # On the home page the words go to its sections; on /privacy they go back to them.
    base = "" if page == "home" else "/"
    words = NAV_WORDS
    links = "".join(f'<a class="nav__link" href="{base}#{key}">{label}</a>' for key, label in words)
    action = "#access-hero" if page == "home" else "/#access-hero"
    return f"""<header class="nav nav--centre">
  <div class="wrap nav__bar">
    <a class="skip-link" href="#top">Skip to content</a>
    <a class="nav__logo" href="/" aria-label="Equanta, home">{MARK}<span>Equanta</span></a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      <a class="nav__link nav__sheet-only" href="/signin">Sign in</a>
      <a class="btn btn--primary nav__sheet-cta" href="{action}" data-access-link>{ACTION}</a>
    </nav>
    <div class="nav__actions">
      <a class="nav__link nav__signin" href="/signin">Sign in</a>
      <a class="btn btn--primary nav__cta" href="{action}" data-access-link>{ACTION}</a>
      <button class="nav__toggle" type="button" aria-expanded="false" aria-controls="menu" aria-label="Menu"><span></span><span></span></button>
    </div>
  </div>
</header>"""


def _nav_signed_in(who) -> str:
    links = "".join(f'<a class="nav__link" href="{href}">{label}</a>'
                    for href, label in ((DASHBOARD_PATH, DASHBOARD), ("/portfolio", "Portfolio"), ("/settings", "Settings")))
    return f"""<header class="nav nav--centre">
  <div class="wrap nav__bar">
    <a class="skip-link" href="#top">Skip to content</a>
    <a class="nav__logo" href="{DASHBOARD_PATH}" aria-label="Equanta, home">{MARK}<span>Equanta</span></a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      {sheet_usage(who.owner)}
      {sheet_sign_out(who.csrf)}
    </nav>
    <div class="nav__actions">
      {account_menu(who.account, who.csrf, who.owner)}
      <button class="nav__toggle" type="button" aria-expanded="false" aria-controls="menu" aria-label="Menu"><span></span><span></span></button>
    </div>
  </div>
</header>"""


@dataclass(frozen=True)
class Figures:
    """The sample plumbing deal's numbers as the page words them, all from the real pipeline and the settings."""
    sde: str
    manager: str
    cash_flow: str
    debt_service: str
    dscr: str
    dscr_dollars: str  # "$1.54": what is left for each $1 due
    rate: str
    down: str
    term: str
    threshold: str  # the lender's cover, "1.25"
    threshold_dollars: str  # "$1.25"
    cushion: str
    shortfall: str
    breakeven: str  # the lowest earnings that still cover the payments
    stress: str  # the cushion sentence the product prints
    cut: str  # the what-if cut, "20%"
    cut_dscr: str  # cover after that cut
    cuts: str  # every configured cut, "10, 20 or 30%"
    concern: str  # a cushion under this goes on the Worth checking list
    labels: tuple[str, str, str]  # the verdict cut-offs: Strong on paper, Worth a call, Keep watching
    prime: str
    prime_date: str
    unrated: str
    paper: str  # the sample's On paper score, whole number
    full: str  # its Full picture score
    verdict: str  # its verdict label
    why: str  # the line the listing page prints under the verdict
    favour: str  # the first "Working in its favour" line the listing page prints
    site: str  # the site's own address, from the settings
    benchmark: str  # how the sample's price is scored: its sourced industry figure, or the default range


@cache
def default_config() -> Config:
    return load_config(REPO_CONFIG)


def _pct_list(cuts: tuple[float, ...]) -> str:
    words = [f"{c * 100:g}" for c in cuts]
    return f"{', '.join(words[:-1])} or {words[-1]}%" if len(words) > 1 else f"{words[0]}%"


def figures(cfg: Config) -> Figures:
    from .sample import build, whole  # sample.py imports this module, so only when the page is drawn
    s = build(cfg)
    v = verdict(s.result, cfg)
    favour, _ = glance(s.result, cfg)
    m, a = s.result.metrics, cfg.assumptions
    cut = min(haircut_table(s.result, cfg).rows[1:], key=lambda r: abs(r.cut - cfg.stress.what_if_cut))
    when = date.fromisoformat(str(cfg.loan_rate.prime_checked))
    ind, sc = industry_for(s.listing, cfg), cfg.scoring
    name, span = industry_name(s.listing.industry or ""), f"{sc.multiple_best:g}–{sc.multiple_worst:g}x"
    benchmark = (f"Scored against the sourced {name} {ind.multiple_basis}; without a benchmark the {span} default range applies."
                 if ind is not None and ind.multiple_median is not None else
                 f"No sourced benchmark for {name}, so the {span} default range applies.")
    return Figures(
        sde=money(s.listing.sde), manager=money(m.manager_salary), cash_flow=money(m.cash_flow_for_debt),
        debt_service=money(m.total_debt_service), dscr=ratio(m.dscr), dscr_dollars=f"${m.dscr:.2f}",
        rate=f"{m.annual_rate:.2%}", down=f"{a.down_payment:.0%}", term=f"{a.term_years:g}",
        threshold=f"{a.dscr_threshold:g}", threshold_dollars=f"${a.dscr_threshold:.2f}",
        cushion=f"{m.sde_cushion:.0%}", shortfall=money(s.listing.sde - m.breakeven_sde), breakeven=money(m.breakeven_sde),
        stress=stress_sentence(m, cfg) or "", cut=f"{cut.cut:.0%}", cut_dscr=ratio(cut.dscr),
        cuts=_pct_list(cfg.stress.haircuts), concern=f"{cfg.stress.concern_below:.0%}",
        labels=(f"{cfg.verdict.move_at:g}", f"{cfg.verdict.call_at:g}", f"{cfg.verdict.watch_at:g}"),
        prime=f"{cfg.loan_rate.prime_rate:.2%}", prime_date=f"{when.day} {when:%b %Y}",
        unrated=f"{cfg.factors.unrated_score:g}", paper=whole(s.result.total), full=whole(s.full_total),
        verdict=v.label, why=v.reason, favour=favour[0].text if favour else "", site=urlparse(cfg.site.base_url).hostname or "",
        benchmark=benchmark)


def _form(*, key: str, csrf: str, state: str, error: str, line: str = "") -> str:
    """The early-access form. key names this copy ("hero" or "close") so ids stay unique.
    `line` is the small line right under the button, before the privacy note. Signed in,
    there is no form (the sign-up would land on the dashboard with no thanks): one plain line instead."""
    if chrome().account:
        return (f'<div class="access access--done" id="access-{key}"><p>{SIGNED_IN_LINE}</p>'
                f'<p><a class="btn btn--primary" href="{DASHBOARD_PATH}">{BACK_TO_DASHBOARD}</a></p></div>')
    if state == "done":
        return (f'<div class="access access--done" id="access-{key}" role="status">'
                f'<p class="access__done-h">{DONE_HEAD}</p><p>{DONE_LINE}</p></div>')
    fid = f"email-{key}"
    invalid = ' aria-invalid="true"' if error else ""
    return f"""<form class="access" id="access-{key}" method="post" action="/early-access" novalidate data-access>
  <input type="hidden" name="csrf" value="{e(csrf)}">
  <input type="hidden" name="where" value="{key}">
  <div class="access__hp" aria-hidden="true"><label for="company-{key}">Company</label><input id="company-{key}" name="company" type="text" tabindex="-1" autocomplete="off"></div>
  <div class="field">
    <label class="field__label" for="{fid}">Email</label>
    <div class="access__row">
      <input class="field__input" id="{fid}" name="email" type="email" autocomplete="email" inputmode="email" placeholder="{PLACEHOLDER}" required maxlength="320" aria-describedby="{fid}-error {fid}-note"{invalid}>
      <button class="btn btn--primary access__btn" type="submit">{ACTION}</button>
    </div>
    <p class="field__error" id="{fid}-error" data-field-error>{e(error)}</p>
  </div>
  {f'<p class="access__line">{e(line)}</p>' if line else ""}
  <p class="access__note" id="{fid}-note">{FORM_NOTE} <a class="link" href="/privacy">Privacy</a></p>
</form>"""


# ---------------------------------------------------------------- product views drawn as HTML

def _bar(extra: str = "") -> str:
    """An app bar like the signed-in pages': the mark, the words, the Sample data badge."""
    return (f'<div class="ui-bar"><span class="ui-bar__brand">{MARK}Equanta</span>'
            f'<span class="ui-bar__nav"><span>{DASHBOARD if chrome().account else "Home"}</span><span class="is-on">Portfolio</span><span>Settings</span></span>'
            f'{extra}<span class="ui-badge">Sample data</span></div>')


def _hero_window(f: Figures) -> str:
    rows = (
        ("1", "Sample Co B - Residential Plumbing", f.full, f.verdict, verdict_key(f.verdict), True),
        ("2", "Sample Co C - Commercial Cleaning", "57", "Keep watching", verdict_key("Keep watching"), False),
        ("3", "Sample Co A - HVAC Service", "47", "Keep watching", verdict_key("Keep watching"), False),
        ("4", "Sample Co G - Gift Shop", "45*", "Keep watching", verdict_key("Keep watching"), False),
        ("5", "Sample Co D - Neighborhood Cafe", "40", "Likely a pass", verdict_key("Likely a pass"), False),
    )
    items = "".join(
        f'<li class="ui-list__row{" is-on" if on else ""}"><span class="ui-list__n">{n}</span>'
        f'<span class="ui-list__name">{name}<span class="ui-chip ui-chip--{key}">{verdict}</span></span>'
        f'<span class="ui-list__score">{score}</span></li>'
        for n, name, score, verdict, key, on in rows
    )
    return f"""<div class="hero__window lit" data-enter-media>
  <div class="app-frame app-frame--hero" data-ui role="img" aria-label="Made-up example in Equanta: Sample Co B - Residential Plumbing, {f.verdict}, Full picture {f.full}, On paper {f.paper}">
    {_bar()}
    <div class="ui-split">
      <div class="ui-list"><p class="ui-list__head"><span>Portfolio</span><span>Full picture</span></p><ol>{items}</ol></div>
      <div class="ui-listing">
        <div class="ui-top"><p class="ui-back">‹ Portfolio</p><p class="ui-meta">Ranked 1 of 10 · Plumbing · First saved 29 Nov 2026</p><p class="ui-chips"><span class="ui-chip ui-chip--status">Contacted</span><span class="ui-chip ui-chip--new">New</span></p></div>
        <div class="ui-head">
          <div class="ui-head__v">
            <p class="ui-name">Sample Co B - Residential Plumbing</p>
            <p class="ui-verdict">{f.verdict}</p>
          </div>
          <div class="ui-scores">
            <p class="ui-score"><b>{f.full}</b><span>Full picture</span></p>
            <p class="ui-score ui-score--paper"><b>{f.paper}</b><span>On paper</span></p>
          </div>
        </div>
        <p class="ui-why">{e(f.why)} No sources yet.</p>
        <div class="ui-bars">
          <div class="ui-line" aria-hidden="true">
            <span class="ui-line__pt ui-line__pt--full">Full picture <b>{f.full}</b></span>
            <span class="ui-line__rail"><i class="ui-line__paper"></i><i class="ui-line__full"></i></span>
            <span class="ui-line__pt ui-line__pt--paper">On paper <b>{f.paper}</b></span>
            <span class="ui-line__tk ui-line__tk--0">0</span><span class="ui-line__tk ui-line__tk--50">50</span><span class="ui-line__tk ui-line__tk--100">100</span>
          </div>
        </div>
        <div class="ui-peek">
          <p class="ui-peek__h">Working in its favour</p>
          <p>{e(f.favour)}</p>
        </div>
      </div>
    </div>
  </div>
</div>"""


def _requires(screening: bool) -> str:
    return REQUIRES_ON if screening else REQUIRES_OFF


def _hero(*, csrf: str, state: str, error: str, screening: bool, hero: str, fig: Figures) -> str:
    h1, lead = HEROES[hero]
    long_h1 = " hero--long" if len(h1) > 60 else ""  # a longer headline is set a size smaller
    form = _form(key="hero", csrf=csrf, state=state, error=error, line=_requires(screening))
    h1_html = e(h1).replace("private-equity", '<span class="nobr">private-equity</span>')  # never split at the hyphen
    return f"""<section class="hero hero--centred{long_h1}" id="hero" data-enter aria-labelledby="hero-h">
  <div class="wrap"><div class="hero-text">
    <div class="hero__c">
      <p class="pill">Early access · For people buying a small business</p>
      <h1 id="hero-h">{h1_html}</h1>
      <p class="hero__lead">{e(lead.format(cut=fig.cut))}</p>
      <div class="hero__form">
        {form}
        <p class="hero__demo"><a class="link" href="/sample">See a sample memo</a> <span class="hero__demo-note">(a made-up business, no email needed)</span></p>
      </div>
    </div>
    {_hero_window(fig)}
  </div></div>
</section>"""


def _lender(f: Figures) -> str:
    return f"""<section class="section" id="lender" aria-labelledby="lender-h">
  <div class="wrap">
    <h2 id="lender-h">The listing says one thing. <span class="muted">The lender will see another.</span></h2>
    <div class="grid split">
      <div class="split__text">
        <p class="lender__lead">A listing can look great until someone has to run it and a loan has to be paid.</p>
        <ol class="lender__steps">
          <li>This made-up plumbing business lists {f.sde} a year in the owner's yearly earnings (SDE). Listings often call it "Cash Flow". It's the seller's figure, before tax and before any loan payment.</li>
          <li>Equanta takes off a manager's pay to run it ({f.manager}, assumed), then takes out the yearly loan payments: {f.down} down, {f.term} years, {f.rate} interest.</li>
          <li>What's left covers the payments {f.dscr} times, or {f.dscr_dollars} for every $1 due.</li>
          <li>Now say the real earnings turn out {f.cut} lower than listed. The business no longer covers its loan: {f.cut_dscr} times. Equanta shows you this what-if before you sign an NDA. Your accountant checks the real books.</li>
          <li>If the seller finances part of the price, Equanta counts that note too, and shows the bank's cover on its own while the note is on standby.</li>
        </ol>
        <p class="lender__small">The {f.rate} is today's prime rate plus the highest spread allowed on this size of variable-rate, government-backed small-business loans (SBA 7(a)). Your lender's quote may differ. Below {f.threshold} times, Equanta raises a red flag. Many lenders look for {f.threshold} or more. Not affiliated with the SBA.</p>
      </div>
      <div class="split__visual lender__visual">
        <ol class="numline">
          <li class="numline__row"><span class="numline__k">Owner's yearly earnings (SDE), as listed</span> <span class="numline__v">{f.sde}</span></li>
          <li class="numline__row"><span class="numline__k">After paying a manager to run it ({f.manager}, assumed)</span> <span class="numline__v">{f.cash_flow}</span></li>
          <li class="numline__row"><span class="numline__k">Yearly loan payments (estimated)</span> <span class="numline__v">{f.debt_service} <small>a year</small></span></li>
          <li class="numline__row numline__row--key"><span class="numline__k">Earnings cover the payments (DSCR)</span> <span class="numline__v">{f.dscr}×</span></li>
          <li class="numline__row numline__row--end"><span class="numline__k">If earnings are {f.cut} lower</span> <span class="numline__v">{f.cut_dscr}×</span></li>
        </ol>
        <p class="lender__cap">Made-up example. {STATEMENT}</p>
      </div>
    </div>
  </div>
</section>"""


def _break_even(f: Figures) -> str:
    return f"""<section class="section" id="break-even" aria-labelledby="be-h">
  <div class="wrap">
    <h2 id="be-h">How much room for error does the deal have?</h2>
    <div class="grid cols2">
      <p class="cols2__a">Sellers' numbers can be generous. So Equanta works out how far earnings can fall before the loan payments are no longer covered {f.threshold} times ({f.threshold_dollars} for every $1 due). We call it the earnings cushion.</p>
      <p class="cols2__b">Here it's {f.cushion}. If the real earnings are {f.shortfall} lower than listed, the loan gets tight. That's the first number to check with the seller. By our default, a cushion under {f.concern} goes on the "Worth checking" list. If a number is missing, Equanta says so instead of guessing.</p>
    </div>
    <div class="lit frame frame-wide fill" data-loop-host>
      <div class="app-frame app-frame--gauge" data-ui role="img" aria-label="Made-up example: earnings can drop {f.cushion}, to {f.breakeven}, before the loan gets tight">
        {_bar()}
        <div class="ui-card ui-cushion">
          <p class="ui-card__h">Earnings cushion (room to fall)</p>
          <p class="ui-cushion__line">{e(f.stress)}</p>
          <div class="gauge" data-m-loop>
            <span class="gauge__rail"></span>
            <span class="gauge__fill"></span>
            <span class="gauge__cushion"></span>
            <span class="gauge__mark"><span class="gauge__lbl">Break-even {f.breakeven}</span></span>
            <span class="gauge__listed">Listed {f.sde}</span>
            <span class="gauge__zero">$0</span>
          </div>
          <p class="ui-cushion__foot">Loan payments are {f.debt_service} a year; a replacement manager costs {f.manager}. DSCR {f.dscr} (earnings cover the payments {f.dscr} times).</p>
        </div>
      </div>
    </div>
  </div>
</section>"""


def _verdicts(f: Figures) -> str:
    strong, call, watch = f.labels
    labels = (
        ("Strong on paper.", f"{strong} or more, no missing or doubtful numbers, and the listing's stated earnings cover the loan at least {f.threshold} times.", ""),
        ("Worth a call.", f"{call} or more, no missing or doubtful numbers. Promising, with a few things to check first.", " vlabel--call"),
        ("Keep watching.", f"{watch} or more. Mixed. Wait for more facts or a lower price.", ""),
        ("Likely a pass.", "Weak numbers or serious red flags.", ""),
    )
    rows = "".join(f'<li class="vlabel{cls}"><span class="vlabel__w">{w}</span> <span class="vlabel__d">{d}</span></li>'
                   for w, d, cls in labels)
    return f"""<section class="section g2" id="verdicts" aria-labelledby="verdicts-h">
  <div class="wrap">
    <div class="group">
      <h2 id="verdicts-h">A verdict and a one-page memo for every listing.</h2>
      <div class="grid cols2 vhead">
        <p class="cols2__a">Every listing you save gets the same fast first pass, on its own numbers: price against earnings, whether the loan is covered, earnings that look too high, and what to ask for before you sign an NDA. You decide what earns a call.</p>
        <p class="cols2__b">This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, we flag anything over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 and shows the 90 it would have had. First thing to ask the seller for: the tax returns.</p>
      </div>
      <ul class="vlabels mo-lt__type" data-moment="liquid-type" data-moment-opts='{{"strength": 0.8}}'>{rows}</ul>
      <p class="vnote">Labels sort listings. They don't tell you to buy. The cut-offs are our defaults.</p>
      <p class="vnote">Rate most of a saved listing's buyer factors and it can reach "Strong on paper".</p>
      <p class="vnote">{e(DISCLAIMER)}</p>
    </div>
    <div class="group">
      <div class="lit memo-frame fill">
        <div class="app-frame app-frame--memo" data-ui role="img" aria-label="Two memo cards: Sample Co G - Gift Shop with two red flags, and Sample Co B - Residential Plumbing with no red flags found">
          {_bar()}
          <div class="memo">
            <div class="memo__card">
              <p class="memo__name">Sample Co G - Gift Shop</p>
              <p class="memo__verdict memo__verdict--watch">Keep watching</p>
              <div class="memo__scores"><p><b>45</b>Full picture</p><p class="is-grey"><b>50*</b>On paper</p><p class="memo__was">90 before the cap</p></div>
              <div class="flagbox">
                <p class="flagbox__h"><span>Red flags</span><span class="flagbox__n">2 flags</span></p>
                <p class="flagbox__sub">Check each one with the seller before going further.</p>
                <ul>
                  <li><span class="flagbox__ic">⚠</span>The owner's earnings (SDE) are 57% of revenue (over 50%; default limit), so the price multiple and loan cover (DSCR) may be inflated; scores capped at 50</li>
                  <li><span class="flagbox__ic">⚠</span>Only 2 years in business (under 3)</li>
                </ul>
              </div>
            </div>
            <div class="memo__card">
              <p class="memo__name">Sample Co B - Residential Plumbing</p>
              <div class="glance">
                <p class="glance__h">At a glance: Worth checking</p>
                <p class="glance__row"><span class="glance__ic">!</span>Earnings can fall 10% (to $143,361) before the loan payments are no longer covered 1.25×.</p>
              </div>
              <div class="flagbox flagbox--none">
                <p class="flagbox__h"><span>Red flags</span></p>
                <p class="flagbox__sub">No red flags found by screening.</p>
              </div>
            </div>
          </div>
        </div>
      </div>
      <p class="sample-link"><a class="link" href="/sample">See the full sample memo</a> (a made-up listing, no sign-up needed)</p>
    </div>
  </div>
</section>"""


def _cta_mid() -> str:
    """A small band after the memo: one line, the main button (it goes to the hero's form), the legal line."""
    return f"""<div class="cta on-blue" id="cta">
  <div class="wrap cta__wrap">
    <p class="cta__line">Want a memo like this for the listings you're eyeing?</p>
    <div class="cta__act">
      <a class="btn btn--primary" href="#access-hero" data-access-link>{ACTION}</a>
      <p class="cta__small">{STATEMENT}</p>
    </div>
  </div>
</div>"""


def _sc_rows(rows: tuple[tuple[str, str, str, str, str], ...]) -> str:
    return "".join(
        f'<tr><th scope="row">{part}<span class="sc__why">{why}</span></th><td>{w}</td><td>{s}</td><td>{p}</td></tr>'
        for part, w, s, p, why in rows
    )


def _math(f: Figures, s) -> str:
    """The score tables, built from the sample's real result (s is sample.Sample), not typed in."""
    from .sample import whole
    p = {x.name: x for x in s.result.parts}
    price, cash, debt, risk, data = (p[n] for n in ("Price vs market", "Cash return", "Debt safety", "Risk flags",
                                                    "Data completeness"))
    why = {  # the words beside each part, with the part's own figure and note
        "Price vs market": f"{price.raw} ({price.note}). {f.benchmark}",
        "Cash return": f"{cash.raw} ({cash.note}), before taxes and other costs (made-up example)",
        "Debt safety": f"{debt.raw} (DSCR: earnings cover the payments {debt.raw} times)",
        "Risk flags": risk.raw,
        "Data completeness": data.raw,
    }
    names = {"Price vs market": "Price vs market (price ÷ yearly earnings)", "Debt safety": "Debt safety (loan cover)"}
    paper = _sc_rows(tuple(
        (names.get(x.name, x.name), f"{x.weight:.0%}", whole(x.score), whole(x.points), why[x.name]) for x in s.result.parts))
    rows = []
    for x in s.result.factors:
        if x.name == "On paper":
            note = ""
        elif x.name == "Industry fit":
            note = f"Industry fit {whole(x.score)}, your setting for {x.raw}"
        else:
            note = f"Unrated, counted as {whole(x.score)}"
        rows.append((x.name, f"{x.weight:.0%}", whole(x.score), f"{x.points:.2f}", note))
    full = _sc_rows(tuple(rows))
    bar = _bar(f'<span class="ui-bar__title">Why this score <b>{f.full} and {f.paper}</b></span>')
    return f"""<section class="section g2 ground-surface" id="math" aria-labelledby="math-h">
  <div class="wrap">
    <div class="group">
      <h2 id="math-h">Check our work. <span class="muted">Every point is shown.</span></h2>
      <ol class="proof">
        <li><b>Read a finished memo first.</b> <a class="link" href="/sample">The sample memo</a> shows every figure with the formula behind it, so you can rebuild it in your own spreadsheet. No email needed.</li>
        <li><b>Every number has its quote.</b> A number Claude saves must appear in a quote it copied from the listing, or Equanta refuses it. That proves the number was copied right, not that the seller's number is true. A figure found outside the listing is shown as a labelled outside source. The "earnings {f.cut} lower" test and your accountant are for that.</li>
        <li><b>The bank rate is dated.</b> It shows when prime was last checked ({f.prime}, {f.prime_date}), and every memo repeats that date. The other assumptions are listed on the Settings page; sourced ones name the source, the rest are marked as assumptions.</li>
      </ol>
      <div class="grid split">
        <div class="split__text">
          <p class="t-lead"><b>On paper</b> scores a listing on its own numbers: price, cash return, whether earnings cover the loan, red flags and missing data. You see each part, its weight and the points it adds.</p>
          <p class="proof__formulas"><b>The main formulas</b></p>
          <ul class="fields">
            <li>Price against earnings: multiple = price ÷ SDE</li>
            <li>Earnings against the loan: DSCR = (SDE − manager's pay) ÷ (bank + seller-note payments)</li>
            <li>A loan's payment: payment = L × r ÷ (1 − (1 + r)^−n)</li>
          </ul>
          <p>L is the loan, r the monthly rate and n the number of monthly payments.</p>
        </div>
        <div class="split__visual app-frame app-frame--sc" data-ui role="img" aria-label="Why this score, On paper: {f.paper} from five parts">
          {bar}
          <div class="sc-wrap">
            <p class="sc__title">On paper: the listing's own numbers</p>
            <table class="sc"><thead><tr><th>Part</th><th>Weight</th><th>Part score</th><th>Points</th></tr></thead>
            <tbody>{paper}</tbody><tfoot><tr><th scope="row">On paper</th><td></td><td></td><td>{whole(s.result.total)}</td></tr></tfoot></table>
          </div>
        </div>
      </div>
    </div>
    <div class="group">
      <div class="grid split">
        <div class="split__text">
          <p class="t-lead"><b>Full picture</b> adds what matters if you won't run it yourself: how hands-off it is, how risky, whether sales will last, whether the claims hold up. These ratings come from Claude when you ask, each citing a source. They are judgement, not maths. Until you ask, each counts as a cautious {f.unrated}.</p>
        </div>
        <div class="split__visual app-frame app-frame--sc" data-ui role="img" aria-label="Why this score, Full picture: {f.full} from On paper and five buyer factors">
          {bar}
          <div class="sc-wrap">
            <p class="sc__title">Full picture: On paper plus how the business fits a hands-off, low-risk buyer</p>
            <table class="sc"><thead><tr><th>Part</th><th>Weight</th><th>Rating</th><th>Points</th></tr></thead>
            <tbody>{full}</tbody><tfoot><tr><th scope="row">Full picture</th><td></td><td></td><td>{s.full_total:.2f}</td></tr></tfoot></table>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>"""


def _popup(f: Figures) -> str:
    return f"""<div class="popup">
  <div class="popup__top"><span class="popup__brand">Equanta</span><span class="ui-badge">Sample data</span><span class="popup__opt">Options</span></div>
  <span class="popup__btn">Screen this page</span>
  <p class="popup__title">Sample Co B - Residential Plumbing</p>
  <p class="popup__line">On paper {f.paper} · Full picture {f.full}</p>
  <p class="popup__verdict">{f.verdict}</p>
  <p class="popup__open">Open in Equanta</p>
  <p class="popup__legal">{e(DISCLAIMER)}</p>
</div>"""


def _diagram(f: Figures) -> str:
    # One input, the core, three lanes; the pulses run along the lines (mk-site.css), and rest
    # on a phone, under reduced motion and when paused.
    return f"""<div class="dgm" data-m-loop role="img" aria-label="A listing page goes into Equanta and comes out as a score, a memo and a place on your shortlist">
  <svg class="dgm__lines" viewBox="0 0 600 300" preserveAspectRatio="none" aria-hidden="true">
    <path class="dgm__path" d="M150 150 H250"/>
    <path class="dgm__path" d="M350 150 C 400 150, 400 60, 450 60"/>
    <path class="dgm__path" d="M350 150 H450"/>
    <path class="dgm__path" d="M350 150 C 400 150, 400 240, 450 240"/>
    <path class="dgm__pulse dgm__pulse--a" d="M150 150 H250"/>
    <path class="dgm__pulse dgm__pulse--b" d="M350 150 C 400 150, 400 60, 450 60"/>
    <path class="dgm__pulse dgm__pulse--c" d="M350 150 H450"/>
    <path class="dgm__pulse dgm__pulse--d" d="M350 150 C 400 150, 400 240, 450 240"/>
  </svg>
  <span class="dgm__node dgm__in">Listing page</span>
  <span class="dgm__node dgm__core">Equanta</span>
  <span class="dgm__node dgm__out dgm__out--1">Score {f.full}</span>
  <span class="dgm__node dgm__out dgm__out--2">Memo</span>
  <span class="dgm__node dgm__out dgm__out--3">Shortlist #1</span>
</div>"""


def _research_card() -> str:
    # what "Ask Claude to research a listing" leaves on the listing's page: findings, each with its source
    return """<div class="app-frame app-frame--card" data-ui role="img" aria-label="Equanta listing page: research findings, each with its source link">
  """ + _bar() + """
  <div class="ui-card">
    <p class="ui-card__h">Research on Sample Co B</p>
    <ul class="ui-finds">
      <li><span>The business holds a current trade licence.</span><small>Source: a made-up licence register</small></li>
      <li><span>Other plumbing firms serve the same suburb.</span><small>Source: a made-up business directory</small></li>
    </ul>
  </div>
</div>"""


def _connector_card() -> str:
    # shown in place of the extension popup while screening on the site is off
    return """<div class="app-frame app-frame--card" data-ui role="img" aria-label="Equanta connector: adding a listing from Claude on your Mac">
  """ + _bar() + """
  <div class="ui-card">
    <p class="ui-card__h">Add a listing from Claude</p>
    <ol class="ui-steps"><li>Give Claude the listing page.</li><li>Claude copies out each number with the exact words it came from.</li><li>Equanta checks every number against those words, then scores it.</li></ol>
  </div>
</div>"""


def _where(f: Figures, screening: bool = True) -> str:
    first = (("Screen the page you're on.",
              "Click Screen this page in Chrome once the Equanta extension is added. Equanta reads the tab you're on when you click.")
             if screening else
             ("Save a listing by asking Claude.",
              "On your Mac, ask Claude to add the listing page you're reading. Claude copies out each number with the exact words it came from, and Equanta refuses any listing number that isn't in those words. Figures from outside the listing are labelled as outside sources."))
    first_visual = (
        f'<div class="ui-solo" role="img" aria-label="The Equanta extension popup after screening Sample Co B - Residential Plumbing">{_popup(f)}</div>'
        if screening else _connector_card())
    steps = (
        (*first, first_visual),
        ("See the highest scores on top.",
         "Every saved listing gets a score from 0 to 100 and a plain verdict, from \"Strong on paper\" to \"Likely a pass\". "
         "Track each one with your own status (new, contacted, under NDA, passed) and notes. Ask Claude to re-check a saved link, "
         "and Equanta records what changed: Price down, Price up or Changed. If the listing has come down, mark it No longer listed.",
         _diagram(f)),
        ("Dig deeper when one looks good.",
         "Ask Claude to research a listing. Every finding it saves comes with a source link.",
         _research_card()),
    )
    items = "".join(
        f'<li class="mo-pc__step"><h3>{h}</h3><p>{p}</p>'
        f'<figure class="mo-pc__visual mo-pc__visual--lit lit">{v}</figure></li>'
        for h, p, v in steps
    )
    return f"""<section class="section where hm2" id="where" data-moment="pinned-chapters" aria-labelledby="where-h">
  <div class="wrap mo-pc__grid">
    <div class="mo-pc__text">
      <h2 id="where-h">Every listing you save, scored and ranked.</h2>
      <p class="where__intro">Bring listings from the sites you already browse. Equanta scores each one on the same yardstick, so the highest scores sit on top and the weak ones sink, with the reason written next to them.</p>
      <ol class="mo-pc__steps">{items}</ol>
    </div>
    <div class="mo-pc__visuals frame"></div>
  </div>
</section>"""


SCREEN_ON = ("Equanta uses eight numbers and facts from each listing: name, asking price, sales, owner's earnings, "
             "industry, years in business, reason for sale and seller financing. When you click Screen this page, "
             "that tab's text goes to your Equanta site, where Claude, through Anthropic's API, copies out those eight fields.")
SCREEN_OFF = ("Equanta uses eight numbers and facts from each listing: name, asking price, sales, owner's earnings, "
              "industry, years in business, reason for sale and seller financing. When you add a listing through "
              "Claude on your Mac, Claude reads that page under your own Claude account.")


def _data(screening: bool = True) -> str:
    return """<section class="section hm2" id="data" aria-labelledby="data-h">
  <div class="wrap">
    <h2 id="data-h">What happens to your data</h2>
    <div class="grid split">
      <div class="split__text">
        <p class="t-lead">""" + (SCREEN_ON if screening else SCREEN_OFF) + """</p>
        <ul class="fields">
          <li>Name, asking price, sales, owner's earnings (SDE)</li>
          <li>Industry, years in business, reason for sale, seller financing %</li>
        </ul>
        <p>Equanta stores the listing text, your status and your notes. Your listings and notes stay private to you.</p>
        <p>Download everything, or delete it all, from Settings. The copy on your Mac stays until you delete it.</p>
      </div>
      <div class="split__visual mlit lit frame">
      <div class="app-frame app-frame--data" data-ui role="img" aria-label="Equanta settings: Your data, with Download everything and Delete all data">
        """ + _bar() + """
        <div class="ui-card">
          <p class="ui-card__h ui-card__h--lg">Your data.</p>
          <div class="ui-row"><div><p class="ui-row__h">Download everything</p><p class="ui-row__p">One file with every saved listing, note, rating and research finding.</p></div><span class="ui-btn">Download everything</span></div>
          <div class="ui-row"><div><p class="ui-row__h ui-row__h--red">Delete all data</p><p class="ui-row__p">Removes every saved listing and its history from your online portfolio. This cannot be undone. Your account stays, and so does the copy on your Mac.</p></div><span class="ui-btn ui-btn--danger">Delete all data</span></div>
        </div>
      </div>
      </div>
    </div>
  </div>
</section>"""


def _faq(screening: bool, f: Figures) -> str:
    need = ("Chrome with the Equanta extension, or a Mac and your own Claude account. You add listings with a click "
            f"in Chrome or by asking Claude, and your ranked shortlist also lives on {f.site}."
            if screening else
            f"A Mac and your own Claude account. You add listings by asking Claude, and your ranked shortlist also lives on {f.site}.")
    # true only without the extension; with it, the same words as step 1 of "Where it fits"
    sees = ("Equanta reads the tab you're on when you click," if screening else "Equanta can't see the page itself,")
    qs = (
        ("I've never bought a business. Is this for me?",
         "Yes. Equanta is built for first-time buyers. Every number comes with plain words for what it means and what to ask next."),
        ("Why not just use my own spreadsheet?",
         "You can, and you should compare. The sample memo shows every figure with its formula, so check ours against yours. "
         "What Equanta adds: the same maths for your fortieth listing as your first, numbers tied to quotes from the listing, "
         "one ranked list, a memo you didn't have to write, and a record of price changes when you re-check. "
         "It reads the listing, not the seller's financial statements."),
        ("Does Equanta find listings for me?",
         "No. Equanta doesn't search for listings. Save listings from the sites you already browse, and it scores and ranks the ones you save."),
        ("Can I trust numbers an AI pulled off a page?",
         "Each number Claude saves must appear in a quote it copied from the listing, or Equanta refuses it, so you can read the source "
         "line beside every figure. That proves the number was copied right, not that the seller's number is true. A figure found outside the listing is shown as a labelled outside source. The maths is fixed "
         "code, not AI: the same saved numbers always give the same On paper score. " + sees + " so check "
         "anything important against the listing."),
        ("The seller's numbers might be padded. What good is a score on them?",
         f"That's why Equanta tests them. It shows what happens if earnings come in {f.cuts} lower, flags earnings that look too "
         "high, and lists what to verify. It can't see the real books. Your accountant can, and the memo tells you what to ask for."),
        ("Is this financial advice? Will a bank accept it?",
         "No. It is not financial advice, and a bank won't treat it as underwriting. It helps you pick which listings deserve your "
         "time. Your lender, accountant and lawyer decide the rest."),
        ("What do I need?", need),
    )
    items = "".join(f'<details class="faq__item"><summary>{q}</summary><p>{a}</p></details>' for q, a in qs)
    return f"""<section class="section faq" id="faq" aria-labelledby="faq-h">
  <div class="wrap">
    <h2 id="faq-h">Questions</h2>
    <div class="faq__list">{items}</div>
  </div>
</section>"""


def footer(*, close: str = "", contact: str | None = None) -> str:
    """The blue closing band: the close (on the home page), the name across the page,
    the links and the legal lines. Shared with /privacy (no close there), the error pages
    and the signed-in public pages. `contact` is the address for the Contact link; by default the site's own."""
    who = chrome()
    address = who.contact if contact is None else contact
    links = "".join(f'<a class="foot-link" href="{href}">{label}</a>'
                    for href, label in footer_links(bool(who.account), address))
    cls = "closing footer--dark on-blue" + ("" if close else " closing--plain")
    return f"""<footer class="{cls}" id="contact">
  <div class="wrap">
    <div class="closing__cta">
      {close}
      <p class="closing__word" aria-hidden="true">Equanta</p>
    </div>
    <div class="closing__links">
      <div class="closing__row">
        <nav class="closing__nav" aria-label="Footer">{links}</nav>
        <div class="closing__legal">
          <p class="closing__big">{STATEMENT}</p>
          <p>{e(DISCLAIMER)}</p>
          <p>{NOT_AFFILIATED}</p>
          <p>{COPYRIGHT}</p>
        </div>
      </div>
    </div>
  </div>
</footer>"""


def _close(*, csrf: str, state: str, error: str, screening: bool) -> str:
    return f"""<div class="closing__close" id="access">
      <div class="closing__head">
        <h2 id="access-h">Have the memo written before you call the broker.</h2>
        <p class="t-lead">Early access is by request. Leave your email below.</p>
      </div>
      {_form(key="close", csrf=csrf, state=state, error=error, line=_requires(screening))}
    </div>"""


def _scripts(nonce: str) -> str:
    n = e(nonce)
    menu = f'\n<script type="module" src="/static/mk-usermenu.js" nonce="{n}"></script>' if chrome().account else ""
    return (f'<script type="module" src="/static/mk-site.js" nonce="{n}"></script>\n'
            f'<script type="module" src="/static/mk-moments.js" nonce="{n}"></script>{menu}')


# Vercel Web Analytics (https://vercel.com/docs/analytics/quickstart): a queue stub, then the script.
# The stub also drops a visit when the browser has the va-disable opt-out
# (https://vercel.com/docs/analytics/redacting-sensitive-data).
ANALYTICS_STUB = ("window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); }; "
                  "window.va('beforeSend', function (e) { try { if (localStorage.getItem('va-disable')) return null; } "
                  "catch (_) {} return e; });")


def analytics_html(nonce: str, path: str) -> str:
    """The nonced stub and the same-origin script; empty when there is no path."""
    if not path:
        return ""
    return f'<script nonce="{e(nonce)}">{ANALYTICS_STUB}</script>\n<script defer src="{e(path)}" nonce="{e(nonce)}"></script>'


def document(*, nonce: str, title: str, description: str, og_title: str, og_description: str,
             page: str, main: str, foot: str, analytics: str = "") -> str:
    """A full marketing document: head, black nav, main, the blue footer."""
    head = _head(nonce=nonce, title=title, description=description, og_title=og_title,
                 og_description=og_description)
    return f"""<!doctype html>
<html lang="en" class="no-js" data-type="software" data-radius="sharp" data-buttons="solid" data-motion>
{head}
<body class="mk mk--{e(page)}">
<!-- {DEAL} -->
{_nav(page=page)}
{main}
{foot}
{_scripts(nonce)}{(chr(10) + analytics_html(nonce, analytics)) if analytics else ""}
</body>
</html>
"""


def render(*, csrf: str, nonce: str, state: str = "", error: str = "", analytics: str = "",
           screening: bool = True, where: str = "", hero: str = "", cfg: Config | None = None) -> str:
    """The signed-out home page. state "done" shows the thank-you in place of both
    forms; error is shown (escaped) under the email field of the form named by `where`
    ("close" for the one in the footer; anything else shows it under both). `hero` picks
    the opening ("a" or "b"; the HERO setting when empty). `cfg` is the settings the
    sample's figures come from (the shipped config.toml when not given)."""
    state = "done" if state == "done" else ""
    error = "" if state else error
    hero = hero if hero in HEROES else HERO
    hero_error = "" if where == "close" else error
    close_error = error
    cfg = cfg or default_config()
    fig = figures(cfg)
    from .sample import build  # sample.py imports this module, so only when the page is drawn
    sample = build(cfg)
    h1 = HEROES[hero][0].rstrip(".")
    main = f"""<main id="top">
{_hero(csrf=csrf, state=state, error=hero_error, screening=screening, hero=hero, fig=fig)}
{_where(fig, screening)}
{_lender(fig)}
{_break_even(fig)}
{_verdicts(fig)}
{_cta_mid()}
{_math(fig, sample)}
{_data(screening)}
{_faq(screening, fig)}
</main>"""
    return document(nonce=nonce, title=f"Equanta · {h1}", description=DESCRIPTION, og_title=h1,
                    og_description=OG_DESCRIPTION, page="home", main=main,
                    foot=footer(close=_close(csrf=csrf, state=state, error=close_error, screening=screening)),
                    analytics=analytics)


def notice_page(*, nonce: str, title: str, text: str, links: list[tuple[str, str]], heading: str = "") -> str:
    """A short page (an error or a refusal) in the public shell: the same bar and footer as /privacy, a
    heading (the title unless `heading` is given), one plain sentence and the ways out. `links` are (escaped address, words); the first is the
    main button."""
    buttons = "".join(
        f'<a class="btn{" btn--primary" if i == 0 else " btn--line"}" href="{href}">{e(label)}</a>'
        for i, (href, label) in enumerate(links))
    plain = text.replace("`", "")  # the page description has no markup
    main = f"""<main id="top" class="doc">
  <section class="doc__page" aria-labelledby="notice-h">
    <div class="wrap doc__wrap">
      <h1 id="notice-h">{e(heading or title)}</h1>
      <p class="t-lead">{with_code(text)}</p>
      <p class="doc__actions">{buttons}</p>
    </div>
  </section>
</main>"""
    page = document(nonce=nonce, title=f"{title} · Equanta", description=plain, og_title=f"{title} · Equanta",
                    og_description=plain, page="notice", main=main, foot=footer())
    # the icons, and no search listing for an error page (it has no canonical address of its own)
    page = page.replace('<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">\n', "", 1)  # ICON_LINKS has it
    return page.replace("</head>", f'<meta name="robots" content="noindex">\n{ICON_LINKS}\n</head>', 1)
