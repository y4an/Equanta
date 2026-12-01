"""P59 to P61: plain words in flags, a clean seller email, and small polish."""

import re
from pathlib import Path

from conftest import DEFAULT, ROOT, SPEC
from equanta.glance import glance, industry_sentence
from equanta.models import FIELD_NAMES, Issue, Listing, ScorePart, friendly
from equanta.memo import render_memo
from equanta.page import FIELD_NAMES as PAGE_FIELD_NAMES
from equanta.report import ranked_table
from equanta.scoring import score_all, score_listing
from equanta.seller_email import email_body, questions
from test_web_views_listing import page, results_with

CSS = (ROOT / "src" / "equanta" / "web" / "static" / "style.css").read_text()
RAW_NAME = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")  # any snake_case name


def listing(**kw):
    base = dict(row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
                industry="HVAC", years_in_business=10, reason_for_sale="retiring")
    base.update(kw)
    return Listing(**base)


def messy():
    # no SDE (so n/a notes), a bad seller financing figure, and a missing industry
    l = listing(sde=None, industry=None, seller_financing_pct=None)
    l.raw = {"seller_financing_pct": "abc"}
    l.issues = [Issue("sde", "", "missing"), Issue("industry", "", "missing"),
                Issue("seller_financing_pct", "abc", "not a number")]
    return score_listing(l, SPEC)


# --- P59: plain labels where flags are shown ---

def test_one_label_map():
    assert PAGE_FIELD_NAMES is FIELD_NAMES  # the Numbers and quotes table reads this same map


def test_raw_reasons_are_kept_but_shown_flags_are_plain():
    r = messy()
    assert "cash_flow_for_debt: missing sde" in r.red_flags  # data stays raw
    assert "Data: seller_financing_pct not a number (\"abc\")" in r.red_flags
    assert "Cash flow for debt: missing SDE" in r.shown_flags
    assert 'Data: seller financing not a number ("abc")' in r.shown_flags
    assert not [f for f in r.shown_flags if RAW_NAME.search(f)]


def test_memo_flags_have_no_raw_names():
    text = render_memo(1, 1, messy(), SPEC)
    section = text.split("## Red flags to verify")[1].split("\n## ")[0]
    assert "- Cash flow for debt: missing SDE" in section
    assert "- Bank loan: seller financing is invalid" in section
    assert not RAW_NAME.search(section)


def test_at_a_glance_has_no_raw_names():
    worth = [p.text for p in glance(messy(), SPEC)[1]]
    assert worth and not [t for t in worth if RAW_NAME.search(t)]


def test_listing_page_flags_have_no_raw_names():
    out, _, r = page(results_with(), "J")  # J has no SDE and a bad seller financing figure
    box = out.split('aria-labelledby="rf"')[1].split("</section>")[0]
    assert "Cash flow for debt: missing cash flow (SDE)" in box
    assert not RAW_NAME.search(box)


def test_shortlist_data_issues_use_plain_labels():
    results = score_all([messy().listing], SPEC)
    text = ranked_table(results, SPEC)
    issues = text.split("## Data issues")[1]
    assert "- SDE missing" in issues and "- Industry missing" in issues
    assert '- Seller financing not a number: "abc"' in issues
    assert not RAW_NAME.search(issues)


def test_friendly_keeps_the_quoted_listing_value_word_for_word():
    assert friendly('Data: seller_financing_pct not a number ("sde revenue_x")') == \
        'Data: seller financing not a number ("sde revenue_x")'
    assert friendly('Data: sde not a number ("sde")') == 'Data: SDE not a number ("sde")'


def test_connector_reply_uses_plain_labels():
    from types import SimpleNamespace
    from equanta.actions import Actions
    r = messy()
    lines = Actions._screen_lines(SimpleNamespace(cfg=SPEC), 1, r, 1)
    flags = [l for l in lines if l.startswith("- ")]
    assert "- Cash flow for debt: missing SDE" in flags
    assert '- Data: seller financing not a number ("abc")' in flags
    assert not [l for l in flags if RAW_NAME.search(l.split(' ("')[0])]


def test_friendly_leaves_a_clean_flag_alone():
    assert friendly("Only 1 year in business (under 3)") == "Only 1 year in business (under 3)"


# --- P60: no "Data:" flags in the email to the seller ---

def test_email_leaves_out_our_data_flags():
    r = messy()
    assert any(f.startswith("Data:") for f in r.red_flags)
    assert not [q for q in questions(r) if q.startswith("Data:")]
    body = email_body(r)
    assert "Data:" not in body and not RAW_NAME.search(body)


def test_email_keeps_real_flags_in_plain_words():
    r = score_listing(listing(years_in_business=2, reason_for_sale=None), SPEC)
    body = email_body(r)
    assert "- No reason for sale given" in body and "Only 2 years in business" in body


# --- P61: capital at sentence start, label under the heading, scroll hint ---

def test_industry_sentence_names_the_settings_and_keeps_the_acronym_in_capitals():
    assert industry_sentence(ScorePart("Industry fit", "restaurant", 30.0, 0.05)) == \
        "Your settings rate restaurant at 30 of 100."
    for raw in ("HVAC", "Hvac", "hvac"):  # never "Hvac"
        assert industry_sentence(ScorePart("Industry fit", raw, 75.0, 0.05)) == "Your settings rate HVAC at 75 of 100."


def test_glance_shows_the_industry_from_the_settings():
    l = listing(industry="restaurant", origin="portfolio #1")
    r = score_listing(l, DEFAULT)
    texts = [p.text for side in glance(r, DEFAULT) for p in side]
    assert "Your settings rate restaurant at 30 of 100." in texts
    assert not [t for t in texts if "an industry you rate" in t]


def test_label_drops_under_heading_below_400px():
    rule = re.search(r"@media \(max-width: 399px\) \{ \.acc summary \{[^@]*\}\s*\}", CSS)
    assert rule, "no narrow-screen rule for accordion summaries"
    assert ".acc summary .tag { grid-column: 1 / -1; grid-row: 2" in rule.group(0)


def test_sideways_tables_fade_at_the_edge():
    block = CSS.split(".tblwrap {")[1].split("}")[0]
    assert "overflow-x: auto" in block
    # one cover and one shadow gradient per side, so the fade only shows while more table is hidden
    assert block.count("local") == 2 and block.count("scroll") == 2


def test_the_price_sentence_rounds_like_the_score_table():
    # 6.25 must not show as 6.2 in one place and 6.25 in another
    r = score_listing(listing(asking_price=1_250_000, sde=200_000, revenue=5_000_000), DEFAULT)
    assert r.metrics.multiple == 6.25
    texts = [p.text for side in glance(r, DEFAULT) for p in side]
    assert any(t.startswith("Price is 6.25× a year's earnings") for t in texts)


def test_no_risk_sentence_does_not_contradict_a_red_flag():
    # a loan-cover red flag can sit next to a clean margin, history and sale reason
    r = score_listing(listing(sde=90_000), SPEC)
    assert any(f.startswith("DSCR ") for f in r.red_flags)
    favour = [p.text for p in glance(r, SPEC)[0]]
    assert "No warning signs in the margin, history or sale reason." in favour
    assert not [t for t in favour if "risk flags" in t.lower()]
