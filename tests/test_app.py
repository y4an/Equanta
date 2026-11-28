"""The local page server (`equanta open`), run on a random port against a temp folder."""

import http.client
import json
import re
import threading
from pathlib import Path

import pytest

from equanta.app import TOKEN_HEADER, AppServer
from equanta.cli import main
from equanta.config import load_config
from equanta.portfolio import FILE_NAME, add, empty, load, save

ROOT = Path(__file__).resolve().parents[1]
CFG = load_config(ROOT / "config.toml")

FIELDS = dict(
    name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)
HOSTILE = "<img src=x onerror=alert(1)>"


@pytest.fixture
def srv(tmp_path):
    folder = tmp_path / "equanta"
    data = empty()
    add(data, FIELDS, today="2026-11-26")
    add(data, {**FIELDS, "name": HOSTILE}, today="2026-11-26")
    save(folder / FILE_NAME, data)
    server = AppServer(folder, CFG)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield server
    server.shutdown()
    server.server_close()


def login(srv):
    """Use the launch code once, like the browser does. Returns the session cookie value."""
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    conn.request("GET", f"/?k={srv.launch_code}", headers={"Host": f"127.0.0.1:{srv.port}"})
    r = conn.getresponse()
    r.read()
    conn.close()
    return re.search(rf"{srv.cookie_name}=([^;]+)", r.getheader("Set-Cookie")).group(1)


def request(srv, method, path, body=None, headers=None, host=None, token=True, ctype=True, cookie=True):
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
    if cookie:
        if getattr(srv, "test_session", None) is None:
            srv.test_session = login(srv)
        h["Cookie"] = f"{srv.cookie_name}={srv.test_session}"
    if token:
        h[TOKEN_HEADER] = srv.token
    if ctype and body is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    raw = body if isinstance(body, (bytes, str)) else (json.dumps(body) if body is not None else None)
    conn.request(method, path, body=raw, headers=h)
    r = conn.getresponse()
    out = r.read().decode()
    conn.close()
    return r.status, out, r


def post(srv, path, body, **kw):
    status, out, _ = request(srv, "POST", path, body, **kw)
    return status, json.loads(out)


def ids_in(path):
    return [e["id"] for e in load(path)["listings"]]


def test_binds_to_loopback_only(srv):
    assert srv.server_address[0] == "127.0.0.1" and srv.port > 0


def test_page_has_nonced_script_buttons_and_countdown(srv):
    status, html, r = request(srv, "GET", "/")
    assert status == 200
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", html).group(1)
    assert f'<script nonce="{nonce}">' in html
    assert "connect-src 'self'" in html and "default-src 'none'" in html
    assert html.count("<script") == 1
    assert html.count('class="rm"') == 2
    assert "var SECONDS = 3;" in html  # from config app.confirm_seconds
    assert "Yes, remove (" in html
    assert srv.token in html and srv.token not in r.getheader("Content-Type")
    assert r.getheader("X-Frame-Options") == "DENY"


def test_nonce_changes_each_load(srv):
    n = [re.search(r"nonce-([\w-]+)'", request(srv, "GET", "/")[1]).group(1) for _ in range(2)]
    assert n[0] != n[1]


def test_page_is_built_from_config_seconds(tmp_path):
    import dataclasses

    cfg = dataclasses.replace(CFG, app=dataclasses.replace(CFG.app, confirm_seconds=7))
    server = AppServer(tmp_path / "e", cfg)
    try:
        assert "var SECONDS = 7;" in server.render()
    finally:
        server.server_close()


def test_other_paths_are_404(srv):
    for path in ("/x", "/config.toml", "/../etc/passwd", "/api/remove", "/index.html"):
        assert request(srv, "GET", path)[0] in (403, 404)
        assert request(srv, "GET", path)[0] == 404


def test_hostile_name_is_escaped(srv):
    html = request(srv, "GET", "/")[1]
    assert HOSTILE not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html


def test_post_without_token_is_403(srv):
    status, out = post(srv, "/api/remove", {"id": 1}, token=False)
    assert status == 403 and not out["ok"]
    status, _ = post(srv, "/api/remove", {"id": 1}, token=False, headers={TOKEN_HEADER: "wrong"})
    assert status == 403
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]


def test_bad_host_is_403(srv):
    assert post(srv, "/api/remove", {"id": 1}, host="evil.example")[0] == 403
    assert post(srv, "/api/remove", {"id": 1}, host=f"localhost:{srv.port}")[0] == 403
    assert request(srv, "GET", "/", host="evil.example:80")[0] == 403
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]


def test_foreign_origin_is_403(srv):
    for origin in ("http://evil.example", "null", f"http://localhost:{srv.port}"):
        status, _ = post(srv, "/api/remove", {"id": 1}, headers={"Origin": origin})
        assert status == 403
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]
    own = f"http://127.0.0.1:{srv.port}"
    assert post(srv, "/api/remove", {"id": 1}, headers={"Origin": own})[0] == 200


def test_oversized_body_is_413(srv):
    big = json.dumps({"id": 1, "pad": "x" * CFG.app.max_body_bytes})
    assert post(srv, "/api/remove", big)[0] == 413
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]


@pytest.mark.parametrize("body", [
    {"id": "1"}, {"id": 1.5}, {"id": True}, {"id": -3}, {"id": None}, {"x": 1}, [1], "not json",
])
def test_bad_id_is_400(srv, body):
    raw = body if body == "not json" else json.dumps(body)
    status, out = post(srv, "/api/remove", raw)
    assert status == 400 and not out["ok"] and out["message"]
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]


def test_wrong_content_type_is_415(srv):
    assert post(srv, "/api/remove", {"id": 1}, headers={"Content-Type": "text/plain"})[0] == 415


def test_unknown_id_is_404_and_changes_nothing(srv):
    status, out = post(srv, "/api/remove", {"id": 99})
    assert status == 404 and not out["ok"]
    assert post(srv, "/api/restore", {"id": 1})[0] == 404  # not removed
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]


def test_remove_then_page_shows_removed_then_restore(srv):
    path = srv.folder / FILE_NAME
    status, out = post(srv, "/api/remove", {"id": 1})
    assert status == 200 and out["ok"] and "Removed #1 Test HVAC" in out["message"]
    assert ids_in(path) == [2] and load(path)["archived"][0]["id"] == 1
    html = request(srv, "GET", "/")[1]
    assert "<h2>Removed</h2>" in html and 'class="undo" data-id="1"' in html
    assert html.count('class="rm"') == 1
    status, out = post(srv, "/api/restore", {"id": 1})
    assert status == 200 and out["ok"]
    assert ids_in(path) == [1, 2] and load(path)["archived"] == []
    assert "<h2>Removed</h2>" not in request(srv, "GET", "/")[1]


def test_removed_hostile_name_is_escaped(srv):
    post(srv, "/api/remove", {"id": 2})
    html = request(srv, "GET", "/")[1]
    assert HOSTILE not in html and "&lt;img src=x" in html


def test_cli_and_app_share_the_archive(srv, capsys):
    post(srv, "/api/remove", {"id": 1})
    assert main(["list", "--removed", "--dir", str(srv.folder), "--config", str(ROOT / "config.toml")]) == 0
    assert "#1 Test HVAC" in capsys.readouterr().out


def test_static_report_page_has_no_script(tmp_path, capsys):
    folder = tmp_path / "e"
    assert main(["import", str(ROOT / "fixtures" / "sample_listings.csv"),
                 "--dir", str(folder), "--config", str(ROOT / "config.toml")]) == 0
    assert main(["report", "--dir", str(folder), "--config", str(ROOT / "config.toml")]) == 0
    html = (folder / "output" / "portfolio.html").read_text()
    assert "<script" not in html.lower() and 'class="rm"' not in html
    assert "script-src" not in html


def test_app_page_renders_with_gone_listing_and_price_drop(tmp_path, monkeypatch):
    import datetime
    import types

    from equanta import app as app_module
    from equanta.portfolio import mark_gone, remove, save_listing

    # Fixed clock, so the price-drop badge never depends on the real date.
    class FixedDate(datetime.date):
        @classmethod
        def today(cls):
            return cls(2026, 11, 26)

    monkeypatch.setattr(app_module, "datetime", types.SimpleNamespace(date=FixedDate))
    folder = tmp_path / "equanta"
    data = empty()
    url = "https://example.com/a"
    save_listing(data, FIELDS, source_url=url, today="2026-11-01")
    save_listing(data, {**FIELDS, "asking_price": "$1.0M"}, source_url=url, today="2026-11-20")
    other, _ = save_listing(data, {**FIELDS, "name": "Other Co"}, today="2026-11-01")
    mark_gone(data, other["id"], True, "2026-11-25")
    third, _ = save_listing(data, {**FIELDS, "name": "Third Co"}, today="2026-11-01")
    remove(data, third["id"], today="2026-11-26")
    save(folder / FILE_NAME, data)
    html = AppServer(folder, CFG).render()
    assert "Price down" in html and "No longer listed" in html and "Third Co" in html

# --- launch code and session cookie ---------------------------------------------

def test_get_without_cookie_is_403_and_leaks_nothing(srv):
    status, out, _ = request(srv, "GET", "/", cookie=False)
    assert status == 403
    assert "Open Equanta with the link `equanta open` printed." in out
    assert "Test HVAC" not in out and srv.token not in out and "<html" not in out


def test_valid_code_gives_303_and_session_cookie(srv):
    status, _, r = request(srv, "GET", f"/?k={srv.launch_code}", cookie=False)
    assert status == 303 and r.getheader("Location") == "/"
    c = r.getheader("Set-Cookie")
    assert c.startswith(srv.cookie_name + "=") and "HttpOnly" in c and "SameSite=Strict" in c
    assert "Path=/" in c and "Max-Age" not in c and "Expires" not in c


def test_code_works_only_once(srv):
    assert request(srv, "GET", f"/?k={srv.launch_code}", cookie=False)[0] == 303
    assert request(srv, "GET", f"/?k={srv.launch_code}", cookie=False)[0] == 403


def test_wrong_code_is_403_and_does_not_burn_the_real_one(srv):
    assert request(srv, "GET", "/?k=wrong", cookie=False)[0] == 403
    assert request(srv, "GET", "/?k=", cookie=False)[0] == 403
    assert request(srv, "GET", f"/?k={srv.launch_code}", cookie=False)[0] == 303


def test_wrong_cookie_is_403(srv):
    login(srv)
    assert request(srv, "GET", "/", cookie=False, headers={"Cookie": srv.cookie_name + "=nope"})[0] == 403


def test_get_with_cookie_works_and_page_is_not_cached(srv):
    status, html, r = request(srv, "GET", "/")
    assert status == 200 and "Test HVAC" in html
    assert r.getheader("Cache-Control") == "no-store"
    assert r.getheader("Referrer-Policy") == "no-referrer"


def test_post_without_cookie_is_403_even_with_token(srv):
    status, out = post(srv, "/api/remove", {"id": 1}, cookie=False)
    assert status == 403 and not out["ok"]
    login(srv)  # a session exists now, but this request doesn't carry it
    assert post(srv, "/api/remove", {"id": 1}, cookie=False)[0] == 403
    assert ids_in(srv.folder / FILE_NAME) == [1, 2]


def test_serve_prints_link_with_code(tmp_path, monkeypatch, capsys):
    import equanta.app as app

    def stop(self, *a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(app.AppServer, "serve_forever", stop)
    opened = []
    monkeypatch.setattr(app.webbrowser, "open", opened.append)
    app.serve(tmp_path / "e", CFG)
    out = capsys.readouterr().out
    m = re.search(r"http://127\.0\.0\.1:\d+/\?k=[\w-]+", out)
    assert m and opened == [m.group(0)]


# --- restore duplicates, timeouts, unexpected errors -----------------------------

def test_restore_duplicate_is_409(srv):
    path = srv.folder / FILE_NAME
    assert post(srv, "/api/remove", {"id": 1})[0] == 200
    data = load(path)
    add(data, FIELDS, today="2026-11-27")  # same listing comes back as #3
    save(path, data)
    status, out = post(srv, "/api/restore", {"id": 1})
    assert status == 409 and not out["ok"] and "#3" in out["message"]
    assert ids_in(path) == [2, 3] and [e["id"] for e in load(path)["archived"]] == [1]


def test_idle_connection_is_dropped_after_timeout(tmp_path):
    import dataclasses
    import socket

    cfg = dataclasses.replace(CFG, app=dataclasses.replace(CFG.app, request_timeout_seconds=1))
    server = AppServer(tmp_path / "e", cfg)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        s = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        assert s.recv(1) == b""  # server closed the silent connection
        s.close()
    finally:
        server.shutdown()
        server.server_close()


def test_unexpected_error_is_generic_500(srv, monkeypatch, capsys):
    def boom(self):
        raise RuntimeError("secret-detail")

    monkeypatch.setattr(AppServer, "render", boom)
    status, out, _ = request(srv, "GET", "/")
    assert status == 500 and "Something went wrong in Equanta; see the terminal." in out
    assert "secret-detail" not in out and "Traceback" not in out
    assert "secret-detail" in capsys.readouterr().err

    def boom2(self, action, listing_id):
        raise RuntimeError("secret-detail")

    monkeypatch.setattr(AppServer, "change", boom2)
    status, out = post(srv, "/api/remove", {"id": 1})
    assert status == 500 and not out["ok"] and "secret-detail" not in out["message"]


# --- review fixes: cookies and launch link ------------------------------------

@pytest.mark.parametrize("junk", ['x="a', 'theme={"x": 1}', "a=b"])
def test_other_servers_bad_cookie_does_not_lock_us_out(srv, junk):
    session = login(srv)
    name = srv.cookie_name
    h = {"Cookie": f"{junk}; {name}={session}"}
    assert request(srv, "GET", "/", cookie=False, headers=h)[0] == 200
    h = {"Cookie": f"{junk}; {name}=wrong"}
    assert request(srv, "GET", "/", cookie=False, headers=h)[0] == 403


def test_cookie_name_has_the_port_and_is_per_server(srv, tmp_path):
    other = AppServer(tmp_path / "other", CFG)
    try:
        assert srv.cookie_name != other.cookie_name
        assert str(srv.port) in srv.cookie_name
    finally:
        other.server_close()


def test_each_server_cookie_works_only_on_its_own(srv, tmp_path):
    (tmp_path / "other").mkdir()
    save(tmp_path / "other" / FILE_NAME, empty())
    other = AppServer(tmp_path / "other", CFG)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        mine = f"{srv.cookie_name}={login(srv)}"
        theirs = f"{other.cookie_name}={login(other)}"
        both = f"{mine}; {theirs}"
        assert request(srv, "GET", "/", cookie=False, headers={"Cookie": both})[0] == 200
        assert request(other, "GET", "/", cookie=False, headers={"Cookie": both})[0] == 200
        assert request(other, "GET", "/", cookie=False, headers={"Cookie": mine})[0] == 403
        assert request(srv, "GET", "/", cookie=False, headers={"Cookie": theirs})[0] == 403
    finally:
        other.shutdown()
        other.server_close()


def test_reopening_launch_link_with_valid_session_redirects_home(srv):
    session = login(srv)
    h = {"Cookie": f"{srv.cookie_name}={session}"}
    status, _, r = request(srv, "GET", "/?k=old", cookie=False, headers=h)
    assert status == 303 and r.getheader("Location") == "/"
    assert request(srv, "GET", "/?k=old", cookie=False)[0] == 403
