"""The Pricing page: two plans, a monthly/yearly switch that works without a script, the renewal terms,
the early-access boxes and eight questions.

Public, no sign-in. Prices, allowances, the free week and the notice period come from the settings
([plans] in config.toml) through views/disclosures.py, and the yearly saving is worked out there, so no
number is typed into this page. Display only: no checkout is built and nothing here charges anyone.
"""

from urllib.parse import urlparse

from ...config import Config, Plan
from .common import chrome, contact_line, e, mailto
from .disclosures import D_NEEDS, NO_TRIAL, NEEDS_SHORT, dollars, per_month, save_percent, terms_line, value_line
from .layout import DASHBOARD_PATH, LENDER_LINE, STATEMENT
from .marketing import ACTION, BACK_TO_DASHBOARD, PRICING_PATH, _form, default_config, details_link, document, done_html, faq_items, footer

TITLE = "Equanta · Pricing"
OG_TITLE = "Pricing"
DESCRIPTION = ("Two plans for people buying a small business. {trial} days free, then {gold} {gold_price} a month or {diamond} "
               "{diamond_price} a month (less paid yearly), renewing until you cancel. Card needed to start; cancel any "
               "time in Settings.")
H1 = "Pick how many listings you want to check."
LEAD = ("Both plans include everything: scores, verdicts, memos, the loan check and the lower-earnings table. The "
        "difference is how much you can do each month.")
SUITS = {
    "gold": "Suits a buyer checking a few listings a week.",
    "diamond": "Suits a buyer checking listings most days, or comparing deep dives on several.",
}
RENEWS = "Renews until you cancel."  # right under each price, so the renewal term sits beside it


def both(cfg: Config, haircuts: str) -> tuple[str, ...]:
    """What every plan includes. The site's own address and the lower-earnings cuts come from the settings."""
    site = urlparse(cfg.site.base_url).hostname
    return (
        f"the loan check and the {haircuts}-lower table;",
        "the price compared with industry figures where sourced;",
        "flags and seller questions;",
        f"your ranked list on {site};",
        "status, notes and price-change records;",
        "download or delete everything, any time.",
    )


PLANS = ("gold", "diamond")  # the two plans: the keys of the plan choice and of the cards' links
FORM_KEY = "pricing"  # the one early-access form (its id is access-pricing and its "where" is this word)
SIGNED_IN = "You're signed in. Plans start when charging opens; we'll email you first."
CHOICE_LEGEND = "Plan you're interested in"


def plan_for(cfg: Config, key: str) -> Plan:
    return getattr(cfg.plans, key)


def _under(cfg: Config, plan: Plan, key: str) -> str:
    """What sits under a plan's button: its button (it opens the form with this plan chosen), the one terms line
    with only this plan's price, the short needs line and the screening statement. Signed in, there is no button."""
    if chrome().account:
        return f'<p class="plan__line">{STATEMENT}</p>'
    button = f'<p class="plan__btn"><a class="btn btn--primary btn--big" href="{PRICING_PATH}?plan={key}#early">{ACTION}</a></p>'
    return (button + f'<p class="plan__line">{e(terms_line(cfg, plan))} {details_link("#terms")}</p>'
            f'<p class="plan__line">{e(NEEDS_SHORT)}</p><p class="plan__line plan__line--legal">{STATEMENT}</p>')


def _price(plan: Plan) -> str:
    """Both prices are always in the page. The switch only chooses which one is shown large."""
    return f"""<div class="price">
      <p class="price__m"><b>{dollars(plan.monthly)}</b> <span>a month, or {dollars(plan.yearly)} a year ({per_month(plan)} a month)</span></p>
      <p class="price__y"><b>{dollars(plan.yearly)}</b> <span>a year ({per_month(plan)} a month), or {dollars(plan.monthly)} a month</span></p>
    </div>
    <p class="plan__renew">{RENEWS}</p>"""


def _gold(cfg: Config) -> str:
    g = cfg.plans.gold
    return f"""<article class="plan plan--gold" aria-labelledby="plan-gold-h">
    <h2 id="plan-gold-h">{e(g.name)}</h2>
    <p class="plan__suits">{SUITS["gold"]}</p>
    {_price(g)}
    <p class="plan__each">Each month:</p>
    <ul class="plan__list">
      <li><b>{g.checks} listings checked.</b> A score, a verdict and a memo for each. Re-checking a saved listing counts as one.</li>
      <li><b>{g.deep_dives} deep-dive reports.</b> Claude researches one listing in depth (the market, competitors, risks). Each finding names its source.</li>
      <li><b>{g.ratings} listings rated.</b> Claude rates a listing on how hands-off, how risky and how lasting it is, citing evidence. This fills in its Full picture score.</li>
    </ul>
    {_under(cfg, g, "gold")}
  </article>"""


def _diamond(cfg: Config) -> str:
    d = cfg.plans.diamond
    return f"""<article class="plan plan--diamond on-ink" aria-labelledby="plan-diamond-h">
    <h2 id="plan-diamond-h">{e(d.name)}</h2>
    <p class="plan__suits">{SUITS["diamond"]}</p>
    {_price(d)}
    <p class="plan__each">Each month:</p>
    <ul class="plan__list">
      <li><b>{d.checks} listings checked.</b></li>
      <li><b>{d.deep_dives} deep-dive reports.</b></li>
      <li><b>{d.ratings} listings rated.</b></li>
    </ul>
    {_under(cfg, d, "diamond")}
  </article>"""


def _toggle(cfg: Config) -> str:
    return f"""<fieldset class="bill">
      <legend class="sr-only">Billing period</legend>
      <input class="bill__in" type="radio" name="bill" id="bill-m" value="monthly" checked>
      <label class="bill__opt" for="bill-m">Monthly</label>
      <input class="bill__in" type="radio" name="bill" id="bill-y" value="yearly">
      <label class="bill__opt" for="bill-y">Yearly, save {save_percent(cfg)}%</label>
    </fieldset>"""


def _plans(cfg: Config, contact: str) -> str:
    haircuts = "/".join(f"{c * 100:g}" for c in cfg.stress.haircuts) + "%"
    included = "".join(f"<li>{e(x)}</li>" for x in both(cfg, haircuts))
    ask = contact_line(contact)
    ask = f'\n    <p class="plans__ask">{ask}</p>' if ask else ""
    return f"""<section class="plans" id="plans" aria-labelledby="pricing-h">
  <div class="wrap">
    <div class="plans__head">
      <h1 id="pricing-h">{e(H1)}</h1>
      <div class="plans__intro">
        <p class="t-lead plans__lead">{e(LEAD)}</p>
        <p class="plans__value">{e(value_line(cfg, gold=False))} {e(cfg.plans.gold.name)} covers that many times over.</p>
      </div>
    </div>
    {_toggle(cfg)}
    <div class="plans__grid">
      {_gold(cfg)}
      {_diamond(cfg)}
    </div>
    <p class="plans__free">{e(NO_TRIAL)}</p>
    <div class="both">
      <h2>In both plans</h2>
      <ul>{included}</ul>
    </div>{ask}
  </div>
</section>"""


def _terms(cfg: Config) -> str:
    p = cfg.plans
    return f"""<section class="terms ground-surface" id="terms" aria-labelledby="terms-h">
  <div class="wrap">
    <h2 id="terms-h">What happens after the free week</h2>
    <div class="terms__grid">
      <p class="terms__lead"><b>{p.trial_days} days free. Card needed to start the week. Cancel any time in Settings.</b></p>
      <div class="terms__body">
        <p><b>Renewal.</b> After your {p.trial_days} free days, your plan renews automatically at the price shown, every month on a monthly plan and every year on a yearly plan, until you cancel. We email you at least {p.reminder_days} days before your first charge. Cancel during the free week and you pay nothing.</p>
        <p><b>Yearly plans.</b> You can cancel any time. Your access runs to the end of the year you've paid for. There's no refund for part of a year.</p>
        <p><b>Charging isn't live yet.</b> "{ACTION}" saves your email. One email when Equanta opens.</p>
        <p><b>Who it's for.</b> One person buying for themselves. No team or broker plans.</p>
        <p><b>What you need.</b> {e(D_NEEDS)}</p>
        <p>Launch prices may change. Prices in US dollars. Taxes may apply.</p>
        <p>{STATEMENT} {LENDER_LINE}</p>
      </div>
    </div>
  </div>
</section>"""


def _choice(cfg: Config, choice: str) -> str:
    """Gold or Diamond, as two radios (Gold unless the card's link or the last try said Diamond). Works without a script."""
    opts = "".join(
        f'<input class="choose__in" type="radio" name="plan" id="plan-{k}" value="{k}"{" checked" if k == choice else ""}>'
        f'<label class="choose__opt" for="plan-{k}">{e(plan_for(cfg, k).name)} <span>{dollars(plan_for(cfg, k).monthly)} a month</span></label>'
        for k in PLANS)
    return f'<fieldset class="choose"><legend>{CHOICE_LEGEND}</legend>{opts}</fieldset>'


def _early(cfg: Config, *, csrf: str, state: str, error: str, where: str, choice: str) -> str:
    if chrome().account:
        return f"""<section class="early on-blue" id="early" aria-labelledby="early-h">
  <div class="wrap">
    <h2 id="early-h">Plans start when charging opens</h2>
    <p class="early__signed">{SIGNED_IN}</p>
    <p><a class="btn btn--primary btn--big" href="{DASHBOARD_PATH}">{BACK_TO_DASHBOARD}</a></p>
  </div>
</section>"""
    mine = where == FORM_KEY
    form = _form(key=FORM_KEY, csrf=csrf, state="done" if (mine and state == "done") else "", error=error if mine else "",
                 lines=(f"{e(terms_line(cfg))} {details_link('#terms')}", e(NEEDS_SHORT)), done=done_html(cfg),
                 before=_choice(cfg, choice))
    return f"""<section class="early on-blue" id="early" aria-labelledby="early-h">
  <div class="wrap early__wrap">
    <h2 id="early-h">Get early access</h2>
    <div class="early__box">{form}</div>
  </div>
</section>"""


def _faq(cfg: Config) -> str:
    p = cfg.plans
    contact = chrome().contact
    mail = mailto(contact)
    where = f'<a class="link" href="{mail}">{e(contact)}</a>' if mail else "the contact address"
    qs = (
        ("What counts as a listing checked?",
         "<p>Each time Equanta reads a listing and scores it: a new listing, or a re-check of a saved one to catch price changes.</p>"
         "<p>Opening, sorting and reading your saved memos don't count.</p>", True),
        ("What happens after the free week?",
         "<p>Your plan starts at the price shown and renews every month or every year until you cancel.</p>"
         f"<p>We email you at least {p.reminder_days} days before the first charge. Cancel in the free week and you pay nothing.</p>", True),
        ("How do I cancel?",
         "<p>In Settings, any time. No phone call, no form.</p>"
         "<p>Your plan stays on until the end of the period you've paid for, then stops.</p>", False),
        ("What if I run out before the month ends?",
         "<p>Your saved listings, memos and scores stay open.</p>"
         f"<p>New checks wait until your count resets, or you can move up to {p.diamond.name}.</p>"
         "<p>Unused checks don't carry over.</p>", False),
        ("Can I switch plans?",
         f"<p>Yes, in Settings. Moving up to {p.diamond.name} starts at once, and you pay only the difference for the rest of the period.</p>"
         f"<p>Moving down to {p.gold.name} starts at your next renewal.</p>", False),
        ("Is there a free plan?",
         f'<p>No. Both plans start with {p.trial_days} free days, and you can read a <a class="link" href="/sample">finished sample memo</a> now with no email.</p>', False),
        ("What do I need to use it?",
         f"<p>{e(D_NEEDS)} Claude's plans and prices are set by Anthropic.</p>", False),
        ("Questions about a charge?",
         f"<p>Charged by mistake? Email us within {p.charge_report_days} days of the charge, at {where}.</p>", False),
    )
    return f"""<section class="section faq" id="pricing-faq" aria-labelledby="pricing-faq-h">
  <div class="wrap">
    <h2 id="pricing-faq-h">Questions</h2>
    <div class="faq__list">{faq_items(qs)}</div>
  </div>
</section>"""


def render(*, csrf: str, nonce: str, state: str = "", error: str = "", where: str = "", analytics: str = "",
           contact: str | None = None, cfg: Config | None = None, choice: str = "") -> str:
    """The Pricing page. state "done" shows the thank-you in place of the form; error is shown (escaped) under its
    email field. `choice` is the plan the choice starts on ("gold" unless it names Diamond). `cfg` is the settings
    the plans come from. Signed in, the page has no form and no sign-up button."""
    cfg = cfg or default_config()
    state = "done" if state == "done" else ""
    where = FORM_KEY if where == FORM_KEY else ""
    choice = choice if choice in PLANS else PLANS[0]
    main = f"""<main id="top" class="lp lp--pricing">
{_plans(cfg, chrome().contact if contact is None else contact)}
{_terms(cfg)}
{_early(cfg, csrf=csrf, state=state, error="" if state else error, where=where, choice=choice)}
{_faq(cfg)}
</main>"""
    p = cfg.plans
    description = DESCRIPTION.format(trial=p.trial_days, gold=p.gold.name, gold_price=dollars(p.gold.monthly),
                                     diamond=p.diamond.name, diamond_price=dollars(p.diamond.monthly))
    return document(nonce=nonce, title=TITLE, description=description, og_title=OG_TITLE,
                    og_description=description, page="pricing", main=main, foot=footer(contact=contact),
                    analytics=analytics)
