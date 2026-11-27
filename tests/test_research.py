"""Sourced research per saved listing: storage, validation and display."""

import copy
import json
from pathlib import Path

import pytest

from conftest import DEFAULT
from screenr.config import ConfigError, load_config
from screenr.portfolio import PortfolioError, add, empty, load, save, to_listings
from screenr.research import DEPTHS, TOPICS, run_summary, set_research
from screenr.scoring import score_all

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"
LIMITS = DEFAULT.research

FIELDS = dict(
    name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
)
OTHER = dict(FIELDS, name="Other Co", sde="300k")


def src(n=1):
    return {"title": f"Source {n}", "url": f"https://example.com/{n}"}


def finding(topic="market", text="HVAC demand grows with housing starts.", sources=None):
    return {"topic": topic, "text": text, "sources": [src()] if sources is None else sources}


def one():
    data = empty()
    add(data, FIELDS)
    return data


def save_quick(data, findings=None, **kw):
    return set_research(data, 1, "quick", [finding()] if findings is None else findings, 1, "2026-11-27", limits=LIMITS, **kw)


# --- storage -------------------------------------------------------------------

def test_constants():
    assert TOPICS == ("market", "claims", "comparables", "brand", "risks")
    assert DEPTHS == ("quick", "deep")


def test_save_and_round_trip(tmp_path):
    data = one()
    run = save_quick(data)
    assert run["date"] == "2026-11-27" and run["researchers"] == 1
    path = tmp_path / "portfolio.json"
    save(path, data)
    assert load(path) == data
    (l,) = to_listings(load(path))
    assert l.research["quick"]["findings"][0]["topic"] == "market"


def test_text_cleaned_to_one_line():
    data = one()
    run = save_quick(data, [finding(text="a\nb\x00c  ")])
    assert run["findings"][0]["text"] == "a b c"


@pytest.mark.parametrize("bad, key", [
    ([finding(text="x" * 401)], "finding_max_chars"),
    ([finding()] * 13, "max_findings"),
    ([finding(sources=[src(i) for i in range(5)])], "max_sources_per_finding"),
    ([finding(sources=[{"title": "t" * 121, "url": "https://e.com"}])], "source_title_max_chars"),
])
def test_limits_enforced(bad, key):
    with pytest.raises(PortfolioError, match=key):
        save_quick(one(), bad)


def test_researcher_count_limited():
    with pytest.raises(PortfolioError, match="max_researchers"):
        set_research(one(), 1, "deep", [finding()], 5, "2026-11-27", limits=LIMITS)
    with pytest.raises(PortfolioError):
        set_research(one(), 1, "deep", [finding()], 0, "2026-11-27", limits=LIMITS)


def test_unknown_topic_or_depth_refused():
    with pytest.raises(PortfolioError, match="topic"):
        save_quick(one(), [finding(topic="gossip")])
    with pytest.raises(PortfolioError, match="depth"):
        set_research(one(), 1, "medium", [finding()], 1, "2026-11-27", limits=LIMITS)


def test_no_sources_refused():
    with pytest.raises(PortfolioError, match="source"):
        save_quick(one(), [{"topic": "market", "text": "x", "sources": []}])


@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://a b", "https://x<y", "ftp://x.com"])
def test_unsafe_source_refused(url):
    with pytest.raises(PortfolioError, match="link"):
        save_quick(one(), [finding(sources=[{"title": "t", "url": url}])])


def test_deep_replaces_only_deep():
    data = one()
    save_quick(data)
    set_research(data, 1, "deep", [finding("claims")], 3, "2026-11-28", limits=LIMITS)
    set_research(data, 1, "deep", [finding("risks")], 2, "2026-11-29", limits=LIMITS)
    r = data["listings"][0]["research"]
    assert r["quick"]["findings"][0]["topic"] == "market"
    assert [f["topic"] for f in r["deep"]["findings"]] == ["risks"]


def test_deep_rerun_keeps_brand():
    data = one()
    set_research(data, 1, "deep", [finding("brand")], 4, "2026-11-28", limits=LIMITS, brand="Acme")
    run = set_research(data, 1, "deep", [finding()], 4, "2026-11-29", limits=LIMITS)
    assert run["brand"] == "Acme"


def test_unknown_listing_refused():
    with pytest.raises(PortfolioError, match="#9"):
        set_research(one(), 9, "quick", [finding()], 1, "2026-11-27", limits=LIMITS)


def test_empty_findings_refused():
    with pytest.raises(PortfolioError, match="finding"):
        save_quick(one(), [])


def test_run_summary_counts_unique_sources():
    data = one()
    run = save_quick(data, [finding(sources=[src(1), src(2)]), finding("claims", sources=[src(2)])])
    assert run_summary(run) == (2, 2)


GOOD = {"quick": {"date": "d", "researchers": 1, "findings": [finding()]}}


@pytest.mark.parametrize("research", [
    [],
    {"quick": []},
    {"later": GOOD["quick"]},
    {"quick": {**GOOD["quick"], "findings": [finding(topic="x")]}},
    {"quick": {**GOOD["quick"], "findings": [{**finding(), "sources": "https://e.com"}]}},
    {"quick": {**GOOD["quick"], "findings": [finding(sources=[{"title": "t", "url": "javascript:1"}])]}},
    {"quick": {**GOOD["quick"], "findings": [{**finding(), "text": 5}]}},
    {"quick": {**GOOD["quick"], "researchers": "4"}},
    {"quick": {**GOOD["quick"], "findings": [finding(sources=[])]}},
])
def test_hand_edited_bad_research_rejected(tmp_path, research):
    data = one()
    data["listings"][0]["research"] = copy.deepcopy(research)
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_hand_edited_good_research_loads(tmp_path):
    data = one()
    data["listings"][0]["research"] = copy.deepcopy(GOOD)
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    assert load(path)["listings"][0]["research"] == GOOD


def test_old_file_without_research_loads():
    (l,) = to_listings(one())
    assert l.research == {}


def test_research_never_changes_score():
    data = empty()
    add(data, FIELDS)
    add(data, OTHER)
    before = [(r.listing.row, r.total, r.red_flags, r.has_data_issues) for r in score_all(to_listings(data), DEFAULT)]
    set_research(data, 1, "deep", [finding("claims", "SDE looks inflated")], 4, "d", limits=LIMITS)
    after = [(r.listing.row, r.total, r.red_flags, r.has_data_issues) for r in score_all(to_listings(data), DEFAULT)]
    assert before == after


def test_research_limits_from_config(tmp_path):
    assert LIMITS.max_findings == 12 and LIMITS.max_researchers == 4
    bad = tmp_path / "c.toml"
    bad.write_text(CONFIG.read_text().replace("max_findings = ", "max_findings = -"))
    with pytest.raises(ConfigError, match="research.max_findings"):
        load_config(bad)
