"""Spot changes between runs: re-adding a saved link, gone, badges, history."""

import asyncio
import json
from pathlib import Path

import pytest

from conftest import DEFAULT, SPEC
from equanta.changes import badges
from equanta.cli import main
from equanta.config import ConfigError, parse_config
from equanta.memo import render_memo
from equanta.page import render_page
from equanta.portfolio import (
    PortfolioError, add, empty, load, mark_gone, save, save_listing, set_status, to_listings,
)
from equanta.ratings import set_ratings
from equanta.report import ranked_table
from equanta.scoring import score_all

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"
URL = "https://example.com/listing/1"

FIELDS = dict(
    name="Test HVAC", asking_price="$500,000", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)
CHEAPER = dict(FIELDS, asking_price="$440,000")
DAYS = SPEC.recent_days


def saved(today="2026-11-01"):
    data = empty()
    entry, upd = save_listing(data, FIELDS, source_url=URL, quotes={"sde": "SDE: 400k"}, today=today)
    assert upd is None
    return data, entry


def listing(data):
    return to_listings(data)[0]


# --- re-adding a saved link ---------------------------------------------------

def test_readd_with_price_drop_records_history_and_badge():
    data, entry = saved()
    same, upd = save_listing(data, CHEAPER, source_url=URL, today="2026-11-10")
    assert same is entry and len(data["listings"]) == 1
    assert upd.changes == {"asking_price": ["$500,000", "$440,000"]}
    assert entry["history"] == [{"date": "2026-11-10", "changes": {"asking_price": ["$500,000", "$440,000"]}}]
    assert entry["fields"]["asking_price"] == "$440,000"
    assert [b.text for b in badges(listing(data), "2026-11-12", DAYS)] == ["Price down 12%"]


def test_readd_with_no_change_adds_no_history_but_sets_last_checked():
    data, entry = saved()
    _, upd = save_listing(data, FIELDS, source_url=URL, quotes={"sde": "SDE: 400k"}, today="2026-11-09")
    assert upd.changes == {} and upd.previous_check == "2026-11-01"
    assert "history" not in entry
    assert entry["last_checked"] == "2026-11-09"


def test_spacing_and_case_are_not_a_change():
    data, entry = saved()
    _, upd = save_listing(data, {**FIELDS, "name": " test   hvac "}, source_url=URL, today="2026-11-09")
    assert upd.changes == {} and "history" not in entry


def test_readd_keeps_status_note_research_and_ratings():
    data, entry = saved()
    set_status(data, 1, "contacted", note="Called", today="2026-11-02", max_note=1000)
    entry["research"] = {"quick": {"date": "2026-11-02", "findings": []}}
    entry["ratings"] = {"hands_off": {"score": 70}}
    save_listing(data, CHEAPER, source_url=URL, today="2026-11-10")
    assert entry["status"] == "contacted" and entry["note"] == "Called"
    assert entry["status_changed"] == "2026-11-02"
    assert entry["research"] and entry["ratings"] == {"hands_off": {"score": 70}}


def test_readd_replaces_quotes():
    data, entry = saved()
    save_listing(data, CHEAPER, source_url=URL, quotes={"asking_price": "Price $440,000"}, today="2026-11-10")
    assert entry["quotes"] == {"asking_price": "Price $440,000"}


def test_new_link_is_still_added_and_same_fields_still_refused():
    data, _ = saved()
    other, upd = save_listing(data, dict(FIELDS, name="Other"), source_url="https://example.com/2", today="2026-11-02")
    assert upd is None and other["id"] == 2
    with pytest.raises(PortfolioError, match="already in the portfolio"):
        save_listing(data, FIELDS, source_url="", today="2026-11-02")
    # updating #2 into #1's details is refused too
    with pytest.raises(PortfolioError, match="already in the portfolio"):
        save_listing(data, FIELDS, source_url="https://example.com/2", today="2026-11-03")


# --- gone -----------------------------------------------------------------------

def test_gone_set_and_undo():
    data, entry = saved()
    mark_gone(data, 1, True, "2026-11-05")
    assert entry["gone"] == "2026-11-05" and listing(data).gone == "2026-11-05"
    mark_gone(data, 1, True, "2026-11-08")  # the first date stays
    assert entry["gone"] == "2026-11-05"
    mark_gone(data, 1, False, "2026-11-09")
    assert "gone" not in entry and listing(data).gone == ""


def test_gone_unknown_id():
    with pytest.raises(PortfolioError, match="no listing #4"):
        mark_gone(empty(), 4, True, "2026-11-05")


def test_readding_a_gone_link_clears_gone():
    data, entry = saved()
    mark_gone(data, 1, True, "2026-11-05")
    _, upd = save_listing(data, FIELDS, source_url=URL, today="2026-11-12")
    assert upd.was_gone and "gone" not in entry


def test_gone_keeps_rank_and_fades_on_page():
    data, _ = saved()
    mark_gone(data, 1, True, "2026-11-05")
    results = score_all(to_listings(data), SPEC)
    html = render_page(results, SPEC, ids=[1], today="2026-11-06")
    assert "is-gone" in html and "No longer listed" in html


# --- badges respect recent_days ------------------------------------------------------

def test_new_badge_window():
    data, _ = saved("2026-11-01")
    l = listing(data)
    assert [b.text for b in badges(l, "2026-11-01", DAYS)] == ["New"]
    assert [b.text for b in badges(l, "2026-11-08", DAYS)] == ["New"]  # day 7 still counts
    assert badges(l, "2026-11-09", DAYS) == []  # day 8 does not


def test_price_badge_window_and_direction():
    data, _ = saved("2026-10-01")
    save_listing(data, CHEAPER, source_url=URL, today="2026-11-10")
    l = listing(data)
    assert [b.text for b in badges(l, "2026-11-17", DAYS)] == ["Price down 12%"]
    assert badges(l, "2026-11-18", DAYS) == []
    save_listing(data, dict(FIELDS, asking_price="$462,000"), source_url=URL, today="2026-11-20")
    assert [b.text for b in badges(listing(data), "2026-11-20", DAYS)] == ["Price down 8%"]  # total from $500,000, not the last step


def test_recent_days_comes_from_config():
    data, _ = saved("2026-11-01")
    l = listing(data)
    assert badges(l, "2026-11-04", 2) == []
    assert [b.text for b in badges(l, "2026-11-04", 3)] == ["New"]


def test_other_field_change_shows_changed():
    data, _ = saved("2026-10-01")
    save_listing(data, dict(FIELDS, revenue="2,600,000"), source_url=URL, today="2026-11-10")
    assert [b.text for b in badges(listing(data), "2026-11-11", DAYS)] == ["Changed"]


def test_price_and_other_change_together_and_unparseable_price():
    data, _ = saved("2026-10-01")
    save_listing(data, dict(CHEAPER, sde="420k"), source_url=URL, today="2026-11-10")
    assert [b.text for b in badges(listing(data), "2026-11-11", DAYS)] == ["Price down 12%", "Changed"]
    data, _ = saved("2026-10-01")
    save_listing(data, dict(FIELDS, asking_price="call for price"), source_url=URL, today="2026-11-10")
    assert [b.text for b in badges(listing(data), "2026-11-11", DAYS)] == ["Changed"]


def test_badges_in_list_table_and_page():
    data, _ = saved("2026-10-01")
    save_listing(data, CHEAPER, source_url=URL, today="2026-11-10")
    results = score_all(to_listings(data), SPEC)
    table = ranked_table(results, SPEC, ids=[1], show_status=True, today="2026-11-11")
    assert "| Change |" in table and "Price down 12%" in table
    html = render_page(results, SPEC, ids=[1], today="2026-11-11")
    assert "Price down 12%" in html and 'class="chg down"' in html


def test_csv_mode_is_unaffected(tmp_path):
    out = tmp_path / "out"
    assert main([str(ROOT / "fixtures" / "sample_listings.csv"), "--config", str(CONFIG), "--out", str(out)]) == 0
    text = (out / "ranked.md").read_text()
    assert "Change" not in text
    assert not any("## Changes" in p.read_text() for p in out.glob("*.md"))


# --- memo ------------------------------------------------------------------------------

def test_memo_changes_section_and_header():
    data, _ = saved("2026-10-01")
    save_listing(data, CHEAPER, source_url=URL, today="2026-12-03")
    mark_gone(data, 1, True, "2026-12-05")
    (r,) = score_all(to_listings(data), SPEC)
    memo = render_memo(1, 1, r, SPEC, today="2026-12-06")
    assert "Changes: Price down 12%, No longer listed" in memo
    assert "## Changes" in memo
    assert "3 Dec 2026: asking price $500,000 → $440,000 (down 12%)" in memo
    assert "No longer listed since 5 Dec 2026." in memo


def test_memo_without_history_has_no_changes_section():
    data, _ = saved()
    (r,) = score_all(to_listings(data), SPEC)
    assert "## Changes" not in render_memo(1, 1, r, SPEC, today="2026-11-02")


HOSTILE = '<script>alert(1)</script> [x](http://evil) |'


def test_changed_text_is_escaped_on_page_and_in_memo():
    data, _ = saved("2026-10-01")
    save_listing(data, dict(FIELDS, reason_for_sale=HOSTILE), source_url=URL, today="2026-11-10")
    (r,) = score_all(to_listings(data), SPEC)
    html = render_page([r], SPEC, ids=[1], today="2026-11-11")
    assert "<script>alert" not in html and "&lt;script&gt;" in html
    memo = render_memo(1, 1, r, SPEC, today="2026-11-11")
    assert "<script>" not in memo and "\\<script\\>" in memo and "\\[x\\]" in memo
    assert "\\|" in memo


# --- hand-edited files ------------------------------------------------------------------

@pytest.mark.parametrize("extra", [
    {"history": "x"},
    {"history": [1]},
    {"history": [{"date": 5, "changes": {}}]},
    {"history": [{"date": "2026-11-01", "changes": []}]},
    {"history": [{"date": "2026-11-01", "changes": {"ebitda": ["a", "b"]}}]},
    {"history": [{"date": "2026-11-01", "changes": {"sde": ["a"]}}]},
    {"history": [{"date": "2026-11-01", "changes": {"sde": ["a", 7]}}]},
    {"gone": True},
    {"gone": 5},
    {"last_checked": ["x"]},
])
def test_hand_edited_bad_shapes_rejected(tmp_path, extra):
    data, entry = saved()
    entry.update(extra)
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_older_files_without_the_new_keys_load(tmp_path):
    data, entry = saved()
    path = tmp_path / "portfolio.json"
    save(path, data)
    (l,) = to_listings(load(path))
    assert (l.history, l.gone, l.last_checked) == ([], "", "")


def test_good_new_keys_round_trip(tmp_path):
    data, _ = saved()
    save_listing(data, CHEAPER, source_url=URL, today="2026-11-10")
    mark_gone(data, 1, True, "2026-11-11")
    path = tmp_path / "portfolio.json"
    save(path, data)
    (l,) = to_listings(load(path))
    assert l.gone == "2026-11-11" and l.last_checked == "2026-11-11" and len(l.history) == 1


# --- config -------------------------------------------------------------------------------

def test_recent_days_in_config():
    assert DEFAULT.recent_days == 7
    assert SPEC.recent_days == 7


@pytest.mark.parametrize("value", [0, -1, 1.5, True, "7"])
def test_bad_recent_days_rejected(value):
    import tomllib
    data = tomllib.loads((ROOT / "config.toml").read_text())
    data["changes"]["recent_days"] = value
    with pytest.raises(ConfigError, match="recent_days"):
        parse_config(data)


# --- the CLI --------------------------------------------------------------------------------

def cli(tmp_path, *args):
    return main([*args, "--dir", str(tmp_path / "equanta"), "--config", str(CONFIG)])


def add_cli(price, *more):
    return ["add", "--name", "Test HVAC", "--asking-price", price, "--revenue", "2.5M", "--sde", "400k",
            "--industry", "HVAC", "--years", "12", "--reason", "Retiring", "--source", URL, *more]


def test_cli_readd_prints_update_then_no_changes_then_gone(tmp_path, capsys):
    assert cli(tmp_path, *add_cli("$500,000")) == 0
    assert "Added #1" in capsys.readouterr().out
    assert cli(tmp_path, *add_cli("$440,000")) == 0
    out = capsys.readouterr().out
    assert "Updated #1" in out and "price down 12% ($500,000 → $440,000)" in out
    assert cli(tmp_path, *add_cli("$440,000")) == 0
    assert "no changes since" in capsys.readouterr().out
    assert cli(tmp_path, "gone", "1") == 0
    assert "no longer listed since" in capsys.readouterr().out
    assert cli(tmp_path, "list") == 0
    assert "No longer listed" in capsys.readouterr().out
    assert cli(tmp_path, "gone", "1", "--undo") == 0
    assert "no longer marked" in capsys.readouterr().out
    data = load(tmp_path / "equanta" / "portfolio.json")
    assert "gone" not in data["listings"][0] and len(data["listings"][0]["history"]) == 1


def test_cli_update_with_only_some_flags_keeps_the_rest(tmp_path, capsys):
    cli(tmp_path, *add_cli("$500,000", "--quote", "sde=SDE: 400k"))
    cli(tmp_path, "add", "--source", URL, "--asking-price", "$440,000")
    capsys.readouterr()
    (e,) = load(tmp_path / "equanta" / "portfolio.json")["listings"]
    assert e["fields"]["sde"] == "400k" and e["fields"]["asking_price"] == "$440,000"
    assert e["quotes"] == {"sde": "SDE: 400k"}


def test_cli_gone_bad_id(tmp_path, capsys):
    assert cli(tmp_path, "gone", "9") == 2
    assert cli(tmp_path, "gone", "abc") == 2


# --- the connector ----------------------------------------------------------------------------

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from equanta.connector import INSTRUCTIONS, build_server  # noqa: E402

LISTING = dict(
    name="Harbor Pest Control", asking_price="$500,000", revenue="2.4 million", sde="380k",
    industry="pest control", years_in_business="14", reason_for_sale="Retiring",
    source_url=URL,
    quotes={"asking_price": "Asking Price: $500,000", "revenue": "Gross Revenue: $2.4 million",
            "sde": "Cash Flow (SDE): $380K", "years_in_business": "Serving the area for 14 years"},
)


def call(server, tool, **args):
    result = asyncio.run(server.call_tool(tool, args))
    assert not result.is_error, result.content
    return result.content[0].text


@pytest.fixture
def server(tmp_path):
    return build_server(CONFIG, tmp_path / "equanta")


def cheaper(**over):
    return {**LISTING, "asking_price": "$440,000",
            "quotes": {**LISTING["quotes"], "asking_price": "Asking Price: $440,000"}, **over}


def test_connector_readd_reports_the_update(server):
    call(server, "add_listing", **LISTING)
    text = call(server, "add_listing", **cheaper())
    assert text.startswith("Updated #1 Harbor Pest Control: price down 12% ($500,000 → $440,000)")
    assert "Full picture" in text and "rank 1 of 1" in text


def test_connector_readd_without_change_says_so(server, tmp_path):
    import datetime
    call(server, "add_listing", **LISTING)
    text = call(server, "add_listing", **LISTING)
    assert f"No changes since {datetime.date.today().isoformat()}" in text
    (e,) = load(tmp_path / "equanta" / "portfolio.json")["listings"]
    assert "history" not in e


def test_connector_keeps_status_and_clears_gone(server):
    call(server, "add_listing", **LISTING)
    call(server, "set_listing_status", listing_id=1, status="contacted")
    assert "marked no longer listed" in call(server, "mark_listing_gone", listing_id=1)
    assert "No longer listed" in call(server, "show_portfolio")
    text = call(server, "add_listing", **cheaper())
    assert "listed again" in text
    shown = call(server, "show_portfolio")
    assert "Contacted" in shown and "No longer listed" not in shown


def test_connector_gone_undo_and_unknown_id(server):
    call(server, "add_listing", **LISTING)
    call(server, "mark_listing_gone", listing_id=1)
    assert "no longer marked as gone" in call(server, "mark_listing_gone", listing_id=1, gone=False)
    with pytest.raises(ToolError, match="no listing #7"):
        asyncio.run(server.call_tool("mark_listing_gone", {"listing_id": 7}))


def test_connector_instructions_mention_readding():
    assert "Re-adding a saved link updates" in INSTRUCTIONS
    assert "mark_listing_gone" in INSTRUCTIONS


def test_money_formatting_only_change_records_nothing():
    data, entry = saved()
    _, upd = save_listing(data, dict(FIELDS, asking_price="$500k"), source_url=URL, today="2026-11-09")
    assert upd.changes == {} and "history" not in entry
    assert entry["fields"]["asking_price"] == "$500k"  # new text is still saved


def test_money_real_change_still_recorded():
    data, entry = saved()
    _, upd = save_listing(data, dict(FIELDS, asking_price="$450k"), source_url=URL, today="2026-11-09")
    assert "asking_price" in upd.changes and entry["history"]


def test_percent_rounds_half_up():
    data, _ = saved("2026-10-01")
    save_listing(data, dict(FIELDS, asking_price="$437,500"), source_url=URL, today="2026-11-10")
    assert [b.text for b in badges(listing(data), "2026-11-11", DAYS)] == ["Price down 13%"]


# --- total price change and partial re-adds ---------------------------------------------------

def steps(*prices, start="2026-11-01"):
    data, entry = saved(start)
    for i, p in enumerate(prices):
        save_listing(data, dict(FIELDS, asking_price=p), source_url=URL, today=f"2026-11-{10 + i:02d}")
    return data, entry


def test_badge_shows_total_change_over_several_steps():
    data, _ = steps("$470,000", "$440,000")
    assert [b.text for b in badges(listing(data), "2026-11-13", DAYS)] == ["Price down 12%"]


def test_badge_down_then_back_to_original_falls_back_to_changed():
    data, _ = steps("$440,000", "$500,000")
    assert [b.text for b in badges(listing(data), "2026-11-13", DAYS)] == ["Changed"]


def test_badge_up_then_down_nets_to_total():
    data, _ = steps("$550,000", "$475,000")
    assert [b.text for b in badges(listing(data), "2026-11-13", DAYS)] == ["Price down 5%"]


def test_badge_uses_earliest_old_price_even_if_that_step_is_old():
    data, _ = saved("2026-09-01")
    save_listing(data, dict(FIELDS, asking_price="$470,000"), source_url=URL, today="2026-09-05")
    save_listing(data, dict(FIELDS, asking_price="$440,000"), source_url=URL, today="2026-11-10")
    assert [b.text for b in badges(listing(data), "2026-11-12", DAYS)] == ["Price down 12%"]


def test_memo_history_still_shows_each_step():
    from equanta.changes import history_lines
    data, entry = steps("$470,000", "$440,000")
    lines = history_lines(listing(data))
    assert "(down 6%)" in lines[0] and "(down 6%)" in lines[1]


def test_connector_reply_adds_since_first_saved_when_total_differs(server):
    call(server, "add_listing", **LISTING)
    call(server, "add_listing", **cheaper(
        asking_price="$470,000", quotes={**LISTING["quotes"], "asking_price": "Asking Price: $470,000"}))
    text = call(server, "add_listing", **cheaper())
    assert "price down 6% ($470,000 → $440,000) (down 12% since first saved)" in text


def test_connector_reply_single_step_has_no_since_note(server):
    call(server, "add_listing", **LISTING)
    assert "since first saved" not in call(server, "add_listing", **cheaper())


def test_connector_readd_with_fewer_fields_keeps_saved_values(server, tmp_path):
    call(server, "add_listing", **LISTING)
    call(server, "add_listing", source_url=URL, asking_price="$440,000",
         quotes={"asking_price": "Asking Price: $440,000"})
    (e,) = load(tmp_path / "equanta" / "portfolio.json")["listings"]
    assert e["fields"]["sde"] == "380k" and e["fields"]["name"] == "Harbor Pest Control"
    assert e["fields"]["asking_price"] == "$440,000"
    assert list(e["history"][0]["changes"]) == ["asking_price"]
    assert e["quotes"]["sde"] == "Cash Flow (SDE): $380K"
    assert e["quotes"]["asking_price"] == "Asking Price: $440,000"


def test_connector_readd_with_only_link_changes_nothing(server, tmp_path):
    call(server, "add_listing", **LISTING)
    text = call(server, "add_listing", source_url=URL)
    assert "No changes since" in text
    (e,) = load(tmp_path / "equanta" / "portfolio.json")["listings"]
    assert "history" not in e and e["fields"]["revenue"] == "2.4 million"


def test_portfolio_update_blank_value_keeps_saved():
    data, entry = saved()
    _, upd = save_listing(data, dict(FIELDS, sde="  "), source_url=URL, today="2026-11-09")
    assert upd.changes == {} and entry["fields"]["sde"] == "400k"
    assert entry["quotes"] == {"sde": "SDE: 400k"}


def test_cli_blank_flag_keeps_saved_value(tmp_path, capsys):
    cli(tmp_path, *add_cli("$500,000", "--quote", "sde=SDE: 400k"))
    cli(tmp_path, "add", "--source", URL, "--sde", "", "--asking-price", "$440,000")
    capsys.readouterr()
    (e,) = load(tmp_path / "equanta" / "portfolio.json")["listings"]
    assert e["fields"]["sde"] == "400k" and list(e["history"][0]["changes"]) == ["asking_price"]
    assert e["quotes"] == {"sde": "SDE: 400k"}
