"""The web API's add-back and buyer-cash routes. Two users, each with their own portfolio."""

import copy
import json

import pytest

from equanta.web.api import make_app
from test_web_api import LISTING_FIELDS, MONTH, QUOTES, URL, World, _local_portfolio

ROWS = [{"label": "Owner pay", "amount": 100_000, "category": "owner_salary"},
        {"label": "Projected savings", "amount": "30,000", "category": "pro_forma"}]


def doc_of(w, user="alice"):
    return copy.deepcopy(w.stores[user].doc)


def test_addbacks_route_round_trip():
    w = World()
    twin = w.twin()
    w.add()
    twin.add_listing(LISTING_FIELDS, QUOTES, source_url=URL)
    status, resp, _ = w.post("/api/listings/1/addbacks", {"rows": ROWS, "as_of": "CIM 2025"})
    assert status == 200 and resp["message"] == twin.save_addbacks(1, ROWS, "CIM 2025")
    assert w.stores["alice"].doc == twin.store.doc
    assert w.stores["alice"].doc["listings"][0]["addbacks"]["as_of"] == "CIM 2025"
    status, resp, _ = w.post("/api/listings/1/addbacks", {"clear": True})
    assert status == 200 and resp["message"] == twin.clear_addbacks(1)
    assert "addbacks" not in w.stores["alice"].doc["listings"][0]
    assert w.post("/api/listings/1/addbacks", {"rows": ROWS})[0] == 200  # as_of is optional


@pytest.mark.parametrize("body", [
    {}, {"rows": "x"}, {"rows": {"label": "x"}}, {"rows": ROWS, "as_of": 5}, {"clear": "yes"},
    {"rows": []}, {"rows": [1, 2]},
    {"rows": [{"label": "x", "amount": "$5", "category": "other"}]},
    {"rows": [{"label": "x", "amount": 5, "category": "nope"}]},
    {"rows": [{"label": "x", "amount": 10_000_000, "category": "other"}]},
])
def test_addbacks_bad_bodies_are_400_and_save_nothing(body):
    w = World()
    w.add()
    before = doc_of(w)
    status, resp, _ = w.post("/api/listings/1/addbacks", body)
    assert status == 400 and resp["error"]
    assert w.stores["alice"].doc == before


def test_addbacks_refusal_names_the_row():
    w = World()
    w.add()
    bad = [ROWS[0], {"label": "x", "amount": "1e9", "category": "other"}]
    status, resp, _ = w.post("/api/listings/1/addbacks", {"rows": bad})
    assert status == 400 and "row 2" in resp["error"] and resp["error"].startswith("Not saved: ")


def test_another_user_cannot_save_or_clear_add_backs_on_my_listing():
    w = World()
    w.add("bob")
    assert w.post("/api/listings/1/addbacks", {"rows": ROWS}, user="bob")[0] == 200
    before = doc_of(w, "bob")
    status, resp, _ = w.post("/api/listings/1/addbacks", {"rows": [ROWS[0]]}, user="alice")
    assert status == 400 and "#1" in resp["error"]
    status, resp, _ = w.post("/api/listings/1/addbacks", {"clear": True}, user="alice")
    assert status == 400 and "#1" in resp["error"]
    assert w.stores["bob"].doc == before and w.stores["alice"].doc["listings"] == []
    # no key, no access
    assert w.post("/api/listings/1/addbacks", {"rows": ROWS}, user=None)[0] == 401
    assert w.post("/api/profile/cash", {"cash": 5}, user=None)[0] == 401


def test_cash_route_round_trip_and_stays_in_the_users_own_document():
    w = World()
    w.add()
    w.add("bob")
    status, resp, _ = w.post("/api/profile/cash", {"cash": 150_000})
    assert status == 200 and "$150,000" in resp["message"]
    assert w.stores["alice"].doc["profile"] == {"cash": 150_000}
    assert "profile" not in w.stores["bob"].doc
    # never in the listing JSON (either user's) or a memo
    for user in ("alice", "bob"):
        assert '"cash"' not in json.dumps(w.get("/api/listings", user=user)[1])
    assert '"cash"' not in json.dumps(w.get("/api/listings/1")[1])
    assert "150,000" not in w.get("/api/listings/1")[1]["memo"]
    # an export is the user's own document only
    assert "profile" not in w.get("/api/export", user="bob")[1]["portfolio"]
    assert w.get("/api/export")[1]["portfolio"]["profile"] == {"cash": 150_000}
    status, resp, _ = w.post("/api/profile/cash", {"cash": None})
    assert status == 200 and "Removed" in resp["message"] and "profile" not in w.stores["alice"].doc


@pytest.mark.parametrize("body", [{}, {"cash": "150000"}, {"cash": True}, {"cash": [5]}, {"cash": 0}, {"cash": -5},
                                  {"cash": 1e12}, {"cash": {"a": 1}}])
def test_cash_bad_bodies_are_400(body):
    w = World()
    status, resp, _ = w.post("/api/profile/cash", body)
    assert status == 400 and resp["error"] and "profile" not in w.stores["alice"].doc


def test_cash_nan_in_json_is_400():
    w = World()
    status, resp, _ = w.send("POST", "/api/profile/cash", raw=b'{"cash": NaN}')
    assert status == 400 and "profile" not in w.stores["alice"].doc


def test_the_new_routes_are_post_only():
    w = World()
    w.add()
    for path in ("/api/listings/1/addbacks", "/api/profile/cash"):
        status, _, headers = w.get(path)
        assert status == 405 and headers["Allow"] == "POST"


def test_a_user_off_the_allow_list_is_refused_on_the_new_routes():
    w = World()
    w.add()

    class Guard:
        def api_allows(self, user):
            return False

        def api_throttle(self, environ):
            return 0

    w.app = make_app(w.cfg, lambda u: w.stores[u], w.keys, w.usage, None, month=lambda: MONTH, guard=Guard())
    for path, body in (("/api/listings/1/addbacks", {"rows": ROWS}), ("/api/profile/cash", {"cash": 5})):
        assert w.post(path, body)[0] == 403
    assert "addbacks" not in w.stores["alice"].doc["listings"][0] and "profile" not in w.stores["alice"].doc


def test_upload_keeps_addbacks_and_cash():
    w = World()
    doc = _local_portfolio()
    doc["listings"][0]["addbacks"] = {"rows": [{"label": "Owner pay", "amount": 10_000, "category": "owner_salary"}],
                                      "as_of": "", "saved": "2026-12-08"}
    doc["profile"] = {"cash": 150_000}
    status, resp, _ = w.post("/api/import", {"portfolio": doc})
    assert status == 200, resp
    assert w.stores["alice"].doc["profile"] == {"cash": 150_000}
    assert w.stores["alice"].doc["listings"][0]["addbacks"]["rows"][0]["label"] == "Owner pay"


def test_a_huge_cash_number_is_a_400_not_a_crash():
    w = World()
    status, resp, _ = w.send("POST", "/api/profile/cash", raw=b'{"cash": ' + b"9" * 401 + b"}")
    assert status == 400 and "cash" in json.dumps(resp)
