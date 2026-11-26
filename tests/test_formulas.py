from pathlib import Path

import pytest

from screenr import formulas as f
from screenr.config import load_config
from screenr.models import Listing

ROOT = Path(__file__).resolve().parents[1]
A = load_config(ROOT / "config.toml").assumptions


def listing(**kw):
    base = dict(
        row=2,
        name="Test Co",
        asking_price=600_000,
        revenue=1_500_000,
        sde=200_000,
        industry="hvac",
        years_in_business=10,
        reason_for_sale="retiring",
    )
    base.update(kw)
    return Listing(**base)


# Worked examples from the spec


def test_worked_example_multiple_and_price_to_revenue():
    m = f.compute_metrics(listing(), A)
    assert m.multiple == pytest.approx(3.0)
    assert m.price_to_revenue == pytest.approx(0.4)


def test_worked_example_dscr():
    # 480k loan at 10% for 10 yrs; (200k - 80k) / 76,118.82
    m = f.compute_metrics(listing(), A)
    assert m.loan == pytest.approx(480_000)
    assert m.cash_flow_for_debt == 120_000
    assert m.dscr == pytest.approx(1.58, abs=0.005)


def test_worked_example_low_sde_dscr():
    # Spec said 0.39; the formulas give 0.131 (confirmed with user)
    m = f.compute_metrics(listing(sde=90_000), A)
    assert m.dscr == pytest.approx(0.131, abs=0.001)


# Amortization against known values


def test_monthly_payment_standard_mortgage():
    # 100k, 6%, 30 yrs is a textbook 599.55/month
    assert f.monthly_payment(100_000, 0.06, 30) == pytest.approx(599.55, abs=0.01)


def test_monthly_payment_spec_loan():
    assert f.monthly_payment(480_000, 0.10, 10) == pytest.approx(6343.24, abs=0.01)
    assert f.annual_debt_service(6343.24) == pytest.approx(76118.88)


def test_monthly_payment_zero_rate():
    assert f.monthly_payment(120_000, 0.0, 10) == pytest.approx(1000.0)


def test_monthly_payment_zero_principal():
    assert f.monthly_payment(0, 0.10, 10) == 0.0


# Edge cases


def test_sde_zero_no_crash():
    m = f.compute_metrics(listing(sde=0), A)
    assert m.multiple is None
    assert "sde is 0" in m.notes["multiple"]
    assert m.cash_flow_for_debt == -80_000
    assert m.dscr < 0


def test_sde_negative():
    m = f.compute_metrics(listing(sde=-50_000), A)
    assert m.multiple is None
    assert "negative" in m.notes["multiple"]
    assert m.dscr < 0


def test_zero_loan_full_down_payment():
    a = A.__class__(**{**vars(A), "down_payment": 1.0})
    m = f.compute_metrics(listing(), a)
    assert m.loan == 0
    assert m.monthly_payment == 0
    assert m.dscr is None
    assert m.notes["dscr"] == "no bank debt"


def test_seller_financing_reduces_loan():
    m = f.compute_metrics(listing(seller_financing_pct=0.10), A)
    assert m.seller_financing == pytest.approx(60_000)
    assert m.loan == pytest.approx(420_000)
    assert m.dscr > f.compute_metrics(listing(), A).dscr


def test_seller_financing_over_balance_clamps_loan():
    m = f.compute_metrics(listing(seller_financing_pct=0.90), A)
    assert m.loan == 0
    assert "set to 0" in m.notes["loan"]


def test_missing_fields_give_na():
    m = f.compute_metrics(listing(asking_price=None, sde=None, revenue=None), A)
    assert m.multiple is None and m.price_to_revenue is None
    assert m.loan is None and m.dscr is None
    assert set(m.notes) >= {"multiple", "price_to_revenue", "loan", "dscr"}


def test_revenue_zero():
    m = f.compute_metrics(listing(revenue=0), A)
    assert m.price_to_revenue is None


def test_invalid_seller_pct_makes_loan_na():
    from screenr.models import Issue
    l = listing()
    l.issues = [Issue("seller_financing_pct", "abc", "not a number")]
    m = f.compute_metrics(l, A)
    assert m.loan is None and m.dscr is None
    assert m.notes["loan"] == "seller_financing_pct is invalid"


def test_na_reason_names_only_missing_field():
    m = f.compute_metrics(listing(sde=None), A)
    assert m.notes["multiple"] == "missing sde"
