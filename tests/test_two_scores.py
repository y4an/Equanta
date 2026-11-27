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


# --- Task 2: ratings and Full picture ---

import copy
import json

from screenr.config import ConfigError, parse_config
from screenr.portfolio import PortfolioError, add, empty, load, to_listings
from screenr.ratings import FACTOR_LABELS, RATED_FACTORS, norm_url, rated_count, set_ratings
from screenr.research import set_research
from screenr.scoring import rank, score_all

FIELDS = dict(
    name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
)
URL = "https://listings.example.com/hvac-123"
RES = "https://news.example.com/hvac-market"


def saved():
    # one saved listing with a link and one research source
    data = empty()
    add(data, FIELDS, source_url=URL)
    set_research(data, 1, "quick",
                 [{"topic": "market", "text": "Demand is steady.",
                   "sources": [{"title": "News", "url": RES}]}],
                 1, "2026-11-27", limits=DEFAULT.research)
    return data


def rating(score=80, reason="Owner works 5 hours a week; a manager runs it.", evidence=None):
    return {"score": score, "reason": reason, "evidence": [URL] if evidence is None else evidence}


def portfolio_listing(ratings=None, **kw):
    l = listing(**kw)
    l.origin = "portfolio #1"
    l.ratings = ratings or {}
    return l


def stored(score, date="2026-11-27"):
    return {"score": score, "reason": "r", "evidence": [URL], "date": date}


def factor(result, name):
    return next(p for p in result.factors if p.name == name)


def test_factor_names_and_weights():
    assert RATED_FACTORS == ("hands_off", "risk_exposure", "durability", "claims")
    assert [FACTOR_LABELS[k] for k in RATED_FACTORS] == [
        "Hands-off", "Risk exposure", "Revenue durability", "Claims hold up"]
    f = DEFAULT.factors
    assert (f.paper, f.hands_off, f.risk_exposure, f.durability, f.claims, f.industry_fit) == (
        0.50, 0.15, 0.15, 0.10, 0.05, 0.05)
    assert f.unrated_score == 40
    assert f.reason_max_chars == 300


def test_full_picture_math():
    r = score_listing(portfolio_listing({"hands_off": stored(100), "risk_exposure": stored(50)}), DEFAULT)
    fit = factor(r, "Industry fit").score
    expected = r.raw_total * 0.5 + 100 * 0.15 + 50 * 0.15 + 40 * 0.10 + 40 * 0.05 + fit * 0.05
    assert r.full_total == pytest.approx(expected)
    assert [p.name for p in r.factors] == [
        "On paper", "Hands-off", "Risk exposure", "Revenue durability", "Claims hold up", "Industry fit"]


def test_unrated_shown_as_not_rated():
    l = portfolio_listing({"hands_off": stored(100), "risk_exposure": stored(50)})
    r = score_listing(l, DEFAULT)
    assert factor(r, "Claims hold up").note == "not rated yet"
    assert factor(r, "Claims hold up").score == 40
    assert factor(r, "Hands-off").urls == (URL,)
    assert rated_count(l) == 2


def test_cap_applies_to_both():
    all_100 = {k: stored(100) for k in RATED_FACTORS}
    r = score_listing(portfolio_listing(all_100, sde=900_000), DEFAULT)
    assert r.cap is not None
    assert r.total <= 50
    assert r.full_raw_total > 50
    assert r.full_total == 50


def test_csv_has_no_full_picture():
    r = score_listing(listing(), DEFAULT)
    assert r.full_total is None
    assert r.factors == []


def test_rank_by_full_picture():
    a = portfolio_listing({k: stored(0) for k in RATED_FACTORS}, name="A")  # better on paper
    b = portfolio_listing({k: stored(100) for k in RATED_FACTORS}, name="B", asking_price=900_000)
    ra, rb = score_listing(a, DEFAULT), score_listing(b, DEFAULT)
    assert ra.total > rb.total and rb.full_total > ra.full_total
    assert [r.listing.name for r in rank([ra, rb])] == ["B", "A"]


def test_ratings_never_touch_on_paper():
    bare = score_listing(portfolio_listing(), DEFAULT)
    rated = score_listing(portfolio_listing({k: stored(100) for k in RATED_FACTORS}), DEFAULT)
    assert bare.total == rated.total
    assert bare.parts == rated.parts


def test_set_ratings_saves_and_merges():
    data = saved()
    set_ratings(data, 1, {"hands_off": rating(80)}, "2026-11-27", cfg=DEFAULT)
    set_ratings(data, 1, {"claims": rating(60, evidence=[RES])}, "2026-11-28", cfg=DEFAULT)
    got = data["listings"][0]["ratings"]
    assert set(got) == {"hands_off", "claims"}
    assert got["hands_off"] == {"score": 80, "reason": rating()["reason"], "evidence": [URL], "date": "2026-11-27"}
    assert got["claims"]["date"] == "2026-11-28"
    (l,) = to_listings(data)
    assert rated_count(l) == 2


def test_reason_cleaned_to_one_line():
    data = saved()
    set_ratings(data, 1, {"hands_off": rating(reason="  Absentee\n owner\t ")}, "d", cfg=DEFAULT)
    assert data["listings"][0]["ratings"]["hands_off"]["reason"] == "Absentee owner"


def test_uncited_evidence_refused():
    data = saved()
    before = copy.deepcopy(data)
    with pytest.raises(PortfolioError, match="evidence"):
        set_ratings(data, 1, {"hands_off": rating(), "claims": rating(evidence=["https://other.example.com/x"])},
                    "d", cfg=DEFAULT)
    assert data == before  # nothing saved


@pytest.mark.parametrize("url", [
    URL + "/", URL + "#price", "HTTPS://LISTINGS.EXAMPLE.COM/hvac-123", RES + "/#top",
])
def test_evidence_url_normalised(url):
    data = saved()
    set_ratings(data, 1, {"hands_off": rating(evidence=[url])}, "d", cfg=DEFAULT)
    assert norm_url(url) in {norm_url(URL), norm_url(RES)}


def test_norm_url_keeps_path_case_and_query():
    assert norm_url("HTTPS://A.com/Path/?q=1#f") == "https://a.com/Path?q=1"
    assert norm_url("https://a.com/") == "https://a.com"


def test_no_evidence_refused():
    with pytest.raises(PortfolioError, match="evidence"):
        set_ratings(saved(), 1, {"hands_off": rating(evidence=[])}, "d", cfg=DEFAULT)


def test_listing_without_link_or_research_cannot_be_rated():
    data = empty()
    add(data, FIELDS)
    with pytest.raises(PortfolioError, match="evidence"):
        set_ratings(data, 1, {"hands_off": rating()}, "d", cfg=DEFAULT)


@pytest.mark.parametrize("score", [-1, 101, "50", True, None, float("nan")])
def test_score_out_of_range_refused(score):
    with pytest.raises(PortfolioError, match="0 to 100"):
        set_ratings(saved(), 1, {"hands_off": rating(score)}, "d", cfg=DEFAULT)


@pytest.mark.parametrize("name", ["industry_fit", "on_paper", "Hands-off", ""])
def test_unknown_factor_refused(name):
    with pytest.raises(PortfolioError, match="hands_off"):
        set_ratings(saved(), 1, {name: rating()}, "d", cfg=DEFAULT)


def test_reason_too_long_or_empty_refused():
    with pytest.raises(PortfolioError, match="factors.reason_max_chars"):
        set_ratings(saved(), 1, {"hands_off": rating(reason="x" * 301)}, "d", cfg=DEFAULT)
    with pytest.raises(PortfolioError, match="reason"):
        set_ratings(saved(), 1, {"hands_off": rating(reason="  ")}, "d", cfg=DEFAULT)


def test_empty_or_unknown_listing_refused():
    with pytest.raises(PortfolioError):
        set_ratings(saved(), 1, {}, "d", cfg=DEFAULT)
    with pytest.raises(PortfolioError, match="#9"):
        set_ratings(saved(), 9, {"hands_off": rating()}, "d", cfg=DEFAULT)


@pytest.mark.parametrize("ratings", [
    [],
    {"industry_fit": stored(50)},
    {"hands_off": {**stored(50), "score": "x"}},
    {"hands_off": {**stored(50), "score": 140}},
    {"hands_off": {**stored(50), "evidence": URL}},
    {"hands_off": {**stored(50), "evidence": ["javascript:alert(1)"]}},
    {"hands_off": {**stored(50), "reason": 5}},
    {"hands_off": {**stored(50), "date": None}},
])
def test_hand_edited_bad_ratings_rejected(tmp_path, ratings):
    data = saved()
    data["listings"][0]["ratings"] = copy.deepcopy(ratings)
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_hand_edited_good_ratings_load(tmp_path):
    data = saved()
    data["listings"][0]["ratings"] = {"hands_off": stored(70)}
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    (l,) = to_listings(load(path))
    assert l.ratings == {"hands_off": stored(70)}


def _raw_config():
    import tomllib
    from conftest import ROOT
    return tomllib.loads((ROOT / "config.toml").read_text())


@pytest.mark.parametrize("key,value", [
    ("hands_off", -0.1), ("paper", 0.9), ("unrated_score", 140), ("reason_max_chars", 0),
])
def test_factor_weights_from_config(key, value):
    data = _raw_config()
    data["factors"][key] = value
    with pytest.raises(ConfigError, match="factors"):
        parse_config(data)
