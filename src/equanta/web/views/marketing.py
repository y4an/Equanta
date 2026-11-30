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

from ...report import DISCLAIMER
from .common import chrome, e, mailto
from .layout import MARK, STATEMENT, account_menu, footer_links, sheet_sign_out
from .seo import ICON_LINKS

TITLE = "Equanta · Listing screener for SBA-financed business buyers"
DESCRIPTION = ("Equanta runs lender-style math on the numbers a business listing states and shows how far SDE "
               "can fall before loan cover (DSCR) drops below 1.25×.")
OG_TITLE = "Equanta, a listing screener for SBA-financed business buyers"
OG_DESCRIPTION = ("See a listing's Break-even SDE before you call the broker. Screening only, not financial advice. "
                  "Request early access.")

ACTION = "Request early access"
NOT_AFFILIATED = "Claude and Anthropic are not affiliated with Equanta and do not endorse it."
COPYRIGHT = "© 2026 Equanta"
DONE_HEAD = "Your early-access request is in."
DONE_LINE = "We'll only email you about Equanta's early access and launch."
FORM_NOTE = "We'll only email you about Equanta's early access and launch. We never sell or share your email."
PLACEHOLDER = "Your email, nothing else"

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
<meta name="twitter:card" content="summary_large_image">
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
    words = (("lender", "Lender"), ("verdicts", "Verdicts"), ("math", "Score"), ("limits", "Limits"))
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
                    for href, label in (("/", "Home"), ("/portfolio", "Portfolio"), ("/settings", "Settings")))
    return f"""<header class="nav nav--centre">
  <div class="wrap nav__bar">
    <a class="skip-link" href="#top">Skip to content</a>
    <a class="nav__logo" href="/" aria-label="Equanta, home">{MARK}<span>Equanta</span></a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      {sheet_sign_out(who.csrf)}
    </nav>
    <div class="nav__actions">
      {account_menu(who.account, who.csrf, who.owner)}
      <button class="nav__toggle" type="button" aria-expanded="false" aria-controls="menu" aria-label="Menu"><span></span><span></span></button>
    </div>
  </div>
</header>"""


def _form(*, key: str, csrf: str, state: str, error: str) -> str:
    """The early-access form. key names this copy ("hero" or "close") so ids stay unique."""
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
  <p class="access__note" id="{fid}-note">{FORM_NOTE} <a class="link" href="/privacy">Privacy</a></p>
</form>"""


# ---------------------------------------------------------------- product views drawn as HTML

def _bar(extra: str = "") -> str:
    """An app bar like the signed-in pages': the mark, the words, the Sample data badge."""
    return (f'<div class="ui-bar"><span class="ui-bar__brand">{MARK}Equanta</span>'
            f'<span class="ui-bar__nav"><span>Home</span><span class="is-on">Portfolio</span><span>Settings</span></span>'
            f'{extra}<span class="ui-badge">Sample data</span></div>')


def _hero_window() -> str:
    rows = (
        ("1", "Sample Co B - Residential Plumbing", "61.1", "Worth a call", "call", True),
        ("2", "Sample Co C - Commercial Cleaning", "56.6", "Keep watching", "watch", False),
        ("3", "Sample Co A - HVAC Service", "47.1", "Keep watching", "watch", False),
        ("4", "Sample Co G - Gift Shop", "45.0*", "Keep watching", "watch", False),
        ("5", "Sample Co F - Landscaping", "40.8", "Likely a pass", "pass", False),
    )
    items = "".join(
        f'<li class="ui-list__row{" is-on" if on else ""}"><span class="ui-list__n">{n}</span>'
        f'<span class="ui-list__name">{name}<span class="ui-chip ui-chip--{key}">{verdict}</span></span>'
        f'<span class="ui-list__score">{score}</span></li>'
        for n, name, score, verdict, key, on in rows
    )
    return f"""<div class="hero__window lit" data-enter-media>
  <div class="app-frame app-frame--hero" data-ui role="img" aria-label="Equanta's listing view for Sample Co B - Residential Plumbing: Worth a call, Full picture 61.1, On paper 78.7">
    {_bar()}
    <div class="ui-split">
      <div class="ui-list"><p class="ui-list__head"><span>Portfolio</span><span>Full picture</span></p><ol>{items}</ol></div>
      <div class="ui-listing">
        <div class="ui-top"><p class="ui-back">‹ Portfolio</p><p class="ui-meta">Ranked 1 of 10 · Plumbing · First saved 29 Nov 2026</p><p class="ui-chips"><span class="ui-chip ui-chip--status">Contacted</span><span class="ui-chip ui-chip--new">New</span></p></div>
        <div class="ui-head">
          <div class="ui-head__v">
            <p class="ui-name">Sample Co B - Residential Plumbing</p>
            <p class="ui-verdict">Worth a call</p>
          </div>
          <div class="ui-scores">
            <p class="ui-score"><b>61.1</b><span>Full picture</span></p>
            <p class="ui-score ui-score--paper"><b>78.7</b><span>On paper</span></p>
          </div>
        </div>
        <p class="ui-why">Promising, a few things to check first. No risk flags from the listing's own numbers. No sources yet.</p>
        <div class="ui-bars">
          <div class="ui-line" aria-hidden="true">
            <span class="ui-line__pt ui-line__pt--full">Full picture <b>61.1</b></span>
            <span class="ui-line__rail"><i class="ui-line__paper"></i><i class="ui-line__full"></i></span>
            <span class="ui-line__pt ui-line__pt--paper">On paper <b>78.7</b></span>
            <span class="ui-line__tk ui-line__tk--0">0</span><span class="ui-line__tk ui-line__tk--50">50</span><span class="ui-line__tk ui-line__tk--100">100</span>
          </div>
        </div>
        <div class="ui-peek">
          <p class="ui-peek__h">Earnings cushion</p>
          <p>SDE can fall 10% (to a Break-even SDE of $143,361) before loan cover drops below 1.25×.</p>
        </div>
      </div>
    </div>
  </div>
</div>"""


def _hero(*, csrf: str, state: str, error: str, screening: bool = True) -> str:
    form = _form(key="hero", csrf=csrf, state=state, error=error)
    return f"""<section class="hero hero--centred" id="hero" data-enter aria-labelledby="hero-h">
  <div class="wrap"><div class="hero-text">
    <div class="hero__c">
      <p class="pill">Early access</p>
      <h1 id="hero-h">Listing screener for <span class="nobr">SBA-financed</span> business buyers</h1>
      <p class="hero__lead">Equanta shows how far SDE can fall before loan cover (DSCR) drops below 1.25×. Defaults follow SBA 7(a): prime plus the maximum spread, a manager's salary out, seller note counted. <span class="hero__for">{"For Chrome and Mac." if screening else "For Mac. Chrome extension soon."}</span></p>
      <div class="hero__form">
        {form}
        <p class="hero__statement">{STATEMENT} <a class="link hero__math" href="#math">See the math</a></p>
      </div>
    </div>
    {_hero_window()}
  </div></div>
</section>"""


def _lender() -> str:
    return """<section class="section" id="lender" aria-labelledby="lender-h">
  <div class="wrap">
    <h2 id="lender-h">The listing says one thing. <span class="muted">The lender will see another.</span></h2>
    <div class="grid split">
      <div class="split__text">
        <p class="lender__lead">This made-up plumbing listing states $160,000 of SDE. A lender first takes out a salary for whoever runs it.</p>
        <p class="t-lead">Assumes 20% down, 10 years and the SBA 7(a) maximum rate, 10.00% here.</p>
        <p class="t-lead">Equanta flags anything under 1.25× by default. The SBA minimum is 1.15×.</p>
      </div>
      <ol class="numline split__visual">
        <li class="numline__row"><span class="numline__k">SDE</span> <span class="numline__v">$160,000</span></li>
        <li class="numline__row"><span class="numline__k">After an assumed replacement manager at $72,000,</span> <span class="numline__v">$88,000</span></li>
        <li class="numline__row"><span class="numline__k">Estimated loan payments,</span> <span class="numline__v">$57,089 <small>a year</small></span></li>
        <li class="numline__row numline__row--end"><span class="numline__k">Loan cover</span> <span class="numline__v">1.54×</span></li>
      </ol>
    </div>
  </div>
</section>"""


def _break_even() -> str:
    return """<section class="section" id="break-even" aria-labelledby="be-h">
  <div class="wrap">
    <h2 id="be-h">Break-even SDE, wherever the numbers allow</h2>
    <div class="grid cols2">
      <p class="cols2__a">Break-even SDE is the level where loan cover falls to 1.25×. The gap above it is the earnings cushion; a cushion under 15% goes on the Worth checking list.</p>
      <p class="cols2__b">Here the earnings cushion is 10%. A $16,639 miss in the seller's SDE takes loan cover under 1.25×, so that is the first figure to verify. Without an SDE or a loan figure, it shows n/a.</p>
    </div>
    <div class="lit frame frame-wide fill" data-loop-host>
      <div class="app-frame app-frame--gauge" data-ui role="img" aria-label="Earnings cushion for Sample Co B: SDE can fall 10%, to a Break-even SDE of $143,361, before loan cover drops below 1.25×">
        """ + _bar() + """
        <div class="ui-card ui-cushion">
          <p class="ui-card__h">Earnings cushion</p>
          <p class="ui-cushion__line">SDE can fall 10% (to a Break-even SDE of $143,361) before loan cover drops below 1.25×.</p>
          <div class="gauge" data-m-loop>
            <span class="gauge__rail"></span>
            <span class="gauge__fill"></span>
            <span class="gauge__cushion"></span>
            <span class="gauge__mark"><span class="gauge__lbl">Break-even SDE $143,361</span></span>
            <span class="gauge__listed">Listed SDE $160,000</span>
            <span class="gauge__zero">$0</span>
          </div>
          <p class="ui-cushion__foot">Estimated loan payments are $57,089 a year; an assumed replacement manager costs $72,000. Loan cover 1.54×.</p>
        </div>
      </div>
    </div>
  </div>
</section>"""


def _verdicts() -> str:
    labels = (
        ("Strong on paper.", "Scores 75 or more on the stated numbers.", ""),
        ("Worth a call.", "Promising, a few things to check first.", " vlabel--call"),
        ("Keep watching.", "Mixed; wait for more data or a price drop.", ""),
        ("Likely a pass.", "Weak numbers or serious red flags.", ""),
    )
    rows = "".join(f'<li class="vlabel{cls}"><span class="vlabel__w">{w}</span> <span class="vlabel__d">{d}</span></li>'
                   for w, d, cls in labels)
    return f"""<section class="section g2" id="verdicts" aria-labelledby="verdicts-h">
  <div class="wrap">
    <div class="group">
      <h2 id="verdicts-h">Verdicts in plain words</h2>
      <div class="grid cols2 vhead">
        <p class="cols2__a">Screening labels set by a score. Not advice to buy or to pass.</p>
        <p class="cols2__b">Default cut-offs of 75, 60 and 45, applied to Full picture when there is one, otherwise On paper.</p>
      </div>
      <ul class="vlabels mo-lt__type" data-moment="liquid-type" data-moment-opts='{{"strength": 0.8}}'>{rows}</ul>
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
              <div class="memo__scores"><p><b>45.0</b>Full picture</p><p class="is-grey"><b>50.0*</b>On paper</p><p class="memo__was">90.0 before the cap</p></div>
              <div class="flagbox">
                <p class="flagbox__h"><span>Red flags</span><span class="flagbox__n">2 flags</span></p>
                <p class="flagbox__sub">Check each one with the seller before going further.</p>
                <ul>
                  <li><span class="flagbox__ic">⚠</span>SDE is 57% of revenue (over 50%; default limit), so multiple and loan cover may be inflated; scores capped at 50</li>
                  <li><span class="flagbox__ic">⚠</span>Only 2 years in business (under 3)</li>
                </ul>
              </div>
            </div>
            <div class="memo__card">
              <p class="memo__name">Sample Co B - Residential Plumbing</p>
              <div class="glance">
                <p class="glance__h">At a glance: Worth checking</p>
                <p class="glance__row"><span class="glance__ic">!</span>SDE can fall 10% (to a Break-even SDE of $143,361) before loan cover drops below 1.25×.</p>
              </div>
              <div class="flagbox flagbox--none">
                <p class="flagbox__h"><span>Red flags</span></p>
                <p class="flagbox__sub">No red flags found by screening. That does not mean there are none.</p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>"""


def _sc_rows(rows: tuple[tuple[str, str, str, str, str], ...]) -> str:
    return "".join(
        f'<tr><th scope="row">{part}<span class="sc__why">{why}</span></th><td>{w}</td><td>{s}</td><td>{p}</td></tr>'
        for part, w, s, p, why in rows
    )


def _math() -> str:
    paper = _sc_rows((
        ("Price vs typical multiple", "25%", "79.7", "19.9", "2.81x (default range: 100 at 2.00x, 0 at 6.00x)"),
        ("Cash return", "25%", "81.2", "20.3", "34% a year (cash after manager and all loan payments ÷ down payment)"),
        ("Loan cover (DSCR)", "25%", "54.1", "13.5", "loan cover 1.54"),
        ("Risk flags", "15%", "100.0", "15.0", "0 flags"),
        ("Data completeness", "10%", "100.0", "10.0", "8/8 fields"),
    ))
    full = _sc_rows((
        ("On paper", "50%", "78.7", "39.4", ""),
        ("Hands-off", "15%", "40.0", "6.0", "Unrated, counted as 40"),
        ("Risk exposure", "15%", "40.0", "6.0", "Unrated, counted as 40"),
        ("Revenue durability", "10%", "40.0", "4.0", "Unrated, counted as 40"),
        ("Claims hold up", "5%", "40.0", "2.0", "Unrated, counted as 40"),
        ("Industry fit", "5%", "75.0", "3.8", "Industry fit 75.0, your setting for Plumbing"),
    ))
    bar = _bar('<span class="ui-bar__title">Why this score <b>61.1 and 78.7</b></span>')
    return f"""<section class="section g2 ground-surface" id="math" aria-labelledby="math-h">
  <div class="wrap">
    <div class="group">
      <h2 id="math-h">The score, part by part</h2>
      <div class="grid split">
        <div class="split__text">
          <p class="t-lead">On paper uses only the listing's own numbers. Full picture adds four buyer factors, and a factor nobody has rated counts as 40.</p>
        </div>
        <div class="split__visual app-frame app-frame--sc" data-ui role="img" aria-label="Why this score, On paper: 78.7 from five parts">
          {bar}
          <div class="sc-wrap">
            <p class="sc__title">On paper: the listing's own numbers</p>
            <table class="sc"><thead><tr><th>Part</th><th>Weight</th><th>Part score</th><th>Points</th></tr></thead>
            <tbody>{paper}</tbody><tfoot><tr><th scope="row">On paper</th><td></td><td></td><td>78.7</td></tr></tfoot></table>
          </div>
        </div>
      </div>
    </div>
    <div class="group">
      <div class="grid split">
        <div class="split__text">
          <p class="t-lead">When you ask, Claude rates these factors and cites its evidence. Ratings are background; check the sources.</p>
          <p>Every assumption is a setting you can read. Sourced ones say where from; the rest are marked as assumptions. The listing's own numbers are the seller's.</p>
        </div>
        <div class="split__visual app-frame app-frame--sc" data-ui role="img" aria-label="Why this score, Full picture: 61.1 from On paper and five buyer factors">
          {bar}
          <div class="sc-wrap">
            <p class="sc__title">Full picture: On paper plus how the business fits a hands-off, low-risk buyer</p>
            <table class="sc"><thead><tr><th>Part</th><th>Weight</th><th>Rating</th><th>Points</th></tr></thead>
            <tbody>{full}</tbody><tfoot><tr><th scope="row">Full picture</th><td></td><td></td><td>61.1</td></tr></tfoot></table>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>"""


def _popup() -> str:
    return f"""<div class="popup">
  <div class="popup__top"><span class="popup__brand">Equanta</span><span class="ui-badge">Sample data</span><span class="popup__opt">Options</span></div>
  <span class="popup__btn">Screen this page</span>
  <p class="popup__title">Sample Co B - Residential Plumbing</p>
  <p class="popup__line">On paper 78.7 · Full picture 61.1</p>
  <p class="popup__verdict">Worth a call</p>
  <p class="popup__open">Open in Equanta</p>
  <p class="popup__legal">{e(DISCLAIMER)}</p>
</div>"""


def _diagram() -> str:
    # One input, the core, three lanes; the pulses run along the lines (mk-site.css), and rest
    # on a phone, under reduced motion and when paused.
    return """<div class="dgm" data-m-loop role="img" aria-label="A listing page goes into Equanta and comes out as a score, a memo and a place on your shortlist">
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
  <span class="dgm__node dgm__out dgm__out--1">Score 61.1</span>
  <span class="dgm__node dgm__out dgm__out--2">Memo</span>
  <span class="dgm__node dgm__out dgm__out--3">Shortlist #1</span>
</div>"""


def _mac_card() -> str:
    return """<div class="app-frame app-frame--card" data-ui role="img" aria-label="Equanta settings: Connect your Mac in three steps">
  """ + _bar() + """
  <div class="ui-card">
    <p class="ui-card__h">Connect your Mac</p>
    <ol class="ui-steps"><li>Create a key below.</li><li>Add it to Claude on your Mac.</li><li>Ask Claude to research a saved listing; the findings appear on its page.</li></ol>
  </div>
</div>"""


def _connector_card() -> str:
    # shown in place of the extension popup while screening on the site is off
    return """<div class="app-frame app-frame--card" data-ui role="img" aria-label="Equanta connector: adding a listing from Claude on your Mac">
  """ + _bar() + """
  <div class="ui-card">
    <p class="ui-card__h">Add a listing from Claude</p>
    <ol class="ui-steps"><li>Give Claude the listing page.</li><li>Claude copies out the fields, with a quote for each number.</li><li>Equanta checks each quote and scores the listing.</li></ol>
  </div>
</div>"""


def _where(screening: bool = True) -> str:
    first = (("Screens the tab you are reading",
              "Click Screen this page in Chrome. The beta extension is installed by hand for now. Equanta reads only that tab, only when you click.")
             if screening else
             ("Screens the listing you are reading",
              "Ask Claude on your Mac (the Equanta connector) to add the listing. Claude copies out the fields and Equanta checks every number against its quote. "
              "The Chrome extension comes once screening on the site is switched on."))
    first_visual = (
        f'<div class="ui-solo" role="img" aria-label="The Equanta extension popup after screening Sample Co B - Residential Plumbing">{_popup()}</div>'
        if screening else _connector_card())
    steps = (
        (*first, first_visual),
        ("Ranks every listing you save",
         "Your shortlist from 0 to 100, with your own status and notes. Re-add a link to see a price drop.",
         _diagram()),
        ("Researches with Claude on your Mac",
         "Ask Claude to research a listing. Every finding it saves carries a source link.",
         _mac_card()),
    )
    items = "".join(
        f'<li class="mo-pc__step"><h3>{h}</h3><p>{p}</p>'
        f'<figure class="mo-pc__visual mo-pc__visual--lit lit">{v}</figure></li>'
        for h, p, v in steps
    )
    return f"""<section class="section where hm2" id="where" data-moment="pinned-chapters" aria-labelledby="where-h">
  <div class="wrap mo-pc__grid">
    <div class="mo-pc__text">
      <h2 id="where-h">Works where you read listings</h2>
      <ol class="mo-pc__steps">{items}</ol>
    </div>
    <div class="mo-pc__visuals frame"></div>
  </div>
</section>"""


SCREEN_ON = ("Screen this page sends that tab's text to your Equanta site, where a Claude model "
             "(through Anthropic's API) copies out eight fields for Equanta to check against their quotes.")
SCREEN_OFF = ("Screening on the site isn't switched on yet, so your Equanta site sends no page text to any model. "
              "To screen a listing now, use Claude on your Mac (the Equanta connector): Claude copies out eight fields "
              "and Equanta checks them against their quotes.")


def _data(screening: bool = True) -> str:
    return """<section class="section hm2" id="data" aria-labelledby="data-h">
  <div class="wrap">
    <h2 id="data-h">How the beta handles your data</h2>
    <div class="grid split">
      <div class="split__text">
        <p class="t-lead">""" + (SCREEN_ON if screening else SCREEN_OFF) + """</p>
        <ul class="fields">
          <li>Name, asking price, revenue, SDE</li>
          <li>Industry, years in business, reason for sale, seller financing %</li>
        </ul>
        <p>It stores the listing's text, your status and your notes. It never fetches listing sites or sells your data.</p>
        <p>Delete your online data, or your whole account, from Settings; the copy on your Mac stays until you delete it.</p>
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


def _limits() -> str:
    tiers = "".join(
        f'<tr><th scope="row">{size}</th><td>{spread}</td><td>{rate}</td></tr>'
        for size, spread, rate in (
            ("Bank loan up to $50,000", "+6.50%", "13.50%"),
            ("Bank loan up to $250,000", "+6.00%", "13.00%"),
            ("Bank loan up to $350,000", "+4.50%", "11.50%"),
            ("Above $350,000", "+3.00%", "10.00%"),
        )
    )
    kv = "".join(
        f'<div class="kv__row"><dt>{k}</dt><dd class="kv__v">{v}</dd><dd class="kv__n">{n}</dd></div>'
        for k, v, n in (
            ("Cash down", "20%", "Share of the price paid in cash."),
            ("Loan term", "10 years", "Years the bank loan is paid over."),
            ("Loan cover floor (DSCR)", "1.25×", "A red flag below this. SBA minimum is 1.15 (1.10 for small loans)."),
            ("Interest rate", "Prime + spread", ""),
            ("Prime rate", "7.00%", "Last checked 26 Nov 2026; every memo shows that date."),
        )
    )
    return f"""<section class="section hm2" id="limits" aria-labelledby="limits-h">
  <div class="wrap">
    <h2 id="limits-h">Limits of the screen</h2>
    <div class="grid split">
      <ul class="limits split__text">
        <li>Equanta takes the seller's stated numbers at face value and does not verify add-backs.</li>
        <li>Rates use the SBA 7(a) maximum spread, a worst case; real quotes are often lower.</li>
        <li>Use it on listing pages only.</li>
        <li>Not affiliated with the SBA.</li>
      </ul>
      <div class="split__visual mlit lit frame">
      <div class="app-frame app-frame--set" data-ui role="img" aria-label="Equanta settings: the Bank loan assumptions, 20% down over 10 years at prime plus the SBA 7(a) maximum spread">
        {_bar()}
        <div class="ui-card">
          <p class="ui-card__h ui-set__h"><span>Bank loan</span><span class="ui-set__sum">20% down · 10 years · cover 1.25×</span></p>
          <dl class="kv">{kv}</dl>
          <table class="tiers"><thead><tr><th>Bank loan size</th><th>Spread over prime</th><th>Rate used</th></tr></thead><tbody>{tiers}</tbody></table>
          <dl class="kv kv--foot">
            <div class="kv__row"><dt>Seller note</dt><dd class="kv__v">7% · 7 years · 2 years standby</dd></div>
            <div class="kv__row"><dt>Replacement manager</dt><dd class="kv__v">8% of revenue · $50,000 to $105,770</dd></div>
          </dl>
        </div>
      </div>
      </div>
    </div>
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


def _close(*, csrf: str, state: str, error: str) -> str:
    return f"""<div class="closing__close" id="access">
      <div class="closing__head">
        <h2 id="access-h">Early access to Equanta</h2>
        <p class="t-lead">See your next listing's Break-even SDE before you call the broker. No price yet.</p>
      </div>
      {_form(key="close", csrf=csrf, state=state, error=error)}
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
           screening: bool = True, where: str = "") -> str:
    """The signed-out home page. state "done" shows the thank-you in place of both
    forms; error is shown (escaped) under the email field of the form named by `where`
    ("close" for the one in the footer; anything else shows it under both)."""
    state = "done" if state == "done" else ""
    error = "" if state else error
    hero_error = "" if where == "close" else error
    close_error = error
    main = f"""<main id="top">
{_hero(csrf=csrf, state=state, error=hero_error, screening=screening)}
{_lender()}
{_break_even()}
{_verdicts()}
{_math()}
{_where(screening)}
{_data(screening)}
{_limits()}
</main>"""
    return document(nonce=nonce, title=TITLE, description=DESCRIPTION, og_title=OG_TITLE,
                    og_description=OG_DESCRIPTION, page="home", main=main,
                    foot=footer(close=_close(csrf=csrf, state=state, error=close_error)), analytics=analytics)


def notice_page(*, nonce: str, title: str, text: str, links: list[tuple[str, str]]) -> str:
    """A short page (an error or a refusal) in the public shell: the same bar and footer as /privacy, a
    heading, one plain sentence and the ways out. `links` are (escaped address, words); the first is the
    main button."""
    buttons = "".join(
        f'<a class="btn{" btn--primary" if i == 0 else " btn--line"}" href="{href}">{e(label)}</a>'
        for i, (href, label) in enumerate(links))
    main = f"""<main id="top" class="doc">
  <section class="doc__page" aria-labelledby="notice-h">
    <div class="wrap doc__wrap">
      <h1 id="notice-h">{e(title)}</h1>
      <p class="t-lead">{e(text)}</p>
      <p class="doc__actions">{buttons}</p>
    </div>
  </section>
</main>"""
    page = document(nonce=nonce, title=f"{title} · Equanta", description=text, og_title=f"{title} · Equanta",
                    og_description=text, page="notice", main=main, foot=footer())
    # the icons, and no search listing for an error page (it has no canonical address of its own)
    page = page.replace('<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">\n', "", 1)  # ICON_LINKS has it
    return page.replace("</head>", f'<meta name="robots" content="noindex">\n{ICON_LINKS}\n</head>', 1)
