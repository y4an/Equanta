import pytest

from equanta import formulas as f
from dataclasses import replace

from conftest import SPEC
from equanta.models import Listing

A = SPEC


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
    a = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=1.0))
    m = f.compute_metrics(listing(), a)
    assert m.loan == 0
    assert m.monthly_payment == 0
    assert m.dscr is None
    assert m.notes["dscr"] == "no debt"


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
    from equanta.models import Issue
    l = listing()
    l.issues = [Issue("seller_financing_pct", "abc", "not a number")]
    m = f.compute_metrics(l, A)
    assert m.loan is None and m.dscr is None
    assert m.notes["loan"] == "seller_financing_pct is invalid"


def test_na_reason_names_only_missing_field():
    m = f.compute_metrics(listing(sde=None), A)
    assert m.notes["multiple"] == "missing sde"


# v0.2: rate tiers, scaled salary, seller note in DSCR

from conftest import DEFAULT  # noqa: E402
from equanta.config import LoanRate, ManagerSalary, RateTier  # noqa: E402

TIERS = LoanRate("prime_plus", 0.10, 0.07, (
    RateTier(50_000, 0.065), RateTier(250_000, 0.06),
    RateTier(350_000, 0.045), RateTier(float("inf"), 0.03),
))


@pytest.mark.parametrize("loan_amt,rate", [
    (40_000, 0.135), (50_000, 0.135), (200_000, 0.13),
    (300_000, 0.115), (350_000, 0.115), (480_000, 0.10),
])
def test_bank_rate_tiers(loan_amt, rate):
    assert f.bank_rate(loan_amt, TIERS) == pytest.approx(rate)


def test_bank_rate_fixed_mode():
    assert f.bank_rate(40_000, replace(TIERS, mode="fixed")) == 0.10


MS = ManagerSalary("scaled", 80_000, 0.08, 50_000, 105_770)


@pytest.mark.parametrize("revenue,salary,how", [
    (1_000_000, 80_000, "8% of revenue"),
    (300_000, 50_000, "raised to floor"),
    (2_000_000, 105_770, "capped at max"),
])
def test_scaled_salary(revenue, salary, how):
    got, text = f.manager_salary(revenue, MS)
    assert got == pytest.approx(salary)
    assert how in text


def test_scaled_salary_without_revenue_falls_back():
    got, text = f.manager_salary(None, MS)
    assert got == 80_000 and "revenue unknown" in text


def test_fixed_salary_mode():
    assert f.manager_salary(2_000_000, replace(MS, mode="fixed"))[0] == 80_000


def test_seller_note_counts_in_dscr():
    # 10% seller note on 600k: 60k at 7% over 7 yrs
    cfg = replace(SPEC, seller_note=replace(SPEC.seller_note, include_in_dscr=True))
    m = f.compute_metrics(listing(seller_financing_pct=0.10), cfg)
    seller = f.monthly_payment(60_000, 0.07, 7) * 12
    assert m.seller_annual_debt_service == pytest.approx(seller)
    assert m.total_debt_service == pytest.approx(m.annual_debt_service + seller)
    assert m.dscr == pytest.approx(120_000 / (m.annual_debt_service + seller))
    assert m.dscr_bank_only == pytest.approx(120_000 / m.annual_debt_service)
    assert m.dscr < m.dscr_bank_only


def test_seller_note_left_out_when_configured():
    m = f.compute_metrics(listing(seller_financing_pct=0.10), SPEC)
    assert m.total_debt_service == pytest.approx(m.annual_debt_service)
    assert m.dscr == pytest.approx(m.dscr_bank_only)


def test_all_seller_financed_still_has_dscr():
    # bank loan 0, seller note carries the rest: dscr uses seller payments
    cfg = replace(SPEC, seller_note=replace(SPEC.seller_note, include_in_dscr=True))
    m = f.compute_metrics(listing(seller_financing_pct=0.80), cfg)
    assert m.loan == 0 and m.dscr_bank_only is None
    assert m.dscr is not None and m.dscr > 0


def test_default_config_worked_example():
    # shipped defaults: 480k loan at prime 7% + 3% = 10%, salary capped 105,770
    m = f.compute_metrics(listing(), DEFAULT)
    assert m.annual_rate == pytest.approx(0.10)
    assert m.manager_salary == pytest.approx(105_770)
    assert m.dscr == pytest.approx((200_000 - 105_770) / 76_118.82, abs=0.001)
