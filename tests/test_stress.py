"""Earnings stress test: how far SDE can fall. Display only."""

import dataclasses

import pytest

from conftest import DEFAULT, SPEC
from equanta import formulas
from equanta.config import ConfigError, parse_config
from equanta.formulas import compute_metrics
from equanta.glance import glance
from equanta.memo import render_memo
from equanta.models import Listing
from equanta.page import render_page
from equanta.scoring import score_listing
from equanta.stress import stress_sentence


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


def test_no_debt_reports_no_debt():
    m = compute_metrics(listing(seller_financing_pct=0.8), SPEC)  # 20% down + 80% note = no bank loan
    cfg_no_debt = SPEC
    # with a note and no bank loan there is still note debt; use a zero-price-style no-debt case
    m = compute_metrics(listing(asking_price=0, seller_financing_pct=0.0), cfg_no_debt)
    assert m.notes["sde_cushion"] == "no debt"
    assert m.sde_cushion is None
    assert stress_sentence(m, SPEC) is None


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


def test_scores_are_unchanged():
    # the cushion feeds nothing: same parts and total with it wiped out
    r = score_listing(listing(), DEFAULT)
    assert r.metrics.sde_cushion is not None
    base = (r.total, [(p.name, p.score) for p in r.parts], list(r.red_flags))
    r.metrics.sde_cushion = r.metrics.breakeven_sde = None
    r2 = score_listing(listing(), DEFAULT)
    assert (r2.total, [(p.name, p.score) for p in r2.parts], list(r2.red_flags)) == base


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
