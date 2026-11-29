"""The public page: signed-out home, early-access form, privacy page, owner's CSV, mk-* static files.

The pages are fakes here; the real ones are written separately.
"""

import logging
import os
import stat
import threading
import urllib.parse

import pytest

import equanta.web.site as site_mod
from conftest import DEFAULT
from equanta.web.auth import AuthError, MemoryAuth
from equanta.web.early_access import FILE_NAME, FileEarlyAccess, MemoryEarlyAccess
from test_web_site import EMAIL, FORM, PASSWORD, Env, fake_views

WHO = "Visitor.Name+tag@Example.COM"  # as typed; stored as visitor.name+tag@example.com
STORED = "visitor.name+tag@example.com"
LIMIT = DEFAULT.site.early_access_max_per_window
WINDOW = DEFAULT.site.early_access_window_seconds
SEEN: list[dict] = []


def _marketing(*, csrf, nonce, state="", error=""):
    SEEN.append({"csrf": csrf, "nonce": nonce, "state": state, "error": error})
    return (f'<!doctype html><html><body><script nonce="{nonce}">1</script><main id="top"><h1>marketing</h1>'
            f'<p>state={state}</p><p class="error">{error}</p>'
            f'<input type="hidden" name="csrf" value="{csrf}"></main></body></html>')


def _privacy(*, nonce, contact):
    SEEN.append({"nonce": nonce, "contact": contact})
    return f'<!doctype html><html><body><script nonce="{nonce}">1</script><h1>privacy</h1><p>{contact}</p></body></html>'


class Down:
    """A store that fails; its error text must never reach a visitor."""

    def add(self, email, when):
        raise RuntimeError(f"SECRET-DB-DETAIL {email}")

    def all(self):
        raise RuntimeError("SECRET-DB-DETAIL")


def make(**kw):
    SEEN.clear()
    store = kw.pop("early_access", None) or MemoryEarlyAccess()
    env = Env(views=fake_views(marketing=_marketing, privacy=_privacy), early_access=store, **kw)
    return env, store


def send(browser, fields, *, csrf="auto", **kw):
    """POST /early-access like a form: url-encoded, csrf read from the public page."""
    form = dict(fields)
    if csrf == "auto":
        csrf = browser.get("/").csrf()
    if csrf is not None:
        form["csrf"] = csrf
    return browser.request("POST", "/early-access", raw=urllib.parse.urlencode(form).encode(), **kw)


# --- the signed-out home ---

def test_signed_out_home_is_the_public_page():
    env, _ = make()
    b = env.browser()
    r = b.get("/")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body
    assert SEEN[-1]["state"] == "" and SEEN[-1]["error"] == ""
    assert SEEN[-1]["nonce"] == r.nonce and SEEN[-1]["csrf"] == r.csrf()
    assert any("eq_csrf=" in c for c in r.set_cookies)


def test_the_public_page_is_never_cached_and_varies_by_cookie():
    env, _ = make()
    r = env.browser().get("/")
    assert r.header("Cache-Control") == "no-store"
    assert r.header("Vary") == "Cookie"


def test_signed_in_home_is_home_and_also_varies():
    env, _ = make()
    b = env.signed_in()
    r = b.get("/")
    assert r.status == 200 and "<h1>home</h1>" in r.body and "marketing" not in r.body
    assert r.header("Cache-Control") == "no-store" and r.header("Vary") == "Cookie"


def test_after_signing_out_home_is_public_again():
    env, _ = make()
    b = env.signed_in()
    assert "<h1>home</h1>" in b.get("/").body
    assert b.post("/signout").status == 303
    r = b.get("/")
    assert "<h1>marketing</h1>" in r.body and "home" not in r.body.split("<h1>")[1]


def test_stale_cookies_show_the_public_page():
    env, _ = make()
    b = env.browser()
    b.jar.update({"eq_at": "stale", "eq_rt": "stale"})
    r = b.get("/")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body


def test_the_public_page_works_when_sign_in_is_down():
    class Broken(MemoryAuth):
        def user(self, token):
            raise AuthError(None, reason="down")

        def refresh(self, token):
            raise AuthError(None, reason="down")

    env, _ = make(auth=Broken(EMAIL, PASSWORD, ttl_seconds=100))
    b = env.browser()
    b.jar.update({"eq_at": "something", "eq_rt": "something"})
    assert b.get("/").status == 200 and SEEN[-1]["state"] == ""


def test_other_signed_out_pages_still_go_to_signin():
    env, _ = make()
    for path in ("/portfolio", "/settings", "/listing/1", "/export", "/connect/mac"):
        r = env.browser().get(path)
        assert (r.status, r.location) == (303, "/signin"), path
    assert env.browser().get("/signin").status == 200


def test_done_state_comes_from_a_fixed_flag_only():
    env, _ = make()
    b = env.browser()
    b.get("/", query="requested=1")
    assert SEEN[-1]["state"] == "done"
    for junk in ("requested=2", "requested=", "requested=done", "state=done", "requested=1%0a", "x=1&requested=%3Cb%3E"):
        b.get("/", query=junk)
        assert SEEN[-1]["state"] == "", junk
    r = b.get("/", query="requested=1&email=a@b.test")
    assert "a@b.test" not in r.body


def test_the_public_page_csp_is_as_strict_as_the_rest():
    env, _ = make()
    r = env.browser().get("/")
    csp = r.csp
    for part in ("default-src 'none'", "style-src 'self';", "img-src 'self';", "base-uri 'none'", "frame-ancestors 'none'"):
        assert part in csp
    assert f"script-src 'self' 'nonce-{r.nonce}'" in csp
    assert "form-action 'self'" in csp and "*" not in csp and "unsafe" not in csp
    page_csp = csp.replace(r.nonce, "N")
    other = env.browser().get("/signin")
    assert page_csp == other.csp.replace(other.nonce, "N")


# --- the form ---

def test_a_request_is_stored_and_redirects_to_the_done_page():
    env, store = make()
    b = env.browser()
    r = send(b, {"email": f"  {WHO}  ", "company": ""})
    assert (r.status, r.location) == (303, "/?requested=1")
    assert store.all() == [(STORED, "1970-01-12T13:46:40+00:00")]  # the test clock reads 1,000,000 s
    done = b.follow(r)
    assert done.status == 200 and SEEN[-1]["state"] == "done"


def test_the_visitor_never_sees_their_email_again(caplog, capsys):
    env, store = make()
    b = env.browser()
    with caplog.at_level(logging.DEBUG):
        r = send(b, {"email": WHO})
        page = b.follow(r)
        bad = send(b, {"email": WHO + " x"})
    for resp in (r, page, bad):
        everything = resp.body + repr(resp.headers)
        for needle in (WHO, STORED, urllib.parse.quote(WHO), "visitor.name"):
            assert needle.lower() not in everything.lower()
    out = capsys.readouterr()
    assert STORED not in caplog.text and STORED not in out.out + out.err


def test_a_repeat_is_a_success_and_stored_once():
    env, store = make()
    b = env.browser()
    first = send(b, {"email": WHO})
    again = send(b, {"email": STORED.upper()})
    assert first.location == again.location == "/?requested=1"
    assert len(store.all()) == 1


def test_the_hidden_field_fakes_success_and_stores_nothing():
    env, store = make()
    r = send(env.browser(), {"email": WHO, "company": "Acme"})
    assert (r.status, r.location) == (303, "/?requested=1")
    assert store.all() == []
    r = send(env.browser(), {"email": "not an email", "company": "x"})  # a bot is not told what was wrong
    assert (r.status, r.location) == (303, "/?requested=1")


def test_a_blank_hidden_field_is_a_person():
    env, store = make()
    send(env.browser(), {"email": WHO, "company": "   "})
    assert len(store.all()) == 1


def test_the_hidden_field_does_not_use_up_the_limit():
    env, store = make()
    b = env.browser()
    for _ in range(LIMIT + 2):
        send(b, {"email": "bot@example.com", "company": "x"})
    assert send(b, {"email": WHO}).location == "/?requested=1"


def test_a_missing_or_wrong_csrf_is_refused_and_nothing_is_stored():
    env, store = make()
    b = env.browser()
    b.get("/")
    for csrf in (None, "", "0" * 64, "x"):
        r = send(b, {"email": WHO}, csrf=csrf)
        assert r.status == 403, csrf
    assert send(env.browser(), {"email": WHO}, csrf=None).status == 403  # and with no cookie at all
    assert store.all() == []


def test_a_foreign_origin_is_refused():
    env, store = make()
    b = env.browser()
    for origin in ("https://evil.test", "null", "http://localhost.evil.test"):
        r = send(b, {"email": WHO}, headers={"Origin": origin})
        assert r.status == 403, origin
    assert store.all() == []


def test_a_referer_stands_in_for_a_missing_origin_and_none_is_fine_without_a_session():
    env, store = make()
    b = env.browser()
    ok = send(b, {"email": WHO}, headers={"Origin": None, "Referer": "http://localhost/"})
    assert ok.status == 303
    bad = send(b, {"email": "b@example.com"}, headers={"Origin": None, "Referer": "https://evil.test/x"})
    assert bad.status == 403
    assert send(b, {"email": "c@example.com"}, headers={"Origin": None}).status == 303  # no session to protect
    assert [e for e, _ in store.all()] == [STORED, "c@example.com"]


@pytest.mark.parametrize("bad", [
    "", " ", "plain", "a@", "@b.com", "a@b", "a@b.", "a@.com", "a b@c.com", "a@b c.com", "a@@b.com", "a@b@c.com",
    "a..b@c.com", "a.@c.com", ".a@c.com", "a@-b.com", "a@b-.com", "a@b..com", "a@1.2.3.4", "a@b.123",
    "=cmd@c.com", "+1@c.com", "-a@c.com", "@a@c.com", "<a>@c.com", '"a"@c.com', "a,b@c.com", "a;b@c.com",
    "a\x00@c.com", "a\n@c.com", "a\r\nBcc: x@y.com@c.com", "a\t@c.com", "a@c.com\x00", "a\x7f@c.com", "‮a@c.com",
    "é@c.com", "a@exämple.com", "a@c.com, d@e.com", "a@c.com d@e.com", "a(b)@c.com", "a[b]@c.com", "a\\b@c.com",
])
def test_bad_addresses_are_refused_with_the_form_again(bad):
    env, store = make()
    b = env.browser()
    r = send(b, {"email": bad})
    assert r.status == 400 and "<h1>marketing</h1>" in r.body
    assert SEEN[-1]["error"] == site_mod.BAD_EMAIL and SEEN[-1]["state"] == ""
    assert store.all() == []


def test_a_missing_email_field_is_refused():
    env, store = make()
    assert send(env.browser(), {}).status == 400
    assert store.all() == []


@pytest.mark.parametrize("good", ["a@b.co", "first.last@sub.example.org", "x+tag@example.com", "o'neil@example.ie",
                                  "a_b-c@my-site.example.com", "1234@example.io", "a@xn--bcher-kva.example"])
def test_ordinary_addresses_are_accepted(good):
    env, store = make()
    assert send(env.browser(), {"email": good}).status == 303
    assert [e for e, _ in store.all()] == [good]


def test_an_address_over_the_limit_is_refused_and_one_at_it_is_not():
    env, store = make()
    most = DEFAULT.site.early_access_email_max_chars
    domain = "@" + ("d" * 50 + ".") * 3 + "com"
    at = "a" * (most - len(domain)) + domain
    over = "a" * (most - len(domain) + 1) + domain
    assert len(at) == most and len(over) == most + 1
    b = env.browser()
    r = send(b, {"email": over})
    assert r.status == 400 and SEEN[-1]["error"] == site_mod.BAD_EMAIL
    assert send(b, {"email": at}).status == 303
    assert [e for e, _ in store.all()] == [at]


def test_the_limit_comes_from_config():
    env, store = make()
    assert LIMIT >= 1 and WINDOW >= 1
    cfg_site = env.cfg.site
    assert (cfg_site.early_access_max_per_window, cfg_site.early_access_window_seconds) == (LIMIT, WINDOW)


def test_too_many_from_one_address_gives_429_then_frees_up():
    env, store = make()
    b = env.browser()
    for i in range(LIMIT):
        assert send(b, {"email": f"p{i}@example.com"}).status == 303
    r = send(b, {"email": "late@example.com"})
    assert r.status == 429 and SEEN[-1]["error"] == site_mod.EMAIL_BUSY and "<h1>marketing</h1>" in r.body
    assert int(r.header("Retry-After")) >= 1
    assert len(store.all()) == LIMIT
    other = env.browser()
    other.addr = "198.51.100.9"  # another visitor is not held up
    assert send(other, {"email": "late@example.com"}).status == 303
    env.clock.now += WINDOW + 1
    assert send(b, {"email": "later@example.com"}).status == 303


def test_too_many_for_one_email_from_many_addresses_gives_429():
    env, store = make()
    for i in range(LIMIT):
        b = env.browser()
        b.addr = f"198.51.100.{i + 1}"
        assert send(b, {"email": WHO}).status == 303
    b = env.browser()
    b.addr = "198.51.100.200"
    assert send(b, {"email": WHO}).status == 429


def test_a_bad_address_is_not_counted():
    env, store = make()
    b = env.browser()
    for _ in range(LIMIT + 2):
        assert send(b, {"email": "nope"}).status == 400
    assert send(b, {"email": WHO}).status == 303


def test_a_failing_store_shows_a_plain_error_and_does_not_use_up_a_try(caplog):
    env, store = make(early_access=Down())
    b = env.browser()
    with caplog.at_level(logging.DEBUG):
        for _ in range(LIMIT + 2):
            r = send(b, {"email": WHO})
            assert r.status == 502 and SEEN[-1]["error"] == site_mod.EARLY_DOWN
            assert "SECRET" not in r.body and "RuntimeError" not in r.body and STORED not in r.body
    assert "SECRET" not in caplog.text and STORED not in caplog.text


def test_the_form_must_be_urlencoded():
    env, _ = make()
    b = env.browser()
    b.get("/")
    assert b.request("POST", "/early-access", raw=b'{"email": "a@b.co"}', ctype="application/json").status == 415


def test_get_on_the_form_address_is_not_allowed():
    env, _ = make()
    r = env.browser().get("/early-access")
    assert r.status == 405 and r.header("Allow") == "POST"


def test_a_signed_in_owner_can_use_the_form_too():
    env, store = make()
    b = env.signed_in()
    assert send(b, {"email": WHO}).status == 303
    assert len(store.all()) == 1


# --- the privacy page ---

def test_privacy_is_public_and_gets_nonce_and_contact():
    env, _ = make()
    b = env.browser()
    r = b.get("/privacy")
    assert r.status == 200 and "<h1>privacy</h1>" in r.body
    assert SEEN[-1] == {"nonce": r.nonce, "contact": DEFAULT.site.contact_email}
    assert r.header("Cache-Control") == "no-store"
    assert "default-src 'none'" in r.csp


def test_privacy_takes_get_only():
    env, _ = make()
    assert env.browser().request("HEAD", "/privacy").status == 200
    assert env.browser().post("/privacy", csrf=None).status in (403, 405)


# --- the owner's list ---

def test_the_csv_needs_a_sign_in():
    env, store = make()
    store.add(STORED, "2026-11-29T10:00:00+00:00")
    r = env.browser().get("/settings/early-access.csv")
    assert (r.status, r.location) == (303, "/signin") and STORED not in r.body


def test_the_csv_is_refused_to_an_account_that_may_not_sign_in():
    env, store = make(allowed_users=["someone.else@mail.test"])
    store.add(STORED, "2026-11-29T10:00:00+00:00")
    b = env.browser()
    assert b.login().status == 403
    r = b.get("/settings/early-access.csv")
    assert r.status == 303 and STORED not in r.body


def test_the_csv_is_refused_when_the_session_is_not_allowed_any_more():
    env, store = make(secure_cookies=True)  # a live site: only EMAIL may sign in
    store.add(STORED, "2026-11-29T10:00:00+00:00")
    b = env.signed_in()
    assert b.get("/settings/early-access.csv").status == 200
    env.stores.clear()
    env.app.allowed = {"someone.else@mail.test"}  # the allow list changed under a live session
    r = b.get("/settings/early-access.csv")
    assert r.status == 403 and STORED not in r.body


def test_the_csv_lists_every_request():
    env, store = make()
    store.add("a@example.com", "2026-11-28T09:00:00+00:00")
    store.add("b@example.com", "2026-11-29T10:30:00+00:00")
    r = env.signed_in().get("/settings/early-access.csv")
    assert r.status == 200
    assert r.header("Content-Type") == "text/csv; charset=utf-8"
    assert r.header("Content-Disposition") == 'attachment; filename="equanta-early-access-2026-11-27.csv"'
    assert r.header("Cache-Control") == "no-store"
    assert r.body == ("email,requested_at\n"
                      "a@example.com,2026-11-28T09:00:00+00:00\n"
                      "b@example.com,2026-11-29T10:30:00+00:00\n")


def test_an_empty_list_is_just_the_header():
    env, _ = make()
    assert env.signed_in().get("/settings/early-access.csv").body == "email,requested_at\n"


@pytest.mark.parametrize("cell", ["=1+1@x.com", "+a@x.com", "-a@x.com", "@a@x.com"])
def test_the_csv_cannot_carry_a_spreadsheet_formula(cell):
    env, store = make()
    store.add(cell, "2026-11-29T10:00:00+00:00")
    row = env.signed_in().get("/settings/early-access.csv").body.splitlines()[1]
    assert row.startswith("'" + cell)


def test_a_failing_store_gives_the_csv_page_a_plain_error():
    env, _ = make(early_access=Down())
    r = env.signed_in().get("/settings/early-access.csv")
    assert r.status == 500 and "SECRET" not in r.body


def test_the_csv_takes_get_only():
    env, _ = make()
    b = env.signed_in()
    assert b.post("/settings/early-access.csv").status == 405


def test_a_signed_in_post_with_no_origin_is_still_refused():
    env, store = make()
    b = env.signed_in()
    csrf = b.get("/").csrf()
    r = b.request("POST", "/early-access", raw=urllib.parse.urlencode({"email": WHO, "csrf": csrf}).encode(),
                  headers={"Origin": None})
    assert r.status == 403 and store.all() == []


# --- the public page's static files ---

@pytest.fixture
def files(monkeypatch):
    served = {}

    def fake(name):
        if name not in served:
            raise FileNotFoundError(name)
        return served[name]

    monkeypatch.setattr(site_mod, "_static_bytes", fake)
    return served


@pytest.mark.parametrize("name,ctype", [
    ("mk-main.css", "text/css; charset=utf-8"), ("mk-main.js", "text/javascript; charset=utf-8"),
    ("mk-logo-2.svg", "image/svg+xml"), ("mk-shot.png", "image/png"), ("mk-photo.jpg", "image/jpeg"),
    ("mk-photo-1.webp", "image/webp"), ("mk-font-sans.woff2", "font/woff2"),
])
def test_mk_files_are_served_with_their_type(files, name, ctype):
    files[name] = b"BYTES"
    env, _ = make()
    r = env.browser().get(f"/static/{name}")
    assert r.status == 200 and r.raw == b"BYTES"
    assert r.header("Content-Type") == ctype
    assert r.header("X-Content-Type-Options") == "nosniff"
    assert r.header("Cache-Control") == f"public, max-age={DEFAULT.site.static_cache_seconds}"
    assert "default-src 'none'" in r.csp


@pytest.mark.parametrize("name", [
    "mk-a.exe", "mk-a.html", "mk-a.htm", "mk-a.css.map", "mk-a.CSS", "mk-a", "mk-.png.exe", "mk-a.b.css", "mk-a_b.css",
    "MK-a.css", "mk.css", "mk-.css", "xmk-a.css", "mk-a.css.html", "mk-a.json", "mk-a.txt", "mk-a.svgz", "mk-a.css\n",
    "mk-a.css ", " mk-a.css", "mk-A.css", "mk-a.css%00.png", "mk-é.css", "..", ".", "mk-..css", "mk-a..css",
])
def test_odd_names_are_refused_even_when_a_file_exists(files, name):
    files[name] = b"SECRET-FILE"
    env, _ = make()
    r = env.browser().get(f"/static/{name}")
    assert r.status == 404 and "SECRET-FILE" not in r.body


@pytest.mark.parametrize("path", [
    "/static/../config.toml", "/static/../../../etc/passwd", "/static/mk-a.css/../../x.css", "/static/mk-a/../a.css",
    "/static//etc/passwd", "/static/%2e%2e/x", "/static/mk-a.css/", "/static/sub/mk-a.css", "/static/.mk-a.css",
    "/static/..%2fmk-a.css", "/static/mk-%2e%2e/x.css", "/static/mk-a.css/..", "/static/\\mk-a.css",
    "/static/mk-a\\..\\x.css",
])
def test_traversal_attempts_are_refused(files, path):
    files["mk-a.css"] = b"SECRET-FILE"
    env, _ = make()
    r = env.browser().get(path)
    assert r.status in (404, 405) and "SECRET-FILE" not in r.body


def test_a_missing_mk_file_is_a_plain_404(files):
    env, _ = make()
    r = env.browser().get("/static/mk-nothing.css")
    assert r.status == 404 and "Not found" in r.body


def test_a_directory_named_like_an_mk_file_is_a_404(monkeypatch):
    def fake(name):
        raise IsADirectoryError(name)

    monkeypatch.setattr(site_mod, "_static_bytes", fake)
    env, _ = make()
    assert env.browser().get("/static/mk-dir.css").status == 404


def test_the_three_app_files_are_still_served_and_nothing_else_unprefixed():
    env, _ = make()
    for name in ("style.css", "app.js", "favicon.svg"):
        assert env.browser().get(f"/static/{name}").status == 200, name
    assert sorted(site_mod._STATIC) == ["app.js", "favicon.svg", "style.css"]
    for name in ("schema.sql", "other.css", "secret.js", "__init__.py"):
        assert env.browser().get(f"/static/{name}").status == 404, name


def test_the_real_static_folder_is_read_for_an_mk_file():
    # the real reader: a name that matches but is not in the folder is a 404, never an error page
    env, _ = make()
    assert env.browser().get("/static/mk-surely-not-there.png").status == 404


# --- the stores ---

def test_memory_store_keeps_order_and_refuses_repeats():
    s = MemoryEarlyAccess()
    assert s.add("a@x.com", "t1") is True
    assert s.add("b@x.com", "t2") is True
    assert s.add("a@x.com", "t3") is False
    assert s.all() == [("a@x.com", "t1"), ("b@x.com", "t2")]


def test_file_store_round_trip_and_privacy(tmp_path):
    s = FileEarlyAccess(tmp_path)
    assert s.all() == []
    assert s.add("a@x.com", "t1") is True and s.add("a@x.com", "t2") is False and s.add("é@x.com", "t3") is True
    path = tmp_path / FILE_NAME
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert FileEarlyAccess(tmp_path).all() == [("a@x.com", "t1"), ("é@x.com", "t3")]  # a fresh object sees the same
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")) == []  # no half-written leftovers


def test_file_store_never_overwrites_a_file_it_cannot_read(tmp_path):
    path = tmp_path / FILE_NAME
    path.write_text("not json at all")
    s = FileEarlyAccess(tmp_path)
    with pytest.raises(ValueError):
        s.add("a@x.com", "t")
    assert path.read_text() == "not json at all"
    path.write_text('{"a": 1}')
    with pytest.raises(ValueError):
        s.all()


def test_file_store_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    s = FileEarlyAccess(tmp_path)
    s.add("a@x.com", "t1")

    def boom(*a):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        s.add("b@x.com", "t2")
    monkeypatch.undo()
    assert s.all() == [("a@x.com", "t1")]
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_file_store_takes_many_writers_at_once(tmp_path):
    s = FileEarlyAccess(tmp_path)
    threads = [threading.Thread(target=s.add, args=(f"p{i}@x.com", "t")) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(s.all()) == 20


# --- wiring ---

def test_the_whole_app_passes_the_store_through():
    from equanta.store import MemoryStore
    from equanta.web.keys import MemoryKeyStore
    from equanta.web.server import make_server_app
    from equanta.web.usage import MemoryUsage
    store = MemoryEarlyAccess()
    app = make_server_app(DEFAULT, lambda u: MemoryStore(), MemoryAuth(EMAIL, PASSWORD, ttl_seconds=100),
                          MemoryKeyStore(), MemoryUsage(), None, secret=b"s" * 32, secure_cookies=False,
                          views=fake_views(marketing=_marketing, privacy=_privacy), early_access=store)
    from test_web_site import Browser
    b = Browser(app)
    assert send(b, {"email": WHO}).status == 303
    assert [e for e, _ in store.all()] == [STORED]


def test_the_preview_keeps_requests_in_its_own_folder(tmp_path):
    from equanta.web import preview
    folder = tmp_path / "copy"
    folder.mkdir()
    p = preview.build_preview(folder, DEFAULT, "")
    from test_web_site import Browser
    b = Browser(p.app, host="127.0.0.1:8765")
    # the preview's pages are the real ones; a stand-in public page keeps this test off them
    assert b.get("/signin").status == 200
    token = b.get("/signin").csrf()
    r = b.request("POST", "/early-access", raw=urllib.parse.urlencode({"email": WHO, "csrf": token}).encode())
    assert r.status == 303
    assert FileEarlyAccess(folder).all()[0][0] == STORED
    assert stat.S_IMODE((folder / FILE_NAME).stat().st_mode) == 0o600
