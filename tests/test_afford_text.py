"""The words of the "Can you afford it?" panel (afford_text), for every state, with the pinned copy."""

import pytest

from conftest import DEFAULT
from equanta.afford import AddBack
from equanta.afford_text import FILE, LOCAL, NEEDS_CASH, NEEDS_CASH_FILE, WEB, afford
from equanta.models import Listing
from equanta.report import money
from equanta.scoring import score_listing


def listing(**kw) -> Listing:
    base = dict(row=1, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000, industry="HVAC",
                years_in_business=10, reason_for_sale="retiring", origin="portfolio #1")
    base.update(kw)
    return Listing(**base)


def panel(cash=None, where=WEB, **kw):
    r = score_listing(listing(**kw), DEFAULT)
    return r, afford(r, DEFAULT, cash, where)


def test_earnings_limited_without_cash():
    r, a = panel()
    assert a.headline == f"Highest price the earnings support: {money(r.limits.earnings)}"
    assert a.limited == ""  # the headline already says it
    assert a.assumes == "This assumes the SBA minimum: 10% down, a 10-year loan, no seller payments during the loan."
    assert a.cash == [NEEDS_CASH] == ["Add the cash you can put in, in Settings, to see what your cash covers."]
    assert a.footer == "Screening only, not financial advice."


def test_the_asking_price_line_says_above_or_below():
    r, a = panel(asking_price=1_500_000)
    gap = 1_500_000 - r.limits.earnings
    assert a.ask == (f"Asking $1,500,000 is {money(gap)} ({gap / r.limits.earnings * 100:.0f}%) above what the "
                     "earnings support.")
    r, a = panel(asking_price=300_000)
    gap = r.limits.earnings - 300_000
    assert a.ask == (f"Asking $300,000 is {money(gap)} ({gap / r.limits.earnings * 100:.0f}%) below what the "
                     "earnings support.")
    assert panel(asking_price=None)[1].ask == ""


def test_cash_limited():
    r, a = panel(cash=30_000)
    assert a.headline == "Highest price you can reach: $300,000"
    assert a.limited == "Limited by: your cash."
    assert a.cash == ["Your cash covers up to $300,000 at 10% down.",
                      "If the seller agrees to carry 5% on full standby (no payments for the life of the loan), "
                      "your cash covers the down payment on a price up to $600,000."]


def test_earnings_limited_with_cash_names_it():
    r, a = panel(cash=5_000_000)
    assert a.headline == f"Highest price you can reach: {money(r.limits.earnings)}"
    assert a.limited == "Limited by: the earnings."


def test_cap_limited():
    r, a = panel(sde=10_000_000, revenue=30_000_000, asking_price=6_000_000)
    assert r.limits.earnings >= r.limits.cap
    assert a.headline == f"Highest price the earnings support: {money(r.limits.cap)}"
    assert a.limited == "Limited by: the SBA loan limit."


def test_no_sde_says_what_it_needs():
    _, a = panel(sde=None)
    assert a.headline == "Needs cash flow (SDE) to work out." and a.limited == "" and a.ask == ""


@pytest.mark.parametrize("where,cash,line", [(FILE, 150_000, NEEDS_CASH_FILE), (LOCAL, None, NEEDS_CASH_FILE)])
def test_files_and_no_cash_never_show_cash(where, cash, line):
    _, a = panel(cash=cash, where=where)
    assert a.cash == [line] and "150,000" not in " ".join(a.cash)
    assert line == 'Add your cash on the website or with "equanta profile --cash" to see what your cash covers.'


def test_local_page_shows_the_cash_lines():
    _, a = panel(cash=150_000, where=LOCAL)
    assert a.cash[0] == ("Your cash covers the 10% down payment on a price up to $1,500,000, but the earnings "
                         "keep the price to $528,000 in total.")


def test_notes_and_the_review_threshold():
    _, a = panel(asking_price=2_000_000)
    assert a.notes == ["Earnouts (part of the price paid later only if the business hits targets) aren't "
                       "allowed with an SBA loan.",
                       "The seller can stay on as a paid consultant for up to 24 months.",
                       "The loan can't be more than the lender's valuation of the business."]
    _, a = panel(asking_price=3_000_000)
    assert "A quality-of-earnings review is required at $3,000,000 or more." in a.notes
    assert a.notes[-1] == "The loan can't be more than the lender's valuation of the business."


def rows(*pairs):
    return [AddBack(f"row {i}", amount, cat) for i, (amount, cat) in enumerate(pairs, 1)]


def test_add_backs_applied():
    r, a = panel(addbacks=rows((50_000, "owner_salary"), (20_000, "owner_benefits"), (30_000, "pro_forma")),
                 addbacks_as_of="CIM 2025")
    assert [(x.treatment, x.amount) for x in a.rows] == [("accept", "$50,000"), ("need proof", "$20,000"),
                                                         ("reject", "$30,000")]
    assert a.totals == "Earnings a lender would count: $170,000 (of $200,000). Without proof: $150,000."
    assert a.owner_note == ("Equanta already takes out a manager's salary, so keeping the owner's salary add-back "
                            "isn't double counting.")
    assert a.as_of == "CIM 2025" and a.flag == ""
    # the highest price follows the lender's earnings, not the listing's
    assert a.headline.endswith(money(r.limits.earnings))
    assert r.limits.earnings < score_listing(listing(), DEFAULT).limits.earnings


def test_add_backs_not_applied_show_the_flag_and_the_rows():
    r, a = panel(addbacks=rows((150_000, "owner_salary"), (60_000, "one_time")))
    assert a.flag == "Your add-backs ($210,000) are more than the listing's SDE now ($200,000); check them."
    assert len(a.rows) == 2 and a.totals == ""


def test_an_estimate_for_the_sde_is_said():
    from equanta.actions import Actions
    from equanta.store import MemoryStore
    from test_afford_scoring import BASE, QUOTES, URL
    a = Actions(MemoryStore(), DEFAULT, today=lambda: "2026-12-08")
    a.add_listing({**BASE, "sde": ""}, {k: v for k, v in QUOTES.items() if k != "sde"}, URL)
    figure = {"field": "sde", "value": "$400,000", "kind": "derived", "quote": "Operating profit $400,000",
              "source_title": "Annual report", "as_of": "2020", "source_url": "https://example.com/report",
              "note": "reported profit 400,000"}  # an old derived figure counts as an estimate
    a.save_outside_figures(1, [figure])
    assert afford(a.results()[0], DEFAULT).estimate == "SDE here is an estimate."
    assert afford(score_listing(listing(), DEFAULT), DEFAULT).estimate == ""


def test_a_result_without_limits_has_no_panel():
    r = score_listing(listing(), DEFAULT)
    r.limits = None
    assert afford(r, DEFAULT) is None


# --- review fix: a margin-capped listing says its price may be too high ---

MARGIN = "The listing's SDE looks high for its revenue, so this price may be too high."


def test_the_margin_cap_adds_a_caution_next_to_the_price():
    r, a = panel(sde=900_000, revenue=1_000_000, asking_price=1_000_000)
    assert r.cap_kind == "margin" and a.caution == MARGIN
    assert panel()[1].caution == ""


# --- second review round ---

def test_the_cap_case_compares_with_the_loan_limit_not_the_clamped_earnings():
    r, a = panel(sde=10_000_000, revenue=30_000_000, asking_price=6_000_000)
    gap = 6_000_000 - r.limits.cap
    assert a.ask == (f"Asking $6,000,000 is {money(gap)} ({gap / r.limits.cap * 100:.0f}%) above the most a standard "
                     "SBA 7(a) loan reaches.")
    r, a = panel(sde=10_000_000, revenue=30_000_000, asking_price=4_000_000)
    gap = r.limits.cap - 4_000_000
    assert a.ask == (f"Asking $4,000,000 is {money(gap)} ({gap / r.limits.cap * 100:.0f}%) below the most a standard "
                     "SBA 7(a) loan reaches.")
    assert "what the earnings support" in panel(asking_price=1_500_000)[1].ask


def test_the_caution_follows_the_margin_suspicion_not_which_cap_is_lower():
    from dataclasses import replace
    from equanta.actions import Actions
    from equanta.scoring import margin_suspect
    from equanta.store import MemoryStore
    from test_afford_scoring import BASE, QUOTES, URL
    # an outside revenue estimate lowers the cap below the margin cap, so the cap is "outside"
    low = replace(DEFAULT, outside=replace(DEFAULT.outside, estimate_cap=DEFAULT.scoring.suspect_sde_cap - 10))
    a = Actions(MemoryStore(), low, today=lambda: "2026-12-08")
    a.add_listing({**BASE, "sde": "900k"}, {**QUOTES, "sde": "SDE: 900k"}, URL)
    figure = {"field": "revenue", "value": "$1,000,000", "kind": "estimate", "quote": "Estimated revenue $1,000,000",
              "source_title": "ZoomInfo", "as_of": "2026", "source_url": "https://example.com/z"}
    a.save_outside_figures(1, [figure])
    r = a.results()[0]
    assert margin_suspect(r.listing, low) and r.cap_kind == "outside" and r.margin_flag == ""
    assert afford(r, low).caution == MARGIN
    assert afford(score_listing(listing(), DEFAULT), DEFAULT).caution == ""


# --- visual review round: cash lines and plain words ---

def test_cash_above_the_earnings_says_what_holds_the_price_down():
    r, a = panel(cash=5_000_000)
    assert a.cash[0] == (f"Your cash covers the 10% down payment on a price up to $50,000,000, but the earnings keep "
                         f"the price to {money(r.limits.earnings)} in total.")
    r, a = panel(cash=1_000_000, sde=10_000_000, revenue=30_000_000, asking_price=6_000_000)
    assert a.cash[0] == (f"Your cash covers the 10% down payment on a price up to $10,000,000, but the SBA loan limit "
                         f"keeps the price to {money(r.limits.cap)} in total.")


def test_cash_that_binds_keeps_the_short_line():
    _, a = panel(cash=30_000)
    assert a.cash[0] == "Your cash covers up to $300,000 at 10% down."


def test_the_lede_and_the_plain_words():
    _, a = panel()
    assert a.lede.startswith("The price an SBA 7(a) loan (the US government-backed bank loan most small-business "
                             "buyers use)")
    assert "Earnouts (part of the price paid later only if the business hits targets)" in a.notes[0]
