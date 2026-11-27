"""Clean saved links: tracking parameters are dropped so alert-email links match."""

import asyncio
import json
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.cli import main
from equanta.links import clean_link as links_clean_link, same_link
from equanta.portfolio import (
    FILE_NAME, PortfolioError, add, empty, find_by_url, load, save_listing,
)
from equanta.ratings import clean_link, footnote, norm_url, set_ratings
from equanta.research import set_research

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"
BASE = "https://example.com/listing/123"

FIELDS = dict(
    name="Test HVAC", asking_price="$500,000", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)
CHEAPER = dict(FIELDS, asking_price="$440,000")

TRACKING = ["utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "utm_id", "gclid", "fbclid", "mc_cid", "mc_eid", "_hsenc", "_hsmi", "mkt_tok"]


def test_clean_link_is_reexported_from_ratings():
    assert clean_link is links_clean_link


@pytest.mark.parametrize("param", TRACKING)
def test_clean_link_removes_each_tracking_parameter(param):
    assert clean_link(f"{BASE}?{param}=abc") == BASE
    assert clean_link(f"{BASE}?id=7&{param}=abc") == f"{BASE}?id=7"
    assert clean_link(f"{BASE}?{param}=abc&id=7") == f"{BASE}?id=7"


def test_clean_link_keeps_other_parameters_in_order():
    assert clean_link(f"{BASE}?id=123&utm_source=x&page=2") == f"{BASE}?id=123&page=2"
    assert clean_link(f"{BASE}?z=1&utm_medium=email&a=2&gclid=g&M=3") == f"{BASE}?z=1&a=2&M=3"


def test_clean_link_keeps_ref_id_and_page_parameters():
    url = f"{BASE}?ref=home&id=123&page=2"
    assert clean_link(url) == url


def test_clean_link_keeps_spelling_of_kept_parameters():
    url = f"{BASE}?Listing%5FID=9&q=a%20b+c&flag&empty="
    assert clean_link(url + "&fbclid=z") == url


def test_clean_link_drops_the_fragment():
    assert clean_link(f"{BASE}#photos") == BASE
    assert clean_link(f"{BASE}?id=1#photos") == f"{BASE}?id=1"
    assert clean_link(f"{BASE}?utm_source=x#top") == BASE


def test_clean_link_without_query_is_unchanged():
    for url in (BASE, BASE + "/", "https://example.com", "http://Example.com/A/B/"):
        assert clean_link(url) == url


def test_clean_link_leaves_scheme_host_and_path_alone():
    url = "HTTPS://Example.COM/Listing/ABC/?utm_source=x"
    assert clean_link(url) == "HTTPS://Example.COM/Listing/ABC/"


def test_clean_link_broken_url_is_unchanged():
    for url in ("http://[x/?utm_source=a#f", "http://[x"):  # a broken [ipv6] host
        assert clean_link(url) == url


def test_clean_link_then_norm_url_is_what_matches():
    a = norm_url(clean_link(BASE + "/?utm_source=alert#top"))
    assert a == norm_url(clean_link(BASE))


# --- saving and matching -----------------------------------------------------------------------

def test_add_stores_the_clean_link():
    data = empty()
    entry = add(data, FIELDS, source_url=f"{BASE}?id=5&utm_source=alert&fbclid=z#x", today="2026-11-01")
    assert entry["source_url"] == f"{BASE}?id=5"


def test_add_still_checks_the_link_before_cleaning():
    for bad in ("ftp://example.com/1?utm_source=x", "javascript:alert(1)",
                "https://example.com/a b?utm_source=x", "https://example.com/<x>?utm_source=x"):
        with pytest.raises(PortfolioError, match="http"):
            add(empty(), FIELDS, source_url=bad, today="2026-11-01")


def test_readd_with_tracking_updates_the_saved_listing_not_a_copy():
    data = empty()
    first, upd = save_listing(data, FIELDS, source_url=BASE, today="2026-11-01")
    assert upd is None
    entry, upd = save_listing(data, CHEAPER, source_url=BASE + "/?utm_source=alert",
                              today="2026-11-02")
    assert upd is not None and entry is first
    assert len(data["listings"]) == 1
    assert data["listings"][0]["fields"]["asking_price"] == "$440,000"
    assert data["listings"][0]["source_url"] == BASE


def test_old_saved_link_with_tracking_is_matched_by_the_clean_form():
    data = empty()
    old = add(data, FIELDS, source_url=BASE, today="2026-11-01")
    old["source_url"] = BASE + "?utm_medium=email"  # saved before links were cleaned
    assert find_by_url(data, BASE) is old
    assert find_by_url(data, BASE + "/") is old
    assert find_by_url(data, BASE + "?utm_campaign=other&gclid=1#x") is old
    entry, upd = save_listing(data, CHEAPER, source_url=BASE, today="2026-11-02")
    assert entry is old and upd is not None and len(data["listings"]) == 1
    assert old["source_url"] == BASE + "?utm_medium=email"  # old entries are not rewritten


def test_clean_saved_link_is_matched_by_a_tracking_form_and_vice_versa():
    data = empty()
    entry = add(data, FIELDS, source_url=BASE, today="2026-11-01")
    assert find_by_url(data, BASE + "?utm_source=a") is entry
    entry["source_url"] = BASE + "?utm_source=a"
    assert find_by_url(data, BASE + "?utm_source=b") is entry


def test_other_parameters_still_tell_listings_apart():
    data = empty()
    one = add(data, FIELDS, source_url="https://example.com/view?id=1&utm_source=a", today="2026-11-01")
    assert find_by_url(data, "https://example.com/view?id=2&utm_source=a") is None
    assert find_by_url(data, "https://example.com/view?utm_source=a") is None
    assert find_by_url(data, "https://example.com/view?id=1") is one


def test_find_by_url_ignores_blank_and_tracking_only_input():
    data = empty()
    add(data, FIELDS, today="2026-11-01")  # saved without a link
    assert find_by_url(data, "") is None
    with pytest.raises(PortfolioError, match="http"):  # not a link at all
        find_by_url(data, "?utm_source=x")


def test_add_rejects_a_link_that_only_differs_by_tracking():
    data = empty()
    add(data, FIELDS, source_url=BASE, today="2026-11-01")
    with pytest.raises(PortfolioError, match="already in the portfolio"):
        add(data, CHEAPER, source_url=BASE + "?utm_source=x", today="2026-11-02")


# --- command line and connector ---------------------------------------------------------------

def cli(tmp_path, *args):
    return main([*args, "--dir", str(tmp_path / "equanta"), "--config", str(CONFIG)])


def add_cli(price, source):
    return ["add", "--name", "Test HVAC", "--asking-price", price, "--revenue", "2.5M", "--sde", "400k",
            "--industry", "HVAC", "--years", "12", "--reason", "Retiring", "--source", source]


def test_cli_add_source_stores_the_clean_form(tmp_path, capsys):
    assert cli(tmp_path, *add_cli("$500,000", BASE + "?ref=mail&utm_source=alert&page=2#top")) == 0
    assert "Added #1" in capsys.readouterr().out
    [entry] = load(tmp_path / "equanta" / FILE_NAME)["listings"]
    assert entry["source_url"] == BASE + "?ref=mail&page=2"


def test_cli_readd_with_tracking_updates_instead_of_adding_a_copy(tmp_path, capsys):
    assert cli(tmp_path, *add_cli("$500,000", BASE)) == 0
    capsys.readouterr()
    assert cli(tmp_path, *add_cli("$440,000", BASE + "/?utm_source=alert")) == 0
    assert "Updated #1" in capsys.readouterr().out
    data = load(tmp_path / "equanta" / FILE_NAME)
    assert len(data["listings"]) == 1 and data["listings"][0]["source_url"] == BASE


def test_connector_add_listing_stores_the_clean_form(tmp_path):
    pytest.importorskip("mcp")
    from equanta.connector import build_server

    server = build_server(CONFIG, tmp_path / "equanta")
    args = dict(
        name="Harbor Pest Control", asking_price="$1.1M", revenue="2.4 million", sde="380k",
        industry="pest control", years_in_business="14", reason_for_sale="Retiring",
        source_url=BASE + "?id=9&utm_campaign=alert&mc_eid=1#x",
        quotes={
            "asking_price": "Asking Price: $1,100,000",
            "revenue": "Gross Revenue: $2.4 million",
            "sde": "Cash Flow (SDE): $380K",
            "years_in_business": "Serving the area for 14 years",
        },
    )
    result = asyncio.run(server.call_tool("add_listing", args))
    assert not result.is_error, result.content
    [entry] = json.loads((tmp_path / "equanta" / FILE_NAME).read_text())["listings"]
    assert entry["source_url"] == BASE + "?id=9"
    # the same page again, from an alert email, updates the listing
    again = asyncio.run(server.call_tool("add_listing", {**args, "source_url": BASE + "?id=9&utm_source=e"}))
    assert not again.is_error, again.content
    assert len(json.loads((tmp_path / "equanta" / FILE_NAME).read_text())["listings"]) == 1


# --- hash routes: the listing ID can live after the # ----------------------------------------------

ROUTE = "https://broker.example/#/listing/"
OTHER = dict(FIELDS, name="Other Plumbing", asking_price="$300,000")


def test_clean_link_keeps_a_hash_route():
    for url in (ROUTE + "123", "https://broker.example/#!/listing/123", "https://broker.example/#!listing-123"):
        assert clean_link(url) == url


def test_clean_link_cleans_tracking_before_and_inside_a_hash_route():
    assert clean_link("https://broker.example/?utm_source=x#/listing/1") == ROUTE + "1"
    assert clean_link(ROUTE + "1?utm_source=x&id=4") == ROUTE + "1?id=4"
    assert clean_link(ROUTE + "1?gclid=g") == ROUTE + "1"


def test_hash_routes_tell_links_apart_and_matching_ignores_spelling():
    assert norm_url(ROUTE + "123") != norm_url(ROUTE + "456")
    assert not same_link(ROUTE + "123", ROUTE + "456")
    assert norm_url("HTTPS://Broker.example/#/listing/123/") == norm_url(ROUTE + "123")
    assert "#/listing/123" in norm_url(ROUTE + "123")
    assert same_link(ROUTE + "123", ROUTE + "123/?utm_source=a")
    assert norm_url("https://broker.example/#!/a").endswith("#!/a")
    assert norm_url("https://broker.example/#!/a") != norm_url("https://broker.example/#!/b")
    assert norm_url("https://broker.example/#/") == norm_url("https://broker.example/")


def test_plain_anchor_is_still_dropped_and_still_matches():
    assert clean_link(BASE + "#reviews") == BASE
    assert norm_url(BASE + "#reviews") == norm_url(BASE)
    assert same_link(BASE + "#reviews", BASE)
    data = empty()
    entry = add(data, FIELDS, source_url=BASE, today="2026-11-01")
    assert find_by_url(data, BASE + "#reviews") is entry


def test_two_hash_routed_listings_stay_separate():
    data = empty()
    one, _ = save_listing(data, FIELDS, source_url=ROUTE + "123", today="2026-11-01")
    two, upd = save_listing(data, OTHER, source_url=ROUTE + "456", today="2026-11-02")
    assert upd is None and two is not one and len(data["listings"]) == 2
    assert one["fields"]["name"] == "Test HVAC" and one["source_url"] == ROUTE + "123"
    assert "history" not in one
    # the same route again is an update of its own listing
    again, upd = save_listing(data, CHEAPER, source_url=ROUTE + "123/?utm_source=a", today="2026-11-03")
    assert again is one and upd is not None and len(data["listings"]) == 2


def test_cli_add_source_keeps_hash_routed_listings_separate(tmp_path, capsys):
    assert cli(tmp_path, *add_cli("$500,000", ROUTE + "123")) == 0
    assert cli(tmp_path, "add", "--name", "Other Plumbing", "--asking-price", "$300,000", "--revenue", "2.5M",
               "--sde", "400k", "--industry", "HVAC", "--years", "12", "--reason", "Retiring",
               "--source", ROUTE + "456") == 0
    out = capsys.readouterr().out
    assert "Added #1" in out and "Added #2" in out and "Updated" not in out
    listings = load(tmp_path / "equanta" / FILE_NAME)["listings"]
    assert [e["source_url"] for e in listings] == [ROUTE + "123", ROUTE + "456"]
    assert [e["fields"]["name"] for e in listings] == ["Test HVAC", "Other Plumbing"]


# --- the safe-link check runs on the cleaned link, and before matching -------------------------------

def test_a_link_that_is_empty_after_cleaning_is_refused():
    for bad in ("https://#x", "http://?utm_source=a#x"):
        with pytest.raises(PortfolioError, match="http"):
            add(empty(), FIELDS, source_url=bad, today="2026-11-01")


def test_cleaning_leaves_no_trailing_question_mark():
    page = "https://example.com/a"
    assert clean_link(page + "?&utm_source=x") == page
    assert clean_link(page + "?utm_source=x&") == page
    assert clean_link(page + "?id=1&&utm_source=x") == page + "?id=1"
    assert clean_link(page + "?") == page


def test_unsafe_link_is_refused_instead_of_updating_a_saved_listing():
    data = empty()
    add(data, FIELDS, source_url=BASE, today="2026-11-01")
    before = json.dumps(data, sort_keys=True)
    for bad in (BASE + "#<x>", BASE + "?utm_source=a b", BASE + "?utm_source=<x>", BASE + "/\x00"):
        with pytest.raises(PortfolioError, match="http"):
            find_by_url(data, bad)
        with pytest.raises(PortfolioError, match="http"):
            save_listing(data, CHEAPER, source_url=bad, today="2026-11-02")
    assert json.dumps(data, sort_keys=True) == before
    assert find_by_url(data, "") is None and find_by_url(data, "   ") is None


def test_cli_unsafe_link_does_not_update_a_saved_listing(tmp_path, capsys):
    assert cli(tmp_path, *add_cli("$500,000", BASE)) == 0
    path = tmp_path / "equanta" / FILE_NAME
    before = path.read_bytes()
    assert cli(tmp_path, *add_cli("$440,000", BASE + "#<x>")) == 2
    assert path.read_bytes() == before


# --- ratings and footnotes compare the cleaned link ---------------------------------------------------

RES = "https://news.example.com/hvac-market"


def test_rating_may_cite_the_listing_link_with_tracking_parameters():
    data = empty()
    add(data, FIELDS, source_url=BASE, today="2026-11-01")
    set_research(data, 1, "quick",
                 [{"topic": "market", "text": "Steady.", "sources": [{"title": "News", "url": RES}]}],
                 1, "2026-11-27", limits=DEFAULT.research)
    rating = {"score": 80, "reason": "Manager runs it."}
    set_ratings(data, 1, {"hands_off": {**rating, "evidence": [BASE + "?utm_source=alert"]},
                          "claims": {**rating, "evidence": [RES + "/?fbclid=z#top"]}}, "d", cfg=DEFAULT)
    saved = data["listings"][0]["ratings"]
    assert saved["hands_off"]["evidence"] == [BASE] and saved["claims"]["evidence"] == [RES]
    with pytest.raises(PortfolioError, match="evidence"):
        set_ratings(data, 1, {"durability": {**rating, "evidence": [BASE + "?id=2&utm_source=a"]}}, "d", cfg=DEFAULT)


def test_footnote_counts_spellings_with_tracking_as_one_link():
    numbers = {}
    a = footnote(numbers, BASE + "?utm_source=alert")
    assert footnote(numbers, BASE) == a and footnote(numbers, BASE + "/#top") == a
    assert len(numbers) == 1
    assert footnote(numbers, BASE + "?id=2") != a
    assert footnote(numbers, ROUTE + "1") != footnote(numbers, ROUTE + "2")
