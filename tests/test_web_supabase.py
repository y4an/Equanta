"""Supabase store, keys and usage over PostgREST. Fakes and a local server only."""

import copy
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from equanta import portfolio
from equanta.portfolio import PortfolioError
from equanta.store import ConflictError
from equanta.web.keys import TooManyKeysError, hash_key, new_key
from equanta.web.supabase import (KeyExistsError, Rest, RestError, SupabaseDoNotEmail, SupabaseEarlyAccess, SupabaseKeys, SupabaseStore,
                                  SupabaseUsage)

SERVICE_KEY = "service-key-SECRET-123"
SCHEMA = Path(__file__).resolve().parent.parent / "src" / "equanta" / "web" / "schema.sql"


class FakeRest:
    """In-memory stand-in for the PostgREST calls the three classes make."""

    PRIMARY = {"portfolios": ("user_id",), "api_keys": ("key_hash",), "usage": ("user_id", "month"),
               "early_access": ("email",), "connect_used": ("pair",), "do_not_email": ("unsub_key",),
               "site_counters": ("day", "kind")}

    def __init__(self):
        self.tables = {name: [] for name in self.PRIMARY}
        self.calls = []
        self.max_rows = None  # the database's own cap on rows per reply, when set

    @staticmethod
    def _match(row, query):
        for col, cond in query.items():
            if col in ("select", "limit", "order", "offset", "on_conflict"):
                continue
            op, _, val = cond.partition(".")
            if op == "eq" and str(row.get(col)) != val:
                return False
            if op == "is" and val == "null" and row.get(col) is not None:
                return False
            if op == "lt" and not str(row.get(col)) < val:
                return False
            if op == "gte" and not str(row.get(col)) >= val:
                return False
            if op == "like" and not str(row.get(col)).startswith(val.rstrip("*")):
                return False
        return True

    def request(self, method, table, query, body=None, prefer=None):
        self.calls.append((method, table, dict(query), copy.deepcopy(body), prefer))
        if table == "rpc/bump_usage":
            key = {"user_id": body["p_user"], "month": body["p_month"]}
            rows = self.tables["usage"]
            hit = [r for r in rows if self._match(r, {k: f"eq.{v}" for k, v in key.items()})]
            if hit:
                hit[0]["screens"] += 1
                return [hit[0]["screens"]]
            rows.append({**key, "screens": 1})
            return [1]
        if table == "rpc/add_key":  # like the SQL function: add the key unless the user is at the limit
            rows = self.tables["api_keys"]
            live = [r for r in rows if r["user_id"] == body["p_user"] and r.get("revoked_at") is None]
            if len(live) >= body["p_max"]:
                return [False]
            if any(r["key_hash"] == body["p_hash"] for r in rows):
                raise ConflictError("duplicate")
            rows.append({"key_hash": body["p_hash"], "user_id": body["p_user"], "label": body["p_label"]})
            return [True]
        if table == "rpc/bump_counter":  # like the SQL function: add one, and drop rows older than p_oldest
            rows = self.tables["site_counters"]
            hit = [r for r in rows if (r["day"], r["kind"]) == (body["p_day"], body["p_kind"])]
            if hit:
                hit[0]["count"] += 1
            else:
                rows.append({"day": body["p_day"], "kind": body["p_kind"], "count": 1})
                self.tables["site_counters"] = [r for r in rows if r["day"] >= body["p_oldest"]]
            return []
        rows = self.tables[table]
        if method == "GET":
            hit = [copy.deepcopy(r) for r in rows if self._match(r, query)]
            if "order" in query:  # "col.asc,col.asc"
                for col in reversed([o.split(".")[0] for o in query["order"].split(",")]):
                    hit.sort(key=lambda r: r.get(col) or "")
            start = int(query.get("offset", 0))
            end = start + int(query["limit"]) if "limit" in query else None
            if self.max_rows is not None:
                end = start + self.max_rows if end is None else min(end, start + self.max_rows)
            return hit[start:end]
        if method == "POST":
            pk = self.PRIMARY[table]
            if any(all(r[c] == body[c] for c in pk) for r in rows):
                if prefer and "ignore-duplicates" in prefer:  # on conflict do nothing: no row comes back
                    return []
                raise ConflictError("duplicate")
            rows.append(copy.deepcopy(body))
            return [copy.deepcopy(body)] if "return=representation" in (prefer or "") else []
        if method == "PATCH":
            hit = [r for r in rows if self._match(r, query)]
            for r in hit:
                r.update(copy.deepcopy(body))
            return [copy.deepcopy(r) for r in hit] if prefer == "return=representation" else []
        if method == "DELETE":
            hit = [r for r in rows if self._match(r, query)]
            self.tables[table] = [r for r in rows if r not in hit]
            if "select" in query:  # like PostgREST, only the columns asked for come back
                hit = [{c: r[c] for c in query["select"].split(",")} for r in hit]
            return [copy.deepcopy(r) for r in hit] if prefer == "return=representation" else []
        raise AssertionError(method)


def _add(data, name):
    portfolio.add(data, {"name": name})


def _names(store):
    return [e["fields"]["name"] for e in store.read()["listings"]]


def test_store_first_save_inserts():
    rest = FakeRest()
    store = SupabaseStore(rest, "alice")
    assert store.label == "online"
    assert store.read() == portfolio.empty()
    with store.change() as data:
        _add(data, "Cafe")
    assert _names(store) == ["Cafe"]
    (row,) = rest.tables["portfolios"]
    assert (row["user_id"], row["version"]) == ("alice", 1)
    post = [c for c in rest.calls if c[0] == "POST"]
    assert len(post) == 1 and post[0][4] == "return=representation"


def test_store_update_bumps_version():
    rest = FakeRest()
    store = SupabaseStore(rest, "alice")
    for name in ("A", "B"):
        with store.change() as data:
            _add(data, name)
    assert _names(store) == ["A", "B"]
    assert rest.tables["portfolios"][0]["version"] == 2
    patch = [c for c in rest.calls if c[0] == "PATCH"]
    assert patch[0][2]["user_id"] == "eq.alice" and patch[0][2]["version"] == "eq.1"
    assert patch[0][4] == "return=representation"


def test_store_no_edit_saves_nothing():
    rest = FakeRest()
    store = SupabaseStore(rest, "alice")
    with store.change():
        pass
    with store.change() as data:
        _add(data, "A")
    rest.calls.clear()
    with store.change() as data:
        data["listings"][0]
    assert [c[0] for c in rest.calls] == ["GET"]


def test_store_exception_saves_nothing():
    rest = FakeRest()
    store = SupabaseStore(rest, "alice")
    with pytest.raises(RuntimeError):
        with store.change() as data:
            _add(data, "A")
            raise RuntimeError("boom")
    assert rest.tables["portfolios"] == []


def test_store_conflict_on_stale_version():
    rest = FakeRest()
    one, two = SupabaseStore(rest, "alice"), SupabaseStore(rest, "alice")
    # with a row already saved
    with one.change() as data:
        _add(data, "Base")
    with pytest.raises(ConflictError, match="changed while saving"):
        with one.change() as a:
            _add(a, "A")
            with two.change() as b:
                _add(b, "B")
    assert _names(one) == ["Base", "B"]
    # first save race: both see no row
    rest2 = FakeRest()
    one, two = SupabaseStore(rest2, "bob"), SupabaseStore(rest2, "bob")
    with pytest.raises(ConflictError):
        with one.change() as a:
            _add(a, "A")
            with two.change() as b:
                _add(b, "B")
    assert _names(one) == ["B"]


def test_store_users_are_separate():
    rest = FakeRest()
    alice, bob = SupabaseStore(rest, "alice"), SupabaseStore(rest, "bob")
    with alice.change() as data:
        _add(data, "Alice cafe")
    assert _names(bob) == []
    with bob.change() as data:
        _add(data, "Bob shop")
    assert _names(alice) == ["Alice cafe"]
    assert all(c[2].get("user_id") == "eq.alice" for c in rest.calls if c[0] == "PATCH")


def test_store_rejects_bad_doc():
    rest = FakeRest()
    store = SupabaseStore(rest, "alice")
    with pytest.raises(PortfolioError):
        with store.change() as data:
            data["listings"] = "nonsense"
    assert rest.tables["portfolios"] == [] and not [c for c in rest.calls if c[0] != "GET"]
    # a bad doc already in the database is refused on read
    rest.tables["portfolios"].append({"user_id": "alice", "doc": {"version": 1}, "version": 1})
    with pytest.raises(PortfolioError):
        store.read()


def test_keys_and_usage_round_trip():
    rest = FakeRest()
    keys, usage = SupabaseKeys(rest), SupabaseUsage(rest)
    key = new_key()
    keys.add("alice", hash_key(key), "laptop")
    assert keys.user_for(hash_key(key)) == "alice"
    assert keys.user_for(hash_key("eq_other")) is None
    assert key not in json.dumps(rest.tables)
    with pytest.raises(KeyExistsError):
        keys.add("mallory", hash_key(key), "stolen")
    assert keys.user_for(hash_key(key)) == "alice"
    assert keys.revoke("alice", hash_key(key)) is True
    assert keys.user_for(hash_key(key)) is None
    assert keys.revoke("alice", hash_key(key)) is False

    assert usage.count("alice", "2026-11") == 0
    assert [usage.bump("alice", "2026-11") for _ in range(3)] == [1, 2, 3]
    assert usage.count("alice", "2026-11") == 3
    assert usage.count("alice", "2026-12") == 0 and usage.count("bob", "2026-11") == 0
    assert usage.bump("bob", "2026-11") == 1


def test_bob_cannot_revoke_alices_key():
    rest = FakeRest()
    keys = SupabaseKeys(rest)
    keys.add("alice", "h1", "laptop")
    assert keys.revoke("bob", "h1") is False
    assert keys.user_for("h1") == "alice"
    patch = [c for c in rest.calls if c[0] == "PATCH"]
    assert patch[0][2]["user_id"] == "eq.bob" and patch[0][2]["key_hash"] == "eq.h1"


# --- the real HTTP client against a local server ---


class _Server:
    def __init__(self, status=200, body=b"[]"):
        self.status, self.body, self.seen = status, body, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _go(self):
                length = int(self.headers.get("Content-Length") or 0)
                seen = {k.lower(): v for k, v in self.headers.items()}
                outer.seen.append((self.command, self.path, seen, self.rfile.read(length)))
                body = outer.body(self.command) if callable(outer.body) else outer.body  # a callable answers per method
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = do_DELETE = _go

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    made = []

    def make(**kw):
        s = _Server(**kw)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def test_rest_sends_headers_and_query(server):
    srv = server(body=b'[{"doc": 1}]')
    rest = Rest(srv.url + "/", SERVICE_KEY, 5)
    out = rest.request("PATCH", "portfolios", {"user_id": "eq.a b&c", "version": "eq.3"},
                       body={"doc": {"x": 1}}, prefer="return=representation")
    assert out == [{"doc": 1}]
    method, path, headers, body = srv.seen[0]
    assert method == "PATCH"
    assert path == "/rest/v1/portfolios?user_id=eq.a+b%26c&version=eq.3"
    assert headers["apikey"] == SERVICE_KEY
    assert headers["authorization"] == f"Bearer {SERVICE_KEY}"
    assert headers["prefer"] == "return=representation"
    assert headers["content-type"] == "application/json"
    assert json.loads(body) == {"doc": {"x": 1}}


def test_rest_no_body_no_prefer(server):
    srv = server()
    Rest(srv.url, SERVICE_KEY, 5).request("GET", "usage", {})
    method, path, headers, body = srv.seen[0]
    assert path == "/rest/v1/usage" and body == b"" and "prefer" not in headers


def test_rest_rpc_scalar_is_wrapped_in_a_list(server):
    srv = server(body=b"7")
    out = Rest(srv.url, SERVICE_KEY, 5).request("POST", "rpc/bump_usage", {}, body={"p_user": "a", "p_month": "m"})
    assert out == [7]
    assert srv.seen[0][1] == "/rest/v1/rpc/bump_usage"


def test_rest_empty_reply_is_an_empty_list(server):
    srv = server(status=201, body=b"")
    assert Rest(srv.url, SERVICE_KEY, 5).request("POST", "api_keys", {}, body={"a": 1}) == []


def test_rest_409_is_conflict(server):
    srv = server(status=409, body=b'{"code": "23505", "message": "duplicate key"}')
    with pytest.raises(ConflictError):
        Rest(srv.url, SERVICE_KEY, 5).request("POST", "portfolios", {}, body={"a": 1})


def test_rest_error_is_a_portfolio_error_with_a_plain_message():
    err = RestError(503)
    assert isinstance(err, PortfolioError) and not isinstance(err, ConflictError)
    assert str(err) == "Can't reach the online portfolio right now (status 503)"
    assert str(RestError(None, reason="URLError")) == "Can't reach the online portfolio right now (URLError)"


def test_adding_a_repeated_key_is_a_key_error(server):
    srv = server(status=409, body=b'{"code": "23505"}')
    keys = SupabaseKeys(Rest(srv.url, SERVICE_KEY, 5))
    with pytest.raises(KeyExistsError, match="That key already exists.") as e:
        keys.add("alice", "h1", "laptop")
    assert isinstance(e.value, PortfolioError) and not isinstance(e.value, ConflictError)
    assert str(e.value) == "That key already exists."
    assert e.value.__suppress_context__


def test_rest_error_has_status_and_code_only(server):
    srv = server(status=400, body=b'{"code": "PGRST100", "message": "secret detail eq.alice"}')
    with pytest.raises(RestError) as e:
        Rest(srv.url, SERVICE_KEY, 5).request("GET", "portfolios", {"user_id": "eq.alice"})
    text = str(e.value)
    assert "400" in text and "PGRST100" in text
    assert (e.value.status, e.value.code) == (400, "PGRST100")
    assert "secret detail" not in text


def test_rest_error_without_json_body(server):
    srv = server(status=502, body=b"<html>bad gateway</html>")
    with pytest.raises(RestError) as e:
        Rest(srv.url, SERVICE_KEY, 5).request("GET", "portfolios", {})
    assert e.value.status == 502 and e.value.code is None and "502" in str(e.value)


def test_rest_error_hides_key(server):
    srv = server(status=401, body=SERVICE_KEY.encode())
    with pytest.raises(RestError) as e:
        Rest(srv.url, SERVICE_KEY, 5).request("GET", "portfolios", {"user_id": "eq.alice"})
    shown = str(e.value) + repr(e.value)
    assert SERVICE_KEY not in shown and "alice" not in shown and "127.0.0.1" not in shown


def test_rest_unreachable_hides_key_and_url():
    # nothing listens on this port
    probe = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = probe.server_port
    probe.server_close()
    with pytest.raises(RestError) as e:
        Rest(f"http://127.0.0.1:{port}", SERVICE_KEY, 1).request("GET", "portfolios", {"user_id": "eq.alice"})
    shown = str(e.value) + repr(e.value)
    assert SERVICE_KEY not in shown and "alice" not in shown and "127.0.0.1" not in shown
    assert e.value.__suppress_context__ and e.value.__cause__ is None


def test_rest_timeout_is_a_rest_error():
    import socket
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)  # accepts connections but never answers
    try:
        with pytest.raises(RestError):
            Rest(f"http://127.0.0.1:{sock.getsockname()[1]}", SERVICE_KEY, 0.2).request("GET", "usage", {})
    finally:
        sock.close()


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x", "", "example.com"])
def test_rest_refuses_non_http_urls(url):
    with pytest.raises(ValueError):
        Rest(url, SERVICE_KEY, 5)


@pytest.mark.parametrize("url", ["http://example.com", "http://127.0.0.1.evil.com", "http://evil.com/localhost"])
def test_rest_refuses_plain_http_off_localhost(url):
    with pytest.raises(ValueError, match="https"):
        Rest(url, SERVICE_KEY, 5)


@pytest.mark.parametrize("url", ["https://abc.supabase.co", "http://localhost:54321", "http://127.0.0.1:1"])
def test_rest_accepts_https_and_local_http(url):
    Rest(url, SERVICE_KEY, 5)


def test_rest_does_not_follow_redirects(server):
    target = server()
    srv = server(status=307)
    srv.location = target.url + "/stolen"
    # a handler that sends the redirect header: reuse the server with a custom reply
    original = srv.httpd.RequestHandlerClass
    orig_send = original.send_response

    def send_with_location(handler, code, message=None):
        orig_send(handler, code, message)
        handler.send_header("Location", srv.location)

    original.send_response = send_with_location
    with pytest.raises(RestError) as e:
        Rest(srv.url, SERVICE_KEY, 5).request("GET", "portfolios", {})
    assert e.value.status == 307
    assert len(srv.seen) == 1 and target.seen == []


def test_rest_http_client_errors_are_rest_errors(server):
    # a reply that is not HTTP at all raises http.client.BadStatusLine
    import socket
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)

    def junk():
        conn, _ = sock.accept()
        conn.recv(4096)
        conn.sendall(b"garbage\r\n\r\n")
        conn.close()

    threading.Thread(target=junk, daemon=True).start()
    try:
        with pytest.raises(RestError) as e:
            Rest(f"http://127.0.0.1:{sock.getsockname()[1]}", SERVICE_KEY, 2).request("GET", "usage", {})
    finally:
        sock.close()
    assert e.value.status is None and "BadStatusLine" in str(e.value)
    assert "garbage" not in str(e.value)


@pytest.mark.parametrize("code", ["x" * 21, "has space", "a-b", "<script>", "", "PGRST1\nX", 5])
def test_rest_odd_error_codes_are_dropped(server, code):
    srv = server(status=400, body=json.dumps({"code": code}).encode())
    with pytest.raises(RestError) as e:
        Rest(srv.url, SERVICE_KEY, 5).request("GET", "usage", {})
    assert e.value.code is None and str(e.value) == "Can't reach the online portfolio right now (status 400)"


@pytest.mark.parametrize("code", ["23505", "PGRST116", "P0001"])
def test_rest_normal_error_codes_are_kept(server, code):
    srv = server(status=400, body=json.dumps({"code": code}).encode())
    with pytest.raises(RestError) as e:
        Rest(srv.url, SERVICE_KEY, 5).request("GET", "usage", {})
    assert e.value.code == code


@pytest.mark.parametrize("uid", ["x,user_id.eq.y", "a)", "in.(a,b)", "a%26b=c", "a&user_id=eq.b", "a b#c"])
def test_odd_ids_stay_inside_one_filter(server, uid):
    from urllib.parse import parse_qs, urlsplit
    srv = server()
    rest = Rest(srv.url, SERVICE_KEY, 5)
    SupabaseStore(rest, uid).read()
    SupabaseKeys(rest).revoke(uid, "h1")
    SupabaseUsage(rest).count(uid, "2026-11")
    assert len(srv.seen) == 3
    for _, path, _, _ in srv.seen:
        query = parse_qs(urlsplit(path).query, keep_blank_values=True)
        assert query["user_id"] == ["eq." + uid]


def test_store_through_the_real_client(server):
    # reads find no row; the save then meets a 409 from the database
    srv = server(status=200, body=b"[]")
    store = SupabaseStore(Rest(srv.url, SERVICE_KEY, 5), "alice")
    with pytest.raises(ConflictError):
        with store.change() as data:
            _add(data, "A")
            srv.status, srv.body = 409, b'{"code": "23505"}'
    assert [c[0] for c in srv.seen] == ["GET", "POST"]


# --- the schema ---


def _schema():
    return re.sub(r"--.*", "", SCHEMA.read_text())


def test_schema_locks_tables():
    sql = _schema().lower()
    tables = re.findall(r"create table (?:if not exists )?(?:public\.)?(\w+)", sql)
    assert sorted(tables) == ["api_keys", "connect_used", "digest_prefs", "digest_sent", "do_not_email",
                              "early_access", "portfolios", "site_counters", "usage"]
    for t in tables:
        assert re.search(rf"alter table (?:public\.)?{t} enable row level security", sql), t
    assert "create policy" not in sql
    assert not re.search(r"grant\b[^;]*\bto\b[^;]*\b(anon|authenticated|public)\b", sql)
    revoked = re.search(r"revoke all on table ([^;]*?) from [^;]*anon[^;]*authenticated", sql)
    assert revoked
    assert {t.strip() for t in revoked.group(1).split(",")} == set(tables)
    assert re.search(
        r"alter default privileges in schema public revoke all on tables from [^;]*anon[^;]*authenticated", sql)
    assert re.search(r"revoke all on function (?:public\.)?bump_usage\(text, text\) from [^;]*anon[^;]*authenticated", sql)


def test_schema_columns_and_atomic_bump():
    sql = re.sub(r"[ \t]+", " ", _schema().lower())
    assert re.search(r"key_hash\s+text primary key", sql)
    assert re.search(r"user_id text primary key,\s*doc jsonb not null,\s*version int not null", sql)
    assert re.search(r"primary key \(user_id, month\)", sql)
    assert "revoked_at timestamptz" in sql
    fn = sql[sql.index("create or replace function"):]
    assert "p_user text, p_month text" in fn and "returns int" in fn
    assert "set search_path = public" in fn
    assert "insert into" in fn and "on conflict (user_id, month) do update" in fn
    assert "screens = usage.screens + 1" in fn and "returning screens" in fn


def test_keys_list_and_revoke_by_id():
    rest = FakeRest()
    keys = SupabaseKeys(rest)
    a, b = new_key(), new_key()
    keys.add("alice", hash_key(a), "laptop")
    keys.add("bob", hash_key(b), "phone")
    # the database fills created_at; the fake does it by hand
    rest.tables["api_keys"][0]["created_at"] = "2026-11-20T09:30:00+00:00"
    assert keys.list("alice") == [(hash_key(a)[:16], "laptop", "2026-11-20")]
    get = [c for c in rest.calls if c[0] == "GET"][-1]
    assert get[2]["user_id"] == "eq.alice" and get[2]["revoked_at"] == "is.null"
    assert keys.revoke_id("bob", hash_key(a)[:16]) is False
    assert keys.user_for(hash_key(a)) == "alice"
    assert keys.revoke_id("alice", hash_key(a)[:16]) is True
    assert keys.user_for(hash_key(a)) is None
    assert keys.list("alice") == []
    assert keys.revoke_id("alice", hash_key(a)[:16]) is False


@pytest.mark.parametrize("bad", ["", "abc", "*", "0" * 15, "G" * 16, "0" * 16 + "*", "a*"])
def test_keys_revoke_by_id_sends_nothing_for_odd_ids(bad):
    rest = FakeRest()
    keys = SupabaseKeys(rest)
    assert keys.revoke_id("alice", bad) is False
    assert rest.calls == []


def test_keys_list_copes_with_a_missing_label_and_date():
    rest = FakeRest()
    rest.tables["api_keys"].append({"key_hash": "ab" * 32, "user_id": "alice", "label": None, "created_at": None})
    assert SupabaseKeys(rest).list("alice") == [("ab" * 8, "", "")]


def test_keys_add_with_a_limit_is_one_database_call():
    rest = FakeRest()
    keys = SupabaseKeys(rest)
    for i in range(2):
        keys.add("alice", hash_key(f"eq_k{i}"), f"k{i}", limit=2)
    with pytest.raises(TooManyKeysError):
        keys.add("alice", hash_key("eq_over"), "over", limit=2)
    assert len(keys.list("alice")) == 2
    posts = [c for c in rest.calls if c[0] == "POST"]
    assert {c[1] for c in posts} == {"rpc/add_key"}  # never a separate count and insert
    assert posts[0][3] == {"p_user": "alice", "p_hash": hash_key("eq_k0"), "p_label": "k0", "p_max": 2}
    with pytest.raises(KeyExistsError):
        keys.add("alice", hash_key("eq_k1"), "again", limit=5)  # the same key again


class _NoAddKeyRest(FakeRest):
    """Like FakeRest, but the add_key function is missing (or fails some other way) in the database."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def request(self, method, table, query, body=None, prefer=None):
        if table == "rpc/add_key":
            self.calls.append((method, table, dict(query), copy.deepcopy(body), prefer))
            raise self.error
        return super().request(method, table, query, body, prefer)


def _missing():
    return RestError(404, "PGRST202")


def test_keys_add_falls_back_when_the_function_is_missing(caplog, monkeypatch):
    monkeypatch.setattr("equanta.web.supabase._ADD_KEY_MISSING_LOGGED", False)
    rest = _NoAddKeyRest(_missing())
    keys = SupabaseKeys(rest)
    with caplog.at_level("WARNING"):
        for i in range(2):
            keys.add("alice", hash_key(f"eq_k{i}"), f"k{i}", limit=3)
        keys.add("alice", hash_key("eq_k2"), "k2", limit=3)
    assert len(keys.list("alice")) == 3
    inserts = [c for c in rest.calls if c[0] == "POST" and c[1] == "api_keys"]
    assert len(inserts) == 3
    assert inserts[0][3] == {"key_hash": hash_key("eq_k0"), "user_id": "alice", "label": "k0"}
    logged = [r for r in caplog.records if "add_key" in r.getMessage()]
    assert len(logged) == 1  # said once, not on every key
    assert "eq_k" not in caplog.text and hash_key("eq_k0") not in caplog.text


def test_keys_add_fallback_refuses_at_the_cap():
    rest = _NoAddKeyRest(_missing())
    keys = SupabaseKeys(rest)
    for i in range(2):
        keys.add("alice", hash_key(f"eq_k{i}"), f"k{i}", limit=2)
    with pytest.raises(TooManyKeysError):
        keys.add("alice", hash_key("eq_over"), "over", limit=2)
    assert len(keys.list("alice")) == 2
    keys.revoke_id("alice", hash_key("eq_k0")[:16])  # a revoked key frees a place
    keys.add("alice", hash_key("eq_new"), "new", limit=2)
    keys.add("bob", hash_key("eq_bob"), "bob", limit=1)  # another user's keys don't count
    with pytest.raises(KeyExistsError):
        keys.add("bob2", hash_key("eq_bob"), "again", limit=5)


@pytest.mark.parametrize("error", [
    RestError(500, "PGRST202"), RestError(404, "PGRST301"), RestError(404), RestError(401, "PGRST301"),
    RestError(503), RestError(None, reason="URLError"),
])
def test_keys_add_does_not_fall_back_on_other_errors(error):
    rest = _NoAddKeyRest(error)
    keys = SupabaseKeys(rest)
    with pytest.raises(RestError) as e:
        keys.add("alice", hash_key("eq_k0"), "k0", limit=2)
    assert e.value is error
    assert rest.tables["api_keys"] == []
    assert [c[1] for c in rest.calls] == ["rpc/add_key"]  # no count, no insert


def test_keys_add_fallback_error_on_insert_still_raises():
    class Failing(_NoAddKeyRest):
        def request(self, method, table, query, body=None, prefer=None):
            if table == "api_keys" and method == "POST":
                raise RestError(500)
            return super().request(method, table, query, body, prefer)

    with pytest.raises(RestError):
        SupabaseKeys(Failing(_missing())).add("alice", hash_key("eq_k0"), "k0", limit=2)


def test_schema_add_key_counts_and_inserts_under_one_lock():
    sql = re.sub(r"[ \t]+", " ", _schema().lower())
    fn = sql[sql.index("function add_key"):]
    assert "p_user text, p_hash text, p_label text, p_max int" in fn and "returns boolean" in fn
    assert "pg_advisory_xact_lock" in fn  # one add per user at a time
    assert fn.index("pg_advisory_xact_lock") < fn.index("count(*)") < fn.index("insert into public.api_keys")
    assert "revoked_at is null" in fn
    assert re.search(r"revoke all on function (?:public\.)?add_key\(text, text, text, int\) from [^;]*anon[^;]*authenticated", sql)


def test_schema_keeps_created_at_on_keys():
    sql = SCHEMA.read_text()
    assert "created_at timestamptz default now()" in sql


# --- early access ---

K1, K2 = "1" * 64, "2" * 64  # unsubscribe keys


def test_early_access_add_is_insert_on_conflict_do_nothing():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 100, 1000)
    assert ea.add("a@x.com", "2026-11-29T10:00:00+00:00", K1) is True
    assert ea.add("a@x.com", "2026-11-29T11:00:00+00:00", K2) is False  # already there: not an error
    assert rest.tables["early_access"] == [
        {"email": "a@x.com", "requested_at": "2026-11-29T10:00:00+00:00", "unsub_key": K1}]  # the first key stays
    method, table, query, body, prefer = [c for c in rest.calls if c[0] == "POST"][0]
    assert (method, table, query) == ("POST", "early_access", {"on_conflict": "email"})
    assert body == {"email": "a@x.com", "requested_at": "2026-11-29T10:00:00+00:00", "unsub_key": K1}
    assert prefer == "resolution=ignore-duplicates,return=representation"


def test_early_access_all_is_oldest_first_and_reads_every_page():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 2, 1000)
    rows = [("e@x.com", "2026-11-29T05:00:00+00:00"), ("b@x.com", "2026-11-29T02:00:00+00:00"),
            ("a@x.com", "2026-11-29T01:00:00+00:00"), ("d@x.com", "2026-11-29T04:00:00+00:00"),
            ("c@x.com", "2026-11-29T03:00:00+00:00")]
    for email, when in rows:
        ea.add(email, when, K1)
    rest.calls.clear()
    assert [e for e, _ in ea.all()] == ["a@x.com", "b@x.com", "c@x.com", "d@x.com", "e@x.com"]
    gets = [c[2] for c in rest.calls]
    assert [(g["limit"], g["offset"]) for g in gets] == [("2", "0"), ("2", "2"), ("2", "4"), ("2", "5")]
    assert all(g["select"] == "email,requested_at" for g in gets)


def test_early_access_all_reads_on_until_an_empty_page():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 2, 1000)
    ea.add("a@x.com", "1", K1)
    ea.add("b@x.com", "2", K2)
    rest.calls.clear()
    assert len(ea.all()) == 2 and len(rest.calls) == 2  # the empty page is what ends it


def test_early_access_all_is_whole_when_the_database_cap_is_below_the_page_size():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 100, 1000)
    for i in range(7):
        ea.add(f"p{i}@x.com", f"2026-11-29T00:00:0{i}+00:00", K1)
    rest.max_rows = 3  # the database answers with at most 3 rows, whatever limit was asked
    assert [e for e, _ in ea.all()] == [f"p{i}@x.com" for i in range(7)]


def test_early_access_all_gives_up_if_the_database_ignores_the_offset():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 2, 1000)
    rest.request = lambda *a, **k: [{"email": "a@x.com", "requested_at": "1"}]  # the same row every time
    with pytest.raises(RestError):
        ea.all()


def test_early_access_add_is_refused_once_the_list_is_full():
    from equanta.web.early_access import EarlyAccessFull
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 2)
    assert ea.add("a@x.com", "1", K1) and ea.add("b@x.com", "2", K2)
    rest.calls.clear()
    with pytest.raises(EarlyAccessFull):
        ea.add("c@x.com", "3", K1)
    assert [c[0] for c in rest.calls] == ["GET", "GET"]  # the check, then "is it already stored?": nothing written
    method, table, query, _, _ = rest.calls[0]
    assert table == "early_access" and query["limit"] == "1" and query["offset"] == "1"  # is there a row 2?
    assert rest.calls[1][2]["email"] == "eq.c@x.com"
    assert len(rest.tables["early_access"]) == 2


def test_a_stored_email_is_not_a_new_row_so_a_full_list_still_gives_a_keyless_row_its_key():
    rest = FakeRest()
    rest.tables["early_access"] += [{"email": "a@x.com", "requested_at": "1", "unsub_key": None},
                                    {"email": "b@x.com", "requested_at": "2", "unsub_key": K2}]
    ea = SupabaseEarlyAccess(rest, 10, 2)  # full
    assert ea.add("a@x.com", "3", K1) is False  # not refused, not added
    assert [r["unsub_key"] for r in rest.tables["early_access"]] == [K1, K2]
    assert not [c for c in rest.calls if c[0] == "POST"]


def test_a_full_list_leaves_a_stored_key_alone_on_a_repeat():
    rest = FakeRest()
    rest.tables["early_access"] += [{"email": "a@x.com", "requested_at": "1", "unsub_key": K2},
                                    {"email": "b@x.com", "requested_at": "2", "unsub_key": K2}]
    ea = SupabaseEarlyAccess(rest, 10, 2)
    assert ea.add("a@x.com", "3", K1) is False
    assert rest.tables["early_access"][0]["unsub_key"] == K2
    assert not [c for c in rest.calls if c[0] == "PATCH"]


def test_early_access_below_the_cap_is_added():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 3)
    assert [ea.add(f"p{i}@x.com", "t", K1) for i in range(3)] == [True, True, True]


def test_early_access_empty_and_missing_time():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 1000)
    assert ea.all() == []
    rest.tables["early_access"].append({"email": "a@x.com", "requested_at": None})
    assert ea.all() == [("a@x.com", "")]


def test_early_access_errors_carry_no_email(server):
    srv = server(status=500, body=b'{"code": "XX000", "message": "a@x.com broke"}')
    ea = SupabaseEarlyAccess(Rest(srv.url, SERVICE_KEY, 5), 10, 1000)
    with pytest.raises(RestError) as e:
        ea.add("a@x.com", "t", K1)
    assert "a@x.com" not in str(e.value) and SERVICE_KEY not in str(e.value)


def test_early_access_over_the_real_client(server):
    row = b'[{"email": "a@x.com", "requested_at": "t", "unsub_key": "k"}]'
    srv = server(body=lambda method: b"[]" if method == "GET" else row)  # not full; the insert returns its row
    ea = SupabaseEarlyAccess(Rest(srv.url, SERVICE_KEY, 5), 10, 1000)
    assert ea.add("a@x.com", "t", K1) is True
    assert srv.seen[0][0] == "GET" and "offset=999" in srv.seen[0][1]
    method, path, headers, body = srv.seen[1]
    assert (method, path) == ("POST", "/rest/v1/early_access?on_conflict=email")
    assert headers["prefer"] == "resolution=ignore-duplicates,return=representation"
    assert headers["authorization"] == f"Bearer {SERVICE_KEY}"
    assert json.loads(body) == {"email": "a@x.com", "requested_at": "t", "unsub_key": K1}
    srv.body = b"[]"  # a repeat: nothing comes back
    assert ea.add("a@x.com", "t", K1) is False


def test_schema_has_the_early_access_table_locked():
    sql = re.sub(r"[ \t]+", " ", _schema().lower())
    assert re.search(r"create table if not exists early_access \(\s*email text primary key,", sql)
    assert "requested_at timestamptz not null default now()" in sql
    assert "alter table early_access enable row level security" in sql


def test_schema_caps_the_email_length_and_upgrades_an_existing_table():
    from conftest import DEFAULT
    sql = re.sub(r"[ \t]+", " ", _schema().lower())
    cap = DEFAULT.site.early_access_email_max_chars
    assert f"constraint early_access_email_length check (length(email) <= {cap})" in sql
    # for a table made by the first version of this file
    assert "alter table early_access alter column requested_at set default now()" in sql
    assert "update early_access set requested_at = now() where requested_at is null" in sql
    assert "alter table early_access alter column requested_at set not null" in sql
    assert "alter table early_access drop constraint if exists early_access_email_length" in sql
    assert f"alter table early_access add constraint early_access_email_length check (length(email) <= {cap})" in sql


def test_early_access_repeat_gives_a_keyless_row_its_key():
    rest = FakeRest()
    rest.tables["early_access"].append({"email": "a@x.com", "requested_at": "1", "unsub_key": None})
    ea = SupabaseEarlyAccess(rest, 10, 1000)
    assert ea.add("a@x.com", "2", K1) is False
    assert rest.tables["early_access"][0]["unsub_key"] == K1
    patch = [c for c in rest.calls if c[0] == "PATCH"][0]
    assert patch[2] == {"email": "eq.a@x.com", "unsub_key": "is.null"} and patch[3] == {"unsub_key": K1}


def test_early_access_repeat_never_replaces_a_key():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 1000)
    ea.add("a@x.com", "1", K1)
    ea.add("a@x.com", "2", K2)
    assert rest.tables["early_access"][0]["unsub_key"] == K1


def test_early_access_remove_key_deletes_the_row_by_key():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 1000)
    ea.add("a@x.com", "1", K1)
    ea.add("b@x.com", "2", K2)
    rest.calls.clear()
    assert ea.remove_key(K1) is True
    # only the key comes back, so the deleted row's email is never read
    assert rest.calls == [("DELETE", "early_access", {"unsub_key": f"eq.{K1}", "select": "unsub_key"}, None,
                           "return=representation")]
    assert [r["email"] for r in rest.tables["early_access"]] == ["b@x.com"]
    assert ea.remove_key(K1) is False  # used already: no row comes back


@pytest.mark.parametrize("bad", ["", "abc", K1 + "0", "*", K1[:-1] + ")", "is.null", "A" * 64])
def test_early_access_remove_key_sends_nothing_for_a_malformed_key(bad):
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 1000)
    assert ea.remove_key(bad) is False
    assert rest.calls == []


def test_early_access_recipients_are_email_and_key_oldest_first():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 2, 1000)
    ea.add("b@x.com", "2026-11-29T02:00:00+00:00", K2)
    ea.add("a@x.com", "2026-11-29T01:00:00+00:00", K1)
    rest.tables["early_access"].append({"email": "c@x.com", "requested_at": "2026-11-29T03:00:00+00:00",
                                        "unsub_key": None})
    rest.calls.clear()
    assert ea.recipients() == [("a@x.com", K1), ("b@x.com", K2), ("c@x.com", "")]
    assert all(c[2]["select"] == "email,unsub_key" for c in rest.calls)


def test_early_access_remove_over_the_real_client(server):
    srv = server(body=b'[{"unsub_key": "k"}]')
    ea = SupabaseEarlyAccess(Rest(srv.url, SERVICE_KEY, 5), 10, 1000)
    assert ea.remove_key(K1) is True
    method, path, headers, _ = srv.seen[0]
    assert (method, path) == ("DELETE", f"/rest/v1/early_access?unsub_key=eq.{K1}&select=unsub_key")
    assert headers["prefer"] == "return=representation"
    srv.body = b"[]"
    assert ea.remove_key(K1) is False


def test_schema_has_the_unsubscribe_key_and_upgrades_an_existing_table():
    sql = re.sub(r"[ \t]+", " ", _schema().lower())
    assert re.search(r"create table if not exists early_access \([^;]*unsub_key text unique", sql)
    assert "alter table early_access add column if not exists unsub_key text unique" in sql


def test_early_access_has_key():
    rest = FakeRest()
    ea = SupabaseEarlyAccess(rest, 10, 1000)
    ea.add("a@x.com", "1", K1)
    rest.calls.clear()
    assert ea.has_key(K1) is True and ea.has_key(K2) is False
    assert rest.calls[0][2] == {"select": "unsub_key", "unsub_key": f"eq.{K1}", "limit": "1"}
    ea.remove_key(K1)
    assert ea.has_key(K1) is False


@pytest.mark.parametrize("bad", ["", "abc", K1 + "0", "*", "is.null"])
def test_early_access_has_key_sends_nothing_for_a_malformed_key(bad):
    rest = FakeRest()
    assert SupabaseEarlyAccess(rest, 10, 1000).has_key(bad) is False
    assert rest.calls == []


# --- do not email ---

def test_do_not_email_add_is_insert_ignoring_duplicates():
    rest = FakeRest()
    dne = SupabaseDoNotEmail(rest)
    dne.add(K1, "2026-11-29T10:00:00+00:00")
    dne.add(K1, "2026-11-29T11:00:00+00:00")  # a repeat is not an error
    assert rest.tables["do_not_email"] == [{"unsub_key": K1, "added_at": "2026-11-29T10:00:00+00:00"}]
    method, table, query, body, prefer = rest.calls[0]
    assert (method, table, query) == ("POST", "do_not_email", {"on_conflict": "unsub_key"})
    assert body == {"unsub_key": K1, "added_at": "2026-11-29T10:00:00+00:00"}
    assert prefer == "resolution=ignore-duplicates,return=minimal"


def test_do_not_email_has():
    rest = FakeRest()
    dne = SupabaseDoNotEmail(rest)
    assert dne.has(K1) is False
    dne.add(K1, "t")
    rest.calls.clear()
    assert dne.has(K1) is True and dne.has(K2) is False
    assert rest.calls[0][:3] == ("GET", "do_not_email", {"select": "unsub_key", "unsub_key": f"eq.{K1}", "limit": "1"})


@pytest.mark.parametrize("bad", ["", "abc", K1 + "0", "*", "is.null", None])
def test_do_not_email_sends_nothing_for_a_malformed_key(bad):
    rest = FakeRest()
    dne = SupabaseDoNotEmail(rest)
    assert dne.has(bad) is False
    with pytest.raises(ValueError):
        dne.add(bad, "t")
    assert rest.calls == []


def test_do_not_email_errors_carry_no_key(server):
    srv = server(status=500, body=b'{"code": "XX000", "message": "broke"}')
    dne = SupabaseDoNotEmail(Rest(srv.url, SERVICE_KEY, 5))
    for call in (lambda: dne.add(K1, "t"), lambda: dne.has(K1)):
        with pytest.raises(RestError) as e:
            call()
        assert K1 not in str(e.value) and SERVICE_KEY not in str(e.value)


def test_schema_has_the_do_not_email_table_locked():
    sql = re.sub(r"[ \t]+", " ", _schema().lower())
    assert re.search(r"create table if not exists do_not_email \(\s*unsub_key text primary key,", sql)
    assert re.search(r"added_at timestamptz not null", sql)
    assert "alter table do_not_email enable row level security" in sql
    revoke = re.search(r"revoke all on table ([^;]*) from anon, authenticated;", sql).group(1)
    assert "do_not_email" in revoke and "early_access" in revoke


def test_schema_text_has_the_delete_trigger_the_truncate_guard_and_a_locked_search_path():
    sql = re.sub(r"\s+", " ", _schema().lower())
    assert "create or replace function early_access_remember_unsub() returns trigger" in sql
    assert re.search(r"create trigger early_access_remember_unsub after delete on early_access for each row "
                     r"execute function early_access_remember_unsub\(\)", sql)
    assert "insert into public.do_not_email (unsub_key) values (old.unsub_key) on conflict do nothing" in sql
    assert "revoke all on function early_access_remember_unsub() from public, anon, authenticated" in sql
    # safe to run again
    assert "drop trigger if exists early_access_remember_unsub on early_access" in sql
    # the function names the schema, has an empty search_path and is deliberately not security definer
    assert "set search_path = '' as" in sql and "insert into public.do_not_email" in sql
    assert "security definer" not in sql  # comments are stripped by _schema: this is the code only
    assert "deliberately not security definer" in re.sub(r"\s+", " ", re.sub(r"\n--", "", SCHEMA.read_text().lower()))
    # truncate skips row triggers, so it is refused before it runs; safe to run again
    assert "create or replace function early_access_no_truncate() returns trigger" in sql
    assert "raise exception" in sql
    assert re.search(r"create trigger early_access_no_truncate before truncate on early_access for each statement "
                     r"execute function early_access_no_truncate\(\)", sql)
    assert "drop trigger if exists early_access_no_truncate on early_access" in sql
