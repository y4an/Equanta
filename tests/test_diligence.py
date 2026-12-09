"""Diligence to plan for: display-only warnings (quality of earnings review, lease shorter than the loan,
cost of replacing a working owner). They read a scored listing and never change a score."""

import re
import tomllib
from html import escape
from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.afford import AddBack
from equanta.config import ConfigError, parse_config
from equanta.diligence import CHECKLIST, HEADING, INTRO, LEASE_FIELD, HOURS_FIELD, diligence
from equanta.memo import render_memo
from equanta.models import Listing
from equanta.page import render_page
from equanta.scoring import score_listing
from equanta.web.views import listing as listing_view
from test_web_views import KW, TODAY, build, fixture_entries


def listing(**kw) -> Listing:
    base = dict(row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000, industry="HVAC",
                years_in_business=10, reason_for_sale="retiring")
    raw = kw.pop("raw", {})
    base.update(kw)
    return Listing(**base, raw=raw)


def run(cfg=SPEC, **kw):
    r = score_listing(listing(**kw), cfg)
    return r, diligence(r, cfg)


def keys(d):
    return [t.key for t in d.items]


def item(d, key):
    return next(t for t in d.items if t.key == key)


# --- quality of earnings review ---

@pytest.mark.parametrize("cfg", [DEFAULT, SPEC], ids=["default", "spec"])
def test_qoe_fires_at_the_sba_price_not_below(cfg):
    threshold = cfg.sba.qoe_price_threshold
    assert threshold == 3_000_000
    _, below = run(cfg, asking_price=threshold - 1, sde=900_000, revenue=9_000_000)
    _, at = run(cfg, asking_price=threshold, sde=900_000, revenue=9_000_000)
    assert "qoe" not in keys(below) and "qoe" in keys(at)
    assert "$3,000,000" in item(at, "qoe").text and "is at or above" in item(at, "qoe").text


def test_qoe_margin_reason_uses_the_flag_numbers():
    # 60% of revenue; plumbing's limit is 23% x 1.75 = 40.25%, rounded as the red flag rounds it
    r, d = run(DEFAULT, industry="Plumbing", sde=900_000)
    assert "SDE is 60% of revenue (over 40%;" in r.red_flags[0]
    text = item(d, "qoe").text
    assert "the listed cash flow (SDE) is 60% of revenue, above the 40% limit for this industry." in text
    assert "price (" not in text  # only the true reasons are listed


def test_qoe_margin_reason_with_default_limit_does_not_claim_an_industry():
    _, d = run(industry="Dog Grooming", sde=900_000)  # SPEC has no industry margins
    assert "limit." in item(d, "qoe").text and "for this industry" not in item(d, "qoe").text


def test_qoe_rejected_addbacks_reason_only_when_applied():
    rows = [AddBack("savings", 40_000, "pro_forma"), AddBack("rent", 10_000, "owner_salary")]
    _, d = run(addbacks=rows)
    assert "$40,000 of the add-backs you entered are ones lenders often reject" in item(d, "qoe").text
    _, ok = run(addbacks=[AddBack("rent", 10_000, "owner_salary")])  # accepted: nothing rejected
    assert "qoe" not in keys(ok)
    _, over = run(addbacks=[AddBack("savings", 900_000, "pro_forma")])  # more than the SDE: not applied
    assert "qoe" not in keys(over)


def test_qoe_lists_every_true_reason():
    _, d = run(asking_price=3_500_000, sde=900_000, revenue=1_500_000,
               addbacks=[AddBack("savings", 40_000, "pro_forma")])
    text = item(d, "qoe").text
    assert text.count("; ") == 2 and "the price (" in text and "SDE) is" in text and "add-backs" in text


def test_a_clean_mid_price_listing_has_nothing_to_plan_for():
    _, d = run()
    assert d.items == ()


def test_qoe_skips_a_reason_whose_input_is_missing():
    _, d = run(asking_price=None, sde=None)
    assert d.items == ()


def test_qoe_title_and_body_explain_the_term():
    _, d = run(asking_price=3_000_000, sde=900_000, revenue=9_000_000)
    t = item(d, "qoe")
    assert t.title == "Quality of earnings (QoE) review likely needed"
    assert t.text.startswith("A QoE review is when an accountant checks the seller's profit figures against tax returns")


# --- lease shorter than the loan (read from the listing's own text) ---

def test_lease_fires_below_the_loan_term_only():
    assert SPEC.assumptions.term_years == 10
    _, short = run(raw={LEASE_FIELD: "9"})
    _, equal = run(raw={LEASE_FIELD: "10"})
    _, long = run(raw={LEASE_FIELD: "15"})
    assert keys(short) == ["lease"] and keys(equal) == [] and keys(long) == []
    assert "9 years are left on the lease" in short.items[0].text and "runs 10 years" in short.items[0].text


def test_lease_ratio_moves_the_line():
    strict = replace(SPEC, diligence=replace(SPEC.diligence, lease_cover_ratio=1.5))
    loose = replace(SPEC, diligence=replace(SPEC.diligence, lease_cover_ratio=0.5))
    assert keys(run(strict, raw={LEASE_FIELD: "12"})[1]) == ["lease"]
    assert keys(run(loose, raw={LEASE_FIELD: "9"})[1]) == []
    assert keys(run(loose, raw={LEASE_FIELD: "4"})[1]) == ["lease"]


@pytest.mark.parametrize("raw", ["", "  ", "abc", "-3", "ten years", "nan"])
def test_a_blank_or_bad_lease_is_not_stated_and_raises_no_issue(raw):
    r, d = run(raw={LEASE_FIELD: raw})
    assert keys(d) == [] and "lease term" in d.not_stated
    assert r.listing.issues == [] and not r.has_data_issues


def test_a_lease_of_zero_years_is_stated():
    _, d = run(raw={LEASE_FIELD: "0"})
    assert keys(d) == ["lease"]


# --- replacing a working owner ---

def test_owner_fires_at_the_hours_line_not_below():
    assert SPEC.diligence.owner_hours_min == 20
    assert keys(run(raw={HOURS_FIELD: "19"})[1]) == []
    assert keys(run(raw={HOURS_FIELD: "20"})[1]) == ["owner"]
    assert keys(run(raw={HOURS_FIELD: "60"})[1]) == ["owner"]


@pytest.mark.parametrize("raw", ["", "-5", "full time", "abc"])
def test_a_bad_hours_value_is_not_stated(raw):
    r, d = run(raw={HOURS_FIELD: raw})
    assert keys(d) == [] and "owner's weekly hours" in d.not_stated and r.listing.issues == []


def test_owner_money_sentence_matches_the_calculated_numbers():
    r, d = run(raw={HOURS_FIELD: "50"})
    m, text = r.metrics, item(d, "owner").text
    assert m.cash_flow_for_debt == r.listing.sde - m.manager_salary  # what dscr and cash return use
    assert f"Equanta assumes ${m.manager_salary:,.0f} a year, which leaves ${m.cash_flow_for_debt:,.0f} of the listed $200,000." in text
    assert "already use the lower figure, so no score changes" in text


def test_owner_drops_the_money_sentence_without_a_salary_or_sde():
    r = score_listing(listing(raw={HOURS_FIELD: "50"}), SPEC)
    r.metrics.manager_salary = None
    text = item(diligence(r, SPEC), "owner").text
    assert "Equanta assumes" not in text and "no score changes" not in text
    assert text.startswith("The listing says the owner works 50 hours a week") and "you would be working those hours" in text
    _, nosde = run(sde=None, raw={HOURS_FIELD: "50"})
    assert "Equanta assumes" not in item(nosde, "owner").text


# --- missing data ---

def test_not_stated_line_names_only_what_is_missing():
    _, both = run()
    assert both.not_stated == ("Not stated in the listing, so not checked: lease term, owner's weekly hours. "
                               "Ask the broker for both.")
    _, no_hours = run(raw={LEASE_FIELD: "12"})
    assert no_hours.not_stated == "Not stated in the listing, so not checked: owner's weekly hours. Ask the broker for it."
    _, no_lease = run(raw={HOURS_FIELD: "5"})
    assert no_lease.not_stated == "Not stated in the listing, so not checked: lease term. Ask the broker for it."
    _, none = run(raw={LEASE_FIELD: "12", HOURS_FIELD: "5"})
    assert none.not_stated == ""


def test_the_checklist_is_always_there():
    for kw in ({}, {"raw": {LEASE_FIELD: "1", HOURS_FIELD: "60"}}, {"asking_price": None}):
        assert run(**kw)[1].checklist == CHECKLIST
    assert "general, not specific to this listing" in CHECKLIST


# --- wording ---

def all_text(d):
    return " ".join([*(t.title + " " + t.text for t in d.items), d.not_stated, d.checklist])


def test_qoe_is_never_used_without_the_full_name():
    r, d = run(asking_price=3_500_000, sde=900_000, addbacks=[AddBack("x", 40_000, "pro_forma")],
               raw={LEASE_FIELD: "3", HOURS_FIELD: "60"})
    text = all_text(d)
    assert "QoE" in text and "quality of earnings" in text.lower()
    assert text.lower().index("quality of earnings") < text.index("QoE")
    assert "QoE" not in INTRO and "QoE" not in CHECKLIST


def test_plain_words_no_bare_jargon():
    r, d = run(asking_price=3_500_000, sde=900_000, raw={LEASE_FIELD: "3", HOURS_FIELD: "60"})
    for term in ("SDE", "DSCR"):
        for m in re.finditer(rf"(?<![\w(]){term}(?![\w)])", all_text(d)):
            pytest.fail(f"bare {term} in diligence text")
    assert "EBITDA" not in all_text(d)


# --- config ---

def toml():
    return tomllib.loads((ROOT / "config.toml").read_text())


def test_both_tomls_carry_the_diligence_table():
    for cfg in (DEFAULT, SPEC):
        assert (cfg.diligence.lease_cover_ratio, cfg.diligence.owner_hours_min) == (1.0, 20)


def test_shipped_comments_name_the_source_and_the_assumption():
    text = (ROOT / "config.toml").read_text().split("[diligence]")[1].split("\n[")[0]
    assert "SOP 50 10 8.1" in text and "Leasing Space" in text and "ASSUMPTION" in text


@pytest.mark.parametrize("key,bad", [
    ("lease_cover_ratio", 0), ("lease_cover_ratio", -1), ("lease_cover_ratio", "1"), ("lease_cover_ratio", True),
    ("owner_hours_min", 0), ("owner_hours_min", -5), ("owner_hours_min", "20"), ("owner_hours_min", 169),
    ("owner_hours_min", float("inf")),
])
def test_bad_diligence_settings_are_refused(key, bad):
    data = toml()
    data["diligence"][key] = bad
    with pytest.raises(ConfigError, match=f"diligence.{key}"):
        parse_config(data)


def test_a_missing_diligence_table_or_key_is_refused():
    data = toml()
    del data["diligence"]["owner_hours_min"]
    with pytest.raises(ConfigError, match="diligence.owner_hours_min"):
        parse_config(data)
    data = toml()
    del data["diligence"]
    with pytest.raises(ConfigError, match="diligence"):
        parse_config(data)


# --- where it shows ---

def qoe_listing():
    return score_listing(listing(asking_price=3_500_000, sde=900_000, revenue=9_000_000, origin="portfolio #1"), DEFAULT)


def memo_for(result, cfg=DEFAULT):
    return render_memo(1, 1, result, cfg, "2026-12-08")


def test_memo_shows_the_section_once_between_red_flags_and_the_rest():
    memo = memo_for(qoe_listing())
    assert memo.count(f"## {HEADING}") == 1
    assert memo.index("## Red flags to verify") < memo.index(f"## {HEADING}") < memo.index("## Questions to send the seller")
    assert INTRO in memo and CHECKLIST in memo and "Quality of earnings (QoE) review likely needed" in memo


def test_memo_not_stated_line_only_when_needed():
    quiet = score_listing(listing(raw={LEASE_FIELD: "12", HOURS_FIELD: "5"}), DEFAULT)
    assert "Not stated in the listing" not in memo_for(quiet) and CHECKLIST in memo_for(quiet)
    assert "Not stated in the listing, so not checked: lease term, owner's weekly hours" in memo_for(qoe_listing())


def test_diligence_is_not_a_red_flag_and_never_counted():
    r = qoe_listing()
    assert not any("quality of earnings" in f.lower() or "QoE" in f for f in r.flags)
    memo = memo_for(r)
    block = memo.split("## Red flags to verify")[1].split("\n## ")[0]
    assert "Diligence" not in block


def test_page_shows_it_once_per_listing_with_the_checklist():
    r = qoe_listing()
    html = render_page([r], DEFAULT, today="2026-12-08")
    assert html.count(f"<h4>{HEADING}</h4>") == 1 and html.count(escape(CHECKLIST)) == 1
    assert "Quality of earnings (QoE) review likely needed" in html


def render_listing(results):
    return listing_view.render(1, len(results), results[0], DEFAULT, TODAY, **KW, cash=None)


def test_web_listing_shows_the_card_after_red_flags_before_the_earnings_cut():
    results = build(fixture_entries())
    html = render_listing(results)
    assert html.count(f">{HEADING}</h2>") == 1 and html.count(escape(CHECKLIST)) == 1
    assert html.index('id="rf"') < html.index('id="dd"') < html.index('id="hc"')


def test_web_listing_glosses_the_words_like_the_sba_card():
    # a bare "SDE" would read "cash flow (SDE)"; the text already says it that way, so it never nests
    html = render_listing(build(fixture_entries()))
    card = html.split('id="dd"')[1].split("</section>")[0]
    assert "(cash flow (SDE))" not in card and "cash flow (SDE) (SDE)" not in card


# --- review fixes ---

@pytest.mark.parametrize("raw", ["200", "1k", "1e3", "169", "0", "-3"])
def test_owner_hours_beyond_a_week_or_not_above_zero_are_not_stated(raw):
    r, d = run(raw={HOURS_FIELD: raw})
    assert keys(d) == [] and "owner's weekly hours" in d.not_stated and r.listing.issues == []


def test_owner_hours_of_a_full_week_are_stated():
    assert keys(run(raw={HOURS_FIELD: "168"})[1]) == ["owner"]


def test_no_lease_warning_without_a_bank_loan():
    _, no_price = run(asking_price=None, raw={LEASE_FIELD: "3"})
    assert "lease" not in keys(no_price)
    r, no_loan = run(seller_financing_pct=0.9, raw={LEASE_FIELD: "3"})  # the seller note covers it all
    assert not r.metrics.loan
    assert keys(no_loan) == [] and no_loan.not_stated.endswith("owner's weekly hours. Ask the broker for it.")
    assert keys(run(raw={LEASE_FIELD: "3"})[1]) == ["lease"]


def test_an_unreadable_value_is_not_called_not_stated():
    _, d = run(raw={LEASE_FIELD: "forty", HOURS_FIELD: ""})
    assert d.not_stated == ("Not stated as a usable number in the listing, so not checked: lease term. "
                            "Not stated in the listing, so not checked: owner's weekly hours. Ask the broker for both.")
    _, only = run(raw={LEASE_FIELD: "12", HOURS_FIELD: "forty"})
    assert only.not_stated == ("Not stated as a usable number in the listing, so not checked: owner's weekly hours. "
                               "Ask the broker for it.")
    _, blank = run(raw={LEASE_FIELD: "12", HOURS_FIELD: " "})
    assert blank.not_stated == "Not stated in the listing, so not checked: owner's weekly hours. Ask the broker for it."


def test_the_diligence_list_class_leaves_the_status_chip_alone():
    html = render_page([qoe_listing()], DEFAULT, today="2026-12-08")
    assert ".status.diligence { color: var(--ochre); }" in html and ".status.diligence::before" in html
    assert 'class="dd-list"' in html and 'class="diligence"' not in html
    assert ".dd-list li" in html
    assert not re.search(r"(?m)^\.diligence\b", html)  # no bare .diligence rule left to clash with the chip


def test_sba_is_spelled_out_on_first_use():
    _, d = run(asking_price=3_500_000, sde=900_000, revenue=9_000_000)
    text = item(d, "qoe").text
    assert "where SBA (US Small Business Administration) lenders ask for one" in text
    assert text.count("SBA") == 1


def test_the_web_card_keeps_its_paragraphs_apart():
    css = (ROOT / "src" / "equanta" / "web" / "static" / "style.css").read_text()
    assert ".diligence p + p { margin-top: 12px; }" in css
    html = render_listing(build(fixture_entries()))
    card = html.split('id="dd"')[1].split("</section>")[0]
    assert 'class="card mt-24 diligence"' in html and card.count("<p ") >= 2  # intro and checklist at least
