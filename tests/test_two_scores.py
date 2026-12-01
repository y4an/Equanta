"""On paper and Full picture: two scores for a hands-off, low-risk buyer."""

from dataclasses import replace

import pytest

from conftest import DEFAULT, SPEC
from equanta import formulas
from equanta.models import Listing
from equanta.scoring import score_listing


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
    from equanta.scoring import linear_high_is_good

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

from equanta.config import ConfigError, parse_config
from equanta.portfolio import PortfolioError, add, empty, load, to_listings
from equanta.ratings import FACTOR_LABELS, RATED_FACTORS, norm_url, rated_count, set_ratings
from equanta.research import set_research
from equanta.scoring import rank, score_all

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


# --- Task 3: At a glance and research signals ---

from equanta.glance import Point, glance
from equanta.ingest import read_listings
from equanta.models import Metrics, ScorePart, ScoreResult


def result(parts, red_flags=(), metrics=None, l=None):
    return ScoreResult(l or listing(), metrics or Metrics(), list(parts), list(red_flags))


def texts(points):
    return [p.text for p in points]


def test_glance_settings():
    g = DEFAULT.glance
    assert (g.good_at, g.concern_at, g.max_points) == (70, 40, 5)


def test_glance_dscr_sentence():
    r = result([ScorePart("Debt safety", "1.22", 22.0, 0.25)], metrics=Metrics(dscr=1.2234))
    favour, checking = glance(r, DEFAULT)
    assert favour == []
    assert texts(checking) == ["Earns $1.22 for every $1 of loan payment; Equanta flags DSCR under 1.25× by default."]


def test_glance_dscr_sentence_takes_its_number_from_config():
    from dataclasses import replace
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, dscr_threshold=1.4))
    r = result([ScorePart("Debt safety", "1.22", 22.0, 0.25)], metrics=Metrics(dscr=1.2234))
    _, checking = glance(r, cfg)
    assert texts(checking) == ["Earns $1.22 for every $1 of loan payment; Equanta flags DSCR under 1.4× by default."]
    assert "lenders" not in texts(checking)[0]


def test_glance_sides_follow_thresholds():
    m = Metrics(multiple=2.8, cash_return=0.18, dscr=1.6)
    r = result([
        ScorePart("Price vs market", "2.80x", 80.0, 0.25),  # good
        ScorePart("Cash return", "18% a year", 26.7, 0.25),  # concern
        ScorePart("Debt safety", "1.60", 60.0, 0.25),  # middle: neither
        ScorePart("Risk flags", "0 flags", 100.0, 0.15),
        ScorePart("Data completeness", "8/8 fields", 100.0, 0.10),
    ], metrics=m, l=listing(industry="Space Tourism"))  # no benchmark
    favour, checking = glance(r, DEFAULT)
    assert texts(favour) == [
        "No warning signs in the margin, history or sale reason.",
        "Every number on the listing is filled in.",
        "Price is 2.80× a year's earnings; Equanta's default range is 2–6×.",
    ]
    assert texts(checking) == ["A cash return of 18% a year on the money put in."]


def test_price_sentence_uses_industry_median():
    from equanta.config import Industry
    cfg = replace(DEFAULT, industries={"hvac": Industry(fit=70, multiple_median=2.8)})
    r = result([ScorePart("Price vs market", "2.10x", 90.0, 0.25)], metrics=Metrics(multiple=2.1))
    favour, _ = glance(r, cfg)
    assert texts(favour) == ["Price is 2.10× a year's earnings; the median HVAC sale is 2.80×."]
    avg = replace(DEFAULT, industries={"hvac": Industry(fit=70, multiple_median=2.8, multiple_basis="average")})
    favour, _ = glance(r, avg)  # an average is never called a median
    assert texts(favour) == ["Price is 2.10× a year's earnings; the average HVAC sale is 2.80×."]


def test_negative_cash_return_sentence():
    r = result([ScorePart("Cash return", "-12% a year", 0.0, 0.25)], metrics=Metrics(cash_return=-0.12))
    _, checking = glance(r, DEFAULT)
    assert texts(checking) == ["After a manager and every loan payment, it loses 12% a year on the money put in."]


def test_no_debt_sentence():
    r = result([ScorePart("Debt safety", "n/a", 100.0, 0.25, "no debt")])
    favour, _ = glance(r, DEFAULT)
    assert texts(favour) == ["No loan needed."]


def test_red_flags_lead_checking_and_dscr_flag_not_repeated():
    r = result(
        [ScorePart("Debt safety", "1.10", 10.0, 0.25), ScorePart("Cash return", "5% a year", 0.0, 0.25)],
        red_flags=["DSCR 1.10 is below 1.25; profit may not cover the debt", "No reason for sale given"],
        metrics=Metrics(dscr=1.1, cash_return=0.05),
    )
    _, checking = glance(r, DEFAULT)
    assert texts(checking) == [
        "Earns $1.10 for every $1 of loan payment; Equanta flags DSCR under 1.25× by default.",  # in the flag's place
        "No reason for sale given",
        "A cash return of 5% a year on the money put in.",
    ]


def test_glance_max_points():
    r = result([], red_flags=[f"flag {i}" for i in range(9)])
    _, checking = glance(r, DEFAULT)
    assert texts(checking) == [f"flag {i}" for i in range(5)]


def test_rating_and_research_points_carry_urls():
    l = portfolio_listing({"hands_off": {**stored(90), "reason": "Absentee owner."},
                           "claims": {**stored(20), "reason": "Revenue claim not supported."}})
    l.research = {"quick": {"date": "d", "researchers": 1, "findings": [
        {"topic": "risks", "text": "A rival opened nearby.", "signal": "concern",
         "sources": [{"title": "t", "url": RES}]},
        {"topic": "market", "text": "Demand is flat.", "signal": "info",
         "sources": [{"title": "t", "url": RES}]},
    ]}}
    favour, checking = glance(score_listing(l, DEFAULT), DEFAULT)
    assert Point("Hands-off: Absentee owner.", (URL,)) in favour
    assert Point("Claims hold up: Revenue claim not supported.", (URL,)) in checking
    assert Point("Risks: A rival opened nearby.", (RES,)) in checking


def test_info_research_not_in_glance():
    l = portfolio_listing()
    l.research = {"quick": {"date": "d", "researchers": 1, "findings": [
        {"topic": "market", "text": "Demand is flat.", "sources": [{"title": "t", "url": RES}]}]}}
    favour, checking = glance(score_listing(l, DEFAULT), DEFAULT)
    assert not any("Demand" in p.text for p in favour + checking)


def test_glance_handles_all_na():
    from conftest import ROOT
    for l in read_listings(ROOT / "fixtures" / "sample_listings.csv"):
        for cfg in (DEFAULT, SPEC):
            glance(score_listing(l, cfg), cfg)
            l.origin = "portfolio #1"
            favour, checking = glance(score_listing(l, cfg), cfg)
            assert len(favour) <= 5 and len(checking) <= 5


def test_signal_validated():
    good = {"topic": "market", "text": "x", "sources": [{"title": "t", "url": RES}]}
    data = saved()
    run = set_research(data, 1, "quick", [good, {**good, "signal": "good"}], 1, "d", limits=DEFAULT.research)
    assert [f["signal"] for f in run["findings"]] == ["info", "good"]
    with pytest.raises(PortfolioError, match="signal"):
        set_research(data, 1, "quick", [{**good, "signal": "great"}], 1, "d", limits=DEFAULT.research)


def test_hand_edited_bad_signal_rejected(tmp_path):
    data = saved()
    data["listings"][0]["research"]["quick"]["findings"][0]["signal"] = "great"
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


# --- Task 4: display ---

from equanta.memo import render_memo
from equanta.page import render_page
from equanta.report import ranked_table, score_summary


def portfolio_results(rate=True):
    data = saved()
    if rate:
        set_ratings(data, 1, {"hands_off": rating(90, reason="Absentee owner <b>runs</b> it."),
                              "claims": rating(20, reason="Revenue claim not supported.", evidence=[RES])},
                    "2026-11-27", cfg=DEFAULT)
    data["listings"][0]["research"]["quick"]["findings"][0]["signal"] = "concern"
    return score_all(to_listings(data), DEFAULT)


def test_score_summary():
    (r,) = portfolio_results()
    assert score_summary(r) == f"Full picture {r.full_total:.1f} (On paper {r.total:.1f}), 2 of 4 rated"
    csv = score_listing(listing(), DEFAULT)
    assert score_summary(csv) == f"Score {csv.total:.1f}"


def test_page_shows_both_scores():
    (r,) = portfolio_results()
    html = render_page([r], DEFAULT, ids=[1], today="2026-11-27")
    assert f"<b>{r.full_total:.1f}</b>" in html
    assert f"On paper {r.total:.1f}" in html
    assert f"Full picture {r.full_total:.1f}" in html  # hover label
    assert "Why this score" in html and "Full picture" in html


def test_page_rated_count():
    (r,) = portfolio_results()
    html = render_page([r], DEFAULT, ids=[1], today="2026-11-27")
    assert "2 of 4 rated" in html
    assert "not rated yet" in html


def test_page_glance_lists_and_links_safe():
    (r,) = portfolio_results()
    html = render_page([r], DEFAULT, ids=[1], today="2026-11-27")
    assert "Working in its favour" in html and "Worth checking" in html
    assert "Absentee owner &lt;b&gt;runs&lt;/b&gt; it." in html
    assert "<b>runs</b>" not in html
    assert f'href="{URL}"' in html and f'href="{RES}"' in html
    # one number per link across the listing: the glance and research share them
    assert html.count(f'href="{RES}" title') >= 1


def test_page_csv_single_score():
    r = score_listing(listing(), DEFAULT)
    html = render_page([r], DEFAULT, today="2026-11-27")
    assert "of 4 rated" not in html
    assert f"Score {r.total:.1f}" in html
    assert "Working in its favour" in html  # the glance shows in CSV mode too


def test_memo_both_scores_and_glance():
    (r,) = portfolio_results()
    text = render_memo(1, 1, r, DEFAULT)
    assert f"Full picture **{r.full_total:.1f}** · On paper **{r.total:.1f}**" in text
    assert text.index("## At a glance") < text.index("## Inputs")
    assert "## Full picture" in text and "| Hands-off |" in text
    assert "not rated yet" in text
    assert f"<{URL}>" in text
    assert "| Cash return |" in text
    assert "<b>" not in text


def test_memo_csv_keeps_single_score():
    text = render_memo(1, 1, score_listing(listing(), DEFAULT), DEFAULT)
    assert "Score **" in text and "Full picture" not in text
    assert "## At a glance" in text


def test_memo_capped_shows_raw_and_capped_for_both():
    l = portfolio_listing({k: stored(100) for k in RATED_FACTORS}, sde=900_000)
    r = score_listing(l, DEFAULT)
    text = render_memo(1, 1, r, DEFAULT)
    assert f"Full picture **{r.full_total:.1f}** (capped from {r.full_raw_total:.1f})" in text
    assert f"On paper **{r.total:.1f}** (capped from {r.raw_total:.1f})" in text


def test_table_two_score_columns():
    results = portfolio_results()
    text = ranked_table(results, DEFAULT, ids=[1], show_status=True)
    assert "| Full picture | On paper |" in text
    r = results[0]
    assert f"| {r.full_total:.1f} | {r.total:.1f} |" in text
    csv = ranked_table([score_listing(listing(), DEFAULT)], DEFAULT)
    assert "| Score |" in csv and "Full picture" not in csv


def test_cli_add_reports_both(tmp_path, capsys):
    from equanta.cli import main
    code = main(["add", "--dir", str(tmp_path), "--name", "X", "--asking-price", "600k",
                 "--revenue", "1.5M", "--sde", "200k"])
    assert code == 0
    out = capsys.readouterr().out
    assert "Full picture" in out and "On paper" in out and "0 of 4 rated" in out


# --- final review fixes ---

def test_full_picture_uses_capped_on_paper():
    r = score_listing(portfolio_listing(sde=900_000), DEFAULT)
    assert r.capped
    assert factor(r, "On paper").score == pytest.approx(r.total)


def test_completeness_plus_only_when_all_filled():
    from equanta.models import Issue
    l = listing(years_in_business=None)
    l.issues = [Issue("years_in_business", "", "missing")]
    favour, _ = glance(score_listing(l, DEFAULT), DEFAULT)
    assert "Every number on the listing is filled in." not in texts(favour)


def test_debt_point_survives_many_flags():
    r = result(
        [ScorePart("Debt safety", "1.10", 10.0, 0.25)],
        red_flags=[f"flag {i}" for i in range(6)] + ["DSCR 1.10 is below 1.25; profit may not cover the debt"],
        metrics=Metrics(dscr=1.1),
    )
    r.red_flags.insert(0, r.red_flags.pop())  # the DSCR flag comes first
    _, checking = glance(r, DEFAULT)
    assert any(t.startswith("Earns $1.10") for t in texts(checking))
    assert not any(t.startswith("DSCR ") for t in texts(checking))


def test_odd_url_never_crashes_ratings():
    assert isinstance(norm_url("http://[x"), str)
    with pytest.raises(PortfolioError, match="evidence"):
        set_ratings(saved(), 1, {"hands_off": rating(evidence=["http://[x"])}, "d", cfg=DEFAULT)
    data = saved()
    data["listings"][0]["source_url"] = "http://[x"
    set_ratings(data, 1, {"hands_off": rating(evidence=[RES])}, "d", cfg=DEFAULT)


def test_research_footer_no_longer_says_not_part_of_score():
    (r,) = portfolio_results()
    assert "not part of the score" not in render_memo(1, 1, r, DEFAULT)
    assert "not part of the score" not in render_page([r], DEFAULT, ids=[1], today="2026-11-27")


# --- second review fixes ---

NO_RISK = "No warning signs in the margin, history or sale reason."


def test_no_risk_flags_sentence_only_with_zero_flags():
    cfg = replace(DEFAULT, scoring=replace(DEFAULT.scoring, risk_flag_penalty=20.0))
    one = score_listing(listing(years_in_business=1), cfg)  # one flag, risk score 80
    assert part(one, "Risk flags").score == 80
    assert NO_RISK not in texts(glance(one, cfg)[0])
    none = score_listing(listing(), cfg)
    assert NO_RISK in texts(glance(none, cfg)[0])


def test_cash_return_na_not_a_duplicate_flag():
    # cash flow unknown: the dscr note already explains it
    r = score_listing(listing(sde=None), DEFAULT)
    assert not any(f.startswith("cash_return") for f in r.red_flags)
    assert any(f.startswith("dscr") for f in r.red_flags)
    assert "cash_return" in r.metrics.notes  # memo still shows why


def test_cash_return_not_flagged_in_spec_mode():
    cfg = replace(SPEC, assumptions=replace(SPEC.assumptions, down_payment=0.0))
    r = score_listing(listing(), cfg)
    assert cfg.weights.cash_return == 0
    assert not any(f.startswith("cash_return") for f in r.red_flags)
    assert "cash_return" in r.metrics.notes


def test_cash_return_no_money_still_flagged_when_weighted():
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.0))
    r = score_listing(listing(), cfg)
    assert any(f.startswith("cash_return") for f in r.red_flags)


def test_zero_price_reason_not_down_payment_only():
    r = score_listing(listing(asking_price=0), DEFAULT)
    note = r.metrics.notes["cash_return"]
    assert "no down payment" not in note
    assert "price or down payment is 0" in note


def test_rating_stores_saved_url_not_typed_one():
    data = saved()
    out = set_ratings(data, 1, {"hands_off": rating(evidence=[RES + "/#x", URL + "/"])}, "d", cfg=DEFAULT)
    assert out["hands_off"]["evidence"] == [RES, URL]
    assert data["listings"][0]["ratings"]["hands_off"]["evidence"] == [RES, URL]


def _full_only_capped():
    # margin flag fires, On paper stays under the cap, ratings lift Full picture over it
    # an overpriced listing: weak On paper, but all four ratings at 100
    l = portfolio_listing({k: stored(100) for k in RATED_FACTORS}, sde=900_000, asking_price=6_000_000)
    r = score_listing(l, DEFAULT)
    assert r.cap is not None and not r.capped and r.full_capped
    return r, DEFAULT


def test_cap_reason_listed_when_only_full_picture_capped():
    from html import escape
    from equanta.page import _flags
    r, cfg = _full_only_capped()
    assert escape(r.cap_reason) in _flags(r)
    assert f"- {r.cap_reason}" in render_memo(1, 1, r, cfg)
    html = render_page([r], cfg, ids=[1], today="2026-11-27")
    assert f"<span>Red flags</span><b>{len(r.red_flags)}</b>" in html


def test_cap_reason_not_listed_when_nothing_capped():
    from equanta.page import _flags
    cfg = replace(DEFAULT, scoring=replace(DEFAULT.scoring, suspect_sde_cap=100.0))
    r = score_listing(portfolio_listing(sde=900_000), cfg)
    assert r.cap is not None and not r.capped and not r.full_capped
    assert r.cap_reason not in _flags(r)
    assert r.cap_reason not in render_memo(1, 1, r, cfg)


def test_memo_research_findings_carry_signal_marks():
    l = portfolio_listing()
    src = [{"title": "t", "url": RES}]
    l.research = {"quick": {"date": "d", "researchers": 1, "findings": [
        {"topic": "risks", "text": "Rival opened.", "signal": "concern", "sources": src},
        {"topic": "brand", "text": "Good reviews.", "signal": "good", "sources": src},
        {"topic": "market", "text": "Demand flat.", "signal": "info", "sources": src},
    ]}}
    text = render_memo(1, 1, score_listing(l, DEFAULT), DEFAULT)
    assert "- ! **Risks:**" in text
    assert "- ✓ **Brand:**" in text
    assert "- **Market:**" in text


@pytest.mark.parametrize("cfg", [DEFAULT, SPEC], ids=["default", "spec"])
def test_page_and_memo_render_for_every_fixture_row_as_saved(cfg):
    from conftest import ROOT
    results = []
    for l in read_listings(ROOT / "fixtures" / "sample_listings.csv"):
        l.origin, l.status = "portfolio #1", "new"
        results.append(score_listing(l, cfg))
        render_memo(1, 1, results[-1], cfg)
    render_page(results, cfg, ids=list(range(1, len(results) + 1)), today="2026-11-27")
