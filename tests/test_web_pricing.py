"""The Pricing page and the disclosure helpers: every price, allowance and notice comes from the [plans]
settings, "Save 33%" is worked out (never typed), the toggle works without a script, and the plan boxes
sign people up to the list through the same form contract as the front page."""

import dataclasses
import html as htmllib
import re

import pytest

from conftest import DEFAULT
from equanta.web.views import disclosures as dis
from equanta.web.views import pricing, seo
from test_web_marketing import STATIC, forms, text
from test_web_realsite import real_env

NONCE = "n0nce-abc123"
CSRF = "csrf-token-xyz"


def page(**kw) -> str:
    return pricing.render(csrf=CSRF, nonce=NONCE, **kw)


@pytest.fixture(scope="module")
def doc() -> str:
    return page()


def section(d: str, key: str) -> str:
    return re.search(rf'<section[^>]*id="{key}".*?</section>', d, flags=re.S).group(0)


def with_plans(**kw):
    return dataclasses.replace(DEFAULT, plans=dataclasses.replace(DEFAULT.plans, **kw))


# ---------------------------------------------------------------- the helpers

def test_the_yearly_saving_is_worked_out_from_the_prices():
    # Gold saves 33.7% and Diamond 33.5%: the smaller, rounded down, so the one number is true for both
    assert dis.save_percent(DEFAULT) == 33
    g = dataclasses.replace(DEFAULT.plans.gold, monthly=50, yearly=300)  # 50% off
    d = dataclasses.replace(DEFAULT.plans.diamond, monthly=100, yearly=700)  # 41.6% off
    assert dis.save_percent(with_plans(gold=g, diamond=d)) == 41


def test_dollars_and_the_monthly_share_of_a_yearly_price():
    assert dis.dollars(49) == "$49" and dis.dollars(1234) == "$1,234" and dis.dollars(32.5) == "$32.50"
    assert dis.per_month(DEFAULT.plans.gold) == "$32.50"
    assert dis.per_month(DEFAULT.plans.diamond) == "$65.83"


def test_the_worked_example_is_the_settings_listings_over_their_months():
    assert dis.checks_a_month(DEFAULT) == 13
    assert dis.value_line(DEFAULT) == ("For example, a buyer who checks 40 listings over three months uses about 13 checks a month. "
                                       "Gold allows 150.")
    assert dis.value_line(DEFAULT, gold=False).endswith("13 checks a month.")


def test_the_three_disclosures_read_as_the_copy_says():
    assert dis.D_LIST == "Joining the list isn't a trial: no card, no charge. One email when Equanta opens."
    assert dis.d_plan(DEFAULT) == ("7 days free, then $49 a month (or $390 a year), renewing until you cancel. Card needed to "
                                   "start the week. Cancel any time in Settings; we email you at least 3 days before your first charge.")
    assert dis.d_plan(DEFAULT, DEFAULT.plans.diamond).startswith("7 days free, then $99 a month (or $790 a year)")
    assert dis.d_plan(DEFAULT, landing=True).startswith("7 days free, then $49 a month on Gold (or $390 a year)")
    assert dis.D_NEEDS.startswith("Adding listings needs a Mac and your own Claude account")
    assert dis.thanks_line(DEFAULT).startswith("One email when Equanta opens, with a link to start your 7 free days. ")


def test_the_disclosures_follow_the_settings():
    cfg = with_plans(trial_days=14, reminder_days=5)
    assert dis.d_plan(cfg).startswith("14 days free,") and "at least 5 days before" in dis.d_plan(cfg)
    assert dis.short_terms(cfg) == "14 days free, then $49 a month. Cancel any time."


# ---------------------------------------------------------------- the page

def test_it_is_a_full_document_with_one_h1(doc):
    assert doc.startswith("<!doctype html>") and doc.rstrip().endswith("</html>")
    assert doc.count("<h1") == 1 and doc.count("<main") == 1
    assert "<title>Equanta · Pricing</title>" in doc
    t = text(doc)
    assert "Launch prices" in t and "Pick how many listings you want to check." in t
    assert "Both plans include everything: scores, verdicts, memos, the loan check and the lower-earnings table." in t


def test_the_meta_description_names_the_trial_and_the_gold_price(doc):
    served = seo.decorate(doc, "https://example.test", "/pricing")
    heads = {k: htmllib.unescape(v) for k, v in re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', served)}
    assert heads["description"] == ("Two plans for people buying a small business. 7 days free, then Gold $49 a month or Diamond "
                                    "$99 a month (less paid yearly), renewing until you cancel. Card needed to start; cancel any "
                                    "time in Settings.")
    assert heads["og:description"] == heads["twitter:description"] == heads["description"]
    assert heads["og:title"] == "Pricing" and heads["og:url"] == "https://example.test/pricing"


def test_the_toggle_works_without_script_and_the_saving_is_computed(doc):
    t = text(section(doc, "plans"))
    assert "Save 33%" in t
    assert 'id="bill-m" value="monthly" checked' in doc and 'id="bill-y" value="yearly"' in doc
    # both prices are always in the markup, so a reader without CSS or script sees both
    assert "$49 a month, or $390 a year ($32.50 a month)" in t and "$390 a year ($32.50 a month), or $49 a month" in t
    assert "$99 a month, or $790 a year ($65.83 a month)" in t and "$790 a year ($65.83 a month), or $99 a month" in t
    css = (STATIC / "mk-landing.css").read_text()
    assert ":has(#bill-y:checked)" in css
    # the hide rules must beat ".price p { display: flex }" or both prices show at once (seen in a real browser)
    assert ".price .price__y { display: none; }" in css
    assert ".plans:has(#bill-y:checked) .price .price__m { display: none; }" in css
    assert "<script" not in section(doc, "plans")


def test_the_saving_follows_the_settings():
    g = dataclasses.replace(DEFAULT.plans.gold, monthly=50, yearly=300)
    d = dataclasses.replace(DEFAULT.plans.diamond, monthly=100, yearly=700)
    t = text(pricing.render(csrf=CSRF, nonce=NONCE, cfg=with_plans(gold=g, diamond=d)))
    assert "Save 41%" in t and "Save 33%" not in t and "$50 a month, or $300 a year ($25.00 a month)" in t


def test_the_two_cards_come_from_the_plan_settings(doc):
    sec = section(doc, "plans")
    gold = text(re.search(r'<article class="plan plan--gold".*?</article>', sec, flags=re.S).group(0))
    dia = text(re.search(r'<article class="plan plan--diamond.*?</article>', sec, flags=re.S).group(0))
    assert "150 listings checked." in gold and "2 deep-dive reports." in gold and "30 listings rated." in gold
    assert "500 listings checked" in dia and "8 deep-dive reports" in dia and "100 listings rated" in dia
    assert "Suits a buyer checking a few listings a week." in gold and "More reports" in dia
    assert "Re-checking a saved listing counts as one." in gold
    # each plan's button carries D-LIST, its own D-PLAN and D-NEEDS
    for card, plan in ((gold, DEFAULT.plans.gold), (dia, DEFAULT.plans.diamond)):
        assert "Get early access" in card
        for line in (dis.D_LIST, dis.d_plan(DEFAULT, plan), dis.D_NEEDS):
            assert line in card, line
    t = text(sec)
    assert "In both plans" in t and "the loan check and the 10/20/30%-lower table;" in t
    assert "your ranked list on equanta.co;" in t


def test_the_worked_example_sits_above_the_cards(doc):
    sec = section(doc, "plans")
    t = text(sec)
    assert "For example, a buyer who checks 40 listings over three months uses about 13 checks a month. Gold covers that many times over." in t
    assert sec.index("plans__value") < sec.index("bill__in") < sec.index("plans__grid")


def test_the_renewal_block_says_what_happens_after_the_free_week(doc):
    t = text(section(doc, "terms"))
    assert "7 days free. Card needed to start the week. Cancel any time in Settings." in t
    assert "renews automatically at the price shown, every month on a monthly plan and every year on a yearly plan, until you cancel." in t
    assert "We email you at least 3 days before your first charge. Cancel during the free week and you pay nothing." in t
    assert "There's no refund for part of a year." in t
    assert "Charging isn't live yet." in t and "Joining the list isn't a trial: no card, no charge." in t
    assert "One person buying for themselves. No team or broker plans." in t
    assert dis.D_NEEDS in t and "Prices in US dollars. Taxes may apply." in t
    assert "Screening only, not financial advice." in t and "Equanta is not a lender or broker." in t


def test_the_early_access_boxes_are_two_forms_with_the_disclosures(doc):
    sec = section(doc, "early")
    fs = forms(sec)
    assert len(fs) == 2
    assert [re.search(r'name="where" value="([^"]+)"', f).group(1) for f in fs] == ["gold", "diamond"]
    for f, plan in zip(fs, (DEFAULT.plans.gold, DEFAULT.plans.diamond)):
        t = text(f)
        assert 'action="/early-access"' in f and 'name="csrf"' in f and 'type="email"' in f
        assert dis.D_LIST in t and dis.D_NEEDS in t
        assert f"When Equanta opens, you can start 7 free days on this plan. After that, ${plan.monthly} a month (or ${plan.yearly} a year)" in t
        assert "Early-access and launch emails only" in t
    assert "Get early access to Gold" in text(sec) and "Get early access to Diamond" in text(sec)
    assert 'href="#access-gold"' in doc and 'href="#access-diamond"' in doc
    assert 'id="access-gold"' in doc and 'id="access-diamond"' in doc


def test_the_thank_you_shows_in_the_box_that_was_used():
    sec = section(page(state="done", where="diamond"), "early")
    t = text(sec)
    assert t.count("You're on the list for Diamond.") == 1 and "You're on the list for Gold." not in t
    assert len(forms(sec)) == 1  # the other box is still a form


def test_a_refused_email_shows_under_its_own_box_only():
    sec = section(page(error="Please enter a valid email address.", where="gold"), "early")
    assert text(sec).count("Please enter a valid email address.") == 1
    gold_form = forms(sec)[0]
    assert "Please enter a valid email address." in text(gold_form)


def test_the_pricing_faq_has_eight_questions_and_the_first_two_open(doc):
    sec = section(doc, "pricing-faq")
    items = re.findall(r'<details class="faq__item"( open)?><summary>(.*?)</summary>(.*?)</details>', sec, flags=re.S)
    assert [htmllib.unescape(q) for _, q, _ in items] == [
        "What counts as a listing checked?", "What happens after the free week?", "How do I cancel?",
        "What if I run out before the month ends?", "Can I switch plans?", "Is there a free plan?",
        "What do I need to use it?", "Questions about a charge?"]
    assert [bool(o) for o, _, _ in items] == [True, True] + [False] * 6
    t = text(sec)
    assert "Unused checks don't carry over." in t and "you can move up to Diamond." in t
    assert "Moving down to Gold starts at your next renewal." in t
    assert "Email us within 7 days of the charge" in t
    assert "Both plans start with 7 free days" in t and 'href="/sample"' in sec


def test_the_page_follows_the_settings_it_is_given():
    cfg = with_plans(trial_days=14, reminder_days=5, charge_report_days=10,
                     gold=dataclasses.replace(DEFAULT.plans.gold, monthly=59, yearly=480, checks=200))
    t = text(pricing.render(csrf=CSRF, nonce=NONCE, cfg=cfg))
    assert "14 days free. Card needed" in t and "at least 5 days before" in t and "Email us within 10 days" in t
    assert "200 listings checked." in t and "$59 a month, or $480 a year ($40.00 a month)" in t and "Gold allows" not in t
    assert "7 days free" not in t and "$49" not in t


def test_nothing_on_the_page_invents_proof_or_names_internal_folders(doc):
    low = text(doc).lower()
    for gone in ("testimonial", "trusted by", "join thousands", "customers", "pay now", "subscribe now"):
        assert gone not in low, gone
    for internal in (".reports", ".claude", "claude.md", "uv run", "equanta add"):
        assert internal not in low, internal


# ---------------------------------------------------------------- the route

def test_pricing_is_public_and_in_the_nav_and_footer():
    r = real_env().browser().get("/pricing")
    assert r.status == 200 and "<h1" in r.body and "Pick how many listings you want to check." in r.body
    assert 'href="/pricing">Pricing</a>' in r.body
    assert re.search(r'<a class="foot-link" href="/pricing">Pricing</a>', r.body)


def test_pricing_is_in_the_sitemap():
    body = real_env().browser().get("/sitemap.xml").body
    assert f"{DEFAULT.site.base_url}/pricing</loc>" in body


@pytest.mark.parametrize("where", ["gold", "diamond"])
def test_signing_up_in_a_plan_box_lands_on_that_boxs_thank_you(where):
    b = real_env().browser()
    first = b.get("/pricing")
    r = b.post("/early-access", {"email": "visitor@mail.test", "where": where}, csrf=first.csrf())
    assert r.status == 303 and r.location == f"/pricing?requested={where}#access-{where}"
    after = b.get("/pricing", query=f"requested={where}")
    plan = getattr(DEFAULT.plans, where).name
    assert f"on the list for {plan}." in htmllib.unescape(after.body)


def test_an_unknown_requested_value_shows_no_thank_you():
    body = real_env().browser().get("/pricing", query="requested=%3Cb%3Eevil").body
    assert "on the list for" not in body and "<b>evil" not in body


def test_a_bad_email_from_a_plan_box_comes_back_on_pricing():
    b = real_env().browser()
    first = b.get("/pricing")
    r = b.post("/early-access", {"email": "not an email", "where": "diamond"}, csrf=first.csrf())
    assert "Get early access to Diamond" in r.body and "Pick how many listings you want to check." in r.body


def test_the_front_page_still_takes_its_own_forms():
    b = real_env().browser()
    r = b.post("/early-access", {"email": "visitor@mail.test", "where": "hero"}, csrf=b.get("/").csrf())
    assert r.location == "/?requested=1#access-hero"
