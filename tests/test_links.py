"""Clean saved links: tracking parameters are dropped so alert-email links match."""

import asyncio
import json
from pathlib import Path

import pytest

from equanta.cli import main
from equanta.links import clean_link as links_clean_link
from equanta.portfolio import (
    FILE_NAME, PortfolioError, add, empty, find_by_url, load, save_listing,
)
from equanta.ratings import clean_link, norm_url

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
    assert find_by_url(data, "?utm_source=x") is None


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
