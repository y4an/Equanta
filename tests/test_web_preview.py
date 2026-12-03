"""The local preview: refuses the real portfolio folder, binds 127.0.0.1, signs in with a one-off password."""

import io
import json
from pathlib import Path

import pytest

from conftest import DEFAULT, ROOT
from equanta import portfolio
from equanta.web import preview
from equanta.web.keys import hash_key


def call(app, method, path, *, form=None, host="127.0.0.1:8765", cookies=None, headers=None):
    data = "&".join(f"{k}={v}" for k, v in (form or {}).items()).encode()
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "HTTP_HOST": host,
               "wsgi.url_scheme": "http", "wsgi.input": io.BytesIO(data), "CONTENT_LENGTH": str(len(data)),
               "CONTENT_TYPE": "application/x-www-form-urlencoded" if method == "POST" else ""}
    if method == "POST":
        environ["HTTP_ORIGIN"] = f"http://{host}"
    if cookies:
        environ["HTTP_COOKIE"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    environ.update(headers or {})
    seen = {}
    body = b"".join(app(environ, lambda s, h: seen.update(status=int(s.split()[0]), headers=h)))
    jar = {}
    for k, v in seen["headers"]:
        if k == "Set-Cookie":
            name, _, rest = v.partition("=")
            jar[name] = rest.split(";")[0]
    return seen["status"], dict(seen["headers"]), body.decode(), jar


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "copy"
    d.mkdir()
    data = portfolio.empty()
    portfolio.add(data, {"name": "Preview Co", "asking_price": "600000", "revenue": "1500000", "sde": "200000",
                         "industry": "HVAC", "years_in_business": "10", "reason_for_sale": "Retiring"},
                  source_url="https://example.test/p")
    portfolio.save(d / portfolio.FILE_NAME, data)
    return d


def test_sign_in_and_see_pages(folder):
    p = preview.build_preview(folder, DEFAULT, "")
    assert p.email == "you@preview.local" and len(p.password) >= 12
    status, headers, body, jar = call(p.app, "GET", "/signin")
    assert status == 200 and "Local preview" not in headers.get("Set-Cookie", "")
    csrf = body.split('name="csrf" value="')[1].split('"')[0]
    cookies = dict(jar)
    status, headers, _, jar = call(p.app, "POST", "/signin", cookies=cookies,
                                   form={"csrf": csrf, "email": p.email, "password": p.password})
    assert (status, headers["Location"]) == (303, "/dashboard")
    cookies.update(jar)
    assert "Secure" not in headers["Set-Cookie"] and "eq_at" in cookies  # plain http, so no __Host- or Secure
    for path in ("/dashboard", "/portfolio"):
        status, _, body, _ = call(p.app, "GET", path, cookies=cookies)
        assert status == 200 and "Local preview" in body and "Preview Co" in body, path
    status, headers, body, _ = call(p.app, "GET", "/export", cookies=cookies)
    assert status == 200 and json.loads(body)["listings"][0]["fields"]["name"] == "Preview Co"


def test_wrong_password_and_each_start_is_new(folder):
    a, b = preview.build_preview(folder, DEFAULT, ""), preview.build_preview(folder, DEFAULT, "")
    assert a.password != b.password
    status, _, body, jar = call(a.app, "GET", "/signin")
    csrf = body.split('name="csrf" value="')[1].split('"')[0]
    status, _, body, _ = call(a.app, "POST", "/signin", cookies=jar,
                              form={"csrf": csrf, "email": a.email, "password": b.password})
    assert status == 401


def test_changes_go_to_the_folder_not_anywhere_else(folder):
    p = preview.build_preview(folder, DEFAULT, "")
    _, _, body, jar = call(p.app, "GET", "/signin")
    csrf = body.split('name="csrf" value="')[1].split('"')[0]
    _, _, _, more = call(p.app, "POST", "/signin", cookies=jar,
                         form={"csrf": csrf, "email": p.email, "password": p.password})
    jar.update(more)
    _, _, body, _ = call(p.app, "GET", "/portfolio", cookies=jar)
    csrf = body.split('<meta name="csrf" content="')[1].split('"')[0]  # every page carries it in the head
    status, headers, _, _ = call(p.app, "POST", "/listing/1/remove", cookies=jar, form={"csrf": csrf})
    assert (status, headers["Location"]) == (303, "/portfolio?undo=1")
    assert portfolio.load(folder / portfolio.FILE_NAME)["archived"][0]["id"] == 1


def _screen(p):
    p.keys.add("local", hash_key("eq_preview"), "t")
    data = json.dumps({"page_text": "A business for sale", "source_url": "https://example.test/x"})
    return call(p.app, "POST", "/api/screen", host="127.0.0.1:8765",
                headers={"HTTP_AUTHORIZATION": "Bearer eq_preview", "CONTENT_TYPE": "application/json",
                         "wsgi.input": io.BytesIO(data.encode()), "CONTENT_LENGTH": str(len(data))})


def test_screen_says_plainly_that_the_preview_cannot_read_pages(folder):
    status, _, body, _ = _screen(preview.build_preview(folder, DEFAULT, "", screening=True))
    assert status == 502 and "preview" in json.loads(body)["error"].lower()


def test_by_default_the_preview_has_no_reader_so_screening_is_off(folder):
    status, _, body, _ = _screen(preview.build_preview(folder, DEFAULT, ""))
    assert status == 503 and "isn't switched on" in json.loads(body)["error"]


@pytest.mark.parametrize("flag,claims", [([], False), (["--screening", "off"], False), (["--screening", "on"], True)])
def test_the_screening_flag_picks_how_the_preview_runs(folder, monkeypatch, flag, claims):
    started = {}
    monkeypatch.setattr(preview, "serve", lambda app, port, cfg: started.update(app=app) or 0)
    assert preview.main(["--dir", str(folder), *flag]) == 0
    home = call(started["app"], "GET", "/")[2]
    assert ("through Anthropic" in home) is claims and ("tab's text goes" in home) is claims


def test_only_local_hosts_are_answered(folder):
    p = preview.build_preview(folder, DEFAULT, "")
    app = preview.local_only(p.app, 8765)
    assert call(app, "GET", "/signin", host="127.0.0.1:8765")[0] == 200
    assert call(app, "GET", "/signin", host="localhost:8765")[0] == 200
    for host in ("evil.example:8765", "127.0.0.1:9999", "127.0.0.1", "localhost.evil.test:8765", ""):
        status, _, body, _ = call(app, "GET", "/signin", host=host)
        assert status == 400 and "Sign in" not in body, host


# --- the folder rule ---

@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    (h / "Equanta").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    return h


def test_refuses_the_real_portfolio_folder(home, capsys, monkeypatch):
    monkeypatch.setattr(preview, "serve", lambda *a, **k: pytest.fail("must not start"))
    for arg in (str(home / "Equanta"), "~/Equanta", str(home / "Equanta") + "/", str(home / "x" / ".." / "Equanta")):
        (home / "x").mkdir(exist_ok=True)
        assert preview.main(["--dir", arg]) == 2
        err = capsys.readouterr().err
        assert "real portfolio" in err and "copy" in err
    link = home / "link"
    link.symlink_to(home / "Equanta")
    assert preview.main(["--dir", str(link)]) == 2


def test_refuses_the_folder_set_in_the_config(home, tmp_path, capsys, monkeypatch):
    other = tmp_path / "elsewhere"
    other.mkdir()
    cfg_text = (ROOT / "config.toml").read_text().replace('dir = "~/Equanta"', f'dir = "{other}"')
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(cfg_text)
    monkeypatch.setattr(preview, "serve", lambda *a, **k: pytest.fail("must not start"))
    assert preview.main(["--dir", str(other), "--config", str(cfg_file)]) == 2
    assert "real portfolio" in capsys.readouterr().err


def test_needs_an_existing_folder(home, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(preview, "serve", lambda *a, **k: pytest.fail("must not start"))
    assert preview.main(["--dir", str(tmp_path / "missing")]) == 2
    assert "folder" in capsys.readouterr().err
    f = tmp_path / "file.txt"
    f.write_text("x")
    assert preview.main(["--dir", str(f)]) == 2


def test_a_copy_is_served_on_loopback_only(home, folder, capsys, monkeypatch):
    started = {}

    def fake_serve(app, port, cfg):
        started["port"] = port
        started["app"] = app
        return 0
    monkeypatch.setattr(preview, "serve", fake_serve)
    assert preview.main(["--dir", str(folder)]) == 0
    assert started["port"] == DEFAULT.site.preview_port
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{DEFAULT.site.preview_port}/signin" in out
    assert "you@preview.local" in out and "Password:" in out
    assert preview.main(["--dir", str(folder), "--port", "9123"]) == 0 and started["port"] == 9123


@pytest.mark.parametrize("bad", ["0", "70000", "abc", "-1"])
def test_bad_port_is_refused(folder, bad, capsys):
    with pytest.raises(SystemExit) as e:
        preview.main(["--dir", str(folder), "--port", bad])
    assert e.value.code == 2


def test_the_server_binds_127_0_0_1(folder):
    import socket
    import threading
    p = preview.build_preview(folder, DEFAULT, "")
    server = preview.make_local_server(p.app, 0, DEFAULT)
    try:
        host, port = server.server_address[:2]
        assert host == "127.0.0.1"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(f"GET /signin HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            reply = b""
            while chunk := s.recv(65536):
                reply += chunk
        assert reply.startswith(b"HTTP/1.0 200") and b"Content-Security-Policy" in reply
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("error", [TimeoutError("idle"), ConnectionResetError(), BrokenPipeError(), ConnectionAbortedError()])
def test_idle_or_dropped_connections_are_silent(folder, capsys, error):
    p = preview.build_preview(folder, DEFAULT, "")
    server = preview.make_local_server(p.app, 0, DEFAULT)
    try:
        try:
            raise error
        except OSError:
            server.handle_error(None, ("127.0.0.1", 50000))
    finally:
        server.server_close()
    out = capsys.readouterr()
    assert out.err == "" and out.out == ""


def test_other_errors_still_get_the_default_report(folder, capsys):
    p = preview.build_preview(folder, DEFAULT, "")
    server = preview.make_local_server(p.app, 0, DEFAULT)
    try:
        try:
            raise ValueError("a real bug")
        except ValueError:
            server.handle_error(None, ("127.0.0.1", 50000))
    finally:
        server.server_close()
    assert "a real bug" in capsys.readouterr().err


def test_source_never_names_the_real_folder_by_reading_it():
    # the preview must not open ~/Equanta itself, only compare paths
    text = Path(preview.__file__).read_text()
    assert "open(" not in text


def test_the_preview_account_owns_the_early_access_list(folder):
    p = preview.build_preview(folder, DEFAULT, "")
    _, _, body, jar = call(p.app, "GET", "/signin")
    csrf = body.split('name="csrf" value="')[1].split('"')[0]
    cookies = dict(jar)
    _, _, _, jar = call(p.app, "POST", "/signin", cookies=cookies,
                        form={"csrf": csrf, "email": p.email, "password": p.password})
    cookies.update(jar)
    status, _, page, _ = call(p.app, "GET", "/settings", cookies=cookies)
    assert status == 200 and 'href="/settings/early-access.csv"' in page
    assert call(p.app, "GET", "/settings/early-access.csv", cookies=cookies)[0] == 200
