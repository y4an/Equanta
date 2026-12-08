"""RemoteActions' add-back and cash methods, against the real API app (no network)."""

import json

import pytest

from conftest import DEFAULT
from equanta.actions import ActionError
from test_remote import FIELDS, QUOTES, URL, World, calls_of

ROWS = [{"label": "Owner pay", "amount": 100_000, "category": "owner_salary"},
        {"label": "Projected savings", "amount": "30,000", "category": "pro_forma"}]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_remote_addbacks_and_cash_hit_their_endpoints_and_match_file_mode(world):
    r = world.remote
    r.add_listing(FIELDS, QUOTES, URL)
    saved = r.save_addbacks(1, ROWS, "CIM 2025")
    assert "Saved 2 add-backs ($130,000) for ID 1" in saved
    assert world.store.doc["listings"][0]["addbacks"]["as_of"] == "CIM 2025"
    assert "Cleared the add-backs on ID 1" in r.clear_addbacks(1)
    assert r.buyer_cash() is None
    assert "$150,000" in r.set_buyer_cash(150_000)
    assert r.buyer_cash() == 150_000
    assert "Removed" in r.set_buyer_cash(None) and r.buyer_cash() is None
    posts = [(c.path, json.loads(c.body)) for c in world.opener.calls if c.method == "POST"][1:]
    assert posts == [
        ("/api/listings/1/addbacks", {"rows": ROWS, "as_of": "CIM 2025"}),
        ("/api/listings/1/addbacks", {"clear": True}),
        ("/api/profile/cash", {"cash": 150_000}),
        ("/api/profile/cash", {"cash": None}),
    ]
    assert ("GET", "/api/export") in calls_of(world)


def test_remote_refusal_is_the_sites_message(world):
    world.remote.add_listing(FIELDS, QUOTES, URL)
    with pytest.raises(ActionError, match=r"Not saved: .*row 1"):
        world.remote.save_addbacks(1, [{"label": "x", "amount": "12k", "category": "other"}])
    with pytest.raises(ActionError, match="Not saved: .*cash"):
        world.remote.set_buyer_cash(0)
