"""The signed-out front page (copy v5.1): the result first, the hand-work it replaces, what you get for every
saved listing, the loan check, the verdicts, a link to the sample memo, a price teaser, the questions and the close.

One full HTML document. The server sends a strict Content-Security-Policy
(no inline styles, scripts only from /static or with the nonce), so every
style lives in /static/mk-site.css and mk-landing.css, and every script in /static/mk-*.js.

The product views shown here (the listing, the memo cards, the score tables, the settings) are drawn as
live HTML from the made-up sample listings in fixtures/, with a "Made-up example" badge in each app bar.
Their figures are copy, not settings: tests/test_web_marketing.py checks them against the real pipeline so
they cannot drift from what the product shows. Prices, allowances and the free week come from the settings
([plans]) through views/disclosures.py; nothing here types them.

The page works with JavaScript off: the forms post normally, every section shows its finished state, and
nothing waits for a script.
"""

import json
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path

from ...config import Config, load_config
from ...haircut import haircut_table
from ...report import DISCLAIMER, money, ratio
from ...seller_email import ASKS, GREETING
from ...stress import stress_sentence
from ...verdict import verdict
from ..assets import asset_url, plain_url
from .common import chrome, contact_line, e, verdict_key, with_code
from .disclosures import DETAILS, landing_price, landing_thanks, thanks_line, value_line
from .layout import (COPYRIGHT, DASHBOARD_PATH, LENDER_LINE, MARK, NOT_AFFILIATED, STATEMENT, account_menu,
                     footer_links, sheet_sign_out, sheet_usage)
from .seo import FAVICON_LINK, ICON_LINKS, SITE_NAME

REPO_CONFIG = Path(__file__).resolve().parents[4] / "config.toml"  # the page's figures come from the shipped settings

DASHBOARD = "Dashboard"  # the signed-in front page's name in the app bar, as on the app's own pages

H1 = "Spot a bad deal before you call the broker."
SUBHEAD = ("Save any business for sale you're looking at. Equanta takes the seller's yearly profit, subtracts a manager's pay "
           "and the loan payments, and shows what happens if profit falls. The math is done the moment you save it, with a "
           "verdict and questions for the seller.")
SECONDARY = "See a sample memo"
FORM_LINE = "No card needed. We send one email when Equanta opens. The finished memo is a made-up business and needs no email."
# the reason for the Mac and Claude account, once on the page (below the privacy note, softer)
NEEDS_LANDING = ("Saving listings needs a Mac and your own Claude account (Anthropic's AI assistant, sold separately), because "
                 "Claude reads the listing and copies the numbers for you. Your list and memos open on any phone or computer.")
HERO_CAPTION = "Made-up example. Even the top of this list is only \"Keep watching\"."
BAR_BADGE = "Made-up example"

OG_TITLE = H1.rstrip(".")  # the headline, without its full stop, is the share title
TITLE = f"Equanta · {OG_TITLE}"
DESCRIPTION = ("Save the businesses for sale you're eyeing. Equanta subtracts a manager's pay and the loan payments from the "
               "seller's profit, tests lower earnings and gives you a verdict and questions for the seller. Screening only, "
               "not financial advice.")
OG_DESCRIPTION = ("A verdict, the real loan picture and the questions to ask the seller, for every business you save. "
                  "Early access, no card.")

ACTION = "Get early access"
DONE_HEAD = "You're on the list."
CLOSE_LEAD = "Join the early-access list. We send one email when Equanta opens."
CLOSE_LINE = "No card needed."
FORM_NOTE = "Early-access and launch emails only, with an unsubscribe link in every email."
PLACEHOLDER = "Your email address"
# a signed-in visitor already has an account, so the sign-up form gives way to this
SIGNED_IN_LINE = "You're signed in, so there is nothing to sign up for here. Your dashboard is your home page."
BACK_TO_DASHBOARD = "Back to dashboard"
PRICING_PATH = "/pricing"
SEE_PRICING = "See pricing"

# The taste-skill deal for this page, kept in a comment at the top of <body>.
DEAL = ("software page (site-kind software). Deal: hero split (words left, product window right) from 1100px, "
        "stacked below; house colours through start.mjs brand (white ground, black ink, the site's blue, red only "
        "for red flags and the lower-earnings row); the site's own font stacks; radius sharp; nav-centre; "
        "footer-dark on the brand blue; close-word; rhythm: white, ink band, white, grey, white, blue band, grey, "
        "white, blue; buttons solid. Moments: liquid-type (#verdicts), the number line landing in turn (#lender).")

# Runs before first paint: leaves no-JS mode, holds the hero's words for its entrance
# (motion off: they stand as written) and marks the moments loader.
BOOT = (
    "var d=document.documentElement;d.classList.remove('no-js');d.classList.add('js');"
    "d.classList.add('m-enter');setTimeout(function(){d.classList.add('m-enter-done')},700);"
    "d.classList.add('mo-js');setTimeout(function(){d.classList.add('mo-safe')},2500)"
)

# the bar's words, in page order; each goes to its section (Pricing is its own page)
NAV_WORDS = (("how", "How it works"), ("verdicts", "The memo"), (PRICING_PATH, "Pricing"), ("faq", "Questions"))

SHEET_PAGES = ("home", "pricing", "notice-more")  # the pages that load mk-landing.css


def _head(*, nonce: str, title: str, description: str, og_title: str, og_description: str, page: str = "") -> str:
    n = e(nonce)
    menu_css = f'<link rel="stylesheet" href="{asset_url("mk-usermenu.css")}">\n' if chrome().account else ""
    landing_css = f'<link rel="stylesheet" href="{asset_url("mk-landing.css")}">\n' if page in SHEET_PAGES else ""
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
{FAVICON_LINK}
<link rel="stylesheet" href="{asset_url("mk-site.css")}">
{landing_css}{menu_css}<script nonce="{n}">{BOOT}</script>
<link rel="modulepreload" href="{asset_url("mk-moments.js")}" nonce="{n}">
<link rel="modulepreload" href="{plain_url("mk-moment-lib.js")}" nonce="{n}">
</head>"""


def _current(href: str, page: str) -> str:
    """aria-current on the Pricing link while the Pricing page is open."""
    return ' aria-current="page"' if href == PRICING_PATH and page == "pricing" else ""


def _nav(*, page: str) -> str:
    who = chrome()
    if who.account:  # signed in: the app's words and the account menu, not the sign-up bar
        return _nav_signed_in(who, page)
    # On the home page the words go to its sections; elsewhere they go back to them.
    base = "" if page == "home" else "/"
    links = "".join(
        f'<a class="nav__link" href="{key if key.startswith("/") else f"{base}#{key}"}"{_current(key, page)}>{label}</a>'
        for key, label in NAV_WORDS)
    # the button jumps to the form that carries the disclosures: the hero's, or the one on /pricing
    action = {"home": "#access-hero", "pricing": "#access-pricing"}.get(page, "/#access-hero")
    hook = " data-access-link" if page == "home" else ""
    here = ' aria-current="page"' if page == "signin" else ""  # the Sign in links, while a sign-in page shows this bar
    return f"""<header class="nav nav--centre">
  <div class="wrap nav__bar">
    <a class="skip-link" href="#top">Skip to content</a>
    <a class="nav__logo" href="/" aria-label="Equanta, home">{MARK}<span>Equanta</span></a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      <a class="nav__link nav__sheet-only" href="/signin"{here}>Sign in</a>
      <a class="btn btn--primary nav__sheet-cta" href="{action}"{hook}>{ACTION}</a>
    </nav>
    <div class="nav__actions">
      <a class="nav__link nav__signin" href="/signin"{here}>Sign in</a>
      <a class="btn btn--primary nav__cta" href="{action}"{hook}>{ACTION}</a>
      <button class="nav__toggle" type="button" aria-expanded="false" aria-controls="menu" aria-label="Menu"><span></span><span></span></button>
    </div>
  </div>
</header>"""


def _nav_signed_in(who, page: str = "") -> str:
    links = "".join(f'<a class="nav__link" href="{href}"{_current(href, page)}>{label}</a>'
                    for href, label in ((DASHBOARD_PATH, DASHBOARD), ("/portfolio", "Portfolio"), ("/settings", "Settings"),
                                        (PRICING_PATH, "Pricing")))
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
    rate: str
    down: str
    term: str
    threshold: str  # the lender's cover, "1.25"
    cushion: str
    shortfall: str
    stress: str  # the cushion sentence the product prints
    cut: str  # the what-if cut, "20%"
    cut_words: str  # the same cut in words where there is one ("a fifth"), else as a percent
    cut_dscr: str  # cover after that cut
    cuts: str  # every configured cut, "10, 20 or 30%"
    prime_date: str  # when prime was last checked, as the memos word it
    sop: str  # the SBA rulebook edition the settings cite
    min_equity: str  # the SBA's least cash down, "10%"
    paper: str  # the sample's On paper score, whole number
    full: str  # its Full picture score
    verdict: str  # its verdict label


@cache
def default_config() -> Config:
    return load_config(REPO_CONFIG)


def _pct_list(cuts: tuple[float, ...]) -> str:
    words = [f"{c * 100:g}" for c in cuts]
    return f"{', '.join(words[:-1])} or {words[-1]}%" if len(words) > 1 else f"{words[0]}%"


FRACTIONS = {2: "half", 3: "third", 4: "quarter", 5: "fifth", 10: "tenth"}  # 1/n in words


def _fraction_words(cut: float) -> str:
    """0.2 -> "a fifth"; a cut that is not one over a whole number stays a percent."""
    n = round(1 / cut) if cut else 0
    return f"a {FRACTIONS[n]}" if n in FRACTIONS and abs(cut * n - 1) < 1e-9 else f"{cut:.0%}"


_UNITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
          "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def _words(n: int) -> str:
    """A whole number from 0 to 99 as a word; anything else as digits."""
    if not 0 <= n < 100:
        return str(n)
    return _UNITS[n] if n < 20 else _TENS[n // 10] + (f"-{_UNITS[n % 10]}" if n % 10 else "")


def figures(cfg: Config) -> Figures:
    from .sample import build, whole  # sample.py imports this module, so only when the page is drawn
    s = build(cfg)
    v = verdict(s.result, cfg)
    m, a = s.result.metrics, cfg.assumptions
    cut = min(haircut_table(s.result, cfg).rows[1:], key=lambda r: abs(r.cut - cfg.stress.what_if_cut))
    when = date.fromisoformat(str(cfg.loan_rate.prime_checked))
    return Figures(
        sde=money(s.listing.sde), manager=money(m.manager_salary), cash_flow=money(m.cash_flow_for_debt),
        debt_service=money(m.total_debt_service), dscr=ratio(m.dscr),
        rate=f"{m.annual_rate:.2%}", down=f"{a.down_payment:.0%}", term=f"{a.term_years:g}",
        threshold=f"{a.dscr_threshold:g}",
        cushion=f"{m.sde_cushion:.0%}", shortfall=money(s.listing.sde - m.breakeven_sde),
        stress=stress_sentence(m, cfg) or "", cut=f"{cut.cut:.0%}", cut_words=_fraction_words(cut.cut),
        cut_dscr=ratio(cut.dscr), cuts=_pct_list(cfg.stress.haircuts),
        prime_date=f"{when.day} {when:%b %Y}", sop=cfg.sba.sop, min_equity=f"{cfg.sba.min_equity_injection:.0%}",
        paper=whole(s.result.total), full=whole(s.full_total), verdict=v.label)


def _form(*, key: str, csrf: str, state: str, error: str, lines: tuple[str, ...] = (), secondary: str = "",
          done: str = "", before: str = "", after: tuple[str, ...] = ()) -> str:
    """An early-access form. key names this copy ("hero", "close", "pricing") so ids stay unique.
    `lines` are the disclosures (trusted HTML, already escaped) that sit right under the button, each its own
    paragraph, before the privacy note; `after` are the same, after it. `before` is HTML above the email field
    (the plan choice on /pricing).
    `secondary` is a second action shown beside the button (the hero's sample memo). `done` is the
    thank-you's inner HTML. Signed in, there is no form (the sign-up would land on the dashboard with no
    thanks): one plain line instead."""
    second = f'<div class="hero__second">{secondary}</div>' if secondary else ""
    if chrome().account:
        return (f'<div class="access access--done" id="access-{key}"><p>{SIGNED_IN_LINE}</p>'
                f'<p><a class="btn btn--primary" href="{DASHBOARD_PATH}">{BACK_TO_DASHBOARD}</a></p></div>{second}')
    if state == "done":
        return f'<div class="access access--done" id="access-{key}" role="status">{done}</div>{second}'
    fid = f"email-{key}"
    invalid = ' aria-invalid="true"' if error else ""
    button = f'<button class="btn btn--primary access__btn" type="submit">{ACTION}</button>'
    row = f'<input class="field__input" id="{fid}" name="email" type="email" autocomplete="email" inputmode="email" placeholder="{PLACEHOLDER}" required maxlength="320" aria-describedby="{fid}-error {fid}-note"{invalid}>'
    if secondary:  # the button and the second action share a row under the field
        field = f'<div class="access__row">{row}</div>\n    <div class="access__acts">{button}{secondary}</div>'
    else:
        field = f'<div class="access__row">{row}{button}</div>'
    said = "".join(f'<p class="access__line">{line}</p>' for line in lines)
    later = "".join(f'\n  <p class="access__line">{line}</p>' for line in after)
    return f"""<form class="access" id="access-{key}" method="post" action="/early-access" novalidate data-access>
  <input type="hidden" name="csrf" value="{e(csrf)}">
  <input type="hidden" name="where" value="{key}">
  <div class="access__hp" aria-hidden="true"><label for="company-{key}">Company</label><input id="company-{key}" name="company" type="text" tabindex="-1" autocomplete="off"></div>
  {before}
  <div class="field">
    <label class="field__label" for="{fid}">Email</label>
    {field}
    <p class="field__error" id="{fid}-error" data-field-error aria-live="polite">{e(error)}</p>
  </div>
  {said}
  <p class="access__note" id="{fid}-note">{FORM_NOTE} <a class="link" href="/privacy">Privacy</a></p>{later}
</form>"""


def done_html(cfg: Config) -> str:
    """The thank-you inside a landing-page form: the list, the free week, what is needed, and the sample memo."""
    return (f'<p class="access__done-h">{DONE_HEAD}</p><p>{e(thanks_line(cfg))}</p>'
            f'<p>Meanwhile, <a class="link" href="/sample">read the sample memo</a>.</p>')


def details_link(href: str) -> str:
    return f'<a class="link" href="{href}">{DETAILS}</a>'


def landing_done_html(cfg: Config) -> str:
    """The thank-you inside the front page's forms (the Pricing page keeps done_html)."""
    return (f'<p class="access__done-h">{DONE_HEAD}</p><p>{e(landing_thanks(cfg))}</p>'
            f'<p>Meanwhile, <a class="link" href="/sample">read the sample memo</a>.</p>')


# ---------------------------------------------------------------- product views drawn as HTML

def _bar(extra: str = "", *, badge: bool = True) -> str:
    """An app bar like the signed-in pages': the mark, the words, the made-up badge (once per band: a card that
    sits under words already saying it is made up goes without)."""
    tag = f'<span class="ui-badge">{BAR_BADGE}</span>' if badge else ""
    return (f'<div class="ui-bar"><span class="ui-bar__brand">{MARK}Equanta</span>'
            f'<span class="ui-bar__nav"><span>{DASHBOARD if chrome().account else "Home"}</span><span class="is-on">Portfolio</span><span>Settings</span></span>'
            f'{extra}{tag}</div>')


def _ranked(f: Figures) -> tuple[tuple[str, str, str, str, str, bool], ...]:
    """The made-up portfolio's top five, in Full picture order: (rank, name, score, verdict, chip key, open one)."""
    return (
        ("1", "Sample Co B - Residential Plumbing", f.full, f.verdict, verdict_key(f.verdict), True),
        ("2", "Sample Co C - Commercial Cleaning", "57", "Keep watching", verdict_key("Keep watching"), False),
        ("3", "Sample Co A - HVAC Service", "47", "Keep watching", verdict_key("Keep watching"), False),
        ("4", "Sample Co G - Gift Shop", "45*", "Keep watching", verdict_key("Keep watching"), False),
        ("5", "Sample Co D - Neighborhood Cafe", "40", "Likely a pass", verdict_key("Likely a pass"), False),
    )


def _list_items(rows) -> str:
    return "".join(
        f'<li class="ui-list__row{" is-on" if on else ""}"><span class="ui-list__n">{n}</span>'
        f'<span class="ui-list__name">{name}<span class="ui-chip ui-chip--{key}">{verdict}</span></span>'
        f'<span class="ui-list__score">{score}</span></li>'
        for n, name, score, verdict, key, on in rows
    )


def _hero_window(f: Figures) -> str:
    items = _list_items(_ranked(f))
    return f"""<div class="hero__window lit" data-enter-media>
  <div class="app-frame app-frame--hero" data-ui role="img" aria-label="Made-up example in Equanta: Sample Co B - Residential Plumbing, {f.verdict}, Full picture {f.full}, On paper {f.paper}">
    {_bar()}
    <div class="ui-split">
      <div class="ui-list"><p class="ui-list__head"><span>Portfolio</span><span>Full picture</span></p><ol>{items}</ol></div>
      <div class="ui-listing">
        <div class="ui-top"><p class="ui-meta">Ranked 1 of 10 · Plumbing · First saved 29 Nov 2026</p><p class="ui-chips"><span class="ui-chip ui-chip--status">Contacted</span></p></div>
        <div class="ui-head">
          <p class="ui-name">Sample Co B - Residential Plumbing</p>
          <p class="ui-verdict">{f.verdict}</p>
          <div class="ui-scores">
            <p class="ui-score"><b>{f.full}</b><span>Full picture</span></p>
            <p class="ui-score ui-score--paper"><b>{f.paper}</b><span>On paper</span></p>
          </div>
        </div>
        <div class="ui-worth">
          <p class="ui-worth__h">Worth checking</p>
          <p>{e(f.stress)}</p>
          <p class="ui-worth__note">We test that earnings cover the loan payments {f.threshold} times. Lenders set their own bar.</p>
        </div>
      </div>
    </div>
  </div>
</div>"""


def _hero(*, csrf: str, state: str, error: str, cfg: Config, fig: Figures) -> str:
    secondary = f'<a class="btn btn--line access__btn" href="/sample">{SECONDARY}</a>'
    form = _form(key="hero", csrf=csrf, state=state, error=error, lines=(e(FORM_LINE),), secondary=secondary,
                 after=(e(NEEDS_LANDING),), done=landing_done_html(cfg))
    return f"""<section class="hero" id="hero" data-enter aria-labelledby="hero-h">
  <div class="wrap hero__grid">
    <div class="hero__c">
      <h1 id="hero-h">{e(H1)}</h1>
      <p class="hero__statement">{STATEMENT}</p>
      <p class="hero__sub">{e(SUBHEAD)}</p>
      <div class="hero__form">{form}</div>
    </div>
    <div class="hero__visual">
      {_hero_window(fig)}
      <p class="hero__cap">{e(HERO_CAPTION)}</p>
    </div>
  </div>
</section>"""


def _pain(f: Figures, cfg: Config) -> str:
    # the hour is the copy's own; forty listings of it is a working week only while the settings say forty
    n = _words(cfg.plans.example_listings).capitalize()
    return f"""<section class="band band--ink pain" id="pain" aria-labelledby="pain-h">
  <div class="wrap pain__grid">
    <h2 id="pain-h">A listing's headline number is where the work starts.</h2>
    <div class="pain__text">
      <p>Say a listing claims {f.sde} a year. Take off a manager's pay. Work out the loan payments at the rate that fits the loan's size, with {f.down} down, plus the seller's payments if the seller lends part of the price.</p>
      <p>Check what the government's small-business lender, the SBA, wants a deal to show. Ask what happens if earnings fall {f.cut_words}. Then start again on the next listing.</p>
      <p>Say it takes an hour. {n} listings is a working week at the spreadsheet, and you still haven't called a broker.</p>
      <p class="pain__turn">Save the listing and Equanta has done all of it.</p>
    </div>
  </div>
</section>"""


def _how(f: Figures) -> str:
    # the live email also asks for the add-backs, which names SDE; this plain mock leaves that ask out
    asks = "".join(f"<li>{e(a)}</li>" for a in ASKS if "SDE" not in a)
    rows = _list_items(_ranked(f)[:3])
    mail = (f"<p>{e(GREETING)}</p>"
            "<p>I'm looking at \"[the listing's name]\" and have a few questions before I go further.</p>"
            f"<p>Could you also send:</p><ul>{asks}</ul>")
    return f"""<section class="section how" id="how" aria-labelledby="how-h">
  <div class="wrap how__grid">
    <div class="how__lead">
      <h2 id="how-h">What you get for every listing you save.</h2>
      <p class="t-lead">Ask Claude on your Mac to save the listing you're reading. Claude saves the seller's numbers with the exact words they came from, and a number that isn't in those words is refused. Equanta does the math and files the listing in your ranked list.</p>
      <p class="how__deep">Ask Claude for a deep dive on one listing and each finding names its source. A figure found outside the listing is labelled reported, estimate or benchmark.</p>
    </div>
    <div class="how__frames">
      <p class="how__label">{BAR_BADGE}</p>
      <figure class="how__frame">
        <div class="app-frame app-frame--rows" data-ui role="img" aria-label="Ranked list: Sample Co B - Residential Plumbing at the top, {f.verdict}, Full picture {f.full}, On paper {f.paper}">
          <div class="ui-list"><p class="ui-list__head"><span>Portfolio</span><span>Full picture</span></p><ol>{rows}</ol></div>
          <p class="how__paper">Sample Co B - Residential Plumbing: On paper {f.paper}</p>
        </div>
        <figcaption>One list, highest score on top, from every site you save from.</figcaption>
      </figure>
      <figure class="how__frame">
        <div class="app-frame app-frame--mail">
          <div class="mail">{mail}</div>
        </div>
        <figcaption>Questions for the seller, written from the memo's red flags. Edit it and send it yourself.</figcaption>
      </figure>
      <figure class="how__frame">
        <div class="app-frame app-frame--rows" data-ui role="img" aria-label="A saved listing, Sample Co C - Commercial Cleaning, with the badge Price down 12%">
          <ol><li class="ui-list__row"><span class="ui-list__n">2</span><span class="ui-list__name">Sample Co C - Commercial Cleaning<span class="ui-chip ui-chip--down">Price down 12%</span></span><span class="ui-list__score">57</span></li></ol>
        </div>
        <figcaption>Ask Claude to re-check a saved link and Equanta records Price down, Price up or Changed.</figcaption>
      </figure>
    </div>
  </div>
</section>"""


def _lender(f: Figures) -> str:
    rows = (
        ("What the seller says the owner earns a year", f.sde,
         "Listings call it \"Cash Flow\" or SDE; it's before tax and loan payments."),
        ("After paying someone to run it", f.cash_flow, ""),
        ("Yearly loan payments", f.debt_service, "Equanta's estimate."),
        ("Profit covers the yearly loan payments", f"{f.dscr} times",
         "Equanta's estimate. A lender works out its own figure from the real books."),
        ("If earnings are " + f.cut + " lower", f"{f.cut_dscr} times", "Below 1.0 on these assumptions."),
        (f"How far earnings can fall before that number drops under {f.threshold}", f.cushion, f"({f.shortfall})"),
    )
    classes = ("", "", "", " numline__row--key", " numline__row--red", " numline__row--end")
    items = "".join(
        f'<li class="numline__row{cls}"><span class="numline__k">{k}</span> '
        f'<span class="numline__v">{v}</span>' + (f'<small class="numline__s">{s}</small>' if s else "") + "</li>"
        for (k, v, s), cls in zip(rows, classes))
    return f"""<section class="section ground-surface" id="lender" aria-labelledby="lender-h">
  <div class="wrap">
    <div class="grid split">
      <div class="split__text">
        <h2 id="lender-h">The same {f.sde} listing, after a manager and a loan.</h2>
        <div class="assume">
          <h3>Equanta's assumptions</h3>
          <ul>
            <li>{f.manager} a year for someone to run it.</li>
            <li>{f.down} down, a {f.term}-year loan at {f.rate}. That is the prime rate (last checked {f.prime_date}) plus the highest margin allowed on this size of SBA 7(a) loan; your lender's rate may differ.</li>
            <li>Each assumption is listed in Settings, with its source or marked as an assumption.</li>
          </ul>
        </div>
      </div>
      <div class="split__visual lender__visual">
        <ol class="numline" data-numline>{items}</ol>
        <div class="lender__notes">
          <p>The {f.threshold} comes from the SBA's rulebook (SOP {f.sop}), which asks for at least that on an SBA 7(a) loan to buy a business. Your lender sets its own bar. Below {f.threshold} on Equanta's estimate, the memo raises a red flag.</p>
          <p>Every memo also shows the same numbers if earnings come in {f.cuts} lower, and flags profit that looks too high for the sales. If the seller lends part of the price, those payments go in too, and the bank loan is shown on its own. The SBA comparison, such as the {f.min_equity} minimum down payment, is information only and never changes the score.</p>
        </div>
        <p class="lender__cap">Made-up example. Not affiliated with the SBA.</p>
      </div>
    </div>
  </div>
</section>"""


def _verdicts(f: Figures) -> str:
    labels = (
        ("Strong on paper", "Strong on every count we check, with enough of Claude's cited ratings in.", ""),
        ("Worth a call", "Promising, with a few things to check first.", " vlabel--call"),
        ("Keep watching", "Mixed, so wait for more facts or a lower price.", ""),
        ("Likely a pass", "Weak numbers or serious red flags.", ""),
    )
    rows = "".join(f'<li class="vlabel{cls}"><span class="vlabel__w">{w}</span> <span class="vlabel__d">{d}</span></li>'
                   for w, d, cls in labels)
    return f"""<section class="section" id="verdicts" aria-labelledby="verdicts-h">
  <div class="wrap">
    <h2 id="verdicts-h">Every saved listing gets one plain verdict.</h2>
    <p class="verdicts__body t-lead">Four verdicts, from strongest to weakest. Each listing gets two scores out of 100. On paper uses only the listing's own numbers. Full picture adds Claude's cited ratings of the business, such as how hands-off it is, and your own view of the industry. The verdict follows the Full picture score.</p>
    <ul class="vlabels mo-lt__type" data-moment="liquid-type" data-moment-opts='{{"strength": 0.8}}'>{rows}</ul>
    <div class="grid vfoot">
      <p class="vfoot__text">This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, we flag anything over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 and shows the 90 it would have had. First thing to ask the seller for: the tax returns.</p>
      <div class="lit memo-frame">
        <div class="app-frame app-frame--memo" data-ui role="img" aria-label="Memo card: Sample Co G - Gift Shop with two red flags">
          {_bar(badge=False)}
          <div class="memo">
            <div class="memo__card">
              <p class="memo__name">Sample Co G - Gift Shop</p>
              <p class="memo__verdict memo__verdict--watch">Keep watching</p>
              <div class="memo__scores"><p><b>45</b>Full picture</p><p class="is-grey"><b>50*</b>On paper</p><p class="memo__was">90 before the cap</p></div>
              <div class="flagbox">
                <p class="flagbox__h"><span>Red flags</span><span class="flagbox__n">2 flags</span></p>
                <p class="flagbox__sub">Check each one with the seller before going further.</p>
                <ul>
                  <li><span class="flagbox__ic">⚠</span>The owner's earnings are 57% of sales (over 50%), so the price multiple and the loan cover may be inflated; scores capped at 50</li>
                  <li><span class="flagbox__ic">⚠</span>Only 2 years in business (under 3)</li>
                </ul>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</section>"""


def _sample() -> str:
    return """<section class="band band--ink sample" id="sample" aria-labelledby="sample-h">
  <div class="wrap sample__grid">
    <h2 id="sample-h">Check our math against your spreadsheet.</h2>
    <div class="sample__text">
      <p class="t-lead">Every figure and its formula, for a made-up business, with no email needed. Run your own spreadsheet beside it and compare.</p>
      <p><a class="btn btn--line btn--big" href="/sample">Read the full sample memo</a></p>
    </div>
  </div>
</section>"""


def _price(cfg: Config) -> str:
    free, trial, plans = landing_price(cfg)
    return f"""<section class="section ground-surface cost" id="price" aria-labelledby="price-h">
  <div class="wrap cost__grid">
    <h2 id="price-h">What it costs when we open.</h2>
    <div class="cost__text">
      <p class="cost__lead">{e(free)}</p>
      <p>{e(trial)}</p>
      <p class="cost__plans">{"".join(f'<span>{e(line)}</span>' for line in plans)}</p>
      <p>{e(value_line(cfg))}</p>
      <p>Launch prices may change.</p>
      <p><a class="link" href="{PRICING_PATH}">{SEE_PRICING}</a></p>
    </div>
  </div>
</section>"""


def _panel(title: str, body: str) -> str:
    return f'<details class="panel"><summary>{title}</summary><div class="panel__body">{body}</div></details>'


SCREEN_ON = ("Equanta uses eight numbers and facts from each listing: name, asking price, sales, owner's earnings, "
             "industry, years in business, reason for sale and seller financing. When you click Screen this page, "
             "that tab's text goes to your Equanta site, where Claude, through Anthropic's API, copies out those eight fields.")
SCREEN_OFF = ("Equanta uses eight numbers and facts from each listing: name, asking price, sales, owner's earnings, "
              "industry, years in business, reason for sale and seller financing. When you add a listing through "
              "Claude on your Mac, Claude reads that page under your own Claude account.")


def _data_card() -> str:
    return """<div class="app-frame app-frame--data" data-ui role="img" aria-label="Equanta settings: Your data, with Download everything and Delete all data">
  """ + _bar() + """
  <div class="ui-card">
    <p class="ui-card__h ui-card__h--lg">Your data.</p>
    <div class="ui-row"><div><p class="ui-row__h">Download everything</p><p class="ui-row__p">One file with every saved listing, note, rating and research finding.</p></div><span class="ui-btn">Download everything</span></div>
    <div class="ui-row"><div><p class="ui-row__h ui-row__h--red">Delete all data</p><p class="ui-row__p">Removes every saved listing and its history from your online portfolio. This cannot be undone. Your account stays, and so does the copy on your Mac.</p></div><span class="ui-btn ui-btn--danger">Delete all data</span></div>
  </div>
</div>"""


def _data_panel(screening: bool = True) -> str:
    """The v4.1 data-handling panel, closed, with its text unchanged."""
    data = (f'<div class="panel__cols"><div><p>{SCREEN_ON if screening else SCREEN_OFF}</p>'
            "<ul class=\"fields\"><li>Name, asking price, sales, owner's earnings (SDE)</li>"
            "<li>Industry, years in business, reason for sale, seller financing %</li></ul>"
            "<p>Equanta stores the listing text, your status and your notes. Your listings and notes stay private to you.</p>"
            "<p>Download everything, or delete it all, from Settings. The copy on your Mac stays until you delete it.</p></div>"
            f"<div class=\"panel__card\">{_data_card()}</div></div>")
    return _panel("What happens to your data.", data)


def faq_items(items: tuple[tuple[str, str, bool], ...]) -> str:
    """Questions and answers (the answer is trusted HTML); the open ones show their answer without a click."""
    return "".join(f'<details class="faq__item"{" open" if opened else ""}><summary>{q}</summary>{a}</details>'
                   for q, a, opened in items)


def _faq(f: Figures, screening: bool = True) -> str:
    # true only without the extension; with it, the tab is what Equanta reads
    sees = "Equanta reads the tab you're on when you click." if screening else "Equanta never sees the page itself."
    who = contact_line(chrome().contact, "Questions about Equanta, or who is behind it? Email")  # /about is this page
    qs = (
        ("I've never bought a business. Is this for me?",
         "<p>That is who it's for. Each number says what it means and what to ask next.</p>", True),
        ("The seller's numbers might be padded. What good is a score on them?",
         f"<p>Equanta tests them. It shows what happens if earnings come in {f.cuts} lower, flags profit that looks too high "
         "for the sales, and lists what to check. It can't see the real books. Your accountant can, and the memo says what "
         "to ask for.</p>", True),
        ("Can I trust numbers an AI pulled off a page?",
         "<p>A number only goes in if it appears in the words Claude copied from the listing, and the memo shows those words "
         f"beside it. {sees} The copy check can't tell you whether the seller is honest, so the lower-earnings table covers "
         "that.</p>", False),
        ("Does Equanta find listings for me?",
         "<p>It checks the ones you save, from any listings site you browse.</p>", False),
        ("Is this financial advice? Will a bank accept it?",
         f"<p>It isn't financial advice, {LENDER_LINE.rstrip('.')}, and your lender sets its own terms.</p>", False),
    ) + ((("Who runs Equanta?", f"<p>{who}</p>", False),) if who else ())
    return f"""<section class="section faq" id="faq" aria-labelledby="faq-h">
  <div class="wrap">
    <h2 id="faq-h">Questions</h2>
    <div class="faq__col">
      <div class="faq__list">{faq_items(qs)}</div>
      {_data_panel(screening)}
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
    ask = contact_line(address)
    ask = f'\n          <p class="closing__ask">{ask}</p>' if ask else ""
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
          <p>{LENDER_LINE}</p>
          <p>{NOT_AFFILIATED}</p>{ask}
          <p>{COPYRIGHT}</p>
        </div>
      </div>
    </div>
  </div>
</footer>"""


def _close(*, csrf: str, state: str, error: str, cfg: Config) -> str:
    return f"""<div class="closing__close" id="access">
      <div class="closing__head">
        <h2 id="access-h">Have the memo written before you call the broker.</h2>
        <p class="t-lead">{CLOSE_LEAD}</p>
      </div>
      {_form(key="close", csrf=csrf, state=state, error=error, lines=(e(CLOSE_LINE),), done=landing_done_html(cfg))}
    </div>"""


def _scripts(nonce: str) -> str:
    n = e(nonce)
    menu = f'\n<script type="module" src="{asset_url("mk-usermenu.js")}" nonce="{n}"></script>' if chrome().account else ""
    return (f'<script type="module" src="{asset_url("mk-site.js")}" nonce="{n}"></script>\n'
            f'<script type="module" src="{asset_url("mk-moments.js")}" nonce="{n}"></script>{menu}')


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
                 og_description=og_description, page=page)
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


LOGO_PATH = "/android-chrome-512x512.png"  # the square logo the site already serves at its root (seo.ICON_FILES)


def structured_data(cfg: Config, nonce: str) -> str:
    """The front page's facts for search engines, as JSON-LD: who the site is (Organization) and what it is
    called (WebSite). Only what the site already says: its name, address, logo and support address; no
    ratings, prices or reviews. The address and email come from the settings. It is data, not script, so
    the page's script rule does not block it; it carries the page's nonce all the same, like every tag here."""
    base = cfg.site.base_url
    org = {"@type": "Organization", "name": SITE_NAME, "url": base, "logo": f"{base}{LOGO_PATH}"}
    if cfg.site.contact_email.strip():
        org["email"] = cfg.site.contact_email.strip()
    site = {"@type": "WebSite", "name": SITE_NAME, "url": base}
    text = json.dumps({"@context": "https://schema.org", "@graph": [org, site]}, separators=(",", ":"))
    # "<", ">", "&" and "/" as \u escapes (all still plain JSON): the text can never close the tag
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("/", "\\u002f")
    return f'<script type="application/ld+json" nonce="{e(nonce)}">{text}</script>'


def render(*, csrf: str, nonce: str, state: str = "", error: str = "", analytics: str = "",
           screening: bool = True, where: str = "", cfg: Config | None = None) -> str:
    """The signed-out home page. state "done" shows the thank-you in place of both
    forms; error is shown (escaped) under the email field of the form named by `where`
    ("close" for the one in the footer; anything else shows it under both). `cfg` is the settings
    the sample's figures, the prices and the free week come from (the shipped config.toml when not given).
    `screening` says whether the site has a field reader: it changes only what the page says about reading a tab
    (the data panel and one answer). Everything else words the Mac route, which is true either way."""
    state = "done" if state == "done" else ""
    error = "" if state else error
    hero_error = "" if where == "close" else error
    cfg = cfg or default_config()
    fig = figures(cfg)
    main = f"""<main id="top" class="lp">
{_hero(csrf=csrf, state=state, error=hero_error, cfg=cfg, fig=fig)}
{_pain(fig, cfg)}
{_how(fig)}
{_lender(fig)}
{_verdicts(fig)}
{_sample()}
{_price(cfg)}
{_faq(fig, screening)}
</main>
{structured_data(cfg, nonce)}"""
    return document(nonce=nonce, title=TITLE, description=DESCRIPTION, og_title=OG_TITLE,
                    og_description=OG_DESCRIPTION, page="home", main=main,
                    foot=footer(close=_close(csrf=csrf, state=state, error=error, cfg=cfg)),
                    analytics=analytics)


def notice_page(*, nonce: str, title: str, text: str, links: list[tuple[str, str]], heading: str = "",
                more: tuple[str, str] | None = None, after: str = "") -> str:
    """A short page (an error or a refusal) in the public shell: the same bar and footer as /privacy, a
    heading (the title unless `heading` is given), one plain sentence and the ways out. `links` are (escaped address, words); the first is the
    main button. `more` is an optional closed block (its title, then its text in `like this` code marks);
    `after` is one more plain line under it."""
    buttons = "".join(
        f'<a class="btn{" btn--primary" if i == 0 else " btn--line"}" href="{href}">{e(label)}</a>'
        for i, (href, label) in enumerate(links))
    plain = text.replace("`", "")  # the page description has no markup
    block = ""
    if more:
        paragraphs = "".join(f"<p>{with_code(line)}</p>" for line in more[1].split("\n"))
        block = f'\n      <div class="doc__more">{_panel(e(more[0]), paragraphs)}</div>'
    if after:
        block += f'\n      <p class="doc__after">{with_code(after)}</p>'
    main = f"""<main id="top" class="doc">
  <section class="doc__page" aria-labelledby="notice-h">
    <div class="wrap doc__wrap">
      <h1 id="notice-h">{e(heading or title)}</h1>
      <p class="t-lead">{with_code(text)}</p>
      <p class="doc__actions">{buttons}</p>{block}
    </div>
  </section>
</main>"""
    page = document(nonce=nonce, title=f"{title} · Equanta", description=plain, og_title=f"{title} · Equanta",
                    og_description=plain, page="notice-more" if more else "notice", main=main, foot=footer())
    # the icons, and no search listing for an error page (it has no canonical address of its own)
    page = page.replace(FAVICON_LINK + "\n", "", 1)  # ICON_LINKS has it
    return page.replace("</head>", f'<meta name="robots" content="noindex">\n{ICON_LINKS}\n</head>', 1)
