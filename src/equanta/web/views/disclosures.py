"""The plans and the three disclosure blocks, worded from the settings ([plans] in config.toml).

Every price, allowance, trial length and notice period on the front page and the Pricing page comes through
here, so no number is typed into a page. Display only: nothing here charges anyone, and the percent saved
on a yearly plan is worked out, never written.
"""

import math

from ...config import Config, Plan
from .common import count_words

# Under every early-access button sits one terms line (terms_line) and one short needs line (NEEDS_SHORT).
# NO_TRIAL (said once, under the plan cards) and D_NEEDS are the longer wordings, used in the thank-you, the terms block and the questions.
NO_TRIAL = "Joining the list isn't a trial: no card, no charge."
D_NEEDS = ("Adding listings needs a Mac and your own Claude account (Claude is an AI assistant from Anthropic, "
           "sold separately). Your list and memos open on any phone or computer.")
NEEDS_SHORT = "Adding listings needs a Mac and your own Claude account (sold separately)."
DETAILS = "Details"


def dollars(x: float) -> str:
    """$49, $390, $32.50: whole dollars stay whole, anything else shows cents."""
    return f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def per_month(plan: Plan) -> str:
    """What a yearly plan comes to a month, with cents ($32.50, $65.83)."""
    return f"${plan.yearly / 12:,.2f}"


def save_percent(cfg: Config) -> int:
    """The whole percent a yearly plan saves on twelve months, rounded down so it is never overstated.
    The smaller of the two plans' savings is used, so one number is true for both."""
    plans = (cfg.plans.gold, cfg.plans.diamond)
    return math.floor(min(100 * (1 - p.yearly / (12 * p.monthly)) for p in plans))


def checks_a_month(cfg: Config) -> int:
    """The worked example's listings a month, to the nearest whole check."""
    p = cfg.plans
    return round(p.example_listings / p.example_months)


def value_line(cfg: Config, *, gold: bool = True) -> str:
    p = cfg.plans
    tail = f" Gold allows {p.gold.checks}." if gold else ""
    return (f"For example, a buyer who checks {p.example_listings} listings over {count_words(p.example_months)} months "
            f"uses about {checks_a_month(cfg)} checks a month.{tail}")


def d_plan(cfg: Config, plan: Plan | None = None, *, landing: bool = False) -> str:
    """D-PLAN: what happens after the free week, with the plan's own prices. On the landing page the
    plan is named, since nothing there has chosen one."""
    p = cfg.plans
    plan = plan or p.gold
    name = f" on {plan.name}" if landing else ""
    return (f"{p.trial_days} days free, then {dollars(plan.monthly)} a month{name} (or {dollars(plan.yearly)} a year), "
            f"renewing until you cancel. Card needed to start the week. Cancel any time in Settings; we email you at "
            f"least {p.reminder_days} days before your first charge.")


def landing_price(cfg: Config) -> tuple[str, str, tuple[str, str]]:
    """The front page's price teaser in short lines: the list is free; the free week and what starts the charge; then
    one line per plan, each with its renewal term beside its price. Nothing is typed: the figures come from [plans]."""
    p = cfg.plans
    g, d = p.gold, p.diamond
    return ("Joining the list is free and takes no card.",
            f"Charging starts when Equanta opens: {p.trial_days} days free. A card is needed to start the free week. "
            f"Cancel any time in Settings; we email you at least {p.reminder_days} days before your first charge.",
            (f"After the free week, {g.name} is {dollars(g.monthly)} a month (or {dollars(g.yearly)} a year), renewing until you cancel.",
             f"{d.name} is {dollars(d.monthly)} a month (or {dollars(d.yearly)} a year), renewing until you cancel."))


def terms_line(cfg: Config, plan: Plan | None = None) -> str:
    """The one line under an early-access button: what the launch offer is, in one breath (that joining the list
    is free is said once, in NO_TRIAL, under the plan cards). With no plan it names both plans' prices; with a plan, only that plan's."""
    p = cfg.plans
    if plan is None:
        g, d = p.gold, p.diamond
        price = (f"{g.name} {dollars(g.monthly)} a month or {dollars(g.yearly)} a year "
                 f"({d.name} {dollars(d.monthly)} / {dollars(d.yearly)})")
    else:
        price = f"{dollars(plan.monthly)} a month or {dollars(plan.yearly)} a year"
    return (f"When it opens: {p.trial_days} days free, then {price}, renews until you "
            f"cancel; card needed to start; cancel any time in Settings; we email you at least {p.reminder_days} days "
            f"before your first charge.")


def short_terms(cfg: Config) -> str:
    """The short form of the offer for a page description."""
    return f"{cfg.plans.trial_days} days free, then {dollars(cfg.plans.gold.monthly)} a month. Cancel any time."


def landing_thanks(cfg: Config) -> str:
    """The thank-you on the front page's forms: one email at launch, the free week, and that joining is free."""
    return (f"One email when Equanta opens, with a link to start your {cfg.plans.trial_days} free days. "
            "Joining the list is free and takes no card.")


def thanks_line(cfg: Config) -> str:
    """The thank-you after joining the list (DONE_LINE): the list, the free week, then D-NEEDS."""
    return (f"One email when Equanta opens, with a link to start your {cfg.plans.trial_days} free days. "
            f"{NO_TRIAL} {D_NEEDS}")
