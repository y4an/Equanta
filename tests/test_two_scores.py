"""On paper and Full picture: two scores for a hands-off, low-risk buyer."""

from dataclasses import replace

import pytest

from conftest import DEFAULT, SPEC
from screenr import formulas
from screenr.models import Listing
from screenr.scoring import score_listing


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


# --- Task 1: On paper ---

def test_cash_return_worked_example():
    # (200k cash flow - 120k debt service) / 80k down payment = 100% a year
    assert formulas.cash_return(200_000, 120_000, 80_000) == pytest.approx(1.0)


def test_cash_return_zero_down_na():
    assert formulas.cash_return(1, 0, 0) is None
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.0))
    r = score_listing(listing(), cfg)
    assert r.metrics.cash_return is None
    assert part(r, "Cash return").score == 0
    assert part(r, "Cash return").raw == "n/a"


def test_cash_return_metric_uses_all_debt():
    r = score_listing(listing(seller_financing_pct=0.10), DEFAULT)
    m = r.metrics
    expected = (m.cash_flow_for_debt - m.annual_debt_service - m.seller_annual_debt_service) / (
        600_000 * DEFAULT.assumptions.down_payment
    )
    assert m.cash_return == pytest.approx(expected)


def test_cash_return_no_debt_divides_by_price():
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=1.0))
    r = score_listing(listing(), cfg)
    assert r.metrics.cash_return == pytest.approx(r.metrics.cash_flow_for_debt / 600_000)


def test_cash_return_negative_scores_zero_but_shown():
    r = score_listing(listing(sde=60_000), DEFAULT)
    p = part(r, "Cash return")
    assert r.metrics.cash_return < 0
    assert p.score == 0
    assert p.raw.startswith("-") and p.raw.endswith("% a year")


def test_cash_return_scoring_is_linear():
    from screenr.scoring import linear_high_is_good

    s = DEFAULT.scoring
    assert (s.cash_return_best, s.cash_return_worst) == (0.40, 0.10)
    assert linear_high_is_good(0.25, s.cash_return_best, s.cash_return_worst) == pytest.approx(50)


def test_new_default_weights():
    r = score_listing(listing(), DEFAULT)
    got = [(p.name, p.weight) for p in r.parts]
    assert got == [
        ("Price vs market", 0.25),
        ("Cash return", 0.25),
        ("Debt safety", 0.25),
        ("Risk flags", 0.15),
        ("Data completeness", 0.10),
    ]
    assert sum(w for _, w in got) == pytest.approx(1.0)


def test_spec_breakdown_unchanged():
    r = score_listing(listing(), SPEC)
    got = [(p.name, p.weight) for p in r.parts]
    assert got == [
        ("Price vs market", 0.30),
        ("Debt safety", 0.30),
        ("Industry fit", 0.15),
        ("Risk flags", 0.15),
        ("Data completeness", 0.10),
    ]
