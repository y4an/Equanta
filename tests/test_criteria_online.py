"""What you're looking for over the wire: RemoteActions, POST /api/profile/criteria and the connector tool."""

import asyncio
import copy
import json

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from equanta.actions import ActionError  # noqa: E402
from equanta.connector import INSTRUCTIONS, build_server  # noqa: E402
from equanta.criteria import Criteria  # noqa: E402
from equanta.web.api import make_app  # noqa: E402
from test_connector_addbacks import CONFIG, call, doc as file_doc  # noqa: E402
from test_remote import FIELDS, QUOTES, URL, World as RemoteWorld, calls_of  # noqa: E402
from test_web_api import MONTH, _local_portfolio, World as ApiWorld  # noqa: E402

C = Criteria(max_price=1_000_000, min_cash_flow=150_000, industries=("HVAC", "Plumbing"), max_owner_hours=20)
C_DICT = {"max_price": 1_000_000, "min_cash_flow": 150_000, "industries": ["HVAC", "Plumbing"],
          "max_owner_hours": 20}


# --- RemoteActions ---

@pytest.fixture
def world(tmp_path):
    return RemoteWorld(tmp_path)


def test_remote_hits_its_endpoint_and_matches_file_mode(world):
    r = world.remote
    r.add_listing(FIELDS, QUOTES, URL)
    assert r.criteria() is None
    msg = r.set_criteria(C)
    assert "Saved what you're looking for" in msg and "display only" in msg
    assert world.store.doc["profile"]["criteria"] == C_DICT
    assert r.criteria() == C
    assert "Removed" in r.set_criteria(None) and r.criteria() is None
    assert "profile" not in world.store.doc
    r.set_criteria(C)
    assert "Removed" in r.set_criteria(Criteria())  # empty is the same as clearing
    assert "profile" not in world.store.doc
    posts = [(c.path, json.loads(c.body)) for c in world.opener.calls if c.method == "POST"][1:]
    assert posts == [
        ("/api/profile/criteria", {"criteria": C_DICT}),
        ("/api/profile/criteria", {"criteria": None}),
        ("/api/profile/criteria", {"criteria": C_DICT}),
        ("/api/profile/criteria", {"criteria": None}),
    ]
    assert ("GET", "/api/export") in calls_of(world)


def test_remote_message_is_the_same_as_file_mode(world):
    assert world.remote.set_criteria(C) == world.remote._local_view().set_criteria(C)


def test_remote_refusal_is_the_sites_message(world):
    with pytest.raises(ActionError, match="Not saved: .*too big"):
        world.remote.set_criteria(Criteria(max_price=5e9))
    assert "profile" not in world.store.doc


def test_remote_keeps_cash_when_criteria_change(world):
    world.remote.set_buyer_cash(150_000)
    world.remote.set_criteria(C)
    world.remote.set_criteria(None)
    assert world.store.doc["profile"] == {"cash": 150_000}


# --- the API route ---

def doc_of(w, user="alice"):
    return copy.deepcopy(w.stores[user].doc)


def test_route_round_trip_and_stays_in_the_users_own_document():
    w = ApiWorld()
    w.add()
    w.add("bob")
    twin = w.twin()
    status, resp, _ = w.post("/api/profile/criteria", {"criteria": C_DICT})
    assert status == 200 and resp["message"] == twin.set_criteria(C)
    assert w.stores["alice"].doc["profile"] == {"criteria": C_DICT}
    assert "profile" not in w.stores["bob"].doc
    # an export is the user's own document only; the listing JSON and memo never carry it
    assert w.get("/api/export")[1]["portfolio"]["profile"] == {"criteria": C_DICT}
    assert "profile" not in w.get("/api/export", user="bob")[1]["portfolio"]
    assert "criteria" not in json.dumps(w.get("/api/listings")[1])
    assert "looking for" not in w.get("/api/listings/1")[1]["memo"].lower()
    status, resp, _ = w.post("/api/profile/criteria", {"criteria": None})
    assert status == 200 and resp["message"] == twin.set_criteria(None)
    assert "profile" not in w.stores["alice"].doc


def test_route_empty_object_clears_and_keeps_cash():
    w = ApiWorld()
    w.post("/api/profile/cash", {"cash": 150_000})
    w.post("/api/profile/criteria", {"criteria": {"max_price": 5}})
    assert w.stores["alice"].doc["profile"] == {"cash": 150_000, "criteria": {"max_price": 5}}
    status, resp, _ = w.post("/api/profile/criteria", {"criteria": {}})
    assert status == 200 and "Removed" in resp["message"]
    assert w.stores["alice"].doc["profile"] == {"cash": 150_000}
    w.post("/api/profile/criteria", {"criteria": None})  # nothing to remove is fine
    assert w.stores["alice"].doc["profile"] == {"cash": 150_000}


def test_route_normalises_industries():
    w = ApiWorld()
    assert w.post("/api/profile/criteria", {"criteria": {"industries": ["hvac", "Plumbing", "HVAC"]}})[0] == 200
    assert w.stores["alice"].doc["profile"]["criteria"] == {"industries": ["HVAC", "Plumbing"]}


@pytest.mark.parametrize("body", [
    {}, {"criteria": "x"}, {"criteria": []}, {"criteria": 5}, {"criteria": True},
    {"criteria": {"max_price": "1000"}}, {"criteria": {"max_price": True}}, {"criteria": {"max_price": [1]}},
    {"criteria": {"max_price": -1}}, {"criteria": {"max_price": 0}}, {"criteria": {"min_cash_flow": -1}},
    {"criteria": {"max_price": 1e12}}, {"criteria": {"max_owner_hours": 169}}, {"criteria": {"max_owner_hours": -2}},
    {"criteria": {"industries": "hvac"}}, {"criteria": {"industries": [1]}}, {"criteria": {"industries": [""]}},
    {"criteria": {"industries": [str(i) for i in range(31)]}}, {"criteria": {"colour": "red"}},
    {"criteria": {"industries": ["x" * 81]}}, {"criteria": {"industries": ["x" * 200_000]}},
])
def test_route_bad_bodies_are_400_and_save_nothing(body):
    w = ApiWorld()
    w.add()
    before = doc_of(w)
    status, resp, _ = w.post("/api/profile/criteria", body)
    assert status == 400 and resp["error"]
    assert w.stores["alice"].doc == before and "profile" not in w.stores["alice"].doc


def test_route_refusal_says_not_saved_and_names_the_item():
    w = ApiWorld()
    status, resp, _ = w.post("/api/profile/criteria", {"criteria": {"max_owner_hours": 500}})
    assert status == 400 and resp["error"].startswith("Not saved: ") and "owner hours" in resp["error"]


def test_route_nan_and_huge_numbers_are_400():
    w = ApiWorld()
    assert w.send("POST", "/api/profile/criteria", raw=b'{"criteria": {"max_price": NaN}}')[0] == 400
    status, resp, _ = w.send("POST", "/api/profile/criteria", raw=b'{"criteria": {"max_price": ' + b"9" * 401 + b"}}")
    assert status == 400 and resp["error"]
    assert "profile" not in w.stores["alice"].doc


def test_route_needs_a_key_like_the_cash_route():
    w = ApiWorld()
    assert w.post("/api/profile/criteria", {"criteria": C_DICT}, user=None)[0] == 401
    assert w.post("/api/profile/criteria", {"criteria": C_DICT}, key="eq_nope")[0] == 401
    assert w.post("/api/profile/cash", {"cash": 5}, user=None)[0] == 401
    assert "profile" not in w.stores["alice"].doc


def test_route_is_post_only():
    w = ApiWorld()
    status, _, headers = w.get("/api/profile/criteria")
    assert status == 405 and headers["Allow"] == "POST"


def test_a_user_off_the_allow_list_is_refused():
    w = ApiWorld()

    class Guard:
        def api_allows(self, user):
            return False

        def api_throttle(self, environ):
            return 0

    w.app = make_app(w.cfg, lambda u: w.stores[u], w.keys, w.usage, None, month=lambda: MONTH, guard=Guard())
    assert w.post("/api/profile/criteria", {"criteria": C_DICT})[0] == 403
    assert "profile" not in w.stores["alice"].doc


def test_upload_keeps_criteria_and_refuses_unknown_profile_keys():
    w = ApiWorld()
    d = _local_portfolio()
    d["profile"] = {"cash": 150_000, "criteria": C_DICT}
    status, resp, _ = w.post("/api/import", {"portfolio": d})
    assert status == 200, resp
    assert w.stores["alice"].doc["profile"] == {"cash": 150_000, "criteria": C_DICT}
    w2 = ApiWorld()
    d["profile"] = {"criteria": {"colour": "red"}}
    assert w2.post("/api/import", {"portfolio": d})[0] == 400
    assert "profile" not in w2.stores["alice"].doc


@pytest.mark.parametrize("bad", [
    {"max_price": "lots"}, {"max_price": -5}, {"max_price": 0}, {"max_price": 1e12}, {"max_price": True},
    {"min_cash_flow": "150000"}, {"max_owner_hours": 500},
    {"industries": [str(i) for i in range(5000)]}, {"industries": ["x" * 200_000]}, {"industries": ["x" * 81]},
    {"industries": "hvac"}, {"industries": [5]}, {"industries": [""]}, {"colour": 1},
    {"industries": ["hvac"]},  # not as saved: a name is stored as industry_name writes it ("HVAC")
    {"industries": ["Plumbing", "HVAC"]},  # not sorted
    {"industries": ["HVAC", "hvac"]},  # not unique
])
def test_upload_refuses_bad_criteria_values(bad):
    w = ApiWorld()
    d = _local_portfolio()
    d["profile"] = {"criteria": bad}
    status, resp, _ = w.post("/api/import", {"portfolio": d})
    assert status == 400 and resp["error"], resp  # an unknown key is the shape check's, the rest this one's
    assert "profile" not in w.stores["alice"].doc


def test_upload_keeps_a_clean_criteria_exactly():
    w = ApiWorld()
    d = _local_portfolio()
    d["profile"] = {"criteria": {"max_price": 1_000_000.0, "industries": ["x" * 80]}}
    assert w.post("/api/import", {"portfolio": d})[0] == 200
    assert w.stores["alice"].doc["profile"]["criteria"]["industries"] == ["x" * 80]


# --- the connector tool ---

@pytest.fixture
def server(tmp_path):
    return build_server(CONFIG, tmp_path / "equanta")


def test_tool_round_trip_merge_and_clear(server, tmp_path):
    text = call(server, "set_buyer_criteria", max_price=1_000_000, industries=["hvac"])
    assert "Saved what you're looking for" in text and "never changes a score" in text
    assert file_doc(tmp_path)["profile"]["criteria"] == {"max_price": 1_000_000, "industries": ["HVAC"]}
    # a second call keeps what it leaves out and replaces what it sends
    call(server, "set_buyer_criteria", max_owner_hours=20, max_price=900_000)
    assert file_doc(tmp_path)["profile"]["criteria"] == {"max_price": 900_000, "industries": ["HVAC"],
                                                         "max_owner_hours": 20}
    assert "Removed" in call(server, "set_buyer_criteria", clear=True)
    assert "profile" not in file_doc(tmp_path)


def test_tool_refusals_save_nothing(server, tmp_path):
    for args, match in (({"max_price": -1}, "Not saved: .*highest asking price"),
                        ({"max_owner_hours": 500}, "Not saved: .*too big"),
                        ({"industries": [str(i) for i in range(31)]}, "Not saved: .*Too many"),
                        ({"clear": True, "max_price": 5}, "on its own"),
                        ({}, "Say what")):
        with pytest.raises(ToolError, match=match):
            asyncio.run(server.call_tool("set_buyer_criteria", args))
    assert not (tmp_path / "equanta" / "portfolio.json").exists() or "profile" not in file_doc(tmp_path)


def test_tool_removes_one_wish_or_the_industries(server, tmp_path):
    call(server, "set_buyer_criteria", max_price=1_000_000, min_cash_flow=100_000, industries=["hvac"])
    call(server, "set_buyer_criteria", remove=["max_price"])
    assert file_doc(tmp_path)["profile"]["criteria"] == {"min_cash_flow": 100_000, "industries": ["HVAC"]}
    call(server, "set_buyer_criteria", industries=[])  # an empty list removes the industries
    assert file_doc(tmp_path)["profile"]["criteria"] == {"min_cash_flow": 100_000}
    call(server, "set_buyer_criteria", max_owner_hours=20, remove=["min_cash_flow"])
    assert file_doc(tmp_path)["profile"]["criteria"] == {"max_owner_hours": 20}
    assert "Removed" in call(server, "set_buyer_criteria", remove=["max_owner_hours"])  # nothing left
    assert "profile" not in file_doc(tmp_path)
    call(server, "set_buyer_criteria", max_price=5)
    for args, match in (({"remove": ["colour"]}, "remove takes only"),
                        ({"remove": ["max_price"], "max_price": 7}, "remove takes only"),
                        ({"clear": True, "remove": ["max_price"]}, "on its own")):
        with pytest.raises(ToolError, match=match):
            asyncio.run(server.call_tool("set_buyer_criteria", args))
    assert file_doc(tmp_path)["profile"]["criteria"] == {"max_price": 5}


@pytest.mark.parametrize("args", [
    {"max_price": True}, {"min_cash_flow": False}, {"max_owner_hours": True}, {"max_price": "1e3"},
    {"max_price": "1000"}, {"min_cash_flow": "$5"},
])
def test_tool_numbers_are_strict_no_true_no_text(server, tmp_path, args):
    with pytest.raises(ToolError):
        asyncio.run(server.call_tool("set_buyer_criteria", args))
    assert not (tmp_path / "equanta" / "portfolio.json").exists() or "profile" not in file_doc(tmp_path)


@pytest.mark.parametrize("amount", [True, False, "1e3", "150000"])
def test_buyer_cash_is_strict_too(server, tmp_path, amount):
    with pytest.raises(ToolError):
        asyncio.run(server.call_tool("set_buyer_cash", {"amount": amount}))
    assert not (tmp_path / "equanta" / "portfolio.json").exists() or "profile" not in file_doc(tmp_path)


def test_tool_still_takes_whole_and_decimal_numbers(server, tmp_path):
    call(server, "set_buyer_criteria", max_price=900_000, min_cash_flow=150000.5, max_owner_hours=12.5)
    assert file_doc(tmp_path)["profile"]["criteria"] == {"max_price": 900_000, "min_cash_flow": 150000.5,
                                                         "max_owner_hours": 12.5}
    assert "$150,000" in call(server, "set_buyer_cash", amount=150_000)
    assert "$150,000" in call(server, "set_buyer_cash", amount=150000.0)


def test_tool_is_described_as_display_only(server):
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    t = tools["set_buyer_criteria"]
    assert t.annotations.read_only_hint is False and t.annotations.destructive_hint is False
    text = " ".join(t.description.split())
    assert "display only" in text and "never changes a score" in text
    assert "industries=[] removes the industries" in text and "remove" in text
    assert "set_buyer_criteria" in INSTRUCTIONS and "display only" in INSTRUCTIONS
