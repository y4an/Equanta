"""The web API's queue routes ("Send to Equanta"). Two users, each with their own portfolio."""

import contextlib
import copy
import io
import json
from dataclasses import replace

import pytest
from wsgiref.util import setup_testing_defaults

from conftest import DEFAULT
from equanta.report import DISCLAIMER
from equanta.store import MemoryStore
from equanta.web.api import make_app
from test_web_api import AUTH_MSG, MONTH, PAGE, URL, World

PAGE_URL = "https://example.com/listing/9?utm_source=mail"
Q = DEFAULT.queue
SECRET_TEXT = "Cash flow $380K. PRIVATE-PAGE-TEXT"


def send(w, user="alice", **body):
    return w.post("/api/queue", {"url": PAGE_URL, "title": "Harbor Pest Control", "text": SECRET_TEXT, **body},
                  user=user)


def doc_of(w, user="alice"):
    return copy.deepcopy(w.stores[user].doc)


# --- happy paths ---

def test_save_list_read_remove_round_trip():
    w = World()
    status, resp, headers = send(w)
    assert status == 200 and headers["Content-Type"].startswith("application/json")
    assert set(resp) == {"message", "count", "max", "replaced", "truncated", "already_saved", "disclaimer"}
    assert (resp["count"], resp["max"], resp["replaced"], resp["truncated"], resp["already_saved"]) == (
        1, Q.items_max, False, False, False)
    assert resp["disclaimer"] == DISCLAIMER and "1 page waiting" in resp["message"]
    saved = doc_of(w)["queue"]["items"][0]
    assert saved["url"] == "https://example.com/listing/9" and saved["text"] == SECRET_TEXT

    status, resp, _ = w.get("/api/queue")
    assert status == 200
    assert resp["items"] == [{"id": 1, "url": "https://example.com/listing/9", "title": "Harbor Pest Control",
                              "saved_at": resp["items"][0]["saved_at"], "chars": len(SECRET_TEXT)}]
    assert (resp["count"], resp["max"], resp["text_max_chars"], resp["screen_on"]) == (1, 25, 12000, True)
    assert "text" not in resp["items"][0] and "PRIVATE-PAGE-TEXT" not in json.dumps(resp)

    status, resp, _ = w.get("/api/queue/1")
    assert status == 200 and resp["item"]["text"] == SECRET_TEXT and resp["item"]["id"] == 1
    assert resp["item"]["url"] == "https://example.com/listing/9"

    status, resp, _ = w.post("/api/queue/1/remove", {})
    assert status == 200 and resp["message"] == "Removed queued page 1."
    assert w.post("/api/queue/1/remove", {})[1]["message"] == "Queued page 1 was already removed."
    assert w.get("/api/queue")[1]["items"] == []
    assert doc_of(w)["queue"] == {"next_id": 2, "items": []}  # the key stays, so no ID is used twice


def test_save_reply_never_echoes_the_title_or_text():
    w = World()
    status, resp, _ = send(w, title="Secret title", text="Secret body " * 5000)
    assert status == 200
    assert "Secret" not in json.dumps(resp)


def test_resending_replaces_in_place_and_says_so():
    w = World()
    send(w, url="https://example.com/a", text="old")
    send(w, url="https://example.com/b", text="b")
    status, resp, _ = send(w, url="https://example.com/a?utm_x=1", text="new")
    assert status == 200 and resp["replaced"] is True and resp["count"] == 2
    assert [i["text"] for i in doc_of(w)["queue"]["items"]] == ["new", "b"]


def test_long_text_is_cut_and_says_so():
    w = World()
    status, resp, _ = send(w, text="word " * (Q.text_max_chars // 2))
    assert status == 200 and resp["truncated"] is True
    assert w.get("/api/queue")[1]["items"][0]["chars"] <= Q.text_max_chars


def test_a_link_that_is_a_saved_listing_is_queued_and_says_which():
    w = World()
    w.add()
    status, resp, _ = send(w, url=URL)
    assert status == 200 and resp["already_saved"] is True and "already saved as #1" in resp["message"].lower()
    assert w.get("/api/queue")[1]["count"] == 1


def test_full_queue_is_400_with_the_plain_message_and_replace_still_works():
    cfg = replace(DEFAULT, queue=replace(Q, items_max=2))
    w = World(cfg=cfg)
    send(w, url="https://example.com/a")
    send(w, url="https://example.com/b")
    status, resp, _ = send(w, url="https://example.com/c")
    assert status == 400
    assert resp["error"] == ('The queue is full (2 pages waiting). In Claude on your Mac, ask: '
                             '"Screen my Equanta queue." Or remove some on your dashboard.')
    assert send(w, url="https://example.com/a", text="again")[0] == 200


@pytest.mark.parametrize("body", [
    {}, {"url": URL}, {"url": URL, "text": ""}, {"url": URL, "text": "   \n "}, {"url": URL, "text": 5},
    {"text": "x"}, {"url": "", "text": "x"}, {"url": 5, "text": "x"}, {"url": "javascript:alert(1)", "text": "x"},
    {"url": "https://exa mple.com/", "text": "x"}, {"url": "ftp://example.com/", "text": "x"},
    {"url": URL, "text": "x", "title": 5}, {"url": "https://example.com/" + "a" * Q.url_max_chars, "text": "x"},
])
def test_bad_bodies_are_400_and_save_nothing(body):
    w = World()
    before = doc_of(w)
    status, resp, _ = w.post("/api/queue", body)
    assert status == 400 and resp["error"]
    assert doc_of(w) == before


def test_errors_never_repeat_the_page_text():
    w = World()
    status, resp, _ = w.post("/api/queue", {"url": "javascript:PRIVATE-PAGE-TEXT", "text": "PRIVATE-PAGE-TEXT"})
    assert status == 400 and "PRIVATE-PAGE-TEXT" not in json.dumps(resp)


def test_reading_an_unknown_id_is_400():
    w = World()
    status, resp, _ = w.get("/api/queue/7")
    assert status == 400 and resp["error"] == "No queued page with ID 7."


# --- auth, limits, conflicts ---

def test_every_queue_route_needs_a_key():
    w = World()
    send(w)
    for method, path in (("GET", "/api/queue"), ("POST", "/api/queue"), ("GET", "/api/queue/1"),
                         ("POST", "/api/queue/1/remove")):
        for kw in ({"user": None}, {"key": "eq_wrong"}):
            status, resp, _ = w.send(method, path, {} if method == "POST" else None, **kw)
            assert (status, resp["error"]) == (401, AUTH_MSG), (method, path, kw)
    assert len(doc_of(w)["queue"]["items"]) == 1


def test_the_queue_has_its_own_body_limit_checked_before_reading():
    w = World()
    assert Q.body_max_bytes < DEFAULT.online.max_body_bytes
    reads = []

    class Spy(io.BytesIO):
        def read(self, *a):
            reads.append(a)
            return super().read(*a)

    env = {}
    setup_testing_defaults(env)
    env.update(REQUEST_METHOD="POST", PATH_INFO="/api/queue", CONTENT_LENGTH=str(Q.body_max_bytes + 1),
               HTTP_AUTHORIZATION=f"Bearer {w.key['alice']}", **{"wsgi.input": Spy(b"{}")})
    got = {}
    out = b"".join(w.app(env, lambda s, h, e=None: got.setdefault("s", s)))
    assert got["s"].startswith("413") and reads == [] and "too large" in json.loads(out)["error"].lower()
    # a body just inside the limit is read
    ok = json.dumps({"url": URL, "text": "x" * (Q.body_max_bytes - 200)}).encode()
    assert len(ok) <= Q.body_max_bytes
    assert w.send("POST", "/api/queue", raw=ok)[0] == 200


def test_other_routes_keep_their_own_body_limit():
    w = World()
    # over the queue's limit, under the shared one: only POST /api/queue is refused
    status, _, _ = w.send("POST", "/api/queue/1/remove", raw=b"{}", length=Q.body_max_bytes + 1)
    assert status == 200
    assert w.send("POST", "/api/queue/1/remove", raw=b"x", length=DEFAULT.online.max_body_bytes + 1)[0] == 413


def test_conflict_is_409():
    class Racing(MemoryStore):
        """Someone else always saved in between."""

        @contextlib.contextmanager
        def change(self):
            with super().change() as data:
                yield data
                self.version += 1

    w = World(store_cls=Racing)
    status, resp, _ = send(w)
    assert status == 409 and "changed while saving" in resp["error"]
    assert "queue" not in doc_of(w)


def test_non_json_is_415_and_a_throttled_key_is_429():
    w = World()
    assert w.send("POST", "/api/queue", raw=b"not json")[0] == 415

    class Guard:
        def api_allows(self, user):
            return True

        def api_throttle(self, environ):
            return 7

    w.app = make_app(w.cfg, lambda u: w.stores[u], w.keys, w.usage, None, month=lambda: MONTH, guard=Guard())
    status, _, headers = send(w)
    assert status == 429 and headers["Retry-After"] == "7"
    assert w.get("/api/queue")[0] == 429


def test_a_user_off_the_allow_list_is_refused():
    w = World()

    class Guard:
        def api_allows(self, user):
            return False

        def api_throttle(self, environ):
            return 0

    w.app = make_app(w.cfg, lambda u: w.stores[u], w.keys, w.usage, None, month=lambda: MONTH, guard=Guard())
    assert send(w)[0] == 403 and w.get("/api/queue")[0] == 403
    assert "queue" not in doc_of(w)


def test_the_new_routes_allow_the_right_methods():
    w = World()
    status, _, headers = w.send("DELETE", "/api/queue")
    assert status == 405 and set(headers["Allow"].split(", ")) == {"POST", "GET"}
    status, _, headers = w.post("/api/queue/1")
    assert status == 405 and headers["Allow"] == "GET"
    status, _, headers = w.get("/api/queue/1/remove")
    assert status == 405 and headers["Allow"] == "POST"
    assert w.get("/api/queue/x")[0] == 404


# --- users stay apart ---

def test_user_a_cannot_see_or_remove_user_bs_queue():
    w = World()
    send(w, user="bob", text="Bob's page text")
    assert w.get("/api/queue")[1]["items"] == []
    assert w.get("/api/queue/1")[0] == 400
    assert w.post("/api/queue/1/remove", {})[1]["message"] == "Queued page 1 was already removed."
    assert w.get("/api/queue", user="bob")[1]["count"] == 1
    assert w.get("/api/queue/1", user="bob")[1]["item"]["text"] == "Bob's page text"
    assert "queue" not in doc_of(w) and len(doc_of(w, "bob")["queue"]["items"]) == 1


# --- screening is unchanged ---

def test_screen_is_still_503_with_no_key_and_works_with_one():
    off = World(reader=False)
    assert send(off)[0] == 200  # the queue works with no key
    assert off.get("/api/queue")[1]["screen_on"] is False
    status, resp, _ = off.post("/api/screen", {"page_text": PAGE, "source_url": URL})
    assert status == 503 and "isn't switched on yet" in resp["error"]
    assert off.usage.count("alice", MONTH) == 0

    on = World()
    assert on.get("/api/queue")[1]["screen_on"] is True
    assert on.post("/api/screen", {"page_text": PAGE, "source_url": URL})[0] == 200
    assert on.usage.count("alice", MONTH) == 1  # only the screen counted
    assert send(on)[0] == 200 and on.usage.count("alice", MONTH) == 1  # a queue save is no monthly use


def test_saving_to_the_queue_changes_no_score_and_no_listing():
    w = World()
    w.add()
    before = w.get("/api/listings")[1]
    send(w)
    assert w.get("/api/listings")[1] == before


# --- export and upload ---

def test_export_carries_the_queue_and_an_upload_keeps_it():
    w = World()
    send(w)
    exported = w.get("/api/export")[1]["portfolio"]
    assert exported["queue"]["items"][0]["text"] == SECRET_TEXT
    other = World()
    status, resp, _ = other.post("/api/import", {"portfolio": exported})
    assert status == 200, resp
    assert other.stores["alice"].doc["queue"] == exported["queue"]


def test_an_upload_with_a_dirty_queue_is_refused():
    w = World()
    send(w)
    doc = w.get("/api/export")[1]["portfolio"]
    doc["queue"]["items"][0]["text"] = "bad\x00text"
    other = World()
    status, _, _ = other.post("/api/import", {"portfolio": doc})
    assert status == 400 and "queue" not in other.stores["alice"].doc
