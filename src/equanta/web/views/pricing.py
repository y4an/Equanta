"""The Pricing page: two plans, a monthly/yearly switch that works without a script, the renewal terms,
the early-access boxes and eight questions.

Public, no sign-in. Prices, allowances, the free week and the notice period come from the settings
([plans] in config.toml) through views/disclosures.py, and the "Save 33%" is worked out there, so no
number is typed into this page. Display only: no checkout is built and nothing here charges anyone.
"""

from urllib.parse import urlparse

from ...config import Config, Plan
from .common import chrome, e, mailto
from .disclosures import D_LIST, D_NEEDS, d_plan, dollars, per_month, save_percent, value_line
from .layout import LENDER_LINE, STATEMENT
from .marketing import ACTION, _form, default_config, document, faq_items, footer

TITLE = "Equanta · Pricing"
OG_TITLE = "Pricing"
DESCRIPTION = ("Two plans for people buying a small business. {trial} days free, then {gold} {gold_price} a month or {diamond} "
               "{diamond_price} a month (less paid yearly), renewing until you cancel. Card needed to start; cancel any "
               "time in Settings.")
PILL = "Launch prices"
H1 = "Pick how many listings you want to check."
LEAD = ("Both plans include everything: scores, verdicts, memos, the loan check and the lower-earnings table. The "
        "difference is how much you can do each month.")
SUITS = {
    "gold": "Suits a buyer checking a few listings a week.",
    "diamond": "Suits a buyer checking listings most days, or comparing deep dives on several.",
}
BADGE = "More reports"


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


PLANS = ("gold", "diamond")  # the keys of the two early-access boxes and their form ids


def plan_for(cfg: Config, key: str) -> Plan:
    return getattr(cfg.plans, key)


def _lines(cfg: Config, plan: Plan) -> str:
    """D-LIST, D-PLAN (the plan's own prices) and D-NEEDS: what sits under a plan's button."""
    return "".join(f'<p class="plan__line">{e(x)}</p>' for x in (D_LIST, d_plan(cfg, plan), D_NEEDS))


def _price(plan: Plan) -> str:
    """Both prices are always in the page. The switch only chooses which one is shown large."""
    return f"""<div class="price">
      <p class="price__m"><b>{dollars(plan.monthly)}</b> <span>a month, or {dollars(plan.yearly)} a year ({per_month(plan)} a month)</span></p>
      <p class="price__y"><b>{dollars(plan.yearly)}</b> <span>a year ({per_month(plan)} a month), or {dollars(plan.monthly)} a month</span></p>
    </div>"""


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
    <p class="plan__btn"><a class="btn btn--primary btn--big" href="#access-gold">{ACTION}</a></p>
    {_lines(cfg, g)}
  </article>"""


def _diamond(cfg: Config) -> str:
    d = cfg.plans.diamond
    return f"""<article class="plan plan--diamond on-ink" aria-labelledby="plan-diamond-h">
    <h2 id="plan-diamond-h">{e(d.name)} <span class="plan__badge">{BADGE}</span></h2>
    <p class="plan__suits">{SUITS["diamond"]}</p>
    {_price(d)}
    <p class="plan__each">Each month:</p>
    <p class="plan__big"><b>{d.checks} listings checked</b> · <b>{d.deep_dives} deep-dive reports</b> · <b>{d.ratings} listings rated</b></p>
    <p class="plan__btn"><a class="btn btn--primary btn--big" href="#access-diamond">{ACTION}</a></p>
    {_lines(cfg, d)}
  </article>"""


def _toggle(cfg: Config) -> str:
    return f"""<fieldset class="bill">
      <legend class="sr-only">Billing period</legend>
      <input class="bill__in" type="radio" name="bill" id="bill-m" value="monthly" checked>
      <label class="bill__opt" for="bill-m">Monthly</label>
      <input class="bill__in" type="radio" name="bill" id="bill-y" value="yearly">
      <label class="bill__opt" for="bill-y">Yearly <span class="bill__chip">Save {save_percent(cfg)}%</span></label>
    </fieldset>"""


def _plans(cfg: Config) -> str:
    haircuts = "/".join(f"{c * 100:g}" for c in cfg.stress.haircuts) + "%"
    included = "".join(f"<li>{e(x)}</li>" for x in both(cfg, haircuts))
    return f"""<section class="plans" id="plans" aria-labelledby="pricing-h">
  <div class="wrap">
    <p class="pill">{PILL}</p>
    <h1 id="pricing-h">{e(H1)}</h1>
    <p class="t-lead plans__lead">{e(LEAD)}</p>
    <p class="plans__value">{e(value_line(cfg, gold=False))} {e(cfg.plans.gold.name)} covers that many times over.</p>
    {_toggle(cfg)}
    <div class="plans__grid">
      {_gold(cfg)}
      {_diamond(cfg)}
    </div>
    <div class="both">
      <h2>In both plans</h2>
      <ul>{included}</ul>
    </div>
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
        <p><b>Charging isn't live yet.</b> "{ACTION}" saves your email. Joining the list isn't a trial: no card, no charge. One email when Equanta opens.</p>
        <p><b>Who it's for.</b> One person buying for themselves. No team or broker plans.</p>
        <p><b>What you need.</b> {e(D_NEEDS)}</p>
        <p>Launch prices may change. Prices in US dollars. Taxes may apply.</p>
        <p>{STATEMENT} {LENDER_LINE}</p>
      </div>
    </div>
  </div>
</section>"""


def _box(cfg: Config, key: str, *, csrf: str, state: str, error: str, where: str) -> str:
    plan = plan_for(cfg, key)
    p = cfg.plans
    mine = where == key
    after = (f"When Equanta opens, you can start {p.trial_days} free days on this plan. After that, {dollars(plan.monthly)} a "
             f"month (or {dollars(plan.yearly)} a year), renewing until you cancel. Card needed to start the week. Cancel any "
             f"time in Settings; we email you at least {p.reminder_days} days before your first charge.")
    done = (f'<p class="access__done-h">You\'re on the list for {e(plan.name)}.</p><p>One email when Equanta opens.</p>')
    form = _form(key=key, csrf=csrf, state="done" if (mine and state == "done") else "", error=error if mine else "",
                 lines=(D_LIST, after, D_NEEDS), done=done)
    return f"""<div class="early__box">
      <h3>Get early access to {e(plan.name)}</h3>
      {form}
    </div>"""


def _early(cfg: Config, *, csrf: str, state: str, error: str, where: str) -> str:
    boxes = "".join(_box(cfg, k, csrf=csrf, state=state, error=error, where=where) for k in PLANS)
    return f"""<section class="early on-blue" id="early" aria-labelledby="early-h">
  <div class="wrap">
    <h2 id="early-h">Get early access</h2>
    <div class="early__grid">{boxes}</div>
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
           contact: str | None = None, cfg: Config | None = None) -> str:
    """The Pricing page. state "done" shows the thank-you in the box named by `where` ("gold" or "diamond");
    error is shown (escaped) under that box's email field. `cfg` is the settings the plans come from."""
    cfg = cfg or default_config()
    state = "done" if state == "done" else ""
    where = where if where in PLANS else PLANS[0]
    main = f"""<main id="top" class="lp lp--pricing">
{_plans(cfg)}
{_terms(cfg)}
{_early(cfg, csrf=csrf, state=state, error="" if state else error, where=where)}
{_faq(cfg)}
</main>"""
    p = cfg.plans
    description = DESCRIPTION.format(trial=p.trial_days, gold=p.gold.name, gold_price=dollars(p.gold.monthly),
                                     diamond=p.diamond.name, diamond_price=dollars(p.diamond.monthly))
    return document(nonce=nonce, title=TITLE, description=description, og_title=OG_TITLE,
                    og_description=description, page="pricing", main=main, foot=footer(contact=contact),
                    analytics=analytics)
