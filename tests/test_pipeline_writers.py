"""The deal pipeline through every writer: connector, CLI (file and online), web API, remote, CSV and memo."""

import asyncio
import copy
import json

import pytest

from conftest import DEFAULT, ROOT
from equanta import portfolio
from equanta.actions import ActionError
from equanta.cli import main
from equanta.export import COLUMNS, ranked_csv
from equanta.memo import render_memo
from equanta.scoring import score_all
from test_cli_online import connected, run as run_online
from test_export import GOOD, build, export, parse
from test_remote import FIELDS, QUOTES, URL, World as RemoteWorld
from test_web_api import World as ApiWorld

CONFIG = str(ROOT / "config.toml")
P = DEFAULT.pipeline
STAGES = list(portfolio.STATUSES)
ACTION = "Call the broker about the lease"


# --- CSV and memo ---

def test_csv_has_next_action_columns_right_after_note():
    cols = list(COLUMNS)
    assert cols[cols.index("note") + 1:cols.index("note") + 3] == ["next_action", "next_action_due"]
    data = build()
    portfolio.set_status(data, 1, "cim", "n", today="2026-12-01", max_note=500,
                         next_action=ACTION, due="2026-12-20", pipeline=P)
    [row] = parse(export(data))
    assert (row["status"], row["note"], row["next_action"], row["next_action_due"]) == (
        "CIM received", "n", ACTION, "2026-12-20")


def test_csv_blank_for_no_next_action_and_every_stage_has_its_label():
    [row] = parse(export(build()))
    assert row["next_action"] == "" and row["next_action_due"] == ""
    for key, label in portfolio.STATUSES.items():
        data = build()
        portfolio.set_status(data, 1, key, max_note=500)
        assert parse(export(data))[0]["status"] == label


def test_csv_guards_a_next_action_that_looks_like_a_formula():
    data = build()
    portfolio.set_status(data, 1, next_action='=HYPERLINK("http://x")', pipeline=P, max_note=500)
    assert parse(export(data))[0]["next_action"].startswith("'=")


def memo_for(data):
    return render_memo(1, 1, score_all(portfolio.to_listings(data), DEFAULT)[0], DEFAULT)


def test_memo_shows_stage_and_next_step_with_due():
    data = build()
    portfolio.set_status(data, 1, "loi", today="2026-12-02", max_note=500,
                         next_action="Send the LOI | draft", due="2026-12-20", pipeline=P)
    memo = memo_for(data)
    assert "Your status: **LOI sent** (since 2026-12-02)" in memo
    assert "Your next step: Send the LOI \\| draft (due 2026-12-20)" in memo


def test_memo_next_step_without_a_date_or_without_text():
    data = build()
    portfolio.set_status(data, 1, "nda", max_note=500, next_action="Read it", pipeline=P)
    assert "Your next step: Read it\n" in memo_for(data).replace("  \n", "\n")
    portfolio.clear_next_action(data, 1)
    assert "next step" not in memo_for(data)
    portfolio.set_status(data, 1, max_note=500, due="2026-12-20", pipeline=P)
    assert "Your next step is due: 2026-12-20" in memo_for(data)


def test_memo_escapes_a_hostile_next_action():
    data = build()
    portfolio.set_status(data, 1, "nda", max_note=500, next_action="<script>alert(1)</script> [x](http://e)",
                         pipeline=P)
    memo = memo_for(data)
    assert "<script>" not in memo and "[x](http://e)" not in memo


# --- connector (file mode) ---

def test_connector_sets_every_stage_and_the_next_step(tmp_path):
    pytest.importorskip("mcp")
    from test_connector import LISTING, call
    from equanta.connector import build_server

    server = build_server(ROOT / "config.toml", tmp_path / "equanta")
    call(server, "add_listing", **LISTING)
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    props = tools["set_listing_status"].input_schema["properties"]
    assert {"status", "note", "next_action", "next_action_due"} <= set(props)
    for key in STAGES:
        call(server, "set_listing_status", listing_id=1, status=key)
    text = call(server, "set_listing_status", listing_id=1, status="CIM received",
                next_action=ACTION, next_action_due="2026-12-20")
    assert "CIM received (was Passed)" in text and f'Next: "{ACTION}" (due 2026-12-20)' in text
    saved = json.loads((tmp_path / "equanta" / "portfolio.json").read_text())["listings"][0]
    assert saved["status"] == "cim" and saved["next_action"] == ACTION and saved["next_action_due"] == "2026-12-20"
    assert saved["status_history"][-1]["status"] == "cim" and len(saved["status_history"]) == 8
    assert "Your next step: " + ACTION in call(server, "get_memo", listing_id=1)
    # empty text clears; leaving it out keeps
    call(server, "set_listing_status", listing_id=1, note="n")
    call(server, "set_listing_status", listing_id=1, next_action="")
    saved = json.loads((tmp_path / "equanta" / "portfolio.json").read_text())["listings"][0]
    assert saved["next_action"] == "" and saved["next_action_due"] == "2026-12-20"


@pytest.mark.parametrize("args", [
    {"next_action_due": "2026-02-30"}, {"next_action_due": "tomorrow"}, {"next_action_due": "1999-01-01"},
    {"next_action_due": "2101-01-01"}, {"next_action": "x" * (P.next_action_max_chars + 1)},
    {"status": "won"},
])
def test_connector_refuses_bad_pipeline_input_and_saves_nothing(tmp_path, args):
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError
    from test_connector import LISTING, call
    from equanta.connector import build_server

    server = build_server(ROOT / "config.toml", tmp_path / "equanta")
    call(server, "add_listing", **LISTING)
    before = (tmp_path / "equanta" / "portfolio.json").read_text()
    with pytest.raises(ToolError, match="Not changed"):
        asyncio.run(server.call_tool("set_listing_status", {"listing_id": 1, **args}))
    assert (tmp_path / "equanta" / "portfolio.json").read_text() == before


# --- CLI, file mode ---

def cli(tmp_path, *args):
    return main([*args, "--config", CONFIG, "--dir", str(tmp_path)])


def cli_listing(tmp_path):
    assert cli(tmp_path, "add", "--name", "Test HVAC", "--asking-price", "$1.2M", "--revenue", "2.5M",
               "--sde", "400k", "--industry", "HVAC", "--years", "12", "--reason", "Retiring") == 0


def saved_entry(tmp_path):
    return json.loads((tmp_path / "portfolio.json").read_text())["listings"][0]


def test_cli_status_sets_stage_next_and_due(tmp_path, capsys):
    cli_listing(tmp_path)
    capsys.readouterr()
    assert cli(tmp_path, "status", "1", "cim received", "--next", ACTION, "--due", "2026-12-20") == 0
    out = capsys.readouterr().out
    assert "CIM received" in out and "next step saved" in out and "due 2026-12-20" in out
    e = saved_entry(tmp_path)
    assert (e["status"], e["next_action"], e["next_action_due"]) == ("cim", ACTION, "2026-12-20")
    assert [h["status"] for h in e["status_history"]] == ["cim"]
    # next and due alone, no stage
    assert cli(tmp_path, "status", "1", "--due", "2026-12-25") == 0
    e = saved_entry(tmp_path)
    assert e["status"] == "cim" and e["next_action"] == ACTION and e["next_action_due"] == "2026-12-25"
    assert len(e["status_history"]) == 1


@pytest.mark.parametrize("given,key", [("under nda", "nda"), ("cim received", "cim"), ("loi", "loi"),
                                       ("bought", "closed"), ("in diligence", "diligence")])
def test_cli_stage_aliases(tmp_path, given, key):
    cli_listing(tmp_path)
    assert cli(tmp_path, "status", "1", given) == 0
    assert saved_entry(tmp_path)["status"] == key


def test_cli_clear_next_empties_both_and_keeps_the_stage(tmp_path, capsys):
    cli_listing(tmp_path)
    cli(tmp_path, "status", "1", "nda", "--next", ACTION, "--due", "2026-12-20")
    capsys.readouterr()
    assert cli(tmp_path, "status", "1", "--clear-next") == 0
    assert "next step cleared" in capsys.readouterr().out
    e = saved_entry(tmp_path)
    assert e["status"] == "nda" and e["next_action"] == "" and e["next_action_due"] == ""
    assert cli(tmp_path, "status", "1", "--clear-next", "--next", "x") == 2


@pytest.mark.parametrize("due", ["2026-02-30", "tomorrow", "1999-01-01", "2101-01-01"])
def test_cli_refuses_a_bad_date_and_writes_nothing(tmp_path, capsys, due):
    cli_listing(tmp_path)
    before = (tmp_path / "portfolio.json").read_text()
    capsys.readouterr()
    assert cli(tmp_path, "status", "1", "nda", "--due", due) == 2
    assert "due date" in capsys.readouterr().err
    assert (tmp_path / "portfolio.json").read_text() == before


def test_cli_refuses_a_long_next_action(tmp_path, capsys):
    cli_listing(tmp_path)
    capsys.readouterr()
    assert cli(tmp_path, "status", "1", "--next", "x" * (P.next_action_max_chars + 1)) == 2
    assert "next action" in capsys.readouterr().err


# --- CLI, online ---

def test_online_cli_sends_the_pipeline_to_the_site(tmp_path, capsys):
    world, _, services, _ = connected(tmp_path)
    world.remote.add_listing(FIELDS, QUOTES, URL)
    capsys.readouterr()
    code = run_online(tmp_path, "status", "1", "loi", "--next", ACTION, "--due", "2026-12-20", services=services)
    assert code == 0 and "LOI sent" in capsys.readouterr().out
    e = world.store.doc["listings"][0]
    assert (e["status"], e["next_action"], e["next_action_due"]) == ("loi", ACTION, "2026-12-20")
    code = run_online(tmp_path, "status", "1", "--clear-next", services=services)
    assert code == 0
    e = world.store.doc["listings"][0]
    assert e["status"] == "loi" and e["next_action"] == "" and e["next_action_due"] == ""
    code = run_online(tmp_path, "status", "1", "--due", "2026-02-30", services=services)
    assert code == 2 and "due date" in capsys.readouterr().err
    assert not (tmp_path / "mac" / "portfolio.json").exists()


# --- remote ---

def test_remote_sends_and_returns_the_pipeline(tmp_path):
    world = RemoteWorld(tmp_path)
    r = world.remote
    r.add_listing(FIELDS, QUOTES, URL)
    text = r.set_status(1, "diligence", None, ACTION, "2026-12-20")
    assert "In diligence" in text and ACTION in text
    body = [json.loads(c.body) for c in world.opener.calls if c.path == "/api/listings/1/status"][-1]
    assert body == {"status": "diligence", "next_action": ACTION, "next_action_due": "2026-12-20"}
    [res] = r.results()
    assert (res.listing.status, res.listing.next_action, res.listing.next_action_due) == (
        "diligence", ACTION, "2026-12-20")
    assert [h["status"] for h in res.listing.status_history] == ["diligence"]
    r.set_status(1, "", None, clear_next=True)
    body = [json.loads(c.body) for c in world.opener.calls if c.path == "/api/listings/1/status"][-1]
    assert body == {"status": "", "clear_next": True}
    assert world.store.doc["listings"][0]["next_action"] == ""
    # an old call sends nothing new
    r.set_status(1, "passed", "n")
    body = [json.loads(c.body) for c in world.opener.calls if c.path == "/api/listings/1/status"][-1]
    assert body == {"status": "passed", "note": "n"}


def test_remote_refusal_is_the_sites_message(tmp_path):
    world = RemoteWorld(tmp_path)
    world.remote.add_listing(FIELDS, QUOTES, URL)
    with pytest.raises(ActionError, match=r"Not changed: .*due date"):
        world.remote.set_status(1, "nda", None, None, "2026-02-30")
    assert world.store.doc["listings"][0].get("status", "new") == "new"


# --- web API ---

def test_api_status_route_round_trip_for_every_stage():
    w = ApiWorld()
    w.add()
    for key in STAGES:
        status, resp, _ = w.post("/api/listings/1/status", {"status": key})
        assert status == 200 and portfolio.STATUSES[key] in resp["message"]
    status, resp, _ = w.post("/api/listings/1/status", {"status": "bought", "next_action": ACTION,
                                                         "next_action_due": "2026-12-20"})
    assert status == 200 and ACTION in resp["message"]
    listing = w.get("/api/listings")[1]["listings"][0]
    assert listing["status"] == "closed"
    assert (listing["next_action"], listing["next_action_due"]) == (ACTION, "2026-12-20")
    assert [h["status"] for h in listing["status_history"]][-2:] == ["passed", "closed"]
    one = w.get("/api/listings/1")[1]["listing"]
    assert one["next_action"] == ACTION
    status, _, _ = w.post("/api/listings/1/status", {"clear_next": True})
    assert status == 200
    listing = w.get("/api/listings")[1]["listings"][0]
    assert listing["status"] == "closed" and listing["next_action"] == "" and listing["next_action_due"] == ""


def test_api_listing_without_a_pipeline_shows_blanks():
    w = ApiWorld()
    w.add()
    listing = w.get("/api/listings")[1]["listings"][0]
    assert (listing["next_action"], listing["next_action_due"], listing["status_history"]) == ("", "", [])


@pytest.mark.parametrize("body", [
    {"status": "nda", "next_action_due": "2026-02-30"}, {"next_action_due": "tomorrow"},
    {"next_action_due": "1999-01-01"}, {"next_action_due": "2101-01-01"},
    {"next_action": "x" * (P.next_action_max_chars + 1)}, {"next_action": 5}, {"next_action_due": 20261220},
    {"clear_next": "yes"}, {"clear_next": True, "next_action": "x"}, {"status": "won"}, {},
])
def test_api_bad_pipeline_bodies_are_400_and_save_nothing(body):
    w = ApiWorld()
    w.add()
    before = copy.deepcopy(w.stores["alice"].doc)
    status, resp, _ = w.post("/api/listings/1/status", body)
    assert status == 400 and resp["error"]
    assert w.stores["alice"].doc == before


def test_api_another_user_cannot_set_my_next_step():
    w = ApiWorld()
    w.add("bob")
    before = copy.deepcopy(w.stores["bob"].doc)
    status, resp, _ = w.post("/api/listings/1/status", {"next_action": "x"}, user="alice")
    assert status == 400 and "#1" in resp["error"]
    assert w.stores["bob"].doc == before
    assert w.post("/api/listings/1/status", {"next_action": "x"}, user=None)[0] == 401


def test_a_hostile_next_action_is_stored_as_one_plain_line():
    w = ApiWorld()
    w.add()
    w.post("/api/listings/1/status", {"next_action": "a\r\nb\x00<img src=x onerror=1>"})
    assert w.stores["alice"].doc["listings"][0]["next_action"] == "a b <img src=x onerror=1>"


# --- review follow-ups ---

def test_offline_cli_refuses_clear_next_together_with_next_or_due(tmp_path, capsys):
    cli_listing(tmp_path)
    cli(tmp_path, "status", "1", "nda", "--next", ACTION, "--due", "2026-12-20")
    before = (tmp_path / "portfolio.json").read_text()
    capsys.readouterr()
    for extra in (["--next", "x"], ["--due", "2026-12-25"], ["--next", "x", "--due", "2026-12-25"]):
        assert cli(tmp_path, "status", "1", "--clear-next", *extra) == 2
        assert "--clear-next" in capsys.readouterr().err
        assert (tmp_path / "portfolio.json").read_text() == before


def test_online_api_refuses_clear_next_together_with_a_next_step():
    w = ApiWorld()
    w.add()
    w.post("/api/listings/1/status", {"next_action": ACTION, "next_action_due": "2026-12-20"})
    before = copy.deepcopy(w.stores["alice"].doc)
    for extra in ({"next_action": "x"}, {"next_action_due": "2026-12-25"}, {"next_action": ""}):
        status, resp, _ = w.post("/api/listings/1/status", {"clear_next": True, **extra})
        assert status == 400 and "not both" in resp["error"]
        assert w.stores["alice"].doc == before
