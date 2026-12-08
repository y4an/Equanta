"""Scoring with the buyer's add-backs (Chairman's option A): On paper never moves; Full picture starts
from an On paper re-run on the lender-view SDE. Shipped settings, except where a test says SPEC."""

from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta import portfolio, scoring
from equanta.actions import Actions
from equanta.afford import AddBack, lender_view, price_limits
from equanta.formulas import manager_salary
from equanta.ingest import read_listings
from equanta.models import Listing
from equanta.portfolio import set_addbacks, to_listings
from equanta.scoring import factor_parts, rank, score_all, score_listing
from equanta.store import MemoryStore
from equanta.web.views.sample import SAMPLE_ROW

TODAY = "2026-12-08"
PRO_FORMA, OWNER = "pro_forma", "owner_salary"


def listing(**kw) -> Listing:
    base = dict(row=1, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000, industry="HVAC",
                years_in_business=10, reason_for_sale="retiring", origin="portfolio #1")
    base.update(kw)
    return Listing(**base)


def rows(*pairs) -> list[AddBack]:
    return [AddBack(f"row {i}", amount, cat) for i, (amount, cat) in enumerate(pairs, 1)]


def on_paper(r):
    # everything On paper shows: the parts, the raw and capped total and the cap
    return ([(p.name, p.raw, p.score, p.weight, p.note) for p in r.parts], r.raw_total, r.total, r.cap,
            r.cap_kind, r.cap_reason, r.capped, r.metrics)


# --- On paper never moves ---

def test_on_paper_unchanged_everywhere():
    fixture = read_listings(ROOT / "fixtures" / "sample_listings.csv", DEFAULT.sanity)
    for cfg in (DEFAULT, SPEC):
        moved = 0
        for base in fixture:
            plain = replace(base, origin=f"portfolio #{base.row}")
            if not plain.sde or plain.sde <= 0:
                continue
            with_rows = replace(plain, addbacks=rows((plain.sde * 0.30, PRO_FORMA), (plain.sde * 0.10, OWNER)))
            a, b = score_listing(plain, cfg), score_listing(with_rows, cfg)
            assert on_paper(a) == on_paper(b), base.name
            assert b.lender.applied and b.lender.rejected_total > 0
            assert b.red_flags[:-1] == a.red_flags and b.red_flags[-1].startswith("Lender view drops ")
            if a.cap is None:
                assert b.full_total <= a.full_total, base.name
            else:
                # a listing the margin or outside cap holds down: the lender-view re-run can drop the
                # margin flag, so Full picture may rise, but never above the cap that was already there
                assert b.full_total <= a.cap, base.name
            moved += b.full_total < a.full_total
        assert moved >= 5  # the check is not vacuous


def test_on_paper_unchanged_for_the_sample_and_a_saved_portfolio():
    from equanta.ingest import parse_row
    sample = replace(parse_row(1, SAMPLE_ROW, DEFAULT.sanity, TODAY), origin="portfolio #1")
    with_rows = replace(sample, addbacks=rows((sample.sde * 0.30, PRO_FORMA)))
    assert on_paper(score_listing(sample, DEFAULT)) == on_paper(score_listing(with_rows, DEFAULT))

    # the same through a saved portfolio document: fixtures saved as listings, add-backs saved by set_addbacks
    plain_doc, rows_doc = portfolio.empty(), portfolio.empty()
    for l in read_listings(ROOT / "fixtures" / "sample_listings.csv", DEFAULT.sanity):
        portfolio.add(plain_doc, l.raw, today=TODAY)
        portfolio.add(rows_doc, l.raw, today=TODAY)
    saved = 0
    for e in rows_doc["listings"]:
        sde = to_listings({"listings": [e]}, DEFAULT.sanity, TODAY, DEFAULT.outside)[0].sde
        if sde and sde > 0:
            set_addbacks(rows_doc, e["id"], [{"label": "Projected savings", "amount": int(sde * 0.3), "category": PRO_FORMA}],
                         "", DEFAULT, TODAY)
            saved += 1
    assert saved >= 7
    a = sorted(score_all(to_listings(plain_doc, DEFAULT.sanity, TODAY, DEFAULT.outside), DEFAULT), key=lambda r: r.listing.row)
    b = sorted(score_all(to_listings(rows_doc, DEFAULT.sanity, TODAY, DEFAULT.outside), DEFAULT), key=lambda r: r.listing.row)
    assert [on_paper(r) for r in a] == [on_paper(r) for r in b]
    assert [r.total for r in a] == [r.total for r in b]  # byte-identical, not approximately


# --- Full picture starts from the lender-view SDE ---

def test_full_picture_uses_lender_view():
    base = listing()
    withrows = replace(base, addbacks=rows((50_000, OWNER), (40_000, PRO_FORMA)))  # lender SDE 160,000
    got, plain = score_listing(withrows, DEFAULT), score_listing(base, DEFAULT)
    assert got.lender.applied and got.lender.lender_sde == 160_000
    rerun = score_listing(replace(base, sde=160_000), DEFAULT)  # On paper on the lender-view SDE, same caps
    expected = sum(p.points for p in factor_parts(withrows, rerun.total, DEFAULT))
    if got.cap is not None:
        expected = min(expected, got.cap)
    assert got.full_total == expected
    assert got.full_total < plain.full_total
    assert got.total == plain.total  # On paper is the listing's own SDE
    # the factor parts say what they start from
    assert got.factors[0].name == "On paper" and got.factors[0].score == rerun.total


def test_only_accepted_add_backs_leave_full_picture_unchanged():
    base = listing()
    accepted = replace(base, addbacks=rows((50_000, OWNER), (20_000, "depreciation_amortization")))
    got, plain = score_listing(accepted, DEFAULT), score_listing(base, DEFAULT)
    assert got.lender.applied and got.lender.rejected_total == 0
    assert got.full_total == plain.full_total and got.total == plain.total
    assert not any(f.startswith("Lender view") for f in got.red_flags) and got.red_flags == plain.red_flags
    # needs-proof rows are shown, not scored
    proof = replace(base, addbacks=rows((50_000, "owner_benefits")))
    assert score_listing(proof, DEFAULT).full_total == plain.full_total


def test_the_red_flag_names_what_is_dropped():
    cats = DEFAULT.addbacks.categories
    r = score_listing(listing(addbacks=rows((50_000, PRO_FORMA), (10_000, "unreported_cash"), (5_000, PRO_FORMA))), DEFAULT)
    want = "Lender view drops $65,000 of add-backs (Projected savings, Cash sales not on the tax return)"
    assert "(" not in want.split("add-backs (")[1].rstrip(")")  # no brackets inside the brackets
    assert want in r.red_flags and r.red_flags.count(want) == 1
    assert want in r.flags  # shown with the rest


def test_the_flag_is_in_the_flags_a_cap_rewrites():
    # a margin cap swaps the margin flag for the cap reason; the lender flag stays
    r = score_listing(listing(sde=900_000, addbacks=rows((100_000, PRO_FORMA))), DEFAULT)
    assert r.cap is not None
    assert any(f.startswith("Lender view drops $100,000") for f in r.flags)


def test_rank_moves():
    a = listing(row=1, name="A Co", addbacks=rows((60_000, PRO_FORMA)))  # 30% of the SDE is rejected
    b = listing(row=2, name="B Co")
    assert score_listing(a, DEFAULT).total == score_listing(b, DEFAULT).total
    # with equal scores the name decides, so without add-backs A is first
    assert [r.listing.name for r in rank([score_listing(replace(a, addbacks=[]), DEFAULT), score_listing(b, DEFAULT)])] \
        == ["A Co", "B Co"]
    assert [r.listing.name for r in score_all([a, b], DEFAULT)] == ["B Co", "A Co"]


# --- one reading of the add-backs: no recursion ---

def test_full_picture_is_one_pass_with_no_recursion(monkeypatch):
    seen = []
    real = scoring.lender_view

    def spy(sde, rows_, cfg):
        seen.append((sde, len(rows_)))
        return real(sde, rows_, cfg)

    monkeypatch.setattr(scoring, "lender_view", spy)
    score_listing(listing(addbacks=rows((50_000, PRO_FORMA))), DEFAULT)
    assert seen == [(200_000, 1)]  # the re-run on the lender SDE never reads the add-backs again


# --- add-backs saved, then the SDE moves ---

BASE = dict(name="Harbor HVAC", asking_price="$600,000", sde="400k", industry="hvac",
            years_in_business="12", reason_for_sale="Retiring")
QUOTES = {"asking_price": "Asking price: $600,000", "sde": "SDE: 400k", "years_in_business": "12 years"}
URL = "https://example.com/listing/1"
SAVED_ROWS = [{"label": "Owner pay", "amount": 100_000, "category": OWNER},
              {"label": "Projected savings", "amount": 30_000, "category": PRO_FORMA}]


def saved_actions() -> Actions:
    a = Actions(MemoryStore(), DEFAULT, today=lambda: TODAY)
    a.add_listing(BASE, QUOTES, URL)
    return a


def test_rows_exceed_after_sde_change():
    a, twin = saved_actions(), saved_actions()
    a.save_addbacks(1, SAVED_ROWS)
    # the broker lowers the SDE below the add-backs: the same link is added again
    a.add_listing({"sde": "120k"}, {"sde": "SDE: 120k"}, URL)
    twin.add_listing({"sde": "120k"}, {"sde": "SDE: 120k"}, URL)
    r, plain = a.results()[0], twin.results()[0]
    assert a.store.read()["listings"][0]["addbacks"]["rows"]  # kept
    assert r.lender.applied is False and r.lender.lender_sde is None
    assert r.lender.flag == "Your add-backs ($130,000) are more than the listing's SDE now ($120,000); check them."
    assert r.full_total == plain.full_total and r.total == plain.total
    # no "Lender view drops" while the rows are not used; the flag says why they are not
    assert r.red_flags == [*plain.red_flags, r.lender.flag]
    assert r.limits == price_limits(r.metrics.cash_flow_for_debt, DEFAULT)  # the listing's own SDE


def test_rows_kept_but_not_applied_when_the_sde_is_cleared():
    a, twin = saved_actions(), saved_actions()
    a.save_addbacks(1, SAVED_ROWS)
    a.clear_fields(1, ["sde"])
    twin.clear_fields(1, ["sde"])
    r, plain = a.results()[0], twin.results()[0]
    assert a.store.read()["listings"][0]["addbacks"]["rows"]
    assert r.lender.applied is False and r.lender.flag == "Your add-backs need the listing's SDE; it is blank now."
    assert r.full_total == plain.full_total and r.limits.earnings is None


def test_the_rows_apply_again_when_the_sde_comes_back():
    a = saved_actions()
    a.save_addbacks(1, SAVED_ROWS)
    a.add_listing({"sde": "120k"}, {"sde": "SDE: 120k"}, URL)
    a.add_listing({"sde": "400k"}, {"sde": "SDE: 400k"}, URL)
    assert a.results()[0].lender.applied is True


# --- an SDE that came from outside ---

def test_outside_estimate_sde():
    a = Actions(MemoryStore(), DEFAULT, today=lambda: TODAY)
    a.add_listing({**BASE, "sde": ""}, {k: v for k, v in QUOTES.items() if k != "sde"}, URL)
    figure = {"field": "sde", "value": "$400,000", "kind": "derived", "quote": "Operating profit $400,000",
              "source_title": "Annual report", "as_of": "2020", "source_url": "https://example.com/report",
              "note": "reported profit 400,000"}  # an old derived figure counts as an estimate
    a.save_outside_figures(1, [figure])
    before = a.results()[0]
    assert before.listing.outside_used["sde"].eff_kind == "estimate" and before.cap_kind == "outside"
    a.save_addbacks(1, SAVED_ROWS)  # allowed: the SDE the score uses is the outside one
    r = a.results()[0]
    assert r.lender.applied and r.lender.lender_sde == 370_000
    assert r.cap == before.cap and r.cap_kind == "outside"  # the existing cap still applies
    assert r.full_total <= r.cap and r.total == before.total
    assert any("estimate" in f for f in r.flags)


# --- the highest price follows the lender-view SDE ---

def test_limits_use_lender_sde():
    base = listing()
    r = score_listing(replace(base, addbacks=rows((50_000, PRO_FORMA), (30_000, OWNER))), DEFAULT)  # lender 150,000
    salary = manager_salary(base.revenue, DEFAULT.manager_salary)[0]
    assert r.lender.lender_sde == 150_000
    assert r.limits == price_limits(150_000 - salary, DEFAULT)
    plain = score_listing(base, DEFAULT)
    assert plain.limits == price_limits(200_000 - salary, DEFAULT)
    assert r.limits.earnings < plain.limits.earnings
    # the listing's own cash-flow metric is the On paper one
    assert r.metrics.cash_flow_for_debt == 200_000 - salary


def test_accepted_only_rows_give_the_same_limits():
    base = listing()
    a = score_listing(base, DEFAULT)
    b = score_listing(replace(base, addbacks=rows((50_000, OWNER))), DEFAULT)
    assert a.limits == b.limits


def test_no_sde_gives_no_price_and_no_crash():
    r = score_listing(listing(sde=None), DEFAULT)
    assert r.limits.earnings is None and r.limits.note == "Needs cash flow (SDE) to work out."
    assert r.lender is not None and r.lender.applied is False


def test_a_csv_row_gets_limits_and_no_factors():
    r = score_listing(listing(origin=""), DEFAULT)
    assert r.factors == [] and r.full_total is None and r.limits.earnings is not None


def test_lender_view_is_the_one_from_afford():
    base = listing(addbacks=rows((50_000, PRO_FORMA), (10_000, "owner_benefits")))
    r = score_listing(base, DEFAULT)
    assert r.lender == lender_view(200_000, base.addbacks, DEFAULT)


# --- Rejected add-backs never raise Full picture (CEO decision 2026-12-08) ---

def _saved_fixture_listings():
    fixture = read_listings(ROOT / "fixtures" / "sample_listings.csv", DEFAULT.sanity)
    return [replace(l, origin=f"portfolio #{l.row}") for l in fixture if l.sde and l.sde > 0]


def test_rejected_add_backs_never_raise_full_picture_on_the_gift_shop():
    gift = next(l for l in _saved_fixture_listings() if "Gift Shop" in l.name)
    plain = score_listing(gift, DEFAULT)
    assert plain.cap_kind == "margin"  # the margin cap is what could have let the re-run score higher
    got = score_listing(replace(gift, addbacks=rows((gift.sde * 0.30, PRO_FORMA))), DEFAULT)
    assert got.lender.applied and got.lender.rejected_total > 0
    assert got.full_total <= plain.full_total


def test_rejected_add_backs_never_raise_full_picture_on_any_fixture():
    for cfg in (DEFAULT, SPEC):
        for base in _saved_fixture_listings():
            plain = score_listing(base, cfg)
            for share in (0.05, 0.30, 0.60):
                got = score_listing(replace(base, addbacks=rows((base.sde * share, PRO_FORMA))), cfg)
                assert got.full_total <= plain.full_total, (base.name, share)


# --- review fix: the "not used" flag is a red flag too ---

def test_the_flag_for_unused_rows_is_in_the_red_flags():
    over = score_listing(listing(addbacks=rows((150_000, OWNER), (60_000, "one_time"))), DEFAULT)
    want = "Your add-backs ($210,000) are more than the listing's SDE now ($200,000); check them."
    assert not over.lender.applied and want in over.red_flags and want in over.flags
    assert over.red_flags.count(want) == 1
    blank = score_listing(listing(sde=None, addbacks=rows((5_000, OWNER))), DEFAULT)
    want = "Your add-backs need the listing's SDE; it is blank now."
    assert want in blank.red_flags and want in blank.flags
    # used rows add no such flag, and no rows add nothing
    assert not any(f.startswith("Your add-backs") for f in score_listing(listing(addbacks=rows((5_000, OWNER))), DEFAULT).red_flags)
    assert score_listing(listing(), DEFAULT).red_flags == score_listing(listing(addbacks=[]), DEFAULT).red_flags
