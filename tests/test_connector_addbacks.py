"""The connector's add-back and buyer-cash tools (file mode, no network)."""

import asyncio
import json
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from equanta.config import load_config  # noqa: E402
from equanta.connector import INSTRUCTIONS, build_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"

LISTING = dict(
    name="Harbor Pest Control", asking_price="$1.1M", revenue="2.4 million", sde="380k",
    industry="pest control", years_in_business="14", reason_for_sale="Retiring",
    seller_financing_pct="10%", source_url="https://example.com/listing/123",
    quotes={
        "asking_price": "Asking Price: $1,100,000",
        "revenue": "Gross Revenue: $2.4 million",
        "sde": "Cash Flow (SDE): $380K",
        "years_in_business": "Serving the area for 14 years",
        "seller_financing_pct": "Seller will finance 10%",
    },
)
ROWS = [{"label": "Owner pay", "amount": 100_000, "category": "owner_salary"},
        {"label": "Projected savings", "amount": "30,000", "category": "pro_forma"}]


def call(server, tool, **args):
    result = asyncio.run(server.call_tool(tool, args))
    assert not result.is_error, result.content
    return result.content[0].text


def doc(tmp_path) -> dict:
    return json.loads((tmp_path / "equanta" / "portfolio.json").read_text())


@pytest.fixture
def server(tmp_path):
    return build_server(CONFIG, tmp_path / "equanta")


def test_save_addbacks_round_trip(server, tmp_path):
    call(server, "add_listing", **LISTING)
    text = call(server, "save_addbacks", listing_id=1, rows=ROWS, as_of="CIM 2025")
    assert "Saved 2 add-backs ($130,000) for ID 1" in text
    assert "Earnings a lender would count: $350,000 (of $380,000)" in text
    saved = doc(tmp_path)["listings"][0]["addbacks"]
    assert saved["as_of"] == "CIM 2025" and [r["category"] for r in saved["rows"]] == ["owner_salary", "pro_forma"]
    assert "Cleared the add-backs on ID 1" in call(server, "clear_addbacks", listing_id=1)
    assert "addbacks" not in doc(tmp_path)["listings"][0]
    assert "no add-backs" in call(server, "clear_addbacks", listing_id=1)


def test_save_addbacks_refusals_name_the_row(server, tmp_path):
    call(server, "add_listing", **LISTING)
    bad = [ROWS[0], {"label": "Rent", "amount": "$5,000", "category": "other"}]
    with pytest.raises(ToolError, match=r"Not saved: .*row 2"):
        asyncio.run(server.call_tool("save_addbacks", {"listing_id": 1, "rows": bad}))
    with pytest.raises(ToolError, match="Not saved"):
        asyncio.run(server.call_tool("save_addbacks", {"listing_id": 9, "rows": ROWS}))
    assert "addbacks" not in doc(tmp_path)["listings"][0]


def test_save_addbacks_describes_every_category():
    desc = {t.name: t for t in asyncio.run(build_server(CONFIG).list_tools())}["save_addbacks"].description
    for key in load_config(CONFIG).addbacks.categories:
        assert key in desc
    assert "never" in desc.lower() and "$12,500" in desc  # no estimates; money strings are refused


def test_set_buyer_cash_round_trip_and_stays_private(server, tmp_path):
    call(server, "add_listing", **LISTING)
    assert "$150,000" in call(server, "set_buyer_cash", amount=150_000)
    assert doc(tmp_path)["profile"] == {"cash": 150_000}
    for text in (call(server, "show_portfolio"), call(server, "get_memo", listing_id=1)):
        assert "150,000" not in text
    assert "Removed" in call(server, "set_buyer_cash", amount=None)
    assert "profile" not in doc(tmp_path)
    with pytest.raises(ToolError, match="Not saved: .*cash"):
        asyncio.run(server.call_tool("set_buyer_cash", {"amount": -1}))


def test_instructions_tell_claude_not_to_invent_add_backs():
    assert "save_addbacks" in INSTRUCTIONS and "Never estimate" in INSTRUCTIONS
