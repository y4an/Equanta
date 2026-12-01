"""Earnings stress test: how far SDE can fall. Display only."""

import dataclasses

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta import formulas, scoring
from equanta.config import ConfigError, parse_config
from equanta.formulas import compute_metrics
from equanta.glance import glance
from equanta.ingest import read_listings
from equanta.memo import render_memo
from equanta.models import Listing, friendly
from equanta.page import render_page
from equanta.scoring import score_all, score_listing
from equanta.verdict import verdict
from equanta.stress import stress_cell, stress_sentence


def listing(**kw):
    base = dict(
        row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
        industry="HVAC", years_in_business=10, reason_for_sale="retiring",
    )
    base.update(kw)
    return Listing(**base)


def expected(cfg, price=600_000, sde=200_000, pct=0.0):
    # the breakeven worked out from the spec formulas
    a = cfg.assumptions
    note = price * pct
    bank = price * (1 - a.down_payment) - note
    r = a.annual_rate / 12 if hasattr(a, "annual_rate") else cfg.loan_rate.fixed_rate / 12
    n = a.term_years * 12
    service = bank * r / (1 - (1 + r) ** -n) * 12
    be = a.dscr_threshold * service + cfg.manager_salary.fixed
    return be, (sde - be) / sde


def test_worked_example_spec():
    m = compute_metrics(listing(), SPEC)
    be, cushion = expected(SPEC)
    assert m.breakeven_sde == pytest.approx(be)
    assert m.sde_cushion == pytest.approx(cushion)
    # at the breakeven sde, dscr equals the threshold
    assert (be - m.manager_salary) / m.total_debt_service == pytest.approx(SPEC.assumptions.dscr_threshold)


def test_negative_cushion_when_dscr_is_below_threshold():
    m = compute_metrics(listing(sde=90_000), SPEC)
    assert m.sde_cushion < 0
    assert m.breakeven_sde > 90_000
    assert "would need to rise" in stress_sentence(m, SPEC)


def test_zero_and_negative_sde_are_na():
    for sde in (0, -5_000):
        m = compute_metrics(listing(sde=sde), SPEC)
        assert m.sde_cushion is None and m.breakeven_sde is None
        assert "sde" in m.notes["sde_cushion"]
        assert stress_sentence(m, SPEC) is None


def test_formula_function_na_for_bad_sde():
    assert formulas.sde_cushion(0, 100) is None
    assert formulas.sde_cushion(-1, 100) is None


def no_debt_cfg():
    # the down payment covers the whole price, so there is no bank loan; built
    # here from SPEC, never read from the live config.toml
    return dataclasses.replace(SPEC, assumptions=dataclasses.replace(SPEC.assumptions, down_payment=1.0))


def test_no_debt_reports_no_debt():
    cfg = no_debt_cfg()
    m = compute_metrics(listing(), cfg)
    assert m.total_debt_service == 0 and m.notes["dscr"] == "no debt"  # really no debt
    assert m.notes["sde_cushion"] == "no debt"
    assert m.sde_cushion is None and m.breakeven_sde is None
    assert stress_cell(m) == "no debt"
    assert stress_sentence(m, cfg) is None


def test_na_when_dscr_na_for_another_reason():
    m = compute_metrics(listing(asking_price=None), SPEC)
    assert m.sde_cushion is None and m.notes["sde_cushion"] != "no debt"
    m = compute_metrics(listing(seller_financing_pct=None), SPEC)  # blank is fine
    assert m.sde_cushion is not None


def test_salary_depends_on_revenue_not_sde():
    a = compute_metrics(listing(sde=150_000), DEFAULT)
    b = compute_metrics(listing(sde=300_000), DEFAULT)
    assert a.manager_salary == b.manager_salary


def seller_cfg(include):
    sn = dataclasses.replace(DEFAULT.seller_note, include_in_dscr=include)
    return dataclasses.replace(DEFAULT, seller_note=sn)


def test_seller_note_in_and_out_of_dscr():
    l = listing(seller_financing_pct=0.2)
    inn = compute_metrics(l, seller_cfg(True))
    out = compute_metrics(l, seller_cfg(False))
    t = DEFAULT.assumptions.dscr_threshold
    assert inn.total_debt_service == pytest.approx(inn.annual_debt_service + inn.seller_annual_debt_service)
    assert out.total_debt_service == pytest.approx(out.annual_debt_service)
    assert inn.breakeven_sde == pytest.approx(t * inn.total_debt_service + inn.manager_salary)
    assert out.breakeven_sde == pytest.approx(t * out.annual_debt_service + out.manager_salary)
    assert inn.breakeven_sde > out.breakeven_sde


def saved_fixtures():
    # the fixture rows as saved listings, so Full picture is scored too
    rows = read_listings(ROOT / "fixtures" / "sample_listings.csv")
    for i, l in enumerate(rows, 1):
        l.origin = f"portfolio #{i}"
        l.ratings = {"hands_off": {"score": 20 + 7 * i, "reason": "r", "evidence": [], "date": "2026-11-27"}}
    return rows


def snapshot(results, cfg):
    # everything a score, the ranking or the verdict could be made of
    out = []
    for r in results:
        v = verdict(r, cfg)
        out.append((r.listing.label, r.total, r.full_total, r.raw_total, r.has_data_issues,
                    v.label, v.meaning,
                    [(p.name, p.score, p.points) for p in r.parts],
                    [(p.name, p.score, p.points) for p in r.factors], list(r.red_flags)))
    return out


def run_fixtures(cfg, saved):
    rows = saved_fixtures() if saved else read_listings(ROOT / "fixtures" / "sample_listings.csv")
    return score_all(rows, cfg)


def test_scores_are_unchanged(monkeypatch):
    # Overwrite the stress values inside the real pipeline with extreme ones.
    # If scoring, ranking or the verdict ever read them, this fails.
    cfg = DEFAULT
    base_saved = snapshot(run_fixtures(cfg, True), cfg)
    base_csv = snapshot(run_fixtures(cfg, False), cfg)
    assert any(row[2] is not None for row in base_saved)  # Full picture is covered
    real = scoring.compute_metrics
    mid = (cfg.stress.concern_below + cfg.stress.good_at) / 2
    for cushion, breakeven in ((-1e6, 1e12), (1e6, -1e12), (1.0, 0.0), (mid, 1.0)):
        def stressed(listing, c, cushion=cushion, breakeven=breakeven):
            m = real(listing, c)
            m.sde_cushion, m.breakeven_sde = cushion, breakeven  # even where it was n/a
            return m

        monkeypatch.setattr(scoring, "compute_metrics", stressed)
        saved = run_fixtures(cfg, True)
        assert all(r.metrics.sde_cushion == cushion for r in saved)  # the patch took effect
        assert snapshot(saved, cfg) == base_saved
        assert snapshot(run_fixtures(cfg, False), cfg) == base_csv


def test_sentences():
    m = compute_metrics(listing(), SPEC)
    be, cushion = expected(SPEC)
    s = stress_sentence(m, SPEC)
    assert s == (f"Earnings can fall {cushion:.0%} (to ${be:,.0f}) before the loan payments "
                 f"are no longer covered 1.25×.")


def test_memo_has_plain_line_and_term():
    text = render_memo(1, 1, score_listing(listing(), SPEC), SPEC)
    assert "Earnings can fall" in text and "SDE cushion" in text
    assert "| Earnings cushion (SDE cushion) |" in text
    short = render_memo(1, 1, score_listing(listing(sde=90_000), SPEC), SPEC)
    assert "Earnings would need to rise" in short


def test_memo_no_debt_and_bad_sde():
    text = render_memo(1, 1, score_listing(listing(sde=0), SPEC), SPEC)
    assert "| Earnings cushion (SDE cushion) | n/a |" in text and "Earnings can fall" not in text


# --- red flags and At a glance stay as before ---

def test_cushion_notes_are_not_red_flags():
    cases = [listing(sde=None), listing(sde=0), listing(asking_price=None)]
    results = [(score_listing(l, SPEC)) for l in cases] + [score_listing(listing(), no_debt_cfg())]
    for r in results:
        assert "sde_cushion" in r.metrics.notes  # there is a note, it just isn't a flag
        assert not [f for f in r.red_flags if "sde_cushion" in f]
        assert not [p for p in glance(r, SPEC)[1] if "sde_cushion" in p.text]


# What the fixtures gave before the stress test (commit 9e2ab51), under SPEC. H (7 to 5) and
# J (8 to 7) lost lines later: a missing field is listed once, not again as "Data:".
FLAGS_BEFORE = {
    "Sample Co A - HVAC Service": 0, "Sample Co B - Residential Plumbing": 0,
    "Sample Co C - Commercial Cleaning": 1, "Sample Co D - Neighborhood Cafe": 1,
    "Sample Co E - Online Pet Supplies": 0, "Sample Co F - Landscaping": 1,
    "Sample Co G - Gift Shop": 2, "Sample Co I - Dog Grooming": 6,
    "Sample Co H - Auto Repair": 5, "Sample Co J - Mobile Detailing": 7,
}
WORTH_CHECKING_BEFORE = {  # the messy rows have no cushion, so their lists must not move
    "Sample Co I - Dog Grooming": [
        "multiple: missing asking_price", "price_to_revenue: missing asking_price",
        "loan: missing asking_price", "dscr: needs cash flow and debt service, see above",
        'Data: asking_price not a number ("call for price")'],
    "Sample Co H - Auto Repair": [
        "No reason for sale given", "multiple: missing asking_price",
        "price_to_revenue: missing asking_price", "loan: missing asking_price",
        "dscr: needs cash flow and debt service, see above"],
    "Sample Co J - Mobile Detailing": [
        "Only 1 year in business (under 3)", "multiple: missing sde",
        "cash_flow_for_debt: missing sde", "loan: seller_financing_pct is invalid",
        "dscr: needs cash flow and debt service, see above"],
}


def test_fixture_flags_and_worth_checking_match_before_the_stress_test():
    results = run_fixtures(SPEC, False)
    assert {r.listing.label: len(r.red_flags) for r in results} == FLAGS_BEFORE
    seen = {r.listing.label: [p.text for p in glance(r, SPEC)[1]] for r in results}
    for name, before in WORTH_CHECKING_BEFORE.items():
        assert seen[name] == [friendly(f) for f in before]  # same points, now in plain words


# --- config ---

def test_stress_settings_and_validation():
    assert (DEFAULT.stress.concern_below, DEFAULT.stress.good_at) == (0.15, 0.30)
    import tomllib
    from conftest import ROOT
    data = tomllib.loads((ROOT / "config.toml").read_text())
    data["stress"]["good_at"] = 0.1
    with pytest.raises(ConfigError):
        parse_config(data)
    del data["stress"]
    with pytest.raises(ConfigError):
        parse_config(data)


# --- glance ---

def cushion_result(sde):
    return score_listing(listing(sde=sde), DEFAULT)


def sde_for_cushion(target):
    # sde that gives this cushion under DEFAULT: breakeven / (1 - target)
    be = compute_metrics(listing(), DEFAULT).breakeven_sde
    return be / (1 - target)


def stress_points(points):
    return [p.text for p in points if "Earnings can fall" in p.text or "Earnings would need" in p.text]


def test_glance_concern_below_threshold():
    r = cushion_result(sde_for_cushion(0.10))
    favour, check = glance(r, DEFAULT)
    assert stress_points(check) and not stress_points(favour)


def test_glance_favour_at_threshold():
    r = cushion_result(sde_for_cushion(0.35))
    favour, check = glance(r, DEFAULT)
    assert stress_points(favour) and not stress_points(check)


def test_glance_silent_in_the_middle():
    r = cushion_result(sde_for_cushion(0.22))
    favour, check = glance(r, DEFAULT)
    assert not stress_points(favour) and not stress_points(check)


def test_glance_merges_with_dscr_sentence():
    # a failing dscr is in the concern list and so is a thin cushion: one point, not two
    r = cushion_result(90_000)
    _, check = glance(r, DEFAULT)
    earns = [p.text for p in check if p.text.startswith("Earns $")]
    assert len(earns) == 1 and "Earnings would need to rise" in earns[0]
    assert not [p for p in check if p.text.startswith("Earnings")]


def test_glance_respects_max_points():
    r = cushion_result(sde_for_cushion(0.10))
    favour, check = glance(r, DEFAULT)
    assert len(check) <= DEFAULT.glance.max_points


# --- page ---

def test_page_shows_cushion_and_escapes():
    r = score_listing(listing(name="<b>X</b>"), SPEC)
    html = render_page([r], SPEC)
    assert "Earnings cushion" in html and "Earnings can fall" in html
    assert "<b>X</b>" not in html


def test_page_shows_no_debt_like_the_memo():
    cfg = no_debt_cfg()
    r = score_listing(listing(), cfg)
    assert "| Earnings cushion (SDE cushion) | no debt |" in render_memo(1, 1, r, cfg)
    assert "<h4>Earnings cushion</h4><p>no debt " in render_page([r], cfg)


def test_page_shows_na_like_the_memo():
    r = score_listing(listing(sde=0), SPEC)
    assert "| Earnings cushion (SDE cushion) | n/a |" in render_memo(1, 1, r, SPEC)
    html = render_page([r], SPEC)
    assert "<h4>Earnings cushion</h4><p>n/a: sde is zero or negative " in html
    assert "Earnings can fall" not in html


# --- wording ---

def test_glance_names_the_dscr_threshold_once():
    t = f"{SPEC.assumptions.dscr_threshold:g}"
    for sde, phrase in ((90_000, "Earnings would need to rise"), (400_000, "Earnings can fall")):
        favour, check = glance(score_listing(listing(sde=sde), SPEC), SPEC)
        earns = [p.text for p in favour + check if p.text.startswith("Earns $")]
        assert len(earns) == 1 and phrase in earns[0]
        assert earns[0].count(t) == 1
    # on its own the sentence still names it once
    assert stress_sentence(compute_metrics(listing(), SPEC), SPEC).count(t) == 1


def near_breakeven(offset: float):
    # sde a hair off the breakeven, so the cushion is `offset` (a tiny fraction)
    be, _ = expected(SPEC)
    return compute_metrics(listing(sde=be / (1 - offset)), SPEC)


def test_tiny_shortfall_never_says_zero_percent():
    m = near_breakeven(-0.003)
    assert m.sde_cushion < 0
    one = stress_sentence(m, SPEC)
    joined = stress_sentence(m, SPEC, joined=True)
    assert "less than 1%" in one and "0%" not in one
    assert joined == "Earnings would need to rise less than 1% to reach that."
    assert stress_cell(m) == "-<1%"


def test_tiny_cushion_never_says_zero_percent():
    m = near_breakeven(0.003)
    assert "less than 1%" in stress_sentence(m, SPEC) and "0%" not in stress_sentence(m, SPEC)
    assert stress_cell(m) == "<1%"


def test_whole_percents_are_unchanged():
    m = near_breakeven(-0.05)
    assert "rise 5%" in stress_sentence(m, SPEC) and stress_cell(m) == "-5%"
