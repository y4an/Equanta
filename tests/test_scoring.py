from dataclasses import replace
from pathlib import Path

import pytest

from screenr.config import load_config
from screenr.models import Issue, Listing
from screenr.scoring import (
    linear_high_is_good,
    linear_low_is_good,
    rank,
    score_listing,
)

ROOT = Path(__file__).resolve().parents[1]
CFG = load_config(ROOT / "config.toml")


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
    assert part(r, "Multiple").score == pytest.approx(75)  # 3.0x
    assert part(r, "DSCR").score == pytest.approx(57.65, abs=0.01)  # 1.5765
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
    assert part(r, "Multiple").score == 0
    assert part(r, "Multiple").raw == "n/a"
    assert any("sde is 0" in f for f in r.red_flags)


def test_no_bank_debt_scores_full_dscr():
    cfg = replace(CFG, assumptions=replace(CFG.assumptions, down_payment=1.0))
    r = score_listing(listing(), cfg)
    assert part(r, "DSCR").score == 100
    assert part(r, "DSCR").note == "no bank debt"


def test_completeness_counts_bad_fields():
    l = listing(sde=None, industry=None)
    l.issues = [Issue("sde", "", "missing"), Issue("industry", "", "missing")]
    r = score_listing(l, CFG)
    assert part(r, "Data completeness").score == pytest.approx(75)  # 6/8
    assert any(f.startswith("Data: sde missing") for f in r.red_flags)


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
