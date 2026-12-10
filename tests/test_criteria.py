"""What you're looking for: evaluate(), parsing, storage, Actions, and that nothing else moves."""

import copy
import math
import re

import pytest

import equanta.criteria as criteria_mod
from conftest import DEFAULT, ROOT
from equanta import portfolio
from equanta.actions import ActionError, Actions
from equanta.afford_text import WEB, afford
from equanta.config import ConfigError, load_config
from equanta.criteria import Check, Criteria, Fit, criteria_to_dict, evaluate, parse_criteria, read_criteria
from equanta.export import ranked_csv
from equanta.glance import glance
from equanta.ingest import parse_row, read_listings
from equanta.memo import render_memo
from equanta.models import FIELDS
from equanta.portfolio import PortfolioError, get_cash, get_criteria, set_cash, set_criteria, to_listings, validate
from equanta.scoring import score_all, score_listing
from equanta.store import FileStore, MemoryStore
from equanta.verdict import verdict

TODAY = "2026-12-09"
CFG = DEFAULT
BASE = dict(name="Harbor HVAC", asking_price="$600,000", revenue="1.5M", sde="400k", industry="hvac",
            years_in_business="12", reason_for_sale="Retiring", owner_hours_per_week="25")


def listing(**over):
    return parse_row(1, {**BASE, **over}, CFG.sanity, TODAY)


def states(fit):
    return {c.key: c.state for c in fit.checks}


# --- config ---

def test_criteria_limits_are_in_config():
    s = DEFAULT.criteria
    assert (s.max_amount, s.max_hours, s.max_industries, s.industry_max_chars) == (1_000_000_000, 168, 30, 80)


def _with(tmp_path, old, new):
    text = (ROOT / "config.toml").read_text()
    assert old in text
    path = tmp_path / "c.toml"
    path.write_text(text.replace(old, new, 1))
    return load_config(path)


@pytest.mark.parametrize("old,new,match", [
    ("max_amount = 1000000000", "max_amount = 0", "criteria.max_amount"),
    ("max_amount = 1000000000", 'max_amount = "x"', "criteria.max_amount"),
    ("max_hours = 168", "max_hours = 169", "criteria.max_hours"),
    ("max_hours = 168", "max_hours = -1", "criteria.max_hours"),
    ("max_industries = 30", "max_industries = 2.5", "criteria.max_industries"),
    ("max_industries = 30", "max_industries = 0", "criteria.max_industries"),
    ("industry_max_chars = 80", "industry_max_chars = 0", "criteria.industry_max_chars"),
    ("industry_max_chars = 80", "industry_max_chars = 80.5", "criteria.industry_max_chars"),
])
def test_bad_criteria_limits_refused(tmp_path, old, new, match):
    with pytest.raises(ConfigError, match=match):
        _with(tmp_path, old, new)


def test_missing_criteria_section_refused(tmp_path):
    text = (ROOT / "config.toml").read_text()
    text = re.sub(r"\[criteria\].*?\n\n(?=\[)", "", text, count=1, flags=re.S)
    path = tmp_path / "c.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match="criteria"):
        load_config(path)


# --- evaluate: each criterion and state ---

def test_no_criteria_no_checks():
    for c in (None, Criteria()):
        fit = evaluate(listing(), c, None, CFG)
        assert fit.checks == () and fit.status == "none" and fit.summary() == ""
        assert (fit.meets, fit.misses, fit.unknown) == (0, 0, 0)


def test_price_meets_equal_and_misses():
    c = Criteria(max_price=600_000)
    assert states(evaluate(listing(), c, None, CFG)) == {"price": "meets"}  # equal is a fit
    assert states(evaluate(listing(asking_price="$600,001"), c, None, CFG)) == {"price": "misses"}
    miss = evaluate(listing(asking_price="1.2M"), Criteria(max_price=1_000_000), None, CFG).checks[0]
    assert miss.label == "Asking price" and miss.detail == "Asking $1,200,000, above your maximum of $1,000,000."


def test_price_unknown_when_missing_or_unreadable():
    c = Criteria(max_price=600_000)
    for v in ("", "abc"):
        chk = evaluate(listing(asking_price=v), c, None, CFG).checks[0]
        assert chk.state == "unknown" and chk.detail == "Asking price not stated."


def test_cash_flow_meets_misses_unknown():
    c = Criteria(min_cash_flow=400_000)
    assert states(evaluate(listing(), c, None, CFG)) == {"cash_flow": "meets"}
    assert states(evaluate(listing(sde="399k"), c, None, CFG)) == {"cash_flow": "misses"}
    assert states(evaluate(listing(sde=""), c, None, CFG)) == {"cash_flow": "unknown"}
    text = evaluate(listing(sde="90k"), Criteria(min_cash_flow=150_000), None, CFG).checks[0].detail
    assert text == "Earnings $90,000 (as listed), below your minimum of $150,000." and "SDE" not in text


def test_cash_flow_uses_the_figure_the_listing_page_uses_outside_figure_included():
    data = portfolio.empty()
    portfolio.add(data, {**BASE, "sde": ""}, source_url="https://x.test/1", quotes={}, today=TODAY)
    blank = to_listings(data, CFG.sanity, TODAY, CFG.outside)[0]
    assert evaluate(blank, Criteria(min_cash_flow=1), None, CFG).checks[0].state == "unknown"
    filled = copy.copy(blank)
    filled.sde = 300_000.0  # what an outside figure fills into the listing
    assert states(evaluate(filled, Criteria(min_cash_flow=250_000), None, CFG)) == {"cash_flow": "meets"}


def test_industry_meets_misses_unknown_and_ignores_case():
    c = Criteria(industries=("HVAC", "Plumbing"))
    assert states(evaluate(listing(), c, None, CFG)) == {"industry": "meets"}
    assert states(evaluate(listing(industry="plumbing"), c, None, CFG)) == {"industry": "meets"}
    assert states(evaluate(listing(industry="  Hvac "), c, None, CFG)) == {"industry": "meets"}
    miss = evaluate(listing(industry="Dentist"), c, None, CFG).checks[0]
    assert miss.state == "misses" and miss.detail == "Industry is Dentist, not one you chose."
    assert states(evaluate(listing(industry=""), c, None, CFG)) == {"industry": "unknown"}


def test_listing_text_is_not_escaped_in_the_detail():
    miss = evaluate(listing(industry="<b>Spa</b>"), Criteria(industries=("HVAC",)), None, CFG).checks[0]
    assert "<b>Spa</b>" in miss.detail


def test_owner_hours_meets_misses_unknown():
    c = Criteria(max_owner_hours=25)
    assert states(evaluate(listing(), c, None, CFG)) == {"owner_hours": "meets"}  # equal is a fit
    assert states(evaluate(listing(owner_hours_per_week="40"), c, None, CFG)) == {"owner_hours": "misses"}
    blank = evaluate(listing(owner_hours_per_week=""), c, None, CFG).checks[0]
    assert blank.state == "unknown" and blank.detail == "Not stated; ask the broker."
    for junk in ("abc", "-3", "0", "169"):  # the diligence section treats these as unusable too
        assert states(evaluate(listing(owner_hours_per_week=junk), c, None, CFG)) == {"owner_hours": "unknown"}
    assert evaluate(listing(owner_hours_per_week="12.5"), c, None, CFG).checks[0].detail == \
        "The owner works 12.5 hours a week; your maximum is 25."


def test_hours_missing_from_the_row_entirely_is_unknown():
    row = {k: v for k, v in BASE.items() if k != "owner_hours_per_week"}
    l = parse_row(1, row, CFG.sanity, TODAY)
    assert states(evaluate(l, Criteria(max_owner_hours=10), None, CFG)) == {"owner_hours": "unknown"}


def cash_check(l, cash):
    """The cash check alone: it shows only beside a saved wish, so save a wide-open price wish with it."""
    fit = evaluate(l, Criteria(max_price=CFG.criteria.max_amount), cash, CFG)
    return next(c for c in fit.checks if c.key == "cash")


def test_order_is_price_cash_flow_cash_industry_hours():
    c = Criteria(max_price=1e6, min_cash_flow=1, industries=("HVAC",), max_owner_hours=30)
    fit = evaluate(listing(), c, 500_000, CFG)
    assert [x.key for x in fit.checks] == ["price", "cash_flow", "cash", "industry", "owner_hours"]


def test_cash_alone_makes_no_check_without_a_saved_wish():
    # the cash check only shows beside a saved criterion: no wishes, no Fit, whatever the cash
    for c in (None, Criteria()):
        fit = evaluate(listing(), c, 500_000, CFG)
        assert fit.checks == () and fit.status == "none" and fit.summary() == ""
    # with one wish saved the cash check joins it
    fit = evaluate(listing(), Criteria(max_price=1e6), 500_000, CFG)
    assert [x.key for x in fit.checks] == ["price", "cash"]


def test_a_criterion_not_set_makes_no_check():
    fit = evaluate(listing(), Criteria(max_price=1e6), None, CFG)
    assert [x.key for x in fit.checks] == ["price"]


# --- the cash check is the listing page's own affordability figure ---

def _headline_top(r, cash):
    text = afford(r, CFG, cash, WEB).headline
    m = re.search(r"\$([\d,]+)$", text)
    return int(m.group(1).replace(",", "")) if m else None


@pytest.mark.parametrize("cash", [20_000, 60_000, 100_000, 500_000, 5_000_000])
@pytest.mark.parametrize("ask,sde", [("$600,000", "400k"), ("$1,500,000", "200k"), ("$300,000", "150k"),
                                     ("$4,000,000", "2M")])
def test_cash_check_agrees_with_the_listing_pages_highest_price(cash, ask, sde):
    l = listing(asking_price=ask, sde=sde)
    top = _headline_top(score_listing(l, CFG), cash)
    chk = cash_check(l, cash)
    assert top is not None
    assert chk.state == ("meets" if l.asking_price <= top else "misses")
    assert f"${top:,.0f}" in chk.detail


def test_cash_check_calls_the_same_afford_function_the_page_uses(monkeypatch):
    seen = []
    real_highest, real_limits = criteria_mod.highest, criteria_mod.cash_limits
    monkeypatch.setattr(criteria_mod, "highest", lambda *a: seen.append("highest") or real_highest(*a))
    monkeypatch.setattr(criteria_mod, "cash_limits", lambda *a: seen.append("cash_limits") or real_limits(*a))
    cash_check(listing(), 100_000)
    assert seen == ["cash_limits", "highest"]
    assert criteria_mod.highest is not None and criteria_mod.cash_limits.__module__ != ""
    # and they are afford.py's own functions, which afford_text uses too
    from equanta import afford as afford_mod, afford_text
    assert real_highest is afford_mod.highest is afford_text.highest
    assert real_limits is afford_mod.cash_limits is afford_text.cash_limits


@pytest.mark.parametrize("amount", [100_000, 300_000])
def test_cash_check_follows_the_page_when_add_backs_lower_the_cash_flow(amount):
    data = portfolio.empty()
    portfolio.add(data, BASE, source_url="https://x.test/1", quotes={}, today=TODAY)
    rows = [{"label": "Projected", "amount": amount, "category": "pro_forma"}]
    portfolio.set_addbacks(data, 1, rows, "", CFG, TODAY)
    l = to_listings(data, CFG.sanity, TODAY, CFG.outside)[0]
    top = _headline_top(score_listing(l, CFG), 5_000_000)
    chk = cash_check(l, 5_000_000)
    if top is None:  # the panel could not work a highest price out: so does the check
        assert chk.state == "unknown"
    else:
        assert chk.state == ("meets" if l.asking_price <= top else "misses")
        assert f"${top:,.0f}" in chk.detail
    assert (top is None) == (amount == 300_000)


def test_cash_check_unknown_when_the_panel_has_no_price_or_no_ask():
    assert cash_check(listing(sde="0"), 100_000).state == "unknown"
    assert cash_check(listing(sde=""), 100_000).state == "unknown"
    assert cash_check(listing(asking_price=""), 100_000).detail == "Asking price not stated."
    assert "SDE" not in cash_check(listing(sde="0"), 100_000).detail


# --- Fit status and wording ---

def fit_of(*states_):
    return Fit(tuple(Check("price", "x", s, "d") for s in states_))


def test_fit_status_and_summary_wording():
    assert fit_of("meets", "meets", "meets", "meets").summary() == "Fits all 4"
    assert fit_of("meets", "meets", "meets", "meets").status == "fits"
    assert fit_of("meets").summary() == "Fits all 1"
    assert fit_of("meets", "misses", "meets", "meets").summary() == "Misses 1 of 4"
    assert fit_of("misses", "misses", "unknown").summary() == "Misses 2 of 3"
    assert fit_of("misses", "misses", "unknown").status == "misses"  # a miss beats a not-stated
    assert fit_of("meets", "unknown", "meets", "meets").summary() == "Fits so far; 1 not stated"
    assert fit_of("meets", "unknown", "unknown").summary() == "Fits so far; 2 not stated"
    assert fit_of("unknown").status == "unclear"
    assert fit_of().status == "none" and fit_of().summary() == ""
    f = fit_of("meets", "misses", "unknown")
    assert (f.meets, f.misses, f.unknown) == (1, 1, 1)


# --- parse_criteria ---

def parse(**raw):
    return parse_criteria(raw, CFG)


def test_parse_good():
    c = parse(max_price=1_000_000, min_cash_flow=150000.5, industries=["hvac", "Plumbing", "HVAC", " plumbing "],
              max_owner_hours=20)
    assert c == Criteria(1_000_000, 150000.5, ("HVAC", "Plumbing"), 20)
    assert not c.empty() and Criteria().empty()
    assert parse() == Criteria() and parse(max_price=None, industries=None) == Criteria()
    assert parse(industries=[]) == Criteria()


def test_parse_whole_floats_become_ints_and_industries_sort():
    c = parse(max_price=500000.0, industries=["b", "a", "C"])
    assert c.max_price == 500000 and isinstance(c.max_price, int)
    assert c.industries == ("a", "b", "C")


@pytest.mark.parametrize("raw,match", [
    ({"max_price": -1}, "highest asking price"),
    ({"max_price": 0}, "above 0"),
    ({"min_cash_flow": -5}, "least yearly earnings"),
    ({"max_owner_hours": -1}, "most owner hours"),
    ({"max_owner_hours": 0}, "above 0"),
    ({"max_price": True}, "must be a number"),
    ({"max_owner_hours": False}, "must be a number"),
    ({"min_cash_flow": "150000"}, "must be a number"),
    ({"max_price": [5]}, "must be a number"),
    ({"max_price": float("nan")}, "above 0"),
    ({"max_price": float("inf")}, "above 0"),
    ({"max_price": 10 ** 400}, "too big"),
    ({"max_price": 1_000_000_001}, "too big"),
    ({"min_cash_flow": 1e12}, "too big"),
    ({"max_owner_hours": 169}, "too big"),
    ({"industries": "hvac"}, "list of names"),
    ({"industries": [5]}, "in text"),
    ({"industries": [None]}, "in text"),
    ({"industries": ["  "]}, "blank"),
    ({"industries": ["a\x00b"]}, "control characters"),
    ({"industries": ["x" * 81]}, "81 characters; the most is 80"),
    ({"industries": ["x" * 200_000]}, "most is 80"),
    ({"industries": [f"i{n}" for n in range(31)]}, "Too many industries: 31"),
    ({"colour": 1}, "Unknown item: colour"),
])
def test_parse_refusals(raw, match):
    with pytest.raises(ValueError, match=match):
        parse_criteria(raw, CFG)


def test_parse_refuses_a_non_object():
    for bad in ([], "x", 5, None):
        with pytest.raises(ValueError, match="must be an object"):
            parse_criteria(bad, CFG)


def test_parse_edges_that_are_allowed():
    assert parse(industries=["x" * 80]).industries == ("x" * 80,)  # exactly the limit is fine
    assert parse(industries=["  " + "x" * 80 + "  "]).industries == ("x" * 80,)  # measured after tidying spaces
    assert parse(max_owner_hours=168).max_owner_hours == 168
    assert parse(max_price=1_000_000_000).max_price == 1_000_000_000
    assert len(parse(industries=[f"i{n}" for n in range(30)]).industries) == 30
    # 31 spellings of 30 industries are 30 industries
    assert len(parse(industries=[f"i{n}" for n in range(30)] + ["I0"]).industries) == 30


def test_criteria_to_dict_has_only_the_set_keys():
    assert criteria_to_dict(Criteria()) == {}
    assert criteria_to_dict(Criteria(max_price=5)) == {"max_price": 5}
    full = Criteria(1, 2, ("a",), 3)
    assert criteria_to_dict(full) == {"max_price": 1, "min_cash_flow": 2, "industries": ["a"], "max_owner_hours": 3}
    assert parse_criteria(criteria_to_dict(full), CFG) == full


def test_read_criteria_ignores_bad_parts_one_by_one():
    got = read_criteria({"max_price": "x", "min_cash_flow": 5, "industries": "hvac", "max_owner_hours": 999}, CFG)
    assert got == Criteria(min_cash_flow=5)
    assert read_criteria({"max_price": -1}, CFG) is None
    assert read_criteria("x", CFG) is None and read_criteria({}, CFG) is None


# --- storage ---

def doc():
    data = portfolio.empty()
    portfolio.add(data, BASE, source_url="https://x.test/1", quotes={}, today=TODAY)
    return data


def test_round_trip_and_clearing_back_to_the_old_file_shape():
    data, old = doc(), copy.deepcopy(doc())
    assert get_criteria(data, CFG) is None
    c = Criteria(500_000, None, ("HVAC",), 20)
    set_criteria(data, c, CFG)
    assert data["profile"] == {"criteria": {"max_price": 500_000, "industries": ["HVAC"], "max_owner_hours": 20}}
    assert get_criteria(data, CFG) == c
    validate(copy.deepcopy(data), CFG)  # still a readable file
    set_criteria(data, None, CFG)
    assert data == old and "profile" not in data
    set_criteria(data, c, CFG)
    set_criteria(data, Criteria(), CFG)  # empty removes too
    assert data == old


def test_clearing_keeps_the_cash():
    data = doc()
    set_cash(data, 150_000, CFG.afford.max_cash)
    set_criteria(data, Criteria(max_price=5), CFG)
    assert data["profile"] == {"cash": 150_000, "criteria": {"max_price": 5}}
    set_criteria(data, None, CFG)
    assert data["profile"] == {"cash": 150_000}
    set_criteria(data, Criteria(max_price=5), CFG)
    set_cash(data, None, CFG.afford.max_cash)
    assert data["profile"] == {"criteria": {"max_price": 5}}
    assert get_cash(data, CFG.afford.max_cash) is None


def test_removing_when_nothing_is_saved_is_fine():
    data = doc()
    set_criteria(data, None, CFG)
    assert "profile" not in data


def test_old_files_with_no_criteria_read_fine():
    data = doc()
    data["profile"] = {"cash": 100_000}
    validate(copy.deepcopy(data), CFG)
    assert get_criteria(data, CFG) is None
    assert get_criteria(doc(), CFG) is None


def test_a_hand_built_bad_criteria_is_refused_and_nothing_saved():
    data = doc()
    for bad in (Criteria(industries=("x" * 81,)), Criteria(max_price=-1), Criteria(max_owner_hours=500), Criteria(industries=tuple(str(i) for i in range(31)))):
        with pytest.raises(PortfolioError):
            set_criteria(data, bad, CFG)
    assert "profile" not in data


@pytest.mark.parametrize("profile", [{"criteria": "x"}, {"criteria": []}, {"criteria": {"colour": 1}},
                                     {"criteria": {"max_price": 1}, "ssn": "x"}])
def test_a_badly_shaped_profile_is_refused_on_read(profile):
    data = doc()
    data["profile"] = profile
    with pytest.raises(PortfolioError):
        validate(data, CFG)


def test_bad_saved_values_are_ignored_not_fatal():
    data = doc()
    data["profile"] = {"criteria": {"max_price": "lots", "max_owner_hours": 20, "industries": 5}}
    validate(copy.deepcopy(data), CFG)
    assert get_criteria(data, CFG) == Criteria(max_owner_hours=20)


# --- Actions (file mode and memory) ---

def actions() -> Actions:
    a = Actions(MemoryStore(), CFG, today=lambda: TODAY)
    a.add_listing({k: v for k, v in BASE.items() if k in FIELDS and k not in ("revenue", "owner_hours_per_week")}, {"asking_price": "Asking price: $600,000",
                  "sde": "SDE: 400k", "years_in_business": "12 years"}, "https://example.com/l/1")
    return a


def test_actions_set_and_read_and_clear():
    a = actions()
    assert a.criteria() is None
    msg = a.set_criteria(Criteria(max_price=500_000, industries=("HVAC",)))
    assert "highest asking price, industries" in msg and "display only" in msg and "never changes a score" in msg
    assert a.criteria() == Criteria(max_price=500_000, industries=("HVAC",))
    assert a.store.read()["profile"]["criteria"] == {"max_price": 500_000, "industries": ["HVAC"]}
    assert a.set_criteria(None) == "Removed what you're looking for."
    assert a.criteria() is None and "profile" not in a.store.read()
    assert a.set_criteria(Criteria()) == "Removed what you're looking for."


def test_actions_refuse_a_bad_figure_and_save_nothing():
    a = actions()
    with pytest.raises(ActionError, match="Not saved: .*too big"):
        a.set_criteria(Criteria(max_price=2e9))
    assert "profile" not in a.store.read()


def test_actions_refuse_a_long_industry_name_and_save_nothing():
    a = actions()
    with pytest.raises(ActionError, match="Not saved: .*most is 80"):
        a.set_criteria(Criteria(industries=("x" * 81,)))
    assert "profile" not in a.store.read()


def test_actions_in_a_file_store(tmp_path):
    a = Actions(FileStore(tmp_path, CFG), CFG, today=lambda: TODAY)
    a.set_criteria(Criteria(min_cash_flow=100_000))
    b = Actions(FileStore(tmp_path, CFG), CFG)
    assert b.criteria() == Criteria(min_cash_flow=100_000)
    a.set_criteria(None)
    assert b.criteria() is None


# --- display only: nothing else moves ---

FIXTURE = ROOT / "fixtures" / "sample_listings.csv"


def saved_doc():
    data = portfolio.empty()
    for i, l in enumerate(read_listings(FIXTURE), 1):
        portfolio.add(data, {f: l.raw.get(f, "") for f in FIELDS}, source_url=f"https://broker.test/l/{i}",
                      quotes={}, today=TODAY)
    return data


def snapshot(data, cfg):
    results = score_all(to_listings(data, cfg.sanity, TODAY, cfg.outside), cfg)
    rows = []
    for rank, r in enumerate(results, 1):
        rows.append((r.listing.label, r.total, r.full_total, tuple(r.red_flags), tuple(r.shown_flags),
                     verdict(r, cfg).label, verdict(r, cfg).reason, glance(r, cfg),
                     render_memo(rank, len(results), r, cfg)))
    return rows, ranked_csv(results, cfg)


@pytest.mark.parametrize("c", [
    Criteria(max_price=1.0),
    Criteria(max_price=10_000_000, min_cash_flow=1.0, industries=("HVAC", "Plumbing"), max_owner_hours=1),
], ids=["tight", "wide"])
def test_scores_verdicts_flags_glance_memo_and_csv_do_not_move(c):
    plain = saved_doc()
    with_c = copy.deepcopy(plain)
    set_criteria(with_c, c, CFG)
    set_cash(with_c, 150_000, CFG.afford.max_cash)
    only_cash = copy.deepcopy(plain)
    set_cash(only_cash, 150_000, CFG.afford.max_cash)
    a_rows, a_csv = snapshot(plain, CFG)
    b_rows, b_csv = snapshot(with_c, CFG)
    c_rows, c_csv = snapshot(only_cash, CFG)
    assert a_rows and a_rows == b_rows == c_rows
    assert a_csv.encode() == b_csv.encode() == c_csv.encode()
    assert all("looking for" not in memo.lower() and "Fits" not in memo for *_, memo in b_rows)
    # evaluate itself changes nothing it reads
    listings = to_listings(with_c, CFG.sanity, TODAY, CFG.outside)
    before = [(l.asking_price, l.sde, dict(l.raw)) for l in listings]
    for l in listings:
        evaluate(l, c, 150_000, CFG)
    assert before == [(l.asking_price, l.sde, dict(l.raw)) for l in listings]
    assert math.isfinite(sum(r[1] for r in a_rows))
