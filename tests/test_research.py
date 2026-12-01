"""Sourced research per saved listing: storage, validation and display."""

import copy
import json
from pathlib import Path

import pytest

from conftest import DEFAULT, SPEC
from equanta.config import ConfigError, load_config
from equanta.portfolio import PortfolioError, add, empty, load, save, to_listings
from equanta.research import DEPTHS, TOPICS, run_summary, set_research
from equanta.scoring import score_all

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
    assert TOPICS == ("market", "claims", "comparables", "brand", "risks", "country", "competitors", "valuation")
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


def test_source_link_length_capped():
    n = LIMITS.url_max_chars
    assert n == 500 and SPEC.research.url_max_chars == 500
    pad = "https://example.com/"
    at = pad + "a" * (n - len(pad))
    data = one()
    save_quick(data, [finding(sources=[{"title": "t", "url": at}])])  # at the limit: accepted
    assert data["listings"][0]["research"]["quick"]["findings"][0]["sources"][0]["url"] == at
    with pytest.raises(PortfolioError, match=r"501.*500.*research\.url_max_chars"):
        save_quick(one(), [finding(sources=[{"title": "t", "url": at + "a"}])])
    with pytest.raises(PortfolioError, match="url_max_chars"):  # no title: the link would be the title
        save_quick(one(), [finding(sources=[{"url": at + "a"}])])


def test_uploaded_research_with_an_over_limit_link_is_refused():
    from equanta.importcheck import check_import
    from equanta.portfolio import validate
    n = LIMITS.url_max_chars
    at = "https://example.com/" + "a" * (n - 20)
    data = one()
    save_quick(data, [finding(sources=[{"title": "t", "url": at}])])
    assert check_import(validate(copy.deepcopy(data)), DEFAULT)  # at the limit: accepted
    data["listings"][0]["research"]["quick"]["findings"][0]["sources"][0]["url"] = at + "a" * 21
    doc = validate(copy.deepcopy(data))  # a plain load has no config, so it reads
    with pytest.raises(PortfolioError):
        check_import(doc, DEFAULT)


def test_url_limit_must_be_a_whole_number_above_zero(tmp_path):
    for bad in ("0", "-5", "1.5", "true"):
        c = tmp_path / "c.toml"
        c.write_text(CONFIG.read_text().replace("url_max_chars = 500       # one source link. ASSUMPTION: same as dossier",
                                                f"url_max_chars = {bad}  # ", 1))
        with pytest.raises(ConfigError, match="research.url_max_chars"):
            load_config(c)


def test_researcher_count_limited():
    with pytest.raises(PortfolioError, match="max_researchers"):
        set_research(one(), 1, "deep", [finding()], LIMITS.max_researchers + 1, "2026-11-27", limits=LIMITS)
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
    {"quick": {**GOOD["quick"], "findings": [{**finding(), "topic": ["market"]}]}},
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
    assert LIMITS.max_findings == 12 and LIMITS.max_researchers == 7
    bad = tmp_path / "c.toml"
    bad.write_text(CONFIG.read_text().replace("max_findings = ", "max_findings = -"))
    with pytest.raises(ConfigError, match="research.max_findings"):
        load_config(bad)


# --- display -------------------------------------------------------------------

from equanta.ingest import read_listings  # noqa: E402
from equanta.memo import render_memo  # noqa: E402
from equanta.page import render_page  # noqa: E402
from equanta.report import ranked_table  # noqa: E402


def scored(data):
    return score_all(to_listings(data), DEFAULT)


def page(data):
    results = scored(data)
    return render_page(results, DEFAULT, ids=[r.listing.row for r in results], today="2026-11-27")


def with_both():
    data = one()
    save_quick(data, [finding(text="QUICK TEXT")])
    set_research(data, 1, "deep", [
        finding("market", "Deep market line", [src(1), src(2)]),
        finding("claims", "Deep claims line", [src(2), src(3)]),
    ], 2, "2026-11-28", limits=LIMITS)
    return data


def test_page_prefers_deep_and_counts_sources():
    html = page(with_both())
    assert "Deep dive, 2 researchers, 3 sources" in html
    assert "Deep claims line" in html and "QUICK TEXT" not in html
    assert 'class="researched"' in html


def test_page_quick_label():
    data = one()
    save_quick(data)
    html = page(data)
    assert "Quick read, 1 source" in html
    assert 'class="researched"' not in html


def test_page_no_research_hint():
    results = score_all(read_listings(ROOT / "fixtures" / "sample_listings.csv"), DEFAULT)
    csv_page = render_page(results, DEFAULT, today="2026-11-27")
    assert "/research" not in csv_page and 'class="research"' not in csv_page


def test_brand_placeholder_only_when_missing():
    data = one()
    save_quick(data)
    assert "Brand: not researched yet, name revealed after NDA." in page(data)
    save_quick(data, [finding("brand", "Reviews average 4.6")])
    assert "not researched yet" not in page(data)
    data2 = one()
    save_quick(data2, brand="Acme")
    assert "not researched yet" not in page(data2)


def test_hostile_research_text_escaped():
    data = one()
    hostile = "<script>x</script> | [a](b)\nnext"
    save_quick(data, [finding(text=hostile, sources=[{"title": "<b>t</b>", "url": "https://e.com/?a=1&b=2"}])])
    html = page(data)
    assert "<script>" not in html and "<b>t</b>" not in html
    assert "&lt;script&gt;" in html and "https://e.com/?a=1&amp;b=2" in html
    memo = render_memo(1, 1, scored(data)[0], DEFAULT)
    assert "\\<script\\>x\\</script\\> \\| \\[a\\](b) next" in memo


def test_source_links_safe():
    data = one()
    save_quick(data)
    html = page(data)
    assert 'href="https://example.com/1"' in html
    assert 'rel="noopener noreferrer" target="_blank"' in html


def test_memo_research_section():
    memo = render_memo(1, 1, scored(with_both())[0], DEFAULT)
    assert "## Research" in memo
    assert "Deep dive, 2 researchers, 3 sources, 2026-11-28" in memo
    assert "- **Claims:** Deep claims line" in memo
    assert "https://example.com/3" in memo
    assert "Background research. It never changes On paper" in memo
    assert memo.index("## Red flags") < memo.index("## Research")


def test_memo_without_research_has_no_section():
    assert "## Research" not in render_memo(1, 1, scored(one())[0], DEFAULT)


def test_table_research_column():
    data = with_both()
    add(data, OTHER)
    results = scored(data)
    table = ranked_table(results, DEFAULT, ids=[r.listing.row for r in results], show_status=True)
    assert "| Research |" in table and "| deep |" in table
    assert "Research" not in ranked_table(results, DEFAULT)


# --- final review fixes ----------------------------------------------------------

def test_memo_names_the_brand_after_a_rerun():
    data = one()
    set_research(data, 1, "deep", [finding("brand", "Reviews average 4.6")], 4, "d1", limits=LIMITS, brand="Acme")
    set_research(data, 1, "deep", [finding()], 4, "d2", limits=LIMITS)
    memo = render_memo(1, 1, scored(data)[0], DEFAULT)
    assert "Brand researched: Acme" in memo


@pytest.mark.parametrize("bad", [None, 5, {"x": 1}])
def test_non_text_finding_refused(bad):
    with pytest.raises(PortfolioError, match="text"):
        save_quick(one(), [finding(text=bad)])


def test_non_text_title_falls_back_to_url():
    run = save_quick(one(), [finding(sources=[{"title": None, "url": "https://e.com/x"}])])
    assert run["findings"][0]["sources"][0]["title"] == "https://e.com/x"


def test_null_research_in_file_rejected(tmp_path):
    data = one()
    data["listings"][0]["research"] = None
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_memo_source_link_kept_raw():
    data = one()
    url = "https://x.com/?f[a]=1|2"
    save_quick(data, [finding(sources=[{"title": "t", "url": url}])])
    memo = render_memo(1, 1, scored(data)[0], DEFAULT)
    assert f"<{url}>" in memo


def test_public_hint_names_no_internal_command():
    html = page(one())
    assert "/research" not in html
    assert "Ask Claude to research this listing." in html


def test_hand_edited_newline_rendered_on_one_line(tmp_path):
    data = one()
    data["listings"][0]["research"] = {"quick": {"date": "d", "researchers": 1,
                                                 "findings": [finding(text="line one\nline two")]}}
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    memo = render_memo(1, 1, score_all(to_listings(load(path)), DEFAULT)[0], DEFAULT)
    assert "line one line two" in memo
