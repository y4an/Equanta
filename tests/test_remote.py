"""The Mac's API client and RemoteActions, against the real API app. No network."""

import http.server
import io
import json
import os
import stat
import threading
import urllib.error
from types import SimpleNamespace
from wsgiref.util import setup_testing_defaults

import pytest

from conftest import DEFAULT
from equanta.actions import MAYBE_SAVED, ActionError, Actions
from equanta.portfolio import load
from equanta.remote import OFFLINE, OFFLINE_WRITE, SIGN_IN_AGAIN, ApiClient, RemoteActions
from equanta.store import FileStore, MemoryStore
from equanta.web.api import make_app
from equanta.web.keys import MemoryKeyStore, hash_key, new_key
from equanta.web.usage import MemoryUsage

SITE = "https://equanta.example"
URL = "https://example.com/listing/123"
FIELDS = {
    "name": "Harbor Pest Control", "asking_price": "$1.1M", "revenue": "2.4 million", "sde": "380k",
    "industry": "pest control", "years_in_business": "14", "reason_for_sale": "Retiring",
    "seller_financing_pct": "10%",
}
QUOTES = {
    "asking_price": "Asking Price: $1,100,000",
    "revenue": "Gross Revenue: $2.4 million",
    "sde": "Cash Flow (SDE): $380K",
    "years_in_business": "Serving the area for 14 years",
    "seller_financing_pct": "Seller will finance 10%",
}
FINDING = {"topic": "market", "text": "Pest control demand is steady year round.",
           "sources": [{"title": "Industry report", "url": "https://example.com/report"}]}
RATING = {"score": 85, "reason": "Owner works about 5 hours a week; a manager runs routes.",
          "evidence": [URL]}


class Reply:
    """What opener.open returns: a body and a status, usable in a with block."""

    def __init__(self, status, payload):
        self.status, self._payload = status, payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class AppOpener:
    """Calls the real WSGI app in-process, and records every request."""

    def __init__(self, app):
        self.app, self.calls = app, []

    def open(self, req, timeout=None):
        path = req.full_url.removeprefix(SITE)
        body = req.data or b""
        headers = {k.lower(): v for k, v in req.header_items()}
        self.calls.append(SimpleNamespace(method=req.get_method(), path=path, body=body,
                                          headers=headers, timeout=timeout, url=req.full_url))
        env = {}
        setup_testing_defaults(env)
        env.update(REQUEST_METHOD=req.get_method(), PATH_INFO=path, CONTENT_LENGTH=str(len(body)),
                   **{"wsgi.input": io.BytesIO(body)})
        if "authorization" in headers:
            env["HTTP_AUTHORIZATION"] = headers["authorization"]
        out = {}

        def start(status, hdrs, exc_info=None):
            out["status"] = int(status.split()[0])

        payload = b"".join(self.app(env, start))
        if out["status"] >= 400:
            raise urllib.error.HTTPError(req.full_url, out["status"], "x", {}, io.BytesIO(payload))
        return Reply(out["status"], payload)


class World:
    """The real API app, one user with a key, a client and RemoteActions."""

    def __init__(self, tmp_path, cfg=DEFAULT):
        self.cfg = cfg
        self.store = MemoryStore()
        self.keys = MemoryKeyStore()
        self.key = new_key()
        self.keys.add("me", hash_key(self.key), "Mac")
        app = make_app(cfg, lambda u: self.store, self.keys, MemoryUsage(), None, lambda: "2026-11")
        self.opener = AppOpener(app)
        self.backup = tmp_path / "mac"
        self.client = ApiClient(SITE, self.key, cfg.online.client_timeout_seconds, self.opener)
        self.remote = RemoteActions(self.client, cfg, self.backup)

    def add(self):
        return self.remote.add_listing(FIELDS, QUOTES, URL)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


class Canned:
    """An opener that answers every call the same way (or raises)."""

    def __init__(self, status=200, body=None, raises=None, raw=None):
        self.status, self.raises = status, raises
        self.raw = raw if raw is not None else json.dumps(body if body is not None else {}).encode()

    def open(self, req, timeout=None):
        if self.raises:
            raise self.raises
        if self.status >= 400:
            raise urllib.error.HTTPError(req.full_url, self.status, "x", {}, io.BytesIO(self.raw))
        return Reply(self.status, self.raw)


def canned_remote(tmp_path, key=None, **kw):
    key = key or new_key()
    client = ApiClient(SITE, key, 5, Canned(**kw))
    return key, RemoteActions(client, DEFAULT, tmp_path / "mac")


def calls_of(w):
    return [(c.method, c.path) for c in w.opener.calls]


# --- same text as file mode ---

def test_add_then_show_matches_file_mode_text(world, tmp_path):
    local = Actions(FileStore(tmp_path / "file"), DEFAULT)
    saved_local = local.add_listing(FIELDS, QUOTES, URL)
    saved = world.add()
    assert saved.listing_id == saved_local.listing_id == 1
    assert saved.text == saved_local.text
    # the Source line is the only difference: the site, not a file path
    online = world.remote.show_portfolio().replace(world.remote.label, "X")
    assert online == local.show_portfolio().replace(local.store.label, "X")
    assert world.remote.label in world.remote.show_portfolio()
    assert world.remote.get_memo(1) == local.get_memo(1)
    assert [r.total for r in world.remote.results()] == [r.total for r in local.results()]


def test_label_names_the_site(world):
    assert world.remote.label == f"online ({SITE})"


def test_empty_online_portfolio_reads_like_file_mode(world):
    assert world.remote.show_portfolio() == "The portfolio is empty. Add a listing with add_listing."
    with pytest.raises(ActionError, match="No listing with ID 7"):
        world.remote.get_memo(7)


def test_a_plain_refusal_from_the_site_is_shown_as_is(world):
    with pytest.raises(ActionError) as e:
        world.remote.add_listing(FIELDS, {"sde": "Cash Flow: $999"}, URL)
    assert str(e.value).startswith("Not saved.")
    assert not e.value.unavailable and not e.value.conflict


# --- writes go to the matching endpoint ---

def test_every_write_method_hits_its_endpoint(world):
    r = world.remote
    r.add_listing(FIELDS, QUOTES, URL)
    msgs = [
        r.set_status(1, "contacted", "call the broker"),
        r.save_research(1, "quick", [FINDING], 2, "Acme"),
        r.save_ratings(1, {"hands_off": RATING}),
        r.mark_gone(1, True),
        r.mark_gone(1, False),
        r.clear_fields(1, ["reason_for_sale"]),
        r.remove(1),
        r.restore(1),
    ]
    assert all(isinstance(m, str) and m for m in msgs)
    sent = [(c.method, c.path, json.loads(c.body or b"{}")) for c in world.opener.calls
            if c.path.startswith("/api/listings/1/") or (c.method == "POST" and c.path == "/api/listings")]
    assert [(m, p) for m, p, _ in sent] == [
        ("POST", "/api/listings"), ("POST", "/api/listings/1/status"),
        ("POST", "/api/listings/1/research"), ("POST", "/api/listings/1/ratings"),
        ("POST", "/api/listings/1/gone"), ("POST", "/api/listings/1/gone"),
        ("POST", "/api/listings/1/clear"), ("POST", "/api/listings/1/remove"),
        ("POST", "/api/listings/1/restore"),
    ]
    bodies = [b for _, _, b in sent]
    assert bodies[0] == {"fields": FIELDS, "quotes": QUOTES, "source_url": URL}
    assert bodies[1] == {"status": "contacted", "note": "call the broker"}
    assert bodies[2] == {"depth": "quick", "findings": [FINDING], "researchers": 2, "brand": "Acme"}
    assert bodies[3] == {"ratings": {"hands_off": RATING}}
    assert bodies[4] == {"gone": True} and bodies[5] == {"gone": False}
    assert bodies[6] == {"fields": ["reason_for_sale"]}
    # the data really changed on the site
    assert world.store.doc["listings"][0]["status"] == "contacted"


def test_writes_return_the_same_messages_as_file_mode(world, tmp_path):
    local = Actions(FileStore(tmp_path / "file"), DEFAULT)
    local.add_listing(FIELDS, QUOTES, URL)
    world.add()
    assert world.remote.set_status(1, "contacted", "n") == local.set_status(1, "contacted", "n")
    assert world.remote.set_status(1, "", "later") == local.set_status(1, "", "later")  # status kept
    assert world.remote.save_ratings(1, {"hands_off": RATING}) == local.save_ratings(1, {"hands_off": RATING})
    assert world.remote.mark_gone(1) == local.mark_gone(1)
    assert world.remote.remove(1) == local.remove(1)
    assert world.remote.restore(1) == local.restore(1)


def test_writes_do_not_save_a_local_copy(world):
    world.add()
    world.remote.set_status(1, "contacted")
    assert not world.backup.exists()


def test_note_is_left_out_when_not_given(world):
    world.add()
    world.remote.set_status(1, "contacted")
    last = world.opener.calls[-1]
    assert json.loads(last.body) == {"status": "contacted"}


# --- reads keep a private backup ---

def test_read_writes_private_backup(world):
    world.add()
    world.remote.show_portfolio()
    path = world.backup / "online-backup.json"
    assert load(path) == world.store.doc
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(world.backup).st_mode) == 0o700
    assert world.opener.calls[-1].path == "/api/export"
    # every read refreshes it
    world.remote.set_status(1, "contacted")
    world.remote.get_memo(1)
    assert load(path)["listings"][0]["status"] == "contacted"
    world.remote.remove(1)
    world.remote.results()
    assert load(path) == world.store.doc


def test_a_bad_portfolio_reply_is_refused_and_keeps_the_old_backup(world):
    world.add()
    world.remote.show_portfolio()
    path = world.backup / "online-backup.json"
    before = path.read_text()
    bad = {"portfolio": {"version": 1, "next_id": "x", "listings": "nope"}}
    _, remote = canned_remote(world.backup.parent, body=bad)
    remote.backup_dir = world.backup
    with pytest.raises(ActionError) as e:
        remote.show_portfolio()
    assert "can't read" in str(e.value)
    assert path.read_text() == before


def test_the_previous_backup_is_kept_when_it_is_replaced(world):
    world.add()
    world.remote.show_portfolio()
    first = load(world.backup / "online-backup.json")
    assert not (world.backup / "online-backup.prev.json").exists()  # nothing to keep yet
    world.remote.set_status(1, "contacted")
    world.remote.show_portfolio()
    prev = world.backup / "online-backup.prev.json"
    assert load(prev) == first
    assert load(world.backup / "online-backup.json")["listings"][0]["status"] == "contacted"
    assert stat.S_IMODE(os.stat(prev).st_mode) == 0o600
    # a read that changes nothing does not push the older copy out
    world.remote.show_portfolio()
    assert load(prev) == first


def test_an_empty_online_copy_does_not_replace_a_backup_that_had_listings(world, capsys):
    world.add()
    world.remote.show_portfolio()
    path = world.backup / "online-backup.json"
    before = path.read_text()
    world.store.doc["listings"] = []  # the site now answers with nothing
    capsys.readouterr()
    world.remote.show_portfolio()
    world.remote.results()  # a second read says nothing more
    assert path.read_text() == before
    assert not (world.backup / "online-backup.prev.json").exists()
    err = capsys.readouterr().err
    assert err.count("online-backup.json") == 1 and "no listings" in err
    # the read itself still answers from what the site sent
    assert "empty" in world.remote.show_portfolio().lower()


def test_an_empty_online_copy_is_saved_when_the_backup_had_none(world):
    world.remote.show_portfolio()
    path = world.backup / "online-backup.json"
    assert load(path)["listings"] == []
    assert not (world.backup / "online-backup.prev.json").exists()


# --- sign in again, offline, unavailable ---

def test_401_says_sign_in_again(world):
    world.add()
    world.keys._keys.clear()  # the key was revoked
    for call in (world.remote.show_portfolio, lambda: world.remote.set_status(1, "contacted"),
                 world.add, lambda: world.remote.get_memo(1), world.remote.results):
        with pytest.raises(ActionError) as e:
            call()
        assert str(e.value) == SIGN_IN_AGAIN == "Sign in again: run `equanta login`."
        assert not e.value.unavailable


def test_network_error_says_not_reachable_and_writes_nothing_local(tmp_path):
    folder = tmp_path / "mac"
    folder.mkdir()
    # a local file with a listing in it: it must never be served instead
    (folder / "portfolio.json").write_text(json.dumps(
        Actions(MemoryStore(), DEFAULT).store.doc))
    for raises in (urllib.error.URLError("no route"), TimeoutError("timed out"),
                   ConnectionResetError("reset"), OSError("boom")):
        _, remote = canned_remote(tmp_path, raises=raises)
        for call in (remote.show_portfolio, remote.results, lambda: remote.get_memo(1)):
            with pytest.raises(ActionError) as e:
                call()
            assert str(e.value) == OFFLINE and e.value.unavailable
        # a write may have reached the site before the network failed
        for call in (lambda: remote.add_listing(FIELDS, QUOTES, URL),
                     lambda: remote.set_status(1, "contacted"), lambda: remote.remove(1),
                     lambda: remote.save_ratings(1, {"hands_off": RATING})):
            with pytest.raises(ActionError) as e:
                call()
            assert str(e.value) == OFFLINE_WRITE and e.value.unavailable
    assert "nothing was saved locally" in OFFLINE and "not reachable" in OFFLINE
    assert OFFLINE_WRITE == OFFLINE + MAYBE_SAVED
    assert "may not have been saved" in OFFLINE_WRITE
    assert sorted(p.name for p in folder.iterdir()) == ["portfolio.json"]


def test_write_timeout_says_it_may_have_been_saved(world):
    world.add()
    world.client.opener = Canned(raises=TimeoutError("timed out"))
    with pytest.raises(ActionError) as e:
        world.remote.remove(1)
    assert str(e.value).endswith("It may not have been saved; check the portfolio before trying again.")
    assert e.value.unavailable
    with pytest.raises(ActionError) as e:
        world.client.post("/api/import", {"portfolio": {}})  # any post is a write
    assert str(e.value) == OFFLINE_WRITE


def test_offline_never_serves_an_old_backup(world):
    world.add()
    world.remote.show_portfolio()
    assert (world.backup / "online-backup.json").exists()
    world.client.opener = Canned(raises=urllib.error.URLError("down"))
    with pytest.raises(ActionError) as e:
        world.remote.show_portfolio()
    assert str(e.value) == OFFLINE


def test_http_client_errors_that_are_not_http_errors_count_as_offline(tmp_path):
    import http.client
    _, remote = canned_remote(tmp_path, raises=http.client.RemoteDisconnected("gone"))
    with pytest.raises(ActionError) as e:
        remote.show_portfolio()
    assert str(e.value) == OFFLINE and e.value.unavailable


def test_500_is_unavailable_with_the_servers_words(tmp_path):
    msg = "Something went wrong on our side. It may not have been saved; check the portfolio before trying again."
    for status in (500, 502, 503):
        _, remote = canned_remote(tmp_path, status=status, body={"error": msg})
        with pytest.raises(ActionError) as e:
            remote.set_status(1, "contacted")
        assert str(e.value) == msg and e.value.unavailable and not e.value.conflict


def test_5xx_without_json_is_still_a_plain_unavailable(tmp_path):
    _, remote = canned_remote(tmp_path, status=502, raw=b"<html>Bad gateway</html>")
    with pytest.raises(ActionError) as e:
        remote.show_portfolio()
    assert e.value.unavailable and "<html>" not in str(e.value) and str(e.value)


def test_409_is_a_conflict(tmp_path):
    _, remote = canned_remote(tmp_path, status=409, body={"error": "The portfolio changed while saving. Try again."})
    with pytest.raises(ActionError) as e:
        remote.remove(1)
    assert e.value.conflict and not e.value.unavailable
    assert str(e.value) == "The portfolio changed while saving. Try again."


def test_other_4xx_shows_the_servers_error(tmp_path):
    _, remote = canned_remote(tmp_path, status=400, body={"error": "findings must be a list."})
    with pytest.raises(ActionError) as e:
        remote.remove(1)
    assert str(e.value) == "findings must be a list."
    assert not e.value.conflict and not e.value.unavailable
    _, remote = canned_remote(tmp_path, status=429, body={"error": "Slow down."})
    with pytest.raises(ActionError, match="Slow down"):
        remote.remove(1)


def test_a_200_that_is_not_the_expected_json_is_unavailable(tmp_path):
    for raw in (b"not json", b"[1]", b'{"message": 5}', b""):
        _, remote = canned_remote(tmp_path, raw=raw)
        with pytest.raises(ActionError) as e:
            remote.remove(1)
        assert e.value.unavailable
    _, remote = canned_remote(tmp_path, body={"id": "1", "message": "ok"})
    with pytest.raises(ActionError) as e:
        remote.add_listing(FIELDS, QUOTES, URL)
    assert e.value.unavailable


def test_server_text_is_cleaned(tmp_path):
    _, remote = canned_remote(tmp_path, status=400, body={"error": "bad\x1b[31m red\x00"})
    with pytest.raises(ActionError) as e:
        remote.remove(1)
    assert "\x1b" not in str(e.value) and "\x00" not in str(e.value)


# --- the key ---

def test_key_never_in_error_text(tmp_path):
    key = new_key()
    cases = [
        dict(status=401, body={"error": f"bad key {key}"}),
        dict(status=400, body={"error": f"you sent {key}"}),
        dict(status=409, body={"error": f"conflict {key}"}),
        dict(status=500, body={"error": f"oops {key}"}),
        dict(raises=urllib.error.URLError(f"cannot reach {key}")),
        dict(raises=OSError(f"Authorization: Bearer {key}")),
        dict(status=200, raw=f"garbage {key}".encode()),
    ]
    for kw in cases:
        _, remote = canned_remote(tmp_path, key=key, **kw)
        for call in (lambda: remote.set_status(1, "contacted"), remote.show_portfolio):
            with pytest.raises(ActionError) as e:
                call()
            assert key not in str(e.value) and key not in repr(e.value)
            assert e.value.__cause__ is None
            assert e.value.__context__ is None or e.value.__suppress_context__


def test_key_is_sent_only_as_a_bearer_header(world):
    world.add()
    for c in world.opener.calls:
        assert c.headers["authorization"] == f"Bearer {world.key}"
        assert world.key not in c.url and world.key.encode() not in c.body


def test_a_key_with_odd_characters_is_refused_before_any_request(tmp_path):
    opener = Canned()
    for bad in ("", "eq_ x", "eq_a\r\nX-Evil: 1", "eq_é"):
        with pytest.raises(ActionError) as e:
            ApiClient(SITE, bad, 5, opener)
        assert str(e.value) == SIGN_IN_AGAIN


def test_client_checks_the_site_address():
    from equanta.connection import ConnectionError_
    for bad in ("http://example.com", "https://example.com/path", "https://user@example.com"):
        with pytest.raises(ConnectionError_):
            ApiClient(bad, new_key(), 5, Canned())
    assert ApiClient("https://equanta.example/", new_key(), 5, Canned()).site == SITE


def test_the_configured_timeout_is_used(world):
    world.add()
    assert {c.timeout for c in world.opener.calls} == {DEFAULT.online.client_timeout_seconds}
    assert world.client.timeout == DEFAULT.online.client_timeout_seconds


def test_get_and_post_return_the_json(world):
    assert world.client.get("/api/listings") == {"listings": [], "disclaimer": world.client.get("/api/listings")["disclaimer"]}
    reply = world.client.post("/api/listings", {"fields": FIELDS, "quotes": QUOTES, "source_url": URL})
    assert reply["id"] == 1 and "message" in reply
    assert world.opener.calls[-1].headers["content-type"] == "application/json"


# --- no redirects, checked against a real loopback server ---

class _Local:
    """A tiny HTTP server on 127.0.0.1 that records what it is sent."""

    def __init__(self, handler):
        self.seen = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append((self.path, self.headers.get("Authorization")))
                handler(self)

            def log_message(self, *a):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_redirects_are_not_followed_and_the_key_goes_nowhere_else(tmp_path):
    elsewhere = _Local(lambda h: (h.send_response(200), h.end_headers(), h.wfile.write(b"{}")))
    start = _Local(lambda h: (h.send_response(302), h.send_header("Location", elsewhere.url + "/api/export"),
                              h.end_headers()))
    try:
        key = new_key()
        client = ApiClient(start.url, key, 5)  # the real opener
        remote = RemoteActions(client, DEFAULT, tmp_path / "mac")
        with pytest.raises(ActionError) as e:
            remote.show_portfolio()
        assert e.value.unavailable and key not in str(e.value)
        assert start.seen == [("/api/export", f"Bearer {key}")]
        assert elsewhere.seen == []
    finally:
        start.close()
        elsewhere.close()


def test_real_opener_sends_bearer_and_reads_json(tmp_path):
    def answer(h):
        body = json.dumps({"listings": []}).encode()
        h.send_response(200)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    srv = _Local(answer)
    try:
        key = new_key()
        assert ApiClient(srv.url, key, 5).get("/api/listings") == {"listings": []}
        assert srv.seen == [("/api/listings", f"Bearer {key}")]
    finally:
        srv.close()


def test_real_opener_connection_refused_is_offline(tmp_path):
    srv = _Local(lambda h: None)
    url = srv.url
    srv.close()  # nothing listens here now
    remote = RemoteActions(ApiClient(url, new_key(), 5), DEFAULT, tmp_path / "mac")
    with pytest.raises(ActionError) as e:
        remote.show_portfolio()
    assert str(e.value) == OFFLINE
