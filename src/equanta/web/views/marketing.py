"""The signed-out front page: the outcome first, then how it works, the loan check, the verdicts, the
comparison with a spreadsheet, the price, the proof and the questions.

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

from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path

from ...config import Config, load_config
from ...haircut import haircut_table
from ...ratings import RATED_FACTORS
from ...report import DISCLAIMER, money, ratio
from ...scoring import industry_for, industry_name
from ...stress import stress_sentence
from ...verdict import verdict
from .common import chrome, e, verdict_key, with_code
from .disclosures import D_LIST, D_NEEDS, d_plan, dollars, price_line, short_terms, thanks_line, value_line
from .layout import (COPYRIGHT, DASHBOARD_PATH, LENDER_LINE, MARK, NOT_AFFILIATED, STATEMENT, account_menu,
                     footer_links, sheet_sign_out, sheet_usage)
from .seo import ICON_LINKS

REPO_CONFIG = Path(__file__).resolve().parents[4] / "config.toml"  # the page's figures come from the shipped settings

DASHBOARD = "Dashboard"  # the signed-in front page's name in the app bar, as on the app's own pages

H1 = "Spot the businesses worth a call."
PILL = "Early access · For people buying their first business"
LEAD = ("Save a business for sale you're eyeing, from any site you browse. Equanta checks the price, takes off the pay "
        "of someone to run it, adds the loan payments and tests lower earnings. You get a score, a plain verdict and "
        "questions for the seller.")
SECONDARY = "See a finished memo"
SECONDARY_NOTE = "Made-up business. No email needed."
HERO_CAPTION = "Made-up example. Even the top of this list gets \"Keep watching\". A high rank isn't a green light."
BAR_BADGE = "Made-up example"

OG_TITLE = H1.rstrip(".")  # the headline, without its full stop, is the share title
TITLE = f"Equanta · {OG_TITLE}"
DESCRIPTION = ("Save the businesses for sale you're eyeing. Equanta checks the price and the loan payments, tests lower "
               "earnings, sorts your list and flags what to ask the seller. Screening only, not financial advice.")
OG_DESCRIPTION = ("A score, a plain verdict and seller questions for each listing you save. At launch: {trial} days free, "
                  "then from {from_price} a month, renewing until you cancel. Card needed; cancel any time in Settings. "
                  "We email you at least {reminder} days before any charge.")

ACTION = "Get early access"
DONE_HEAD = "You're on the list."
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

SHEET_PAGES = ("home", "pricing")  # the pages that load mk-landing.css


def _head(*, nonce: str, title: str, description: str, og_title: str, og_description: str, page: str = "") -> str:
    n = e(nonce)
    menu_css = '<link rel="stylesheet" href="/static/mk-usermenu.css">\n' if chrome().account else ""
    landing_css = '<link rel="stylesheet" href="/static/mk-landing.css">\n' if page in SHEET_PAGES else ""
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
{landing_css}{menu_css}<script nonce="{n}">{BOOT}</script>
<link rel="modulepreload" href="/static/mk-moments.js" nonce="{n}">
<link rel="modulepreload" href="/static/mk-moment-lib.js" nonce="{n}">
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
    # the button jumps to the form that carries the disclosures: the hero's, or Gold's box on /pricing
    action = {"home": "#access-hero", "pricing": "#access-gold"}.get(page, "/#access-hero")
    hook = " data-access-link" if page == "home" else ""
    return f"""<header class="nav nav--centre">
  <div class="wrap nav__bar">
    <a class="skip-link" href="#top">Skip to content</a>
    <a class="nav__logo" href="/" aria-label="Equanta, home">{MARK}<span>Equanta</span></a>
    <nav class="nav__links" id="menu" aria-label="Main">
      {links}
      <a class="nav__link nav__sheet-only" href="/signin">Sign in</a>
      <a class="btn btn--primary nav__sheet-cta" href="{action}"{hook}>{ACTION}</a>
    </nav>
    <div class="nav__actions">
      <a class="nav__link nav__signin" href="/signin">Sign in</a>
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
    breakeven: str  # the lowest earnings that still cover the payments
    stress: str  # the cushion sentence the product prints
    cut: str  # the what-if cut, "20%"
    cut_dscr: str  # cover after that cut
    cuts: str  # every configured cut, "10, 20 or 30%"
    labels: tuple[str, str, str]  # the verdict cut-offs: Strong on paper, Worth a call, Keep watching
    min_rated: str  # buyer factors a saved listing needs rated for Strong on paper
    factors: str  # how many buyer factors there are
    prime: str
    prime_date: str
    unrated: str
    paper: str  # the sample's On paper score, whole number
    full: str  # its Full picture score
    verdict: str  # its verdict label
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
        debt_service=money(m.total_debt_service), dscr=ratio(m.dscr),
        rate=f"{m.annual_rate:.2%}", down=f"{a.down_payment:.0%}", term=f"{a.term_years:g}",
        threshold=f"{a.dscr_threshold:g}",
        cushion=f"{m.sde_cushion:.0%}", shortfall=money(s.listing.sde - m.breakeven_sde), breakeven=money(m.breakeven_sde),
        stress=stress_sentence(m, cfg) or "", cut=f"{cut.cut:.0%}", cut_dscr=ratio(cut.dscr),
        cuts=_pct_list(cfg.stress.haircuts),
        labels=(f"{cfg.verdict.move_at:g}", f"{cfg.verdict.call_at:g}", f"{cfg.verdict.watch_at:g}"),
        min_rated=str(cfg.verdict.min_rated_to_rush), factors=str(len(RATED_FACTORS)),
        prime=f"{cfg.loan_rate.prime_rate:.2%}", prime_date=f"{when.day} {when:%b %Y}",
        unrated=f"{cfg.factors.unrated_score:g}", paper=whole(s.result.total), full=whole(s.full_total),
        verdict=v.label, benchmark=benchmark)


def _form(*, key: str, csrf: str, state: str, error: str, lines: tuple[str, ...] = (), secondary: str = "",
          done: str = "") -> str:
    """An early-access form. key names this copy ("hero", "close", "gold"...) so ids stay unique.
    `lines` are the disclosures that sit right under the button, each its own paragraph, before the privacy
    note. `secondary` is a second action shown beside the button (the hero's sample memo). `done` is the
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
    said = "".join(f'<p class="access__line">{e(line)}</p>' for line in lines)
    return f"""<form class="access" id="access-{key}" method="post" action="/early-access" novalidate data-access>
  <input type="hidden" name="csrf" value="{e(csrf)}">
  <input type="hidden" name="where" value="{key}">
  <div class="access__hp" aria-hidden="true"><label for="company-{key}">Company</label><input id="company-{key}" name="company" type="text" tabindex="-1" autocomplete="off"></div>
  <div class="field">
    <label class="field__label" for="{fid}">Email</label>
    {field}
    <p class="field__error" id="{fid}-error" data-field-error>{e(error)}</p>
  </div>
  {said}
  <p class="access__note" id="{fid}-note">{FORM_NOTE} <a class="link" href="/privacy">Privacy</a></p>
</form>"""


def done_html(cfg: Config) -> str:
    """The thank-you inside a landing-page form: the list, the free week, what is needed, and the sample memo."""
    return (f'<p class="access__done-h">{DONE_HEAD}</p><p>{e(thanks_line(cfg))}</p>'
            f'<p>Meanwhile, <a class="link" href="/sample">read the sample memo</a>.</p>')


def landing_lines(cfg: Config, *, needs: bool = True) -> tuple[str, ...]:
    """D-LIST, D-PLAN (landing wording) and D-NEEDS, in that order: what goes under every landing early-access button."""
    return (D_LIST, d_plan(cfg, landing=True)) + ((D_NEEDS,) if needs else ())


# ---------------------------------------------------------------- product views drawn as HTML

def _bar(extra: str = "") -> str:
    """An app bar like the signed-in pages': the mark, the words, the made-up badge."""
    return (f'<div class="ui-bar"><span class="ui-bar__brand">{MARK}Equanta</span>'
            f'<span class="ui-bar__nav"><span>{DASHBOARD if chrome().account else "Home"}</span><span class="is-on">Portfolio</span><span>Settings</span></span>'
            f'{extra}<span class="ui-badge">{BAR_BADGE}</span></div>')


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
          <p class="ui-worth__note">Lenders set their own bar; SBA's guide (SOP 50 10 8.1) uses {f.threshold}.</p>
        </div>
      </div>
    </div>
  </div>
</div>"""


def _hero(*, csrf: str, state: str, error: str, cfg: Config, fig: Figures) -> str:
    secondary = (f'<div class="access__cell"><a class="btn btn--line access__btn" href="/sample">{SECONDARY}</a>'
                 f'<small>{SECONDARY_NOTE}</small></div>')
    form = _form(key="hero", csrf=csrf, state=state, error=error, lines=landing_lines(cfg), secondary=secondary,
                 done=done_html(cfg))
    return f"""<section class="hero" id="hero" data-enter aria-labelledby="hero-h">
  <div class="wrap hero__grid">
    <div class="hero__c">
      <p class="pill">{PILL}</p>
      <h1 id="hero-h">{e(H1)}</h1>
      <p class="hero__statement">{STATEMENT}</p>
      <p class="hero__lead">{e(LEAD)}</p>
      <div class="hero__form">{form}</div>
    </div>
    <div class="hero__visual">
      {_hero_window(fig)}
      <p class="hero__cap">{e(HERO_CAPTION)}</p>
    </div>
  </div>
</section>"""


# three line icons (Lucide style, ISC), one per step
_ICONS = {
    "save": '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
    "rank": ('<path d="M10 6h11"/><path d="M10 12h11"/><path d="M10 18h11"/><path d="M4 6h1v4"/><path d="M4 10h2"/>'
             '<path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>'),
    "ask": '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
}


def _icon(name: str) -> str:
    return (f'<svg class="how__icon" viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" '
            f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{_ICONS[name]}</svg>')


def _how() -> str:
    steps = (
        ("save", "Save a listing.",
         ("Found one on BizBuySell or any other listings site? Ask Claude on your Mac to save it.",
          "Each number Claude saves must appear in the listing words it copied, or Equanta refuses it."),
         "Not affiliated with BizBuySell."),
        ("rank", "Get a verdict.",
         ("A score out of 100 and one of four plain verdicts, from \"Strong on paper\" to \"Likely a pass\".",
          "Your listings line up with the highest score on top."), ""),
        ("ask", "Know what to ask.",
         ("A one-page memo flags what to check and lists questions for the seller, before you sign an NDA.",), ""),
    )
    items = "".join(
        f'<li class="how__step how__step--{key}">{_icon(key)}<h3>{h}</h3>' + "".join(f"<p>{t}</p>" for t in texts)
        + (f'<p class="how__small">{small}</p>' if small else "") + "</li>"
        for key, h, texts, small in steps)
    return f"""<section class="band band--ink" id="how" aria-labelledby="how-h">
  <div class="wrap">
    <h2 id="how-h">Three steps. Your first answer is waiting at the end.</h2>
    <ol class="how">{items}</ol>
    <ul class="how__more">
      <li>Track each listing with your own status and notes.</li>
      <li>Ask Claude to re-check a saved link, and Equanta records Price down, Price up or Changed.</li>
      <li>Ask for a deep dive, and each finding names its source. Figures found outside the listing are labelled reported, derived, estimate or benchmark.</li>
    </ul>
  </div>
</section>"""


def _lender(f: Figures) -> str:
    rows = (
        ("What the seller says the owner earns a year", f.sde, "",
         "Listings call it \"Cash Flow\" or SDE; it's before tax and loan payments."),
        ("After paying someone to run it", f.cash_flow, "", ""),
        ("Yearly loan payments", f.debt_service, "", "Equanta's estimate."),
        ("Times that profit pays the yearly loan payments", f.dscr, "×",
         "Equanta's estimate. A lender works out its own figure from the real books."),
        ("If earnings are " + f.cut + " lower", f.cut_dscr, "×", "Below 1.0 on these assumptions."),
        (f"How far earnings can fall before that number drops under {f.threshold}", f.cushion, "", f"({f.shortfall})"),
    )
    classes = ("", "", "", " numline__row--key", " numline__row--red", " numline__row--end")
    items = "".join(
        f'<li class="numline__row{cls}"><span class="numline__k">{k}</span> '
        f'<span class="numline__v">{v}{unit}</span>' + (f'<small class="numline__s">{s}</small>' if s else "") + "</li>"
        for (k, v, unit, s), cls in zip(rows, classes))
    return f"""<section class="section" id="lender" aria-labelledby="lender-h">
  <div class="wrap">
    <h2 id="lender-h">The listing says one thing. <span class="muted">The lender will see another.</span></h2>
    <div class="grid split">
      <div class="split__text">
        <p class="lender__lead">A business can look great until someone has to run it and a loan has to be paid. Here is one made-up plumbing business, checked.</p>
        <div class="assume">
          <h3>Equanta's assumptions</h3>
          <ul>
            <li>{f.manager} a year for someone to run it.</li>
            <li>{f.down} down, a {f.term}-year loan at {f.rate}. That is today's prime rate plus the highest margin allowed on this size of SBA 7(a) loan; your lender's rate may differ.</li>
            <li>Each assumption is listed in Settings, with its source or marked as an assumption.</li>
          </ul>
        </div>
      </div>
      <div class="split__visual lender__visual">
        <ol class="numline" data-numline>{items}</ol>
        <p class="lender__cap">Made-up example. {STATEMENT} Not affiliated with the SBA.</p>
      </div>
    </div>
    <div class="lender__notes">
      <p><b>Why {f.threshold}?</b> For an SBA 7(a) loan to buy a business, the SBA's rulebook (SOP 50 10 8.1) asks for at least {f.threshold}. Your lender sets its own bar. Below {f.threshold} on Equanta's estimate, the memo raises a red flag.</p>
      <p><b>More checks on every memo.</b> A table shows the same numbers if earnings come in {f.cuts} lower. A flag goes up when the profit looks too high for the sales, because it may be overstated.</p>
      <p><b>Notes, not scores.</b> If the seller lends you part of the price, Equanta adds those payments too, and notes the bank loan on its own. Each memo also notes how the deal compares with SBA 7(a) rules, such as the 10% minimum down payment. These notes never change the score.</p>
    </div>
  </div>
</section>"""


def _verdicts(f: Figures) -> str:
    labels = (
        ("Strong on paper.", "Strong on every count we check, including your own ratings.", ""),
        ("Worth a call.", "Promising, with a few things to check first.", " vlabel--call"),
        ("Keep watching.", "Mixed. Wait for more facts or a lower price.", ""),
        ("Likely a pass.", "Weak numbers or serious red flags.", ""),
    )
    rows = "".join(f'<li class="vlabel{cls}"><span class="vlabel__w">{w}</span> <span class="vlabel__d">{d}</span></li>'
                   for w, d, cls in labels)
    return f"""<section class="section ground-surface" id="verdicts" aria-labelledby="verdicts-h">
  <div class="wrap">
    <h2 id="verdicts-h">Some deals don't add up. <span class="muted">Equanta says so.</span></h2>
    <p class="verdicts__body t-lead">Every listing gets the same first pass on its own numbers: the price against the earnings, the loan payments, and earnings that look too good. Then one plain verdict sorts it. You decide what earns a call.</p>
    <ul class="vlabels mo-lt__type" data-moment="liquid-type" data-moment-opts='{{"strength": 0.8}}'>{rows}</ul>
    <div class="grid cols2 vfoot">
      <p class="cols2__a">This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, we flag anything over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 and shows the 90 it would have had. First thing to ask the seller for: the tax returns.</p>
      <div class="cols2__b vfoot__act">
        <a class="btn btn--line btn--big" href="/sample">Read the full sample memo</a>
        <p>Every figure and its formula. Made-up business, no email needed.</p>
      </div>
    </div>
    <div class="lit memo-frame">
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
              <p class="glance__row"><span class="glance__ic">!</span>{e(f.stress)}</p>
            </div>
            <div class="flagbox flagbox--none">
              <p class="flagbox__h"><span>Red flags</span></p>
              <p class="flagbox__sub">No red flags found by screening.</p>
            </div>
          </div>
        </div>
      </div>
    </div>
    <p class="vnote">Labels sort listings. They don't tell you to buy.</p>
    <p class="vnote vnote--legal">{e(DISCLAIMER)}</p>
  </div>
</section>"""


COMPARE = (
    ("Take off someone's pay to run it, add the loan", "Rebuild the sheet for each listing", "Done the same way on every listing"),
    ("Earnings 10, 20, 30% lower", "Copy the sheet, change the cell", "A table on every memo"),
    ("Is the price high for this trade?", "Look up a benchmark", "Compared with a sourced industry figure where we have one"),
    ("Where did that number come from?", "Scroll back through the listing", "The listing's own words sit beside it"),
    ("Which one is ahead so far?", "Sort it yourself", "One list, highest score on top"),
    ("What do I ask the seller?", "Write it yourself", "Flags and questions in the memo"),
)


def _compare() -> str:
    rows = "".join(f'<tr><th scope="row">{job}</th><td data-label="By hand">{hand}</td><td data-label="With Equanta">{us}</td></tr>'
                   for job, hand, us in COMPARE)
    return f"""<section class="section" id="compare" aria-labelledby="compare-h">
  <div class="wrap">
    <h2 id="compare-h">You can do all this in a spreadsheet. <span class="muted">For every listing.</span></h2>
    <table class="cmp">
      <caption class="sr-only">The same jobs done by hand and with Equanta</caption>
      <thead><tr><th scope="col">The job</th><th scope="col">By hand</th><th scope="col">With Equanta</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <p class="cmp__after">The maths is the same as your spreadsheet. <a class="link" href="/sample">The sample memo</a> shows every formula, so check ours against yours.</p>
  </div>
</section>"""


def _cta(cfg: Config) -> str:
    n = cfg.plans.trial_days
    steps = (
        ("Today:", "leave your email. No card, no charge."),
        ("When Equanta opens:", f"one email with a link to start your {n} free days. A card is needed to start them."),
        ("After the free week:", f"your plan renews at the price shown until you cancel in Settings. We email you at least {cfg.plans.reminder_days} days before the first charge."),
    )
    items = "".join(f"<li><b>{h}</b> {t}</li>" for h, t in steps)
    said = "".join(f'<p class="cta__line">{e(x)}</p>' for x in landing_lines(cfg))
    return f"""<section class="cta on-blue" id="cta" aria-labelledby="cta-h">
  <div class="wrap cta__grid">
    <div class="cta__main">
      <h2 id="cta-h">Get a memo like this for the listings you're eyeing.</h2>
      <p class="cta__value">{e(value_line(cfg))}</p>
      <p class="cta__price">{e(price_line(cfg))}</p>
      <p class="cta__btns"><a class="btn btn--primary btn--big" href="#access-hero" data-access-link>{ACTION}</a> <a class="link" href="{PRICING_PATH}">{SEE_PRICING}</a></p>
      {said}
    </div>
    <div class="cta__next">
      <h3>What happens next</h3>
      <ol class="cta__steps">{items}</ol>
      <p class="cta__legal">{STATEMENT} {LENDER_LINE}</p>
    </div>
  </div>
</section>"""


def _sc_rows(rows: tuple[tuple[str, str, str, str, str], ...]) -> str:
    return "".join(
        f'<tr><th scope="row">{part}<span class="sc__why">{why}</span></th><td>{w}</td><td>{s}</td><td>{p}</td></tr>'
        for part, w, s, p, why in rows
    )


def _panel(title: str, body: str) -> str:
    return f'<details class="panel"><summary>{title}</summary><div class="panel__body">{body}</div></details>'


def _score_tables(f: Figures, s) -> str:
    """The two score tables, built from the sample's real result (s is sample.Sample), not typed in."""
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
    return f"""<div class="scores">
  <div class="scores__item">
    <p class="t-lead"><b>On paper</b> scores a listing on its own numbers: price, cash return, whether earnings cover the loan, red flags and missing data. You see each part, its weight and the points it adds.</p>
    <div class="app-frame app-frame--sc" data-ui role="img" aria-label="Why this score, On paper: {f.paper} from five parts">
      {bar}
      <div class="sc-wrap">
        <p class="sc__title">On paper: the listing's own numbers</p>
        <table class="sc"><thead><tr><th>Part</th><th>Weight</th><th>Part score</th><th>Points</th></tr></thead>
        <tbody>{paper}</tbody><tfoot><tr><th scope="row">On paper</th><td></td><td></td><td>{whole(s.result.total)}</td></tr></tfoot></table>
      </div>
    </div>
  </div>
  <div class="scores__item">
    <p class="t-lead"><b>Full picture</b> adds what matters if you won't run it yourself: how hands-off it is, how risky, whether sales will last, whether the claims hold up. These ratings come from Claude when you ask, each citing a source. They are judgement, not maths. Until you ask, each counts as a cautious {f.unrated}.</p>
    <div class="app-frame app-frame--sc" data-ui role="img" aria-label="Why this score, Full picture: {f.full} from On paper and five buyer factors">
      {bar}
      <div class="sc-wrap">
        <p class="sc__title">Full picture: On paper plus how the business fits a hands-off, low-risk buyer</p>
        <table class="sc"><thead><tr><th>Part</th><th>Weight</th><th>Rating</th><th>Points</th></tr></thead>
        <tbody>{full}</tbody><tfoot><tr><th scope="row">Full picture</th><td></td><td></td><td>{s.full_total:.2f}</td></tr></tfoot></table>
      </div>
    </div>
  </div>
</div>"""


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


def _math(f: Figures, s, screening: bool = True) -> str:
    quote = (
        "<p>A number Claude saves must appear in a quote copied from the listing, or Equanta refuses it.</p>"
        "<p>That proves the number was copied right, not that the seller's number is true. The \"earnings "
        f"{f.cut} lower\" test and your accountant are for that.</p>"
        "<p>Figures found outside the listing are labelled reported, derived, estimate or benchmark, with their source.</p>")
    strong, call, watch = f.labels
    rules = (
        ("Strong on paper:", f"{strong} or more, no missing, doubtful or capped numbers, the stated earnings pay the loan "
                             f"payments at least {f.threshold} times, and at least {f.min_rated} of the {f.factors} buyer factors rated."),
        ("Worth a call:", f"{call} or more, no missing, doubtful or capped numbers."),
        ("Keep watching:", f"{watch} or more."),
        ("Likely a pass:", f"below {watch}."),
    )
    rule_items = "".join(f"<li><b>{h}</b> {t}</li>" for h, t in rules)
    score = (
        "<p class=\"panel__def\">Earnings cover the payments (DSCR) = what's left after paying someone to run it ÷ yearly loan payments.</p>"
        + _score_tables(f, s)
        + "<h3>What each verdict needs</h3>"
        "<p>The score is Full picture once a listing is saved; otherwise it is On paper.</p>"
        f'<ul class="rules">{rule_items}</ul><p>These cut-offs are our defaults.</p>'
        f'<p class="panel__stress">{e(f.stress)}</p>')
    formulas = (
        '<p class="proof__formulas"><b>The main formulas</b></p>'
        "<ul class=\"fields\">"
        "<li>Price against earnings: multiple = price ÷ SDE</li>"
        "<li>Earnings against the loan: DSCR = (SDE − manager's pay) ÷ (bank + seller-note payments)</li>"
        "<li>A loan's payment: payment = L × r ÷ (1 − (1 + r)^−n)</li></ul>"
        "<p>L is the loan, r the monthly rate and n the number of monthly payments.</p>"
        f"<p><b>The bank rate is dated.</b> It shows when prime was last checked ({f.prime}, {f.prime_date}), and every memo "
        "repeats that date. The other assumptions are listed on the Settings page; sourced ones name the source, the rest "
        "are marked as assumptions.</p>")
    data = (f'<div class="panel__cols"><div><p>{SCREEN_ON if screening else SCREEN_OFF}</p>'
            "<ul class=\"fields\"><li>Name, asking price, sales, owner's earnings (SDE)</li>"
            "<li>Industry, years in business, reason for sale, seller financing %</li></ul>"
            "<p>Equanta stores the listing text, your status and your notes. Your listings and notes stay private to you.</p>"
            "<p>Download everything, or delete it all, from Settings. The copy on your Mac stays until you delete it.</p></div>"
            f"<div class=\"panel__card\">{_data_card()}</div></div>")
    panels = "".join((
        _panel("Every number has its quote.", quote),
        _panel("How the score adds up, and what each verdict needs.", score),
        _panel("The formulas and the dated rate.", formulas),
        _panel("What happens to your data.", data)))
    return f"""<section class="section ground-surface" id="math" aria-labelledby="math-h">
  <div class="wrap">
    <h2 id="math-h">Check our work. <span class="muted">Every point is shown.</span></h2>
    <p class="t-lead math__lead">Listing numbers trace back to the listing's own words; outside figures are labelled reported or estimate. Every score shows its parts. Open a panel to see the method.</p>
    <div class="panels">{panels}</div>
    <div class="unknowns">
      <h3>What this can't tell you</h3>
      <ul>
        <li>It reads the listing, not the seller's books. Your accountant reads the books.</li>
        <li>It doesn't search for listings. It checks the ones you save.</li>
        <li>It isn't a loan decision. {LENDER_LINE} Your lender decides.</li>
      </ul>
    </div>
  </div>
</section>"""


def faq_items(items: tuple[tuple[str, str, bool], ...]) -> str:
    """Questions and answers (the answer is trusted HTML); the open ones show their answer without a click."""
    return "".join(f'<details class="faq__item"{" open" if opened else ""}><summary>{q}</summary>{a}</details>'
                   for q, a, opened in items)


def _faq(f: Figures, cfg: Config, screening: bool = True) -> str:
    g, d = cfg.plans.gold, cfg.plans.diamond
    # true only without the extension; with it, the tab is what Equanta reads
    sees = "Equanta reads the tab you're on when you click," if screening else "Equanta can't see the page itself,"
    qs = (
        ("I've never bought a business. Is this for me?",
         "<p>Yes. It's built for first-time buyers. Numbers come with plain words for what they mean and what to ask next.</p>", True),
        ("What do I need?",
         f"<p>{e(D_NEEDS)}</p><p>You save listings by asking Claude, from any listings site you browse.</p>", True),
        ("The seller's numbers might be padded. What good is a score on them?",
         f"<p>That's why Equanta tests them. It shows what happens if earnings come in {f.cuts} lower, flags earnings that look too "
         "high, and lists what to check.</p><p>It can't see the real books. Your accountant can, and the memo tells you what to ask for.</p>", True),
        ("What does it cost?",
         f"<p>{g.name} is {dollars(g.monthly)} a month or {dollars(g.yearly)} a year. {d.name} is {dollars(d.monthly)} a month or "
         f"{dollars(d.yearly)} a year.</p><p>{e(d_plan(cfg, landing=True))}</p>"
         f'<p>Launch prices may change. <a class="link" href="{PRICING_PATH}">{SEE_PRICING}</a>.</p>', False),
        ("Why not just use my own spreadsheet?",
         "<p>You can, and you should compare. The sample memo shows every figure with its formula, so check ours against yours. "
         "What Equanta adds: the same maths for your fortieth listing as your first, numbers tied to quotes from the listing, "
         "one ranked list, a memo you didn't have to write, and a record of price changes when you re-check.</p>", False),
        ("Does Equanta find listings for me?",
         "<p>No. Equanta doesn't search for listings. Save listings from the sites you already browse, and it scores and ranks the ones you save.</p>", False),
        ("Can I trust numbers an AI pulled off a page?",
         "<p>Each number Claude saves must appear in a quote it copied from the listing, or Equanta refuses it, so you can read the source "
         "line beside every figure. That proves the number was copied right, not that the seller's number is true. A figure found outside "
         "the listing is shown as a labelled outside source. The maths is fixed code, not AI: the same saved numbers always give the same "
         f"On paper score. {sees} so check anything important against the listing.</p>", False),
        ("Is this financial advice? Will a bank accept it?",
         f"<p>No. It is not financial advice, and a bank won't treat it as underwriting. It helps you pick which listings deserve your "
         f"time. Your lender, accountant and lawyer decide the rest. {LENDER_LINE}</p>", False),
    )
    return f"""<section class="section faq" id="faq" aria-labelledby="faq-h">
  <div class="wrap">
    <h2 id="faq-h">Questions</h2>
    <div class="faq__list">{faq_items(qs)}</div>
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
          <p>{LENDER_LINE}</p>
          <p>{NOT_AFFILIATED}</p>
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
        <p class="t-lead">Get early access. Your free week can start when Equanta opens.</p>
      </div>
      {_form(key="close", csrf=csrf, state=state, error=error, lines=landing_lines(cfg), done=done_html(cfg))}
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
    from .sample import build  # sample.py imports this module, so only when the page is drawn
    sample = build(cfg)
    main = f"""<main id="top" class="lp">
{_hero(csrf=csrf, state=state, error=hero_error, cfg=cfg, fig=fig)}
{_how()}
{_lender(fig)}
{_verdicts(fig)}
{_compare()}
{_cta(cfg)}
{_math(fig, sample, screening)}
{_faq(fig, cfg, screening)}
</main>"""
    og = OG_DESCRIPTION.format(trial=cfg.plans.trial_days, from_price=dollars(cfg.plans.gold.monthly),
                               reminder=cfg.plans.reminder_days)
    description = f"{DESCRIPTION} {short_terms(cfg)}"
    return document(nonce=nonce, title=TITLE, description=description, og_title=OG_TITLE,
                    og_description=og, page="home", main=main,
                    foot=footer(close=_close(csrf=csrf, state=state, error=error, cfg=cfg)),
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
