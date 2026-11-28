"""The clear_listing_fields connector tool (needs the mcp extra)."""

import asyncio
import contextlib
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from equanta.cli import main  # noqa: E402
from equanta import portfolio  # noqa: E402
from equanta.connector import INSTRUCTIONS, build_server  # noqa: E402
from equanta.portfolio import load, remove, save  # noqa: E402
from equanta.report import DISCLAIMER  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"
URL = "https://example.com/listing/1"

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


def entry_of(tmp_path):
    return load(tmp_path / "equanta" / "portfolio.json")["listings"][0]


def test_clear_tool_clears_and_replies_with_scores_verdict_flags_and_disclaimer(server, tmp_path):
    call(server, "add_listing", **LISTING)
    text = call(server, "clear_listing_fields", listing_id=1, fields=["revenue"])
    assert text.startswith("Cleared revenue (was 2.4 million) on #1 Harbor Pest Control")
    assert "Full picture" in text and "On paper" in text and "rank 1 of 1" in text
    assert "Verdict:" in text
    assert "Red flags to verify:" in text and "revenue" in text.split("Red flags to verify:")[1].lower()
    assert text.rstrip().endswith(DISCLAIMER)
    e = entry_of(tmp_path)
    assert e["fields"]["revenue"] == "" and "revenue" not in e["quotes"]
    assert e["history"][0]["changes"] == {"revenue": ["2.4 million", ""]}


def test_clear_tool_matches_the_cli_result(server, tmp_path):
    # the tool and the command go through the same core function
    call(server, "add_listing", **LISTING)
    call(server, "clear_listing_fields", listing_id=1, fields=["revenue", "sde"])
    via_tool = entry_of(tmp_path)
    other = tmp_path / "cli"
    assert main(["add", "--name", "Harbor Pest Control", "--asking-price", "$500,000",
                 "--revenue", "2.4 million", "--sde", "380k", "--industry", "pest control",
                 "--years", "14", "--reason", "Retiring", "--source", URL,
                 "--quote", "asking_price=Asking Price: $500,000", "--quote", "sde=Cash Flow (SDE): $380K",
                 "--quote", "revenue=Gross Revenue: $2.4 million",
                 "--quote", "years_in_business=Serving the area for 14 years",
                 "--dir", str(other), "--config", str(CONFIG)]) == 0
    assert main(["clear", "1", "revenue", "sde", "--dir", str(other), "--config", str(CONFIG)]) == 0
    via_cli = load(other / "portfolio.json")["listings"][0]
    for k in ("fields", "quotes", "history"):
        assert via_tool[k] == via_cli[k], k


def test_clear_tool_keeps_status_and_note(server, tmp_path):
    call(server, "add_listing", **LISTING)
    call(server, "set_listing_status", listing_id=1, status="contacted", note="Called")
    call(server, "clear_listing_fields", listing_id=1, fields=["sde"])
    e = entry_of(tmp_path)
    assert e["status"] == "contacted" and e["note"] == "Called"


def test_clear_tool_unknown_id_and_unknown_field_are_tool_errors(server, tmp_path):
    call(server, "add_listing", **LISTING)
    with pytest.raises(ToolError, match="#9"):
        asyncio.run(server.call_tool("clear_listing_fields", {"listing_id": 9, "fields": ["revenue"]}))
    with pytest.raises(ToolError, match="unknown field"):
        asyncio.run(server.call_tool("clear_listing_fields", {"listing_id": 1, "fields": ["ebitda"]}))
    with pytest.raises(ToolError, match="at least one field"):
        asyncio.run(server.call_tool("clear_listing_fields", {"listing_id": 1, "fields": []}))
    assert entry_of(tmp_path)["fields"]["revenue"] == "2.4 million"
    assert "history" not in entry_of(tmp_path)


def test_clear_tool_already_blank_says_nothing_to_clear_and_writes_nothing(server, tmp_path):
    call(server, "add_listing", **{**LISTING, "revenue": "",
                                   "quotes": {k: v for k, v in LISTING["quotes"].items() if k != "revenue"}})
    path = tmp_path / "equanta" / "portfolio.json"
    before = path.read_bytes()
    text = call(server, "clear_listing_fields", listing_id=1, fields=["revenue"])
    assert "Nothing to clear: revenue is already blank" in text and DISCLAIMER in text
    assert path.read_bytes() == before


def test_clear_tool_description_says_only_when_the_user_asks(server):
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    tool = tools["clear_listing_fields"]
    assert "only clear fields when the user asks" in tool.description.lower()
    assert tool.annotations.read_only_hint is False


def test_instructions_mention_clearing():
    assert "clear_listing_fields" in INSTRUCTIONS


def test_cleared_field_then_readd_restores_it(server, tmp_path):
    call(server, "add_listing", **LISTING)
    call(server, "clear_listing_fields", listing_id=1, fields=["revenue"])
    text = call(server, "add_listing", **LISTING)
    assert text.startswith("Updated #1 Harbor Pest Control: revenue (blank) → $2,400,000")
    assert entry_of(tmp_path)["fields"]["revenue"] == "2.4 million"


def test_clear_tool_refuses_to_make_two_listings_identical(server, tmp_path):
    call(server, "add_listing", **LISTING)
    call(server, "add_listing", **{
        **LISTING, "revenue": "", "source_url": URL + "2",
        "quotes": {k: v for k, v in LISTING["quotes"].items() if k != "revenue"}})
    path = tmp_path / "equanta" / "portfolio.json"
    before = path.read_bytes()
    with pytest.raises(ToolError, match="same as #2"):
        asyncio.run(server.call_tool("clear_listing_fields", {"listing_id": 1, "fields": ["revenue"]}))
    assert path.read_bytes() == before


def test_tools_leave_an_unreadable_portfolio_untouched(server, tmp_path):
    path = tmp_path / "equanta" / "portfolio.json"
    path.parent.mkdir()
    path.write_text("{ not json")
    for tool, args in (("clear_listing_fields", {"listing_id": 1, "fields": ["revenue"]}),
                       ("add_listing", LISTING)):
        with pytest.raises(ToolError, match="not valid JSON"):
            asyncio.run(server.call_tool(tool, args))
    assert path.read_text() == "{ not json"


@pytest.mark.parametrize("tool", ["add_listing", "clear_listing_fields"])
def test_listing_removed_by_another_run_after_saving_is_a_clean_tool_error(server, tmp_path, monkeypatch, tool):
    call(server, "add_listing", **LISTING)
    path = tmp_path / "equanta" / "portfolio.json"
    real = portfolio.locked

    @contextlib.contextmanager
    def racing(folder):
        with real(folder):
            yield
        data = load(path)  # the lock is free: another run removes the listing
        remove(data, 1, "2026-11-28")
        save(path, data)

    monkeypatch.setattr(portfolio, "locked", racing)
    args = ({**LISTING, "asking_price": "$450,000",
             "quotes": {**LISTING["quotes"], "asking_price": "Asking Price: $450,000"}}
            if tool == "add_listing" else {"listing_id": 1, "fields": ["revenue"]})
    with pytest.raises(ToolError, match="changed while saving.*show_portfolio"):
        asyncio.run(server.call_tool(tool, args))
