"""If earnings are lower: SDE cut by each haircut step. Display only."""

import dataclasses
import tomllib

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.config import ConfigError, parse_config
from equanta.haircut import EXPLAIN, HEADING, haircut_table
from equanta.ingest import read_listings
from equanta.memo import render_memo
from equanta.models import Listing
from equanta.scoring import score_all, score_listing
from equanta.verdict import verdict

# Worked by hand for price 600000, sde 200000, revenue 1500000 under SPEC: loan 480000 at 10%
# over 10 years = 6343.2354/mo = 76118.82/yr; manager 80000; down payment 120000; no seller note.
SERVICE = 76_118.82444389
DOWN = 120_000
HAND = {  # cut: (sde, cash flow for debt, dscr, cash return)
    0.0: (200_000, 120_000, 1.576483, 0.365676),
    0.1: (180_000, 100_000, 1.313735, 0.199010),
    0.2: (160_000, 80_000, 1.050988, 0.032343),
    0.3: (140_000, 60_000, 0.788241, -0.134324),
}


def listing(**kw):
    base = dict(row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
                industry="HVAC", years_in_business=10, reason_for_sale="retiring")
    base.update(kw)
    return Listing(**base)


def table(l, cfg=SPEC):
    return haircut_table(score_listing(l, cfg), cfg)


def test_config_lists_the_steps():
    assert SPEC.stress.haircuts == (0.10, 0.20, 0.30)
    assert DEFAULT.stress.haircuts == (0.10, 0.20, 0.30)


def test_shipped_config_marks_haircuts_as_assumption():
    lines = (ROOT / "config.toml").read_text().splitlines()
    i = next(n for n, l in enumerate(lines) if l.startswith("haircuts"))
    assert "ASSUMPTION" in "\n".join(lines[i - 1: i + 3])


def test_hand_computed_rows():
    t = table(listing())
    assert t.reason == ""
    assert [r.cut for r in t.rows] == [0.0, 0.1, 0.2, 0.3]  # as listed, then each step
    for row in t.rows:
        sde, cf, d, cr = HAND[row.cut]
        assert row.sde == pytest.approx(sde)
        assert row.cash_flow == pytest.approx(cf)
        assert row.dscr == pytest.approx(d, abs=1e-5)
        assert row.cash_return == pytest.approx(cr, abs=1e-5)
        assert row.cash_return == pytest.approx((cf - SERVICE) / DOWN)


def test_threshold_column_uses_the_config_threshold():
    t = table(listing())  # threshold 1.25
    assert [r.holds for r in t.rows] == [True, True, False, False]
    lower = dataclasses.replace(SPEC, assumptions=dataclasses.replace(SPEC.assumptions, dscr_threshold=1.0))
    assert [r.holds for r in haircut_table(score_listing(listing(), lower), lower).rows] == [True, True, True, False]


def test_exactly_at_threshold_holds():
    # the threshold set to the row's own DSCR: equal counts as holding, like the main red flag
    d = table(listing()).rows[0].dscr
    cfg = dataclasses.replace(SPEC, assumptions=dataclasses.replace(SPEC.assumptions, dscr_threshold=d))
    assert haircut_table(score_listing(listing(), cfg), cfg).rows[0].holds is True


def test_steps_follow_the_config():
    cfg = dataclasses.replace(SPEC, stress=dataclasses.replace(SPEC.stress, haircuts=(0.5,)))
    t = haircut_table(score_listing(listing(), cfg), cfg)
    assert [r.cut for r in t.rows] == [0.0, 0.5]
    assert t.rows[1].sde == pytest.approx(100_000)


def test_matches_the_main_dscr_and_cash_return():
    r = score_listing(listing(), SPEC)
    first = haircut_table(r, SPEC).rows[0]
    assert first.dscr == pytest.approx(r.metrics.dscr)
    assert first.cash_return == pytest.approx(r.metrics.cash_return)
    assert first.cash_flow == pytest.approx(r.metrics.cash_flow_for_debt)


def seller_cfg(include):
    sn = dataclasses.replace(DEFAULT.seller_note, include_in_dscr=include)
    return dataclasses.replace(DEFAULT, seller_note=sn)


def test_seller_note_in_dscr_matches_the_main_dscr():
    for include in (True, False):
        cfg = seller_cfg(include)
        r = score_listing(listing(seller_financing_pct=0.2), cfg)
        m = r.metrics
        rows = haircut_table(r, cfg).rows
        assert rows[0].dscr == pytest.approx(m.dscr)
        assert rows[0].cash_return == pytest.approx(m.cash_return)
        h = rows[1]  # 10% cut: same salary, same debt service
        assert h.dscr == pytest.approx((0.9 * 200_000 - m.manager_salary) / m.total_debt_service)
        all_debt = m.annual_debt_service + m.seller_annual_debt_service
        equity = 600_000 * cfg.assumptions.down_payment
        assert h.cash_return == pytest.approx((0.9 * 200_000 - m.manager_salary - all_debt) / equity)
    # the seller note lowers DSCR only when it is counted
    l = listing(seller_financing_pct=0.2)
    counted = haircut_table(score_listing(l, seller_cfg(True)), seller_cfg(True)).rows[1]
    left_out = haircut_table(score_listing(l, seller_cfg(False)), seller_cfg(False)).rows[1]
    assert counted.dscr < left_out.dscr


# --- n/a ---

def test_zero_negative_or_missing_sde_gives_no_rows():
    for sde in (0, -5_000, None):
        t = table(listing(sde=sde))
        assert t.rows == [] and t.reason
    assert "sde" in table(listing(sde=0)).reason


def no_debt_cfg():
    return dataclasses.replace(SPEC, assumptions=dataclasses.replace(SPEC.assumptions, down_payment=1.0))


def test_no_debt():
    cfg = no_debt_cfg()
    t = haircut_table(score_listing(listing(), cfg), cfg)
    assert [r.sde for r in t.rows] == pytest.approx([200_000, 180_000, 160_000, 140_000])
    for r in t.rows:
        assert r.dscr is None and r.holds is None and r.dscr_note == "no debt"
        assert r.cash_return == pytest.approx(r.cash_flow / 600_000)  # all cash in


def test_debt_unknown_keeps_sde_and_cash_flow_only():
    t = table(listing(asking_price=None))
    assert t.rows and t.reason == ""
    for r in t.rows:
        assert r.dscr is None and r.holds is None and r.cash_return is None
        assert r.dscr_note != "no debt"
    assert t.rows[1].cash_flow == pytest.approx(100_000)
    assert table(listing(seller_financing_pct=None)).rows[0].dscr is not None  # blank is fine


def test_no_money_put_in_is_na_cash_return():
    cfg = dataclasses.replace(SPEC, assumptions=dataclasses.replace(SPEC.assumptions, down_payment=0.0))
    t = haircut_table(score_listing(listing(asking_price=0), cfg), cfg)
    assert all(r.cash_return is None for r in t.rows)


# --- never scored, never a flag ---

def snap(results, cfg):
    return [(r.total, r.full_total, [(p.name, p.score) for p in r.parts], list(r.red_flags), verdict(r, cfg).label)
            for r in results]


def test_scores_and_flags_ignore_the_haircuts():
    path = ROOT / "fixtures" / "sample_listings.csv"
    base = snap(score_all(read_listings(path), DEFAULT), DEFAULT)
    cfg = dataclasses.replace(DEFAULT, stress=dataclasses.replace(DEFAULT.stress, haircuts=(0.9, 0.95)))
    assert snap(score_all(read_listings(path), cfg), cfg) == base


# --- config checks ---

def cfg_data():
    return tomllib.loads((ROOT / "config.toml").read_text())


@pytest.mark.parametrize("bad", [[], [0.0], [1.0], [-0.1], [0.3, 0.2], [0.1, 0.1], ["x"], [True], 0.1])
def test_bad_haircuts_are_refused(bad):
    data = cfg_data()
    data["stress"]["haircuts"] = bad
    with pytest.raises(ConfigError, match="haircuts"):
        parse_config(data)


@pytest.mark.parametrize("bad", [0, 0.0, 1, 1.0, -0.2, "x", True, None])
def test_bad_what_if_cut_is_refused(bad):
    data = cfg_data()
    data["stress"]["what_if_cut"] = bad
    with pytest.raises(ConfigError, match="what_if_cut"):
        parse_config(data)


def test_what_if_cut_is_set_and_missing_is_refused():
    assert DEFAULT.stress.what_if_cut == 0.20 and SPEC.stress.what_if_cut == 0.20
    data = cfg_data()
    del data["stress"]["what_if_cut"]
    with pytest.raises(ConfigError, match="what_if_cut"):
        parse_config(data)


def test_missing_haircuts_are_refused():
    data = cfg_data()
    del data["stress"]["haircuts"]
    with pytest.raises(ConfigError):
        parse_config(data)


# --- memo ---

def memo(l, cfg=SPEC):
    return render_memo(1, 1, score_listing(l, cfg), cfg)


def sec_of(text):
    return text.split(f"## {HEADING}")[1].split("\n## ")[0]


def test_memo_section_and_table():
    text = memo(listing())
    assert EXPLAIN == ("Sellers often add back costs a new owner will still pay. "
                       "This shows what happens if earnings come in lower.")
    assert "(" in HEADING  # plain heading, jargon in brackets
    sec = sec_of(text)
    assert EXPLAIN in sec
    assert "| As listed | $200,000 | $120,000 | 1.58 | 37% | yes |" in sec
    assert "| 10% | $180,000 | $100,000 | 1.31 | 20% | yes |" in sec
    assert "| 20% | $160,000 | $80,000 | 1.05 | 3% | no |" in sec
    assert "| 30% | $140,000 | $60,000 | 0.79 | -13% | no |" in sec
    assert "1.25" in sec  # the threshold, from config


def test_memo_na_and_no_debt():
    sec = sec_of(memo(listing(sde=0)))
    assert "n/a: sde is zero or negative" in sec and "| 10% |" not in sec
    sec = sec_of(memo(listing(), no_debt_cfg()))
    assert "| 10% | $180,000 | $100,000 | no debt | 17% | no debt |" in sec


def fixture_results():
    rows = read_listings(ROOT / "fixtures" / "sample_listings.csv")
    return {r.listing.name.split(" - ")[0].split()[-1]: r for r in score_all(rows, DEFAULT)}


@pytest.mark.parametrize("letter", ["H", "I"])
def test_unknown_debt_gives_a_reason_in_table_and_memo(letter):
    # fixture listings H and I have no asking price, so the debt service is unknown
    r = fixture_results()[letter]
    t = haircut_table(r, DEFAULT)
    assert t.rows and t.debt_note == "DSCR and cash return are n/a: needs debt service, see above"
    assert f"{t.debt_note}." in sec_of(render_memo(1, 1, r, DEFAULT))


def test_no_reason_line_when_debt_is_known_or_no_debt():
    assert table(listing()).debt_note == ""
    cfg = no_debt_cfg()
    assert haircut_table(score_listing(listing(), cfg), cfg).debt_note == ""
    assert "are n/a:" not in sec_of(memo(listing()))


def test_memo_section_sits_between_metrics_and_score():
    text = memo(listing())
    assert text.index("## Metrics") < text.index(f"## {HEADING}") < text.index("## Score breakdown")

