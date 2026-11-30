"""SBA 7(a) notes: plain-language checks shown in the memo and on the listing page. Display only."""

import datetime
import tomllib
from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.config import ConfigError, parse_config
from equanta.memo import render_memo
from equanta.models import Listing
from equanta.sba import sba_footer, sba_notes
from equanta.scoring import score_listing


def listing(**kw):
    base = dict(
        row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
        industry="HVAC", years_in_business=10, reason_for_sale="retiring",
    )
    base.update(kw)
    return Listing(**base)


def texts(price=600_000, cfg=SPEC, **kw):
    r = score_listing(listing(asking_price=price, **kw), cfg)
    return [n.text for n in sba_notes(r, cfg)]


def find(lines, word):
    hits = [t for t in lines if word in t]
    assert len(hits) == 1, (word, lines)
    return hits[0]


# --- config ---

def data():
    return tomllib.loads((ROOT / "config.toml").read_text())


def test_shipped_values():
    s = DEFAULT.sba
    assert s.sop == "50 10 8.1" and s.effective == datetime.date(2026, 10, 1)
    assert (s.min_equity_injection, s.min_dscr) == (0.10, 1.25)
    assert (s.qoe_price_threshold, s.appraisal_price_threshold) == (3_000_000, 350_000)
    assert (s.max_term_years_business, s.seller_consultant_max_months) == (10, 24)


def test_spec_config_loads_the_same_section():
    assert SPEC.sba == DEFAULT.sba


@pytest.mark.parametrize("key,bad", [
    ("sop", ""), ("sop", 8), ("effective", "2026-10-01"), ("effective", 5),
    ("min_equity_injection", 1.5), ("min_equity_injection", -0.1), ("min_dscr", 0),
    ("qoe_price_threshold", 0), ("appraisal_price_threshold", -1), ("max_term_years_business", 0),
    ("seller_consultant_max_months", 0), ("seller_consultant_max_months", 2.5), ("min_dscr", "1.25"),
])
def test_bad_sba_values_are_rejected(key, bad):
    d = data()
    d["sba"][key] = bad
    with pytest.raises(ConfigError, match=f"sba.{key}"):
        parse_config(d)


@pytest.mark.parametrize("key", ["sop", "effective", "min_equity_injection", "min_dscr", "qoe_price_threshold",
                                 "appraisal_price_threshold", "max_term_years_business", "seller_consultant_max_months"])
def test_missing_sba_key_is_rejected(key):
    d = data()
    del d["sba"][key]
    with pytest.raises(ConfigError, match=f"sba.{key}"):
        parse_config(d)


def test_missing_sba_section_is_rejected():
    d = data()
    del d["sba"]
    with pytest.raises(ConfigError, match="sba"):
        parse_config(d)


def test_appraisal_threshold_must_be_below_qoe_threshold():
    d = data()
    d["sba"]["appraisal_price_threshold"] = d["sba"]["qoe_price_threshold"] + 1
    with pytest.raises(ConfigError, match="appraisal_price_threshold"):
        parse_config(d)


# --- thresholds ---

def test_quality_of_earnings_at_exactly_three_million():
    assert "A quality of earnings report will be required" in find(texts(3_000_000), "quality of earnings")
    assert "will be required" not in find(texts(2_999_999), "quality of earnings")
    assert "will be required" in find(texts(3_000_001), "quality of earnings")


def test_appraisal_at_exactly_350k():
    assert "An independent appraisal will be required" in find(texts(350_001), "appraisal")
    at = find(texts(350_000), "appraisal")
    assert "will be required" not in at and "own valuation" in at
    assert "will be required" not in find(texts(100_000), "appraisal")


def test_thresholds_come_from_config():
    cfg = replace(SPEC, sba=replace(SPEC.sba, qoe_price_threshold=500_000, appraisal_price_threshold=100_000))
    assert "will be required" in find(texts(500_000, cfg), "quality of earnings")
    assert "will be required" not in find(texts(499_999, cfg), "quality of earnings")
    assert "will be required" in find(texts(100_001, cfg), "appraisal")
    assert "$500,000" in find(texts(499_999, cfg), "quality of earnings")


def test_n_a_price_gets_one_plain_line_and_no_threshold_claims():
    t = texts(None)
    assert find(t, "price is missing")
    assert not any("will be required" in x for x in t)


# --- the other checks ---

def test_down_payment_against_the_minimum():
    ok = find(texts(), "down payment of")
    assert "20%" in ok and "10%" in ok and "meets" in ok
    low = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=0.05))
    t = find(texts(600_000, low), "down payment of")
    assert "5%" in t and "below" in t
    exact = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=0.10))
    assert "meets" in find(texts(600_000, exact), "down payment of")


def test_dscr_against_the_minimum():
    t = find(texts(), "DSCR")
    assert "1.58" in t and "1.25" in t and "meets" in t and "historical" in t
    weak = find(texts(sde=90_000), "DSCR")  # 0.13 under the spec formulas
    assert "0.13" in weak and "below" in weak and "historical" in weak


def test_dscr_unknown_or_no_debt():
    assert "can't be checked" in find(texts(sde=None), "DSCR")
    no_debt = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=1.0))
    assert "no loan" in find(texts(600_000, no_debt), "DSCR").lower()


def test_seller_and_seller_note_lines():
    t = texts()
    assert find(t, "employee") == "The seller can't stay on as an employee; consulting is capped at 24 months."
    assert find(t, "seller note") == (
        "A seller note counts toward your down payment only if it takes no payments for the life of the SBA loan.")


def test_term_against_the_cap():
    assert "within" in find(texts(), "term")
    long_term = replace(SPEC, assumptions=replace(SPEC.assumptions, term_years=15))
    t = find(texts(600_000, long_term), "term")
    assert "15" in t and "10-year" in t and "over" in t


def test_footer_names_the_rules_and_date():
    assert sba_footer(SPEC) == "Rules as of SOP 50 10 8.1 (effective 1 Oct 2026). Confirm with your lender."
    cfg = replace(SPEC, sba=replace(SPEC.sba, sop="50 10 9", effective=datetime.date(2027, 3, 14)))
    assert sba_footer(cfg) == "Rules as of SOP 50 10 9 (effective 14 Mar 2027). Confirm with your lender."


# --- display only ---

def test_scores_and_flags_ignore_the_section():
    other = replace(DEFAULT, sba=replace(DEFAULT.sba, min_dscr=9.0, qoe_price_threshold=1, appraisal_price_threshold=0.5))
    a, b = score_listing(listing(), DEFAULT), score_listing(listing(), other)
    assert (a.total, a.red_flags, a.parts) == (b.total, b.red_flags, b.parts)


def test_memo_has_the_section_before_the_red_flags():
    cfg = SPEC
    memo = render_memo(1, 1, score_listing(listing(asking_price=3_500_000, sde=1_200_000, revenue=4_000_000), cfg), cfg)
    assert "## SBA 7(a) notes" in memo
    assert "A quality of earnings report will be required" in memo
    assert "An independent appraisal will be required" in memo
    assert sba_footer(cfg) in memo
    assert memo.index("## Score breakdown") < memo.index("## SBA 7(a) notes") < memo.index("## Red flags to verify")


def test_memo_section_for_n_a_price():
    memo = render_memo(1, 1, score_listing(listing(asking_price=None), SPEC), SPEC)
    assert "## SBA 7(a) notes" in memo and "price is missing" in memo
