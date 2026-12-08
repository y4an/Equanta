"""afford.py: highest price the earnings support, cash limits and the lender view (pure math)."""

import pytest

from conftest import DEFAULT, SPEC
from equanta.afford import (AddBack, CashLimits, Highest, PriceLimits, cash_limits, highest, lender_view,
                            price_limits)
from equanta.formulas import annual_debt_service, bank_rate, monthly_payment

STEP = 1_000  # the price rounding the plan pins (round down to the nearest $1,000)


def _debt(loan, cfg):
    rate = bank_rate(loan, cfg.loan_rate)
    return annual_debt_service(monthly_payment(loan, rate, cfg.sba.max_term_years_business))


def _oracle(cf, cfg):
    """Slow and plain: try every price from $1,000 up to the cap; the highest that passes DSCR."""
    down = cfg.sba.min_equity_injection
    cap = int(cfg.sba.max_loan / (1 - down) // STEP * STEP)
    best = None
    for price in range(STEP, cap + STEP, STEP):
        if price > cap:
            break
        debt = _debt(price * (1 - down), cfg)
        if debt > 0 and cf / debt >= cfg.sba.min_dscr:
            best = price
    return best


def _edge_cash_flows(cfg):
    """Cash flows that put the bank loan on, just under and just over each rate-tier edge."""
    out = []
    for edge in (50_000, 250_000, 350_000):
        for loan in (edge - 2_000, edge - 1_000, edge, edge + 1_000, edge + 2_000):
            out.append(round(cfg.sba.min_dscr * _debt(loan, cfg)))
            out.append(round(cfg.sba.min_dscr * _debt(loan, cfg)) - 1)
    return out


def test_worked_example_top_tier():
    lim = price_limits(200_000, DEFAULT)
    assert lim.earnings == 1_121_000
    assert lim.rate == 0.10  # prime 0.07 + 0.03 spread; loan 1,008,948.84 at the top tier
    assert lim.cap == 5_555_000


@pytest.mark.parametrize("cfg", [DEFAULT, SPEC], ids=["prime_plus", "fixed"])
def test_matches_brute_force_oracle(cfg):
    cash_flows = [5_000, 9_000, 30_000, 45_000, 60_000, 75_000, 200_000, 1_200_000] + _edge_cash_flows(cfg)
    for cf in cash_flows:
        assert price_limits(cf, cfg).earnings == _oracle(cf, cfg), cf


def test_oracle_covers_a_tier_where_the_higher_tier_passes_and_the_lower_fails():
    # loan 351,000 sits in the 10% tier; the same earnings cannot carry a loan of 350,000 at 11.5%
    cf = round(DEFAULT.sba.min_dscr * _debt(351_000, DEFAULT))
    price = price_limits(cf, DEFAULT).earnings
    assert price == _oracle(cf, DEFAULT)
    assert price * 0.9 > 350_000
    down_price = (350_000 / 0.9) // STEP * STEP
    assert cf / _debt(down_price * 0.9, DEFAULT) < DEFAULT.sba.min_dscr


def test_cap_limit():
    lim = price_limits(10_000_000, DEFAULT)
    assert lim.cap == 5_555_000
    assert lim.earnings == lim.cap
    assert highest(lim, None) == Highest(5_555_000, "cap")


def test_cap_beats_a_tie_with_earnings_but_not_a_lower_cash_limit():
    lim = price_limits(10_000_000, DEFAULT)
    assert highest(lim, cash_limits(1_000_000, DEFAULT)).limit == "cap"
    assert highest(lim, cash_limits(400_000, DEFAULT)) == Highest(4_000_000, "cash")


@pytest.mark.parametrize("cf", [None, 0, -1])
def test_no_cash_flow(cf):
    lim = price_limits(cf, DEFAULT)
    assert lim.earnings is None and lim.rate is None
    assert lim.note == "Needs cash flow (SDE) to work out."
    assert lim.cap == 5_555_000
    assert highest(lim, None) == Highest(None, "earnings")


def test_earnings_too_small_for_any_price():
    lim = price_limits(100, DEFAULT)
    assert lim.earnings is None and lim.note != ""
    assert lim.earnings == _oracle(100, DEFAULT)


def test_note_is_blank_when_a_price_is_found():
    assert price_limits(200_000, DEFAULT).note == ""


def test_the_price_found_passes_and_one_more_step_does_not():
    for cf in (45_000, 200_000, 777_777):
        price = price_limits(cf, DEFAULT).earnings
        assert cf / _debt(price * 0.9, DEFAULT) >= DEFAULT.sba.min_dscr
        assert cf / _debt((price + STEP) * 0.9, DEFAULT) < DEFAULT.sba.min_dscr


def test_cash_limits():
    assert cash_limits(150_000, DEFAULT) == CashLimits(1_500_000, 3_000_000)
    assert highest(price_limits(200_000, DEFAULT), cash_limits(100_000, DEFAULT)) == Highest(1_000_000, "cash")


def test_cash_limits_round_down_to_a_thousand():
    assert cash_limits(123_456, DEFAULT) == CashLimits(1_234_000, 2_469_000)


def test_highest_earnings_when_cash_covers_more():
    assert highest(price_limits(200_000, DEFAULT), cash_limits(500_000, DEFAULT)) == Highest(1_121_000, "earnings")


def test_highest_ties_prefer_earnings_then_cash():
    lim = PriceLimits(1_000_000, 5_555_000, 0.1, "")
    assert highest(lim, CashLimits(1_000_000, 2_000_000)) == Highest(1_000_000, "earnings")
    cap_lim = PriceLimits(6_000_000, 5_555_000, 0.1, "")
    assert highest(cap_lim, CashLimits(5_555_000, 9_000_000)) == Highest(5_555_000, "cash")


def test_price_limits_return_types():
    lim = price_limits(200_000, DEFAULT)
    assert isinstance(lim, PriceLimits) and isinstance(lim.earnings, int | float)


ROWS = [
    AddBack("Owner salary", 100_000, "owner_salary"),
    AddBack("Legal fees", 20_000, "one_time"),
    AddBack("Projected savings", 30_000, "pro_forma"),
    AddBack("Cash sales", 50_000, "unreported_cash"),
]


def test_lender_view_treatments():
    lv = lender_view(400_000, ROWS, DEFAULT)
    assert lv.applied is True and lv.flag == ""
    assert lv.lender_sde == 320_000
    assert lv.strict_sde == 300_000
    assert lv.rejected_total == 80_000
    assert lv.needs_proof_total == 20_000
    assert lv.rejected_categories == ("pro_forma", "unreported_cash")


def test_lender_view_only_accepted_rows_changes_nothing():
    lv = lender_view(400_000, [AddBack("Salary", 100_000, "owner_salary")], DEFAULT)
    assert (lv.applied, lv.lender_sde, lv.strict_sde, lv.rejected_total) == (True, 400_000, 400_000, 0)
    assert lv.rejected_categories == ()


def test_lender_view_rows_exceed_sde():
    rows = [AddBack("a", 70_000, "owner_salary"), AddBack("b", 50_000, "pro_forma")]
    lv = lender_view(100_000, rows, DEFAULT)
    assert lv.applied is False and lv.lender_sde is None and lv.strict_sde is None
    assert lv.flag == "Your add-backs ($120,000) are more than the listing's SDE now ($100,000); check them."


def test_lender_view_rows_equal_sde_still_apply_and_never_go_below_zero():
    lv = lender_view(100_000, [AddBack("all", 100_000, "pro_forma")], DEFAULT)
    assert lv.applied is True and lv.lender_sde == 0 and lv.strict_sde == 0


def test_lender_view_no_sde():
    lv = lender_view(None, ROWS, DEFAULT)
    assert lv.applied is False and lv.lender_sde is None
    assert lv.flag == "Your add-backs need the listing's SDE; it is blank now."


@pytest.mark.parametrize("sde", [None, 400_000])
def test_lender_view_no_rows(sde):
    lv = lender_view(sde, [], DEFAULT)
    assert lv.applied is False and lv.flag == "" and lv.lender_sde is None
    assert (lv.rejected_total, lv.needs_proof_total, lv.rejected_categories) == (0, 0, ())


def test_lender_view_counts_a_repeated_category_once():
    rows = [AddBack("a", 10, "pro_forma"), AddBack("b", 20, "unreported_cash"), AddBack("c", 5, "pro_forma")]
    lv = lender_view(1_000, rows, DEFAULT)
    assert lv.rejected_categories == ("pro_forma", "unreported_cash") and lv.rejected_total == 35


def test_lender_view_unknown_category_counts_as_needs_proof():
    lv = lender_view(1_000, [AddBack("x", 100, "no_such_category")], DEFAULT)
    assert lv.applied is True and lv.needs_proof_total == 100 and lv.lender_sde == 1_000 and lv.strict_sde == 900


# --- review fix: the price step comes from config ---

def test_the_price_step_is_the_configured_one():
    from dataclasses import replace
    cfg = replace(DEFAULT, afford=replace(DEFAULT.afford, price_step=500))
    assert cash_limits(150_250, cfg).at_min_down == 1_502_500
    assert price_limits(200_000, cfg).earnings % 500 == 0
    assert price_limits(200_000, cfg).earnings >= price_limits(200_000, DEFAULT).earnings
