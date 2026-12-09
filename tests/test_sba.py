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
    assert ("SBA requires a quality of earnings report when a new owner buys at $3,000,000 or more."
            in find(texts(3_000_000), "quality of earnings"))
    assert "SBA requires" not in find(texts(2_999_999), "quality of earnings")
    assert "SBA requires" in find(texts(3_000_001), "quality of earnings")


def test_appraisal_at_exactly_350k():
    assert "SBA requires an independent business valuation above $350,000." in find(texts(350_001), "business valuation")
    at = find(texts(350_000), "own valuation")
    assert "SBA requires" not in at and at.endswith("instead of an independent valuation.")
    assert "SBA requires" not in find(texts(100_000), "own valuation")
    assert "appraisal" not in " ".join(texts(350_000) + texts(None)).lower()


def test_thresholds_come_from_config():
    cfg = replace(SPEC, sba=replace(SPEC.sba, qoe_price_threshold=500_000, appraisal_price_threshold=100_000))
    assert "SBA requires" in find(texts(500_000, cfg), "quality of earnings")
    assert "SBA requires" not in find(texts(499_999, cfg), "quality of earnings")
    assert "SBA requires" in find(texts(100_001, cfg), "business valuation")
    assert "$500,000" in find(texts(499_999, cfg), "quality of earnings")


def test_n_a_price_gets_one_plain_line_and_no_threshold_claims():
    t = texts(None)
    assert find(t, "price is missing")
    assert not any("SBA requires" in x for x in t)


# --- the other checks ---

def test_down_payment_against_the_minimum():
    assert find(texts(), "down payment") == (
        "Your down payment is 20% of the price. SBA wants at least 10% of the total project cost "
        "(price plus working capital and fees) as equity, so check the full amount with your lender.")
    low = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=0.05))
    t = find(texts(600_000, low), "down payment")
    assert "5%" in t and "below" in t and "as equity" in t and "in cash" not in t
    exact = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=0.10))
    assert "10% of the price" in find(texts(600_000, exact), "down payment")


def test_dscr_against_the_minimum():
    t = find(texts(), "DSCR")
    assert t.startswith("Equanta's DSCR here is 1.58 (SDE minus a manager's salary, over debt service). ")
    assert "at least 1.25 when buying a business" in t and "(EBITDA)" in t and "the lender's figure can differ" in t
    assert "a seller note counts too unless it takes no payments for the life of the SBA loan." in t
    weak = find(texts(sde=90_000), "DSCR")  # 0.13 under the spec formulas
    assert "is 0.13 (" in weak and "meets" not in weak and "below" not in weak


def test_dscr_line_is_always_info_and_never_pass_or_fail():
    for kw in ({}, {"sde": 90_000}):
        r = score_listing(listing(**kw), SPEC)
        assert [n.kind for n in sba_notes(r, SPEC) if "DSCR" in n.text] == ["info"]
    assert all(n.kind == "info" for n in sba_notes(score_listing(listing(), SPEC), SPEC)[:2])


def test_dscr_line_says_when_the_seller_note_is_left_out():
    left_out = "This DSCR leaves out the seller note's payments."
    assert SPEC.seller_note.include_in_dscr is False and left_out in find(texts(), "DSCR")
    cfg = replace(SPEC, seller_note=replace(SPEC.seller_note, include_in_dscr=True))
    assert left_out not in find(texts(cfg=cfg), "DSCR")


def test_dscr_unknown_or_no_debt():
    assert "can't be checked" in find(texts(sde=None), "DSCR")
    no_debt = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=1.0))
    assert "no loan" in find(texts(600_000, no_debt), "DSCR").lower()


def test_seller_and_seller_note_lines():
    t = texts()
    assert find(t, "consult") == (
        "On a full sale to a new owner, the seller can't stay on as an owner, officer, director or employee; "
        "they may consult for up to 24 months in total. A partial buyout follows different rules.")
    assert find(t, "required equity") == (
        "A seller note counts toward SBA's required equity only if it takes no payments for the life of the SBA loan, "
        "and then for no more than half of it. Equanta models a 2-year standby, which doesn't qualify.")
    cfg = replace(SPEC, seller_note=replace(SPEC.seller_note, standby_years=3))
    assert "a 3-year standby" in find(texts(cfg=cfg), "required equity")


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
    assert "SBA requires a quality of earnings report when a new owner buys at" in memo
    assert "SBA requires an independent business valuation above" in memo
    assert sba_footer(cfg) in memo
    assert memo.index("## Score breakdown") < memo.index("## SBA 7(a) notes") < memo.index("## Red flags to verify")


def test_memo_section_for_n_a_price():
    memo = render_memo(1, 1, score_listing(listing(asking_price=None), SPEC), SPEC)
    assert "## SBA 7(a) notes" in memo and "price is missing" in memo


# --- Lender Match link ---

LENDER_URL = "https://www.sba.gov/funding-programs/loans/lender-match"
LENDER_LINE = ("Need a lender? [SBA Lender Match](" + LENDER_URL + ") (free, from SBA) sends your request "
               "to lenders who make these loans.")


def test_lender_match_url_loads_from_config():
    assert DEFAULT.sba.lender_match_url == LENDER_URL
    assert SPEC.sba.lender_match_url == LENDER_URL


@pytest.mark.parametrize("bad", [
    "", 5, "http://www.sba.gov/x", "https://example.com/lender-match", "https://sba.gov.evil.com/x",
    "https://evilsba.gov/x", "https://www.sba.gov@evil.com/x", "https://www.sba.gov:8443/x",
    "javascript:alert(1)", "www.sba.gov/x", 'https://www.sba.gov/x"onclick="y', "https://www.sba.gov/a b",
    " https://www.sba.gov/x",
])
def test_bad_lender_match_url_is_refused(bad):
    d = data()
    d["sba"]["lender_match_url"] = bad
    with pytest.raises(ConfigError, match="sba.lender_match_url"):
        parse_config(d)


def test_missing_lender_match_url_is_refused():
    d = data()
    del d["sba"]["lender_match_url"]
    with pytest.raises(ConfigError, match="sba.lender_match_url"):
        parse_config(d)


@pytest.mark.parametrize("good", ["https://sba.gov/x", "https://www.sba.gov/a/b?c=1"])
def test_sba_hosts_are_accepted(good):
    d = data()
    d["sba"]["lender_match_url"] = good
    assert parse_config(d).sba.lender_match_url == good


def test_bad_lender_match_url_exits_2(tmp_path, capsys):
    from equanta.cli import main
    cfg = tmp_path / "c.toml"
    cfg.write_text((ROOT / "config.toml").read_text().replace(LENDER_URL, "https://example.com/x"))
    code = main([str(ROOT / "fixtures" / "sample_listings.csv"), "--config", str(cfg), "--out", str(tmp_path / "o")])
    assert code == 2
    assert "sba.lender_match_url" in capsys.readouterr().err


def test_memo_has_the_lender_match_line_after_the_footer():
    memo = render_memo(1, 1, score_listing(listing(), DEFAULT), DEFAULT)
    assert LENDER_LINE in memo
    assert memo.index(sba_footer(DEFAULT)) < memo.index(LENDER_LINE)
    low = memo[memo.index(LENDER_LINE):].split("\n")[0].lower()
    assert "approv" not in low and "qualif" not in low


def test_scores_do_not_depend_on_the_lender_match_link():
    from dataclasses import replace
    from equanta.ingest import read_listings
    other = replace(DEFAULT, sba=replace(DEFAULT.sba, lender_match_url="https://www.sba.gov/other"))
    for l in read_listings(ROOT / "fixtures" / "sample_listings.csv", DEFAULT.sanity):
        a, b = score_listing(l, DEFAULT), score_listing(l, other)
        assert (a.total, a.full_total, a.red_flags) == (b.total, b.full_total, b.red_flags)
