from dataclasses import replace
from pathlib import Path

import pytest

from conftest import SPEC
from equanta.models import Issue, Listing
from equanta.scoring import (
    linear_high_is_good,
    linear_low_is_good,
    rank,
    score_listing,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = SPEC


def listing(**kw):
    base = dict(
        row=2,
        name="Test Co",
        asking_price=600_000,
        revenue=1_500_000,
        sde=200_000,
        industry="HVAC",
        years_in_business=10,
        reason_for_sale="retiring",
    )
    base.update(kw)
    return Listing(**base)


def part(result, name):
    return next(p for p in result.parts if p.name == name)


@pytest.mark.parametrize("x,expected", [(1.0, 100), (2.0, 100), (4.0, 50), (6.0, 0), (9.0, 0)])
def test_multiple_curve(x, expected):
    assert linear_low_is_good(x, 2.0, 6.0) == pytest.approx(expected)


@pytest.mark.parametrize("x,expected", [(3.0, 100), (2.0, 100), (1.5, 50), (1.25, 25), (1.0, 0), (-1, 0)])
def test_dscr_curve(x, expected):
    assert linear_high_is_good(x, 2.0, 1.0) == pytest.approx(expected)


def test_worked_example_breakdown():
    r = score_listing(listing(), CFG)
    assert part(r, "Price vs market").score == pytest.approx(75)  # 3.0x
    assert part(r, "Debt safety").score == pytest.approx(57.65, abs=0.01)  # 1.5765
    assert part(r, "Industry fit").score == 75  # hvac in table
    assert part(r, "Risk flags").score == 100
    assert part(r, "Data completeness").score == 100
    # total is the sum of weighted parts
    assert r.total == pytest.approx(sum(p.score * p.weight for p in r.parts))
    assert r.total == pytest.approx(0.3 * 75 + 0.3 * 57.6483 + 0.15 * 75 + 15 + 10, abs=0.01)
    assert r.red_flags == []


def test_weights_match_spec():
    r = score_listing(listing(), CFG)
    assert [p.weight for p in r.parts] == [0.30, 0.30, 0.15, 0.15, 0.10]


def test_unknown_industry_scores_50():
    r = score_listing(listing(industry="Space Tourism"), CFG)
    assert part(r, "Industry fit").score == 50
    assert "default" in part(r, "Industry fit").note


def test_all_three_risk_flags():
    r = score_listing(listing(sde=800_000, years_in_business=2, reason_for_sale=None), CFG)
    assert part(r, "Risk flags").score == 0
    text = " ".join(r.red_flags)
    assert "53% of revenue" in text
    assert "2 years" in text
    assert "No reason for sale" in text


def test_one_risk_flag():
    r = score_listing(listing(years_in_business=1), CFG)
    assert part(r, "Risk flags").score == pytest.approx(66.66)


def test_low_dscr_is_red_flag():
    r = score_listing(listing(sde=90_000), CFG)
    assert any("below 1.25" in f for f in r.red_flags)


def test_sde_zero_scores_zero_and_flags():
    r = score_listing(listing(sde=0), CFG)
    assert part(r, "Price vs market").score == 0
    assert part(r, "Price vs market").raw == "n/a"
    assert any("sde is 0" in f for f in r.red_flags)


def test_no_bank_debt_scores_full_dscr():
    cfg = replace(CFG, assumptions=replace(CFG.assumptions, down_payment=1.0))
    r = score_listing(listing(), cfg)
    assert part(r, "Debt safety").score == 100
    assert part(r, "Debt safety").note == "no debt"


def test_completeness_counts_bad_fields():
    l = listing(sde=None, industry=None)
    l.issues = [Issue("sde", "", "missing"), Issue("industry", "", "missing")]
    r = score_listing(l, CFG)
    assert part(r, "Data completeness").score == pytest.approx(75)  # 6/8
    # sde is named by the metric notes, industry only by the data line
    assert "multiple: missing sde" in r.red_flags
    assert not any(f.startswith("Data: sde") for f in r.red_flags)
    assert "Data: industry missing" in r.red_flags


def test_rank_puts_data_issues_last():
    good = score_listing(listing(name="Good"), CFG)
    weak = score_listing(listing(name="Weak", sde=90_000), CFG)
    messy = score_listing(listing(name="Messy"), CFG)
    messy.listing.issues = [Issue("reason_for_sale", "", "missing")]
    ranked = rank([messy, weak, good])
    assert [r.listing.name for r in ranked] == ["Good", "Weak", "Messy"]


def test_suspect_sde_caps_total():
    # sde 57% of revenue: great multiple and dscr, but capped
    r = score_listing(listing(revenue=400_000, sde=230_000, asking_price=180_000), CFG)
    assert r.raw_total > 50
    assert r.capped and r.total == 50
    assert "capped at 50" in r.cap_reason


def test_cap_not_applied_at_or_under_limit():
    r = score_listing(listing(revenue=400_000, sde=200_000), CFG)  # exactly 50%
    assert r.cap is None and not r.capped
    assert r.total == r.raw_total


def test_cap_of_100_turns_rule_off():
    cfg = replace(CFG, scoring=replace(CFG.scoring, suspect_sde_cap=100))
    r = score_listing(listing(revenue=400_000, sde=230_000, asking_price=180_000), cfg)
    assert not r.capped


# v0.2: industry benchmarks and sanity checks

from equanta.config import Industry  # noqa: E402


def with_industry(**kw):
    return replace(CFG, industries={**CFG.industries, "pest control": Industry(**kw)})


def test_benchmark_shifts_multiple_range():
    # median 2.4x -> 100 at 1.8x, 0 at 4.2x; 3.0x lands at 50
    cfg = with_industry(fit=70, multiple_median=2.4)
    r = score_listing(listing(industry="Pest Control"), cfg)
    p = part(r, "Price vs market")
    assert p.score == pytest.approx(50)
    assert "industry median 2.4x" in p.note


def test_no_benchmark_uses_default_range():
    r = score_listing(listing(), CFG)  # hvac in spec config has no median
    assert part(r, "Price vs market").score == pytest.approx(75)
    assert "default range" in part(r, "Price vs market").note


def test_benchmark_margin_flag_and_cap():
    # typical 20% -> flag above 35%; 40% margin is flagged and capped
    cfg = with_industry(fit=70, sde_margin_typical=0.20)
    r = score_listing(listing(industry="pest control", sde=400_000, revenue=1_000_000), cfg)
    assert any("over 35%" in f and "typical 20%" in f for f in r.red_flags)
    assert r.cap == 50


def test_benchmark_margin_under_limit_not_flagged():
    cfg = with_industry(fit=70, sde_margin_typical=0.20)
    r = score_listing(listing(industry="pest control", sde=300_000, revenue=1_000_000), cfg)
    assert r.cap is None


def test_sanity_sde_over_revenue():
    r = score_listing(listing(sde=2_000_000, revenue=1_000_000), CFG)
    assert any("larger than revenue" in f for f in r.red_flags)


@pytest.mark.parametrize("kw,text", [
    (dict(asking_price=50_000), "under 0.5x"),
    (dict(asking_price=6_000_000, revenue=10_000_000), "x SDE (over 10x)"),
    (dict(asking_price=6_000_000), "x revenue (over 3x)"),
    (dict(years_in_business=1990), "looks like a typo"),
])
def test_sanity_flags(kw, text):
    r = score_listing(listing(**kw), CFG)
    assert any(text in f for f in r.red_flags), r.red_flags


def test_clean_listing_has_no_sanity_flags():
    assert score_listing(listing(), CFG).red_flags == []


@pytest.mark.parametrize("raw,flagged", [("1", True), (" 1 ", True), ("1.0", True), ("1%", False), ("100%", False), ("0.10", False)])
def test_seller_financing_one_is_flagged(raw, flagged):
    # "1" means 100%; warn in case the user meant 1% (P7)
    l = listing(seller_financing_pct=1.0 if flagged else 0.1, raw={"seller_financing_pct": raw})
    r = score_listing(l, CFG)
    hit = any("read as 100%" in f for f in r.red_flags)
    assert hit is flagged, r.red_flags


def test_seller_financing_one_flagged_from_csv(tmp_path):
    # same check, but through the real CSV reader
    from equanta.ingest import read_listings
    p = tmp_path / "in.csv"
    p.write_text(
        "name,asking_price,revenue,sde,industry,years_in_business,reason_for_sale,seller_financing_pct\n"
        "Co,600000,1500000,200000,HVAC,10,Retiring,1\n"
    )
    [l] = read_listings(p)
    assert l.seller_financing_pct == 1.0
    assert any("read as 100%" in f for f in score_listing(l, CFG).red_flags)


# --- the same missing field is flagged once ---------------------------------

def test_missing_reason_for_sale_is_flagged_once():
    l = listing(reason_for_sale=None)
    l.issues = [Issue("reason_for_sale", "", "missing")]
    r = score_listing(l, CFG)
    assert [f for f in r.red_flags if "reason" in f.lower()] == ["No reason for sale given"]
    # the penalty and completeness still count it
    assert part(r, "Risk flags").raw == "1 flag"
    assert part(r, "Data completeness").score == pytest.approx(87.5)  # 7/8


def test_missing_sde_has_no_data_line_when_a_metric_note_says_it():
    l = listing(sde=None)
    l.issues = [Issue("sde", "", "missing")]
    r = score_listing(l, CFG)
    assert "multiple: missing sde" in r.red_flags
    assert not any(f.startswith("Data: sde") for f in r.red_flags)
    assert part(r, "Data completeness").score == pytest.approx(87.5)


def test_invalid_value_keeps_its_data_line():
    l = listing(sde=None)
    l.issues = [Issue("sde", "n/a", "not a number")]
    r = score_listing(l, CFG)
    assert 'Data: sde not a number ("n/a")' in r.red_flags


def test_missing_field_nothing_else_mentions_keeps_its_data_line():
    l = listing(years_in_business=None)
    l.issues = [Issue("years_in_business", "", "missing")]
    r = score_listing(l, CFG)
    assert "Data: years_in_business missing" in r.red_flags


def test_missing_price_is_flagged_once_per_field():
    l = listing(asking_price=None, revenue=None)
    l.issues = [Issue("asking_price", "", "missing"), Issue("revenue", "", "missing")]
    r = score_listing(l, CFG)
    assert not any(f.startswith("Data:") for f in r.red_flags)


def test_note_says_average_when_the_figure_is_an_average():
    r = score_listing(listing(industry="Pest Control"), with_industry(fit=70, multiple_median=2.4, multiple_basis="average"))
    note = part(r, "Price vs market").note
    assert "industry average 2.4x" in note and "median" not in note


def test_median_and_average_score_the_same():
    # the basis only changes the word beside the figure, never the score or the points
    med = score_listing(listing(industry="Pest Control"), with_industry(fit=70, multiple_median=2.4, multiple_basis="median"))
    avg = score_listing(listing(industry="Pest Control"), with_industry(fit=70, multiple_median=2.4, multiple_basis="average"))
    assert med.total == avg.total
    for a, b in zip(med.parts, avg.parts):
        assert (a.name, a.score, a.points) == (b.name, b.score, b.points)
    assert "median" in part(med, "Price vs market").note and "average" in part(avg, "Price vs market").note
