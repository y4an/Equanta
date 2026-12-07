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
from equanta.web.views.common import Chrome, reset_chrome, use_chrome
from test_web_marketing import NEEDS_SHORT, STATIC, TERMS, forms, text
from test_web_realsite import real_env

NONCE = "n0nce-abc123"
CSRF = "csrf-token-xyz"


def page(**kw) -> str:
    return pricing.render(csrf=CSRF, nonce=NONCE, **kw)


def signed_in(**kw) -> str:
    token = use_chrome(Chrome(account="o@x.test", csrf=CSRF))
    try:
        return page(**kw)
    finally:
        reset_chrome(token)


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


def test_the_terms_line_holds_every_element_in_one_line():
    both = dis.terms_line(DEFAULT)
    assert both == ("When it opens: 7 days free, then Gold $49 a month or $390 a year "
                    "(Diamond $99 / $790), renews until you cancel; card needed to start; cancel any time in Settings; "
                    "we email you at least 3 days before your first charge.")
    gold = dis.terms_line(DEFAULT, DEFAULT.plans.gold)
    assert "then $49 a month or $390 a year, renews" in gold and "Diamond" not in gold and "$99" not in gold
    dia = dis.terms_line(DEFAULT, DEFAULT.plans.diamond)
    assert "then $99 a month or $790 a year, renews" in dia and "$49" not in dia
    # "joining is free" is said once on the page (NO_TRIAL, under the cards), so "no card" and "card needed" never meet in one line
    assert gold.startswith("When it opens:") and "no card" not in gold and "card needed to start" in gold
    assert dis.NEEDS_SHORT == "Adding listings needs a Mac and your own Claude account (sold separately)."
    assert dis.d_plan(DEFAULT, landing=True).startswith("7 days free, then $49 a month on Gold (or $390 a year)")
    assert dis.thanks_line(DEFAULT).startswith("One email when Equanta opens, with a link to start your 7 free days. ")


def test_the_disclosures_follow_the_settings():
    cfg = with_plans(trial_days=14, reminder_days=5)
    assert dis.d_plan(cfg).startswith("14 days free,") and "at least 5 days before" in dis.d_plan(cfg)
    assert "14 days free, then Gold" in dis.terms_line(cfg) and "at least 5 days before" in dis.terms_line(cfg)
    assert dis.short_terms(cfg) == "14 days free, then $49 a month. Cancel any time."


# ---------------------------------------------------------------- the page

def test_it_is_a_full_document_with_one_h1(doc):
    assert doc.startswith("<!doctype html>") and doc.rstrip().endswith("</html>")
    assert doc.count("<h1") == 1 and doc.count("<main") == 1
    assert "<title>Equanta · Pricing</title>" in doc
    t = text(doc)
    assert 'class="pill"' not in doc and "Launch prices" not in text(section(doc, "plans"))  # no pill above the headline
    assert "Pick how many listings you want to check." in t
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
    assert "Yearly, save 33%" in t and "bill__chip" not in doc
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
    assert "Yearly, save 41%" in t and "save 33%" not in t and "$50 a month, or $300 a year ($25.00 a month)" in t


def test_the_two_cards_come_from_the_plan_settings(doc):
    sec = section(doc, "plans")
    gold = text(re.search(r'<article class="plan plan--gold".*?</article>', sec, flags=re.S).group(0))
    dia = text(re.search(r'<article class="plan plan--diamond.*?</article>', sec, flags=re.S).group(0))
    assert "150 listings checked." in gold and "2 deep-dive reports." in gold and "30 listings rated." in gold
    assert "500 listings checked" in dia and "8 deep-dive reports" in dia and "100 listings rated" in dia
    assert "Suits a buyer checking a few listings a week." in gold and "More reports" not in dia and "plan__badge" not in sec
    assert "Re-checking a saved listing counts as one." in gold
    # each card: its button (it opens the form on that plan), one terms line with only its own price, the short
    # needs line and the screening statement
    for card, plan, other in ((gold, DEFAULT.plans.gold, "$99"), (dia, DEFAULT.plans.diamond, "$49 a month or")):
        assert "Get early access" in card
        assert dis.terms_line(DEFAULT, plan) in card and NEEDS_SHORT in card and "Screening only, not financial advice." in card
        assert other not in card.split("When it opens")[1]
        assert "Joining the list" not in card  # said once, under both cards
    arts = re.findall(r'<article class="plan plan--(\w+).*?</article>', sec, flags=re.S)
    assert arts == ["gold", "diamond"]
    assert 'href="/pricing?plan=gold#early"' in sec and 'href="/pricing?plan=diamond#early"' in sec
    assert '<a class="link" href="#terms">Details</a>' in sec
    t = text(sec)
    assert "In both plans" in t and "the loan check and the 10/20/30%-lower table;" in t
    assert "your ranked list on equanta.co;" in t
    assert t.count("A score, a verdict and a memo for each.") == 1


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
    assert "Charging isn't live yet." in t and "Joining the list" not in t  # said once, under the cards
    assert "One person buying for themselves. No team or broker plans." in t
    assert dis.D_NEEDS in t and "Prices in US dollars. Taxes may apply." in t
    assert "Screening only, not financial advice." in t and "Equanta is not a lender or broker." in t


def test_there_is_one_early_access_form_with_a_plan_choice(doc):
    sec = section(doc, "early")
    fs = forms(sec)
    assert len(fs) == 1 and doc.count("<form") == 1
    f = fs[0]
    assert 'action="/early-access"' in f and 'name="csrf"' in f and 'type="email"' in f
    assert 'name="where" value="pricing"' in f and 'id="access-pricing"' in doc
    # Gold or Diamond as radios (Gold is the default), so it works without a script
    radios = re.findall(r'<input class="choose__in" type="radio" name="plan" id="plan-(\w+)" value="(\w+)"( checked)?>', f)
    assert radios == [("gold", "gold", " checked"), ("diamond", "diamond", "")]
    assert "<script" not in f
    t = text(f)
    assert "Plan you're interested in" in t and "Gold $49 a month" in t and "Diamond $99 a month" in t
    assert TERMS in t and NEEDS_SHORT in t and "Early-access and launch emails only" in t
    assert f.count('class="access__line"') == 2
    assert '<a class="link" href="#terms">Details</a>' in f
    assert "Get early access" in text(sec)
    assert 'id="access-gold"' not in doc and 'id="access-diamond"' not in doc


def test_a_card_button_opens_the_form_on_its_plan():
    checked = lambda d: re.search(r'name="plan" id="plan-(\w+)" value="\w+" checked', d).group(1)
    assert checked(page()) == "gold" and checked(page(choice="gold")) == "gold"
    assert checked(page(choice="diamond")) == "diamond"
    assert checked(page(choice="<b>evil</b>")) == "gold"  # only the two fixed words count


def test_the_thank_you_takes_the_forms_place():
    d = page(state="done", where="pricing")
    sec = section(d, "early")
    t = text(sec)
    assert t.count("You're on the list.") == 1 and not forms(sec) and 'role="status"' in sec
    assert "Meanwhile, read the sample memo" in t and "Joining the list isn't a trial: no card, no charge." in t


def test_a_refused_email_shows_under_the_form():
    sec = section(page(error="Please enter a valid email address.", where="pricing"), "early")
    assert text(sec).count("Please enter a valid email address.") == 1
    assert 'aria-invalid="true"' in sec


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


def test_signing_up_lands_on_the_forms_thank_you():
    b = real_env().browser()
    first = b.get("/pricing")
    r = b.post("/early-access", {"email": "visitor@mail.test", "where": "pricing", "plan": "diamond"}, csrf=first.csrf())
    assert r.status == 303 and r.location == "/pricing?requested=1#access-pricing"
    after = b.get("/pricing", query="requested=1")
    assert "You're on the list." in htmllib.unescape(after.body) and 'id="access-pricing"' in after.body


def test_an_unknown_requested_value_shows_no_thank_you():
    body = real_env().browser().get("/pricing", query="requested=%3Cb%3Eevil").body
    assert "You&#x27;re on the list" not in body and "<b>evil" not in body and "<form" in body


def test_a_bad_email_comes_back_on_pricing_with_the_plan_kept():
    b = real_env().browser()
    first = b.get("/pricing")
    r = b.post("/early-access", {"email": "not an email", "where": "pricing", "plan": "diamond"}, csrf=first.csrf())
    assert "Pick how many listings you want to check." in r.body and 'aria-invalid="true"' in r.body
    assert re.search(r'name="plan" id="plan-diamond" value="diamond" checked', r.body)
    # an unknown plan word is ignored, not echoed
    r = b.post("/early-access", {"email": "not an email", "where": "pricing", "plan": "<b>x</b>"}, csrf=first.csrf())
    assert "<b>x</b>" not in r.body and re.search(r'name="plan" id="plan-gold" value="gold" checked', r.body)


def test_the_front_page_still_takes_its_own_forms():
    b = real_env().browser()
    r = b.post("/early-access", {"email": "visitor@mail.test", "where": "hero"}, csrf=b.get("/").csrf())
    assert r.location == "/?requested=1#access-hero"


# ---------------------------------------------------------------- signed in

def test_signed_in_there_is_no_form_and_no_sign_up_button():
    d = signed_in()
    main = d[d.index("<main"):d.index("</main>")]  # the sign-out button in the bar is a form, the page is not
    assert "<form" not in main and "early-access" not in main and "access__" not in main
    sec = section(d, "early")
    assert "You're signed in. Plans start when charging opens; we'll email you first." in text(sec)
    assert 'href="/dashboard"' in sec and "Back to dashboard" in text(sec)
    assert "Get early access" not in text(section(d, "plans")) and "Get early access" not in text(sec)
    assert 'href="/pricing?plan=' not in d
    assert len(re.findall(r'<article class="plan ', d)) == 2  # the plans themselves are still shown
    assert "Screening only, not financial advice." in text(section(d, "plans"))


def test_the_signed_out_nav_button_goes_to_the_one_form(doc):
    nav = re.search(r"<header.*?</header>", doc, flags=re.S).group(0)
    assert nav.count('href="#access-pricing">Get early access</a>') == 2


# ---------------------------------------------------------------- layout rules that were wrong in the shots

def test_the_cards_are_one_height_and_the_both_list_is_a_two_column_checklist():
    css = (STATIC / "mk-landing.css").read_text()
    assert re.search(r"\.plans__grid \{[^}]*align-items: stretch", css)
    assert re.search(r"\.both ul \{[^}]*repeat\(2, minmax\(0, 1fr\)\)", css) and ".both li::before" in css


def test_the_footer_has_no_diagonal_glow_and_its_links_wrap_tightly():
    css = (STATIC / "mk-site.css").read_text()
    assert "radial-gradient" not in css
    assert re.search(r"\.closing__nav \{[^}]*grid-column: 1 / span 6; display: flex; flex-wrap: wrap; gap: 8px 24px", css)
    # no special bigger wordmark on the pages without a close form: it is the home page's size everywhere
    assert "closing--plain .closing__word" not in css


def test_every_price_has_its_renewal_term_right_under_it(doc):
    # each card says "Renews until you cancel." straight after its price block, signed in or out
    for d in (doc, signed_in()):
        cards = re.findall(r'<article class="plan plan--(gold|diamond)[^"]*".*?</article>', d, flags=re.S)
        assert cards == ["gold", "diamond"]
        for card in re.findall(r"<article.*?</article>", d, flags=re.S):
            assert re.search(r'</div>\s*<p class="plan__renew">Renews until you cancel\.</p>', card)
            assert card.index('class="price"') < card.index("plan__renew") < card.index("plan__each")
        assert d.count("Renews until you cancel.") == 2


def test_pricing_has_no_pill_chip_or_badge_and_nothing_centred(doc):
    # v5.1 look: the headline sits left with its lead beside it; the saving is plain text, Diamond is marked by its ink card
    sec = section(doc, "plans")
    assert 'class="pill"' not in doc and "bill__chip" not in doc and "plan__badge" not in doc
    assert "Launch prices" not in text(sec) and "More reports" not in doc
    assert sec.count("Renews until you cancel.") == 2
    assert sec.index('class="plans__head"') < sec.index("<h1") < sec.index("plans__intro") < sec.index("plans__grid")
    css = (STATIC / "mk-landing.css").read_text()
    assert ".plans .pill" not in css and ".bill__chip" not in css and ".plan__badge" not in css
    assert ".plan--diamond { background: var(--ink); color: #fff; }" in css


def test_the_two_cards_are_equal_and_line_up_row_for_row(doc):
    sec = section(doc, "plans")
    css = (STATIC / "mk-landing.css").read_text()
    assert "repeat(2, minmax(0, 1fr))" in css and "grid-template-rows: subgrid" in css and "7fr) minmax(0, 5fr)" not in css.split("/* ---------------------------------------------------------------- /pricing */")[1].split(".plans__head")[0]
    # Diamond has the same "Each month:" rows as Gold, one per allowance, the number in bold
    dia = re.search(r'<article class="plan plan--diamond.*?</article>', sec, flags=re.S).group(0)
    assert re.findall(r"<li><b>([^<]+)</b></li>", dia) == ["500 listings checked.", "8 deep-dive reports.", "100 listings rated."]
    assert "plan__big" not in sec and dia.count("<li>") == 3
    # both cards carry the same blocks in the same order, so the grid's rows match
    kids = lambda c: re.findall(r'<(?:h2|p|div|ul) class="(plan__\w+|price)"|<h2 id', c)
    assert len(kids(dia)) == len(kids(re.search(r'<article class="plan plan--gold".*?</article>', sec, flags=re.S).group(0)))


def test_the_billing_toggle_stacks_below_360px_and_keeps_its_words(doc):
    css = (STATIC / "mk-landing.css").read_text()
    assert "@media (max-width: 359px) { .bill { display: flex; flex-direction: column; }" in css
    assert "Yearly, save " in doc and ">Monthly</label>" in doc


def test_joining_the_list_is_free_is_said_once_on_the_pricing_page(doc):
    assert text(doc).count("Joining the list") == 1
    sec = section(doc, "plans")
    free = re.search(r'<p class="plans__free">(.*?)</p>', sec).group(1)
    assert htmllib.unescape(free) == dis.NO_TRIAL
    assert sec.index("plans__grid") < sec.index("plans__free") < sec.index('class="both"')  # right under both cards


def test_the_plan_cards_keep_equal_row_gaps_whatever_their_height():
    css = (STATIC / "mk-landing.css").read_text()
    # the cards share rows (subgrid): the shorter card's list must start at the top, not stretch its gaps
    assert re.search(r"\.plan__list \{[^}]*align-content:\s*start", css)


def test_an_error_pages_wordmark_is_about_half_the_front_pages():
    css = (STATIC / "mk-site.css").read_text()
    base = int(re.search(r"\.closing__word \{ font-size: min\((\d+)cqi", css).group(1))
    small = re.search(r"\.mk--notice \.closing__word[^{]*\{ font-size: min\(([\d.]+)cqi", css)
    assert small and abs(float(small.group(1)) * 2 - base) < 1
    assert ".mk--notice-more .closing__word" in css
