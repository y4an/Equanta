"""The website's WSGI app: sessions, CSRF, headers, forms, keys, export, static files.

The app is driven directly with environ dicts. Pages come from fake renderers
(each prints what it was given), so these tests do not depend on how a page
looks. A few tests use the real Home, Portfolio and Sign-in pages as well.
"""

import hmac
import io
import json
import re
import time
from types import SimpleNamespace

import pytest

from conftest import DEFAULT, leaks_key
from equanta import portfolio
from equanta.report import DISCLAIMER
from equanta.store import MemoryStore
from equanta.web.auth import AuthError, MemoryAuth, session_id_of
from equanta.web.early_access import MemoryDoNotEmail, MemoryEarlyAccess
from equanta.web.keys import MemoryKeyStore, authenticate, hash_key
from equanta.web.usage import MemoryUsage
from equanta.web.used_once import MemoryUsedOnce
from equanta.web.site import make_site
from equanta.web.supabase import RestError

SECRET = b"test-secret-0123456789abcdef"
EMAIL, PASSWORD = "alice@mail.test", "pw-SECRET-1234"
FORM = "application/x-www-form-urlencoded"
NAMES = ["Alpha HVAC", "Beta Plumbing", "Gamma Cleaning"]


# --- fake pages ---

CALLS: list[tuple[str, dict]] = []


def _page(name, nonce, csrf, account="", extra=""):
    return (f'<!doctype html><html><body><script nonce="{nonce}">1</script><main id="top"><h1>{name}</h1>'
            f'<p class="acct">{account}</p><input type="hidden" name="csrf" value="{csrf}">{extra}</main></body></html>')


def _home(results, cfg, today, *, nonce, csrf, account, tag=""):
    return _page("home", nonce, csrf, account, f"<p>n={len(results)} tag={tag} today={today}</p>")


def _portfolio(results, removed, cfg, today, *, nonce, csrf, account, tag="", undo=None):
    CALLS.append(("portfolio", {"undo": undo}))
    names = "|".join(n for _, n, _ in results_names(results))
    gone = "|".join(f"{i}:{n}:{d}" for i, n, d in removed)
    return _page("portfolio", nonce, csrf, account, f"<p>ranked={names}</p><p>removed={gone}</p><p>undo={undo}</p>")


def results_names(results):
    return [(r.listing.row, r.listing.label, "") for r in results]


def _listing(rank, total, result, cfg, today, *, notice="", nonce, csrf, account, tag="", stage_form=None,
             stage_error=""):
    return _page("listing", nonce, csrf, account,
                 f"<p>id={result.listing.row} rank={rank}/{total} status={result.listing.status} "
                 f"note={result.listing.note}</p><p class='notice'>{notice}</p><p class='alert'>{stage_error}</p>")


def _settings(cfg, keys, new_key, *, notes=None, notice="", nonce, csrf, account, tag="", owner=False,
              portfolio_industries=(), **_wishes):  # the industry boxes and the saved wishes: only the real page draws them
    CALLS.append(("settings", {"notes": notes, "owner": owner}))
    rows = ";".join(f"{k}:{label}:{made}" for k, label, made in keys)
    return _page("settings", nonce, csrf, account,
                 f"<p>keys={rows}</p><p>newkey={new_key or ''}</p><p class='notice'>{notice}</p>"
                 + ('<a href="/settings/early-access.csv">list</a>' if owner else ""))


USAGE_SEEN: list[dict] = []


def _usage(summary, cfg, *, nonce, csrf, account, tag=""):
    USAGE_SEEN.append({"summary": summary, "account": account})
    return _page("usage", nonce, csrf, account)


SIGNIN_SEEN = []  # the retry_in each fake sign-in page was given (None when not given)


def _signin(*, error="", google=True, email="", csrf, nonce, retry_in=None):
    SIGNIN_SEEN.append(retry_in)
    return _page("signin", nonce, csrf, "", f"<p>google={google}</p><p class='error'>{error}</p><p class='typed'>{email}</p>")


def _marketing(*, csrf, nonce, state="", error="", cfg=None):
    return _page("marketing", nonce, csrf, "", f"<p>state={state}</p><p class='error'>{error}</p>")


def _privacy(*, nonce, contact, limits="", csrf_lasts=""):
    return _page("privacy", nonce, "", "", f"<p>contact={contact}</p><p>limits={limits}</p><p>csrf={csrf_lasts}</p>")


def fake_views(**over):
    ns = dict(home=SimpleNamespace(render=_home), portfolio=SimpleNamespace(render=_portfolio),
              listing=SimpleNamespace(render=_listing), settings=SimpleNamespace(render=_settings),
              signin=SimpleNamespace(render=_signin), marketing=SimpleNamespace(render=_marketing),
              privacy=SimpleNamespace(render=_privacy), usage=SimpleNamespace(render=_usage))
    ns.update({k: SimpleNamespace(render=v) for k, v in over.items()})
    return SimpleNamespace(**ns)


# --- a tiny browser ---

class Clock:
    def __init__(self, now=1_000_000):
        self.now = now

    def __call__(self):
        return self.now


def life_cookie(secret, keep, start, seen, uid="alice", sid=""):
    """A signed sign-in clock cookie value, made the way the site makes it (for tests that plant cookies)."""
    body = f"{int(keep)}.{start}.{seen}.{uid}.{sid}"
    return body + "." + hmac.new(secret, b"life|" + body.encode(), "sha256").hexdigest()


class Resp:
    def __init__(self, status, headers, body):
        self.status = int(status.split()[0])
        self.headers = headers
        self.body = body.decode("utf-8", errors="replace")  # images are bytes: use .raw
        self.raw = body

    def header(self, name):
        found = [v for k, v in self.headers if k.lower() == name.lower()]
        return found[0] if found else None

    @property
    def location(self):
        return self.header("Location")

    @property
    def set_cookies(self):
        return [v for k, v in self.headers if k.lower() == "set-cookie"]

    @property
    def csp(self):
        return self.header("Content-Security-Policy")

    @property
    def nonce(self):
        return re.search(r"'nonce-([^']+)'", self.csp).group(1)

    def csrf(self):
        return re.search(r'name="csrf" value="([^"]+)"', self.body).group(1)


class Browser:
    def __init__(self, app, host="localhost", scheme="http"):
        self.app, self.host, self.scheme = app, host, scheme
        self.jar: dict[str, str] = {}
        self.log: list[Resp] = []
        self.page: Resp | None = None  # the page a form post would come from
        self.addr = "203.0.113.5"  # where the requests come from

    @property
    def origin(self):
        return f"{self.scheme}://{self.host}"

    def origin_sent(self):
        """The Origin header a real browser sends for a form on the current page.

        Chrome sends "null" when the page said `<meta name="referrer" content="no-referrer">`;
        otherwise it sends the site's own origin. A test can set the header itself with `headers=`.
        """
        if self.page is not None and re.search(r'<meta\s+name="referrer"\s+content="no-referrer"', self.page.body):
            return "null"
        if self.page is not None and self.page.header("Referrer-Policy") == "no-referrer":  # the header does the same
            return "null"
        return self.origin

    def request(self, method, path, form=None, *, raw=None, ctype=FORM, headers=None, drop=(), query=""):
        data = raw if raw is not None else (
            "&".join(f"{k}={v}" for k, v in form.items()).encode() if form is not None else b"")
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "HTTP_HOST": self.host,
            "wsgi.url_scheme": self.scheme, "wsgi.input": io.BytesIO(data),
            "CONTENT_LENGTH": str(len(data)), "SERVER_NAME": "x", "SERVER_PORT": "80", "REMOTE_ADDR": self.addr,
        }
        if method == "POST":
            environ["CONTENT_TYPE"] = ctype
            environ["HTTP_ORIGIN"] = self.origin_sent()
        cookies = {k: v for k, v in self.jar.items() if k not in drop}
        if cookies:
            environ["HTTP_COOKIE"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        for k, v in (headers or {}).items():
            key = k.upper().replace("-", "_")
            key = key if key == "CONTENT_LENGTH" else "HTTP_" + key
            if v is None:
                environ.pop(key, None)
            else:
                environ[key] = v
        seen = {}

        def start_response(status, hdrs):
            seen["s"], seen["h"] = status, hdrs

        body = b"".join(self.app(environ, start_response))
        resp = Resp(seen["s"], seen["h"], body)
        for c in resp.set_cookies:
            name, _, rest = c.partition("=")
            value = rest.split(";")[0]
            if "Max-Age=0" in c:
                self.jar.pop(name, None)
            else:
                self.jar[name] = value
        self.log.append(resp)
        if method == "GET" and resp.status == 200:
            self.page = resp
        return resp

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def follow(self, resp):
        """GET the page a redirect points to, query string and all."""
        path, _, query = resp.location.partition("#")[0].partition("?")  # a browser keeps the #part to itself
        return self.get(path, query=query)

    def post(self, path, form=None, csrf="auto", **kw):
        form = dict(form or {})
        if csrf == "auto":
            csrf = self.token()
        if csrf is not None:
            form["csrf"] = csrf
        return self.request("POST", path, form, **kw)

    def token(self):
        # the csrf value a page would put in its forms
        for path in ("/signin", "/settings"):  # the sign-in page first: a signed-out visit to /settings is remembered
            r = self.get(path)
            if r.status == 200:
                return r.csrf()
        raise AssertionError("no page to read a csrf value from")

    def login(self, email=EMAIL, password=PASSWORD):
        r = self.post("/signin", {"email": email, "password": password})
        return r


def seed(store, names=NAMES):
    with store.change() as data:
        for i, n in enumerate(names):
            portfolio.add(data, {"name": n, "asking_price": "600000", "revenue": "1500000", "sde": "200000",
                                 "industry": "HVAC", "years_in_business": "10", "reason_for_sale": "Retiring"},
                          source_url=f"https://example.test/l/{i}")


class Env:
    """One site with its parts, so tests can look inside."""

    def __init__(self, tmp_path=None, **kw):
        self.clock = kw.pop("clock", None) or Clock()
        self.auth = kw.pop("auth", None) or MemoryAuth(EMAIL, PASSWORD, user_id="alice", clock=self.clock,
                                                      ttl_seconds=100)
        self.stores: dict[str, MemoryStore] = {}
        self.keys = MemoryKeyStore(today=lambda: "2026-11-27")
        self.views = kw.pop("views", None) or fake_views()
        secure = kw.pop("secure_cookies", False)
        kw.setdefault("owners", [EMAIL])  # the test account owns the site
        self.usage = kw.setdefault("usage", MemoryUsage())  # Delete my account clears the usage counts too
        if secure:  # a live site needs both
            kw.setdefault("public_origin", "https://site.test")
            kw.setdefault("allowed_users", [EMAIL])
            kw.setdefault("early_access", MemoryEarlyAccess(DEFAULT.site.early_access_max_rows))
            kw.setdefault("do_not_email", MemoryDoNotEmail())
            kw.setdefault("used_once", MemoryUsedOnce(DEFAULT.site.signin_max_tracked))
        self.cfg = kw.pop("cfg", DEFAULT)
        self.app = make_site(self.cfg, self.store_for, self.auth, self.keys, secret=SECRET,
                             secure_cookies=secure, views=self.views, today=lambda: "2026-11-27",
                             clock=self.clock, **kw)
        self.secure = secure
        seed(self.store_for("alice"))

    def store_for(self, user_id):
        return self.stores.setdefault(user_id, MemoryStore())

    def life(self, keep=True, start=None, seen=None, token=None, uid="alice"):
        """A good sign-in clock cookie value for a planted session: signed in and last seen now by default,
        made for the login that `token` (an access token) belongs to."""
        now = self.clock()
        return life_cookie(SECRET, keep, now if start is None else start, now if seen is None else seen,
                           uid, session_id_of(token))

    def browser(self):
        return Browser(self.app, host="site.test" if self.secure else "localhost",
                       scheme="https" if self.secure else "http")

    def signed_in(self):
        b = self.browser()
        assert b.login().status == 303
        return b


@pytest.fixture
def env():
    CALLS.clear()
    return Env()


@pytest.fixture
def me(env):
    return env.signed_in()


def names_in(store):
    return [e["fields"]["name"] for e in store.read()["listings"]]


# --- signed out ---

@pytest.mark.parametrize("path", ["/portfolio", "/listing/1", "/settings", "/settings/early-access.csv", "/export"])
def test_signed_out_pages_go_to_signin(env, path):
    b = env.browser()
    r = b.get(path)
    assert (r.status, r.location) == (303, "/signin")


def test_signed_out_post_changes_nothing(env):
    b = env.browser()
    r = b.post("/listing/1/remove")
    assert (r.status, r.location) == (303, "/signin")
    assert names_in(env.store_for("alice")) == NAMES


def test_signin_page_renders_with_csrf_cookie(env):
    r = env.browser().get("/signin")
    assert r.status == 200 and "<h1>signin</h1>" in r.body
    assert any("eq_csrf=" in c for c in r.set_cookies)


# --- signing in ---

def test_signin_sets_http_only_cookies(env):
    b = env.browser()
    r = b.login()
    assert (r.status, r.location) == (303, "/dashboard")
    cookies = {c.split("=")[0]: c for c in r.set_cookies}
    for name in ("eq_at", "eq_rt"):
        c = cookies[name]
        assert "HttpOnly" in c and "SameSite=Lax" in c and "Path=/" in c
        assert f"Max-Age={DEFAULT.site.cookie_max_age_seconds}" in c
        assert "Secure" not in c
    assert b.get("/dashboard").status == 200


def test_secure_cookies_when_asked():
    e = Env(secure_cookies=True)
    b = e.browser()
    r = b.login()
    assert r.status == 303
    for c in r.set_cookies:
        assert c.startswith("__Host-eq_") and "; Secure" in c and "HttpOnly" in c and "Path=/" in c and "Domain" not in c
    assert b.get("/dashboard").status == 200


def test_signin_rotates_the_csrf_pair(env):
    b = env.browser()
    before = b.token()
    r = b.login()
    after = b.get("/settings").csrf()
    assert before != after
    assert any("eq_csrf=" in c for c in r.set_cookies)


def test_wrong_password_shows_error_and_sets_no_session(env):
    b = env.browser()
    r = b.login(password="nope-nope")
    assert r.status == 401 and BAD_TEXT in r.body
    assert not any(c.startswith(("eq_at", "eq_rt")) for c in r.set_cookies)
    assert "nope-nope" not in r.body
    assert b.get("/portfolio").location == "/signin"


BAD_TEXT = "do not match"


def test_wrong_email_is_the_same_error(env):
    r = env.browser().login(email="bob@mail.test")
    assert r.status == 401 and BAD_TEXT in r.body


def test_signed_in_visit_to_signin_goes_home(me):
    assert (me.get("/signin").status, me.get("/signin").location) == (303, "/dashboard")


def test_refresh_when_access_expired(env, me):
    old_at, old_rt = me.jar["eq_at"], me.jar["eq_rt"]
    env.clock.now += 101  # past the access token's life
    r = me.get("/portfolio")
    assert r.status == 200
    assert me.jar["eq_at"] != old_at and me.jar["eq_rt"] != old_rt
    assert any(c.startswith("eq_at=") and "HttpOnly" in c for c in r.set_cookies)
    assert me.get("/portfolio").status == 200


def test_refresh_failing_sends_to_signin_and_clears_cookies(env, me):
    env.clock.now += 101
    me.jar["eq_rt"] = "not-a-real-refresh-token"
    r = me.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=1")  # a sign-in that ended says so
    assert "eq_at" not in me.jar and "eq_rt" not in me.jar


def test_garbage_cookies_are_ignored(env):
    b = env.browser()
    b.jar.update({"eq_at": "bad value;<x>", "eq_rt": "../../etc"})
    assert b.get("/portfolio").location == "/signin?expired=1"


def test_signout_clears_cookies_and_revokes(env, me):
    at, rt = me.jar["eq_at"], me.jar["eq_rt"]
    r = me.post("/signout")
    assert (r.status, r.location) == (303, "/")
    assert "eq_at" not in me.jar and "eq_rt" not in me.jar
    assert sum("Max-Age=0" in c for c in r.set_cookies) >= 2
    assert env.auth.user(at) is None and env.auth.refresh(rt) is None
    # the old cookies no longer work
    me.jar.update({"eq_at": at, "eq_rt": rt})
    assert me.get("/portfolio").location == "/signin?expired=1"


def test_signout_with_expired_access_still_revokes(env, me):
    rt = me.jar["eq_rt"]
    env.clock.now += 101
    me.jar.pop("eq_at")
    me.post("/signout")
    assert env.auth.refresh(rt) is None


def test_signout_needs_csrf(env, me):
    r = me.post("/signout", csrf=None)
    assert r.status == 403
    assert me.get("/dashboard").status == 200


# --- CSRF and origin ---

def test_post_without_csrf_field_is_refused_and_changes_nothing(env, me):
    r = me.post("/listing/1/remove", csrf=None)
    assert r.status == 403
    assert names_in(env.store_for("alice")) == NAMES


def test_post_with_wrong_csrf_is_refused(env, me):
    assert me.post("/listing/1/remove", csrf="0" * 64).status == 403
    assert me.post("/listing/1/remove", csrf="").status == 403
    assert names_in(env.store_for("alice")) == NAMES


def test_post_without_csrf_cookie_is_refused(env, me):
    token = me.token()
    me.jar.pop("eq_csrf")
    assert me.post("/listing/1/remove", csrf=token).status == 403
    assert names_in(env.store_for("alice")) == NAMES


def test_csrf_value_is_tied_to_the_cookie(env, me):
    # an attacker who plants their own cookie still can't sign it
    token = me.token()
    me.jar["eq_csrf"] = "1" * 32
    assert me.post("/listing/1/remove", csrf=token).status == 403
    me.jar["eq_csrf"] = "not-hex"
    assert me.post("/listing/1/remove", csrf=token).status == 403
    assert names_in(env.store_for("alice")) == NAMES


@pytest.mark.parametrize("origin", ["http://evil.test", "null", "http://localhost.evil.test", "https://localhost",
                                    "http://localhost:81", ""])
def test_cross_origin_post_is_refused(env, me, origin):
    r = me.post("/listing/1/remove", headers={"Origin": origin})
    assert r.status == 403
    assert names_in(env.store_for("alice")) == NAMES


def test_origin_check_ignores_case(env, me):
    assert me.post("/listing/1/status", {"status": "contacted"}, headers={"Origin": "HTTP://LOCALHOST"}).status == 303


def test_no_origin_and_no_referer_on_a_session_post_is_refused(env, me):
    r = me.post("/listing/1/remove", headers={"Origin": None})
    assert r.status == 403
    assert names_in(env.store_for("alice")) == NAMES


def test_referer_stands_in_for_a_missing_origin(env, me):
    ok = me.post("/listing/1/status", {"status": "contacted"},
                 headers={"Origin": None, "Referer": "http://localhost/listing/1"})
    assert ok.status == 303
    bad = me.post("/listing/1/remove", headers={"Origin": None, "Referer": "http://evil.test/x"})
    assert bad.status == 403


def test_signin_form_works_without_origin_headers_before_a_session(env):
    b = env.browser()
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"Origin": None})
    assert r.status == 303


def test_signin_cross_origin_is_refused(env):
    b = env.browser()
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"Origin": "http://evil.test"})
    assert r.status == 403 and "eq_at" not in b.jar


def test_forged_host_header_is_refused(env):
    b = env.browser()
    b.host = "bad host!"
    assert b.get("/signin").status == 200  # a page needs no origin
    assert b.request("POST", "/signin", {"csrf": "x"}).status == 400


def test_public_origin_is_the_one_that_counts():
    e = Env(public_origin="https://equanta.example")
    b = e.browser()
    ok = b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"Origin": "https://equanta.example"})
    assert ok.status == 303
    bad = b.post("/signout", headers={"Origin": "http://localhost"})
    assert bad.status == 403


# --- form bodies ---

def test_form_must_be_urlencoded(env, me):
    r = me.request("POST", "/listing/1/remove", raw=b'{"csrf": "x"}', ctype="application/json")
    assert r.status == 415


def test_form_too_large(env, me):
    big = b"note=" + b"a" * (DEFAULT.site.form_max_bytes + 1)
    assert me.request("POST", "/listing/1/status", raw=big).status == 413


def test_form_with_bad_bytes_or_length(env, me):
    assert me.request("POST", "/listing/1/status", raw=b"note=\xff\xfe").status == 400
    assert me.request("POST", "/listing/1/status", raw=b"a=1", headers={"Content-Length": "abc"}).status == 400
    assert me.request("POST", "/listing/1/status", raw=b"a=1", headers={"Content-Length": "-5"}).status == 400


# --- listing actions ---

def test_listing_page(env, me):
    r = me.get("/listing/1")
    assert r.status == 200 and "id=1 rank=" in r.body and f"/{len(NAMES)}" in r.body
    assert me.get("/listing/999").status == 404
    assert me.get("/listing/abc").status == 404


def test_status_and_note_saved(env, me):
    r = me.post("/listing/1/status", {"status": "contacted", "note": "called+the+broker"})
    assert (r.status, r.location) == (303, "/listing/1?saved=1")  # post, redirect, get
    assert "no-store" == r.header("Cache-Control")
    r = me.follow(r)
    assert r.status == 200 and "Saved." in r.body
    assert "status=contacted" in r.body and "note=called the broker" in r.body
    entry = env.store_for("alice").read()["listings"][0]
    assert entry["status"] == "contacted" and entry["note"] == "called the broker"


def test_saved_notice_is_fixed_text_from_the_query_and_never_echoes_it(env, me):
    assert "Saved." in me.get("/listing/1", query="saved=1").body
    assert "Saved." not in me.get("/listing/1").body
    for q in ("saved=2", "saved=", "saved=yes", "saved=<script>alert(1)</script>", "notice=Saved."):
        r = me.get("/listing/1", query=q)
        assert r.status == 200 and "Saved." not in r.body and "script>alert" not in r.body, q


def test_a_reload_after_saving_does_not_resubmit(env, me):
    r = me.post("/listing/1/status", {"status": "nda"})
    me.follow(r)
    before = env.store_for("alice").read()
    me.follow(r)  # a reload is a GET
    assert env.store_for("alice").read() == before


def test_status_alone_keeps_the_note(env, me):
    me.post("/listing/1/status", {"status": "contacted", "note": "keep+me"})
    me.post("/listing/1/status", {"status": "nda"})
    entry = env.store_for("alice").read()["listings"][0]
    assert (entry["status"], entry["note"]) == ("nda", "keep me")


def test_bad_status_shows_the_message_as_a_notice(env, me):
    r = me.post("/listing/1/status", {"status": "bogus"})
    assert r.status == 400
    assert "class='alert'>Not changed:" in r.body  # shown once, in the form
    assert "class='notice'></p>" in r.body  # and not again as the top banner


def test_status_on_unknown_listing_is_404(env, me):
    assert me.post("/listing/77/status", {"status": "nda"}).status == 404


def test_remove_redirects_with_undo_and_restore_brings_it_back(env, me):
    r = me.post("/listing/2/remove")
    assert (r.status, r.location) == (303, "/portfolio?undo=2")
    assert names_in(env.store_for("alice")) == [NAMES[0], NAMES[2]]
    page = me.get("/portfolio", query="undo=2")
    assert "undo=(2, 'Beta Plumbing')" in page.body
    assert f"removed=2:{NAMES[1]}:2026-11-27" in page.body
    r = me.post("/listing/2/restore")
    assert (r.status, r.location) == (303, "/portfolio")
    assert names_in(env.store_for("alice")) == NAMES


def test_undo_is_only_for_a_listing_that_was_removed(env, me):
    for q in ("undo=1", "undo=abc", "undo=", "undo=99999999999999999999999", "undo=-1"):
        page = me.get("/portfolio", query=q)
        assert page.status == 200 and "undo=None" in page.body, q


def test_portfolio_render_without_undo_support_still_works(env):
    def old(results, removed, cfg, today, *, nonce, csrf, account, tag=""):  # no undo parameter
        return _page("old-portfolio", nonce, csrf, account)
    e = Env(views=fake_views(portfolio=old))
    b = e.signed_in()
    assert "old-portfolio" in b.get("/portfolio").body
    assert "old-portfolio" in b.get("/portfolio", query="undo=1").body


def test_remove_unknown_listing_is_404_and_restore_unknown_shows_notice(env, me):
    assert me.post("/listing/42/remove").status == 404
    r = me.post("/listing/42/restore")
    assert r.status == 400 and "no removed listing #42" in r.body and 'role="alert"' in r.body


def test_home_and_portfolio_pages_get_the_tag(env):
    e = Env(tag="Local preview")
    b = e.signed_in()
    assert "tag=Local preview" in b.get("/dashboard").body
    assert "ranked=" in b.get("/portfolio").body


def test_each_user_sees_only_their_own_portfolio():
    e = Env()
    other = MemoryAuth("bob@mail.test", "bob-pass-9999", user_id="bob", clock=e.clock, ttl_seconds=100)
    app_b = make_site(DEFAULT, e.store_for, other, e.keys, secret=SECRET, secure_cookies=False,
                      views=e.views, today=lambda: "2026-11-27")
    seed(e.store_for("bob"), ["Bob Only Co"])
    bob = Browser(app_b)
    assert bob.login("bob@mail.test", "bob-pass-9999").status == 303
    page = bob.get("/portfolio")
    assert "Bob Only Co" in page.body and "Alpha HVAC" not in page.body
    assert bob.get("/listing/2").status == 404  # alice's id 2 is not his


# --- Settings: keys, delete all ---

def test_create_key_shows_it_once_and_stores_only_the_hash(env, me):
    r = me.post("/settings/keys", {"label": "Work+laptop"})
    assert r.status == 200
    raw = re.search(r"newkey=(eq_[A-Za-z0-9_-]+)", r.body).group(1)
    assert authenticate(f"Bearer {raw}", env.keys) == "alice"
    assert raw not in repr(vars(env.keys)) and hash_key(raw) in repr(vars(env.keys))
    assert env.keys.list("alice") == [(hash_key(raw)[:16], "Work laptop", "2026-11-27")]
    assert raw not in (r.location or "") and not any(raw in c for c in r.set_cookies)
    # a later visit does not show it again
    assert raw not in me.get("/settings").body
    assert f"{hash_key(raw)[:16]}:Work laptop:2026-11-27" in me.get("/settings").body


def test_new_key_row_is_in_the_list_the_page_gets(env, me):
    me.post("/settings/keys", {"label": "first"})
    r = me.post("/settings/keys", {"label": "second"})
    ids = [k for k, label, made in env.keys.list("alice")]
    assert len(ids) == 2 and all(f"{i}:" in r.body for i in ids)


def test_a_page_that_fails_to_draw_does_not_leave_a_key_nobody_saw(env):
    def boom(cfg, keys, new_key, **k):
        if new_key:
            raise RuntimeError("view broke")
        return _settings(cfg, keys, new_key, **k)
    e = Env(views=fake_views(settings=boom))
    b = e.signed_in()
    assert b.post("/settings/keys", {"label": "lost"}).status == 500
    assert e.keys.list("alice") == []


def test_a_key_that_fails_to_save_is_never_shown(env):
    class Down(MemoryKeyStore):
        def add(self, *a, **k):
            raise RestError(503, "PGRST000")
    e = Env()
    e.keys.add = Down().add
    b = e.signed_in()
    r = b.post("/settings/keys", {"label": "x"})
    assert r.status == 502 and not leaks_key(r.body)


def test_two_key_creations_at_the_same_moment_cannot_pass_the_cap(env, me):
    # both pass the page's own count, then both store: the store itself refuses the one over the cap
    limit = DEFAULT.site.keys_max
    for i in range(limit - 1):
        env.keys.add("alice", hash_key(f"eq_fill{i}"), f"k{i}")
    real_add = env.keys.add

    def racing_add(uid, key_hash, label, limit=None):
        real_add("alice", hash_key("eq_other_request"), "Other", limit=limit)  # the other request stored first
        real_add(uid, key_hash, label, limit=limit)

    env.keys.add = racing_add
    r = me.post("/settings/keys", {"label": "mine"})
    assert r.status == 409 and "most keys allowed" in r.body and "eq_" not in r.body.replace("eq_csrf", "")
    assert len(env.keys.list("alice")) == limit and "mine" not in [l for _, l, _ in env.keys.list("alice")]


def test_key_label_is_cleaned_and_capped(env, me):
    me.post("/settings/keys", {"label": "%0A%0Dx%00%09" + "y" * 200})
    (_, label, _), = env.keys.list("alice")
    assert len(label) <= DEFAULT.site.key_label_max_chars
    assert all(c.isprintable() for c in label) and label.startswith("x y")
    me.post("/settings/keys", {"label": "+++"})
    assert env.keys.list("alice")[1][1] == "Key"


def test_key_count_is_capped(env, me):
    for _ in range(DEFAULT.site.keys_max):
        assert me.post("/settings/keys", {"label": "k"}).status == 200
    r = me.post("/settings/keys", {"label": "one-too-many"})
    assert r.status == 409 and "newkey=eq_" not in r.body
    assert len(env.keys.list("alice")) == DEFAULT.site.keys_max


def test_revoke_key(env, me):
    me.post("/settings/keys", {"label": "a"})
    raw_id = env.keys.list("alice")[0][0]
    r = me.post(f"/settings/keys/{raw_id}/revoke")
    assert (r.status, r.location) == (303, "/settings?done=revoked")
    assert "Key revoked." in me.follow(r).body
    assert env.keys.list("alice") == []


def test_cannot_revoke_another_users_key(env, me):
    env.keys.add("bob", hash_key("eq_bobs"), "phone")
    bob_id = hash_key("eq_bobs")[:16]
    r = me.post(f"/settings/keys/{bob_id}/revoke")
    assert r.status == 404
    assert authenticate("Bearer eq_bobs", env.keys) == "bob"


def test_revoke_with_an_odd_id_is_not_found(env, me):
    me.post("/settings/keys", {"label": "a"})
    for bad in ("abc", "*", "0" * 15, "G" * 16, "..%2f"):
        assert me.post(f"/settings/keys/{bad}/revoke").status in (404, 405)
    assert len(env.keys.list("alice")) == 1


def test_settings_gets_notes_only_when_the_assumptions_page_exists(env, me):
    me.get("/settings")
    assert CALLS[-1] == ("settings", {"notes": None, "owner": True})
    asm = SimpleNamespace(notes_from_toml=lambda text: ["note from " + text])
    views = fake_views()
    views.assumptions = asm
    e = Env(views=views, config_text="TOML TEXT")
    e.signed_in().get("/settings")
    assert CALLS[-1] == ("settings", {"notes": ["note from TOML TEXT"], "owner": True})


def test_delete_all_needs_the_word_delete(env, me):
    for word in ("", "Delete", "delete ", "yes", "DELETE"):
        r = me.post("/settings/delete-all", {"confirm": word.replace(" ", "+")})
        assert r.status == 400, word
    assert me.post("/settings/delete-all", csrf=me.token()).status == 400  # no confirm field at all
    assert names_in(env.store_for("alice")) == NAMES


def test_delete_all_empties_the_portfolio_and_mentions_the_mac(env, me):
    me.post("/listing/3/remove")
    r = me.post("/settings/delete-all", {"confirm": "delete"})
    assert (r.status, r.location) == (303, "/settings?done=deleted")
    page = me.follow(r).body
    assert "Mac" in page and "empty" in page
    data = env.store_for("alice").read()
    assert data["listings"] == [] and data.get("archived", []) == []
    assert "removed=" in me.get("/portfolio").body and "ranked=" in me.get("/portfolio").body


def test_settings_done_notice_is_fixed_text_and_never_echoes_the_query(env, me):
    for q in ("done=other", "done=", "done=<script>alert(1)</script>", "notice=Key+revoked."):
        r = me.get("/settings", query=q)
        assert r.status == 200 and "revoked" not in r.body and "empty" not in r.body and "script>alert" not in r.body, q


def test_a_failed_action_still_renders_its_message_at_the_post(env, me):
    r = me.post("/listing/1/status", {"status": "bogus"})
    assert r.status == 400 and r.location is None
    r = me.post("/settings/delete-all", {"confirm": "nope"})
    assert r.status == 400 and "Type" in r.body


def test_the_new_key_page_is_never_cached(env, me):
    r = me.post("/settings/keys", {"label": "k"})
    assert r.status == 200 and r.header("Cache-Control") == "no-store" and r.location is None


def test_delete_all_never_reuses_an_id(env, me):
    from equanta.actions import Actions
    old = [e["id"] for e in env.store_for("alice").read()["listings"]]
    me.post("/listing/3/remove")  # a removed listing's id is not reused either
    assert me.post("/settings/delete-all", {"confirm": "delete"}).status == 303
    saved = Actions(env.store_for("alice"), DEFAULT, today=lambda: "2026-11-27").add_listing(
        {"name": "Fresh Co"}, {}, source_url="https://example.test/fresh")
    assert saved.listing_id > max(old)
    assert env.store_for("alice").read()["next_id"] == saved.listing_id + 1


def test_delete_all_touches_only_this_user(env, me):
    seed(env.store_for("bob"), ["Bob Co"])
    me.post("/settings/delete-all", {"confirm": "delete"})
    assert names_in(env.store_for("bob")) == ["Bob Co"]


# --- export ---

def test_export_is_the_users_portfolio_as_a_download(env, me):
    seed(env.store_for("bob"), ["Bob Secret Co"])
    r = me.get("/export")
    assert r.status == 200
    assert r.header("Content-Type").startswith("application/json")
    assert r.header("Content-Disposition") == 'attachment; filename="equanta-portfolio-2026-11-27.json"'
    data = json.loads(r.body)
    assert [e["fields"]["name"] for e in data["listings"]] == NAMES
    assert "Bob Secret Co" not in r.body


def test_export_after_remove_keeps_archived(env, me):
    me.post("/listing/1/remove")
    assert json.loads(me.get("/export").body)["archived"][0]["id"] == 1


# --- static files ---

@pytest.mark.parametrize("name,ctype", [("style.css", "text/css"), ("app.js", "text/javascript"),
                                        ("favicon.svg", "image/svg+xml")])
def test_static_files(env, name, ctype):
    r = env.browser().get(f"/static/{name}")
    assert r.status == 200 and r.header("Content-Type").startswith(ctype)
    assert r.header("Cache-Control") == f"public, max-age={DEFAULT.site.static_cache_seconds}"
    assert r.header("X-Content-Type-Options") == "nosniff"
    assert r.raw and r.raw[:60]


def test_static_is_the_real_file(env):
    from pathlib import Path
    real = Path(__file__).resolve().parent.parent / "src" / "equanta" / "web" / "static" / "style.css"
    assert env.browser().get("/static/style.css").raw == real.read_bytes()


@pytest.mark.parametrize("path", ["/static/", "/static", "/static/nope.css", "/static/..", "/static/../site.py",
                                  "/static/../../config.toml", "/static/style.css/", "/static/style.css/x",
                                  "/static/%2e%2e/auth.py", "/static//etc/passwd", "/static/STYLE.CSS",
                                  "/static/app.js%00.css", "/static/__init__.py", "/static/style.css\x00"])
def test_static_has_no_path_tricks(env, path):
    r = env.browser().get(path)
    assert r.status == 404
    assert "def " not in r.body


def test_static_takes_get_only(env):
    r = env.browser().request("POST", "/static/style.css", {})
    assert r.status == 405 and "GET" in r.header("Allow")


# --- headers ---

def all_paths():
    return ["/signin", "/", "/dashboard", "/portfolio", "/listing/1", "/listing/404", "/settings", "/export", "/nope"]


def test_every_response_has_the_security_headers(env, me):
    reqs = [me.get(p) for p in all_paths()] + [me.post("/listing/1/status", {"status": "nda"}),
                                               me.post("/listing/1/remove", csrf="bad"), env.browser().get("/")]
    reqs.append(me.get("/static/app.js"))
    for r in reqs:
        csp = r.csp
        assert csp.startswith("default-src 'none'; script-src 'self' 'nonce-")
        for part in ("style-src 'self'", "img-src 'self'", "connect-src 'self'", "form-action 'self'",
                     "base-uri 'none'", "frame-ancestors 'none'"):
            assert part in csp, part
        assert "unsafe" not in csp and "*" not in csp
        assert r.header("X-Frame-Options") == "DENY"
        assert r.header("X-Content-Type-Options") == "nosniff"
        assert r.header("Referrer-Policy") == "same-origin"
        assert r.header("Cache-Control") in ("no-store", "private, no-store", f"public, max-age={DEFAULT.site.static_cache_seconds}")
    assert all(r.header("Cache-Control") in ("no-store", "private, no-store") for r in reqs if r.status == 200 and r.header("Content-Type").startswith("text/html"))


def test_nonce_is_fresh_and_matches_the_scripts(env, me):
    seen = set()
    for p in ("/signin", "/dashboard", "/portfolio", "/listing/1", "/settings"):
        r = me.get(p) if p != "/signin" else env.browser().get(p)
        assert r.status == 200, p
        scripts = re.findall(r"<script\b[^>]*>", r.body)
        assert scripts and all(f'nonce="{r.nonce}"' in s for s in scripts), p
        seen.add(r.nonce)
    assert len(seen) == 5


def test_error_pages_have_a_matching_nonce_too(env, me):
    r = me.get("/nope")
    assert r.status == 404
    assert all(f'nonce="{r.nonce}"' in s for s in re.findall(r"<script\b[^>]*>", r.body))


def test_form_action_allows_the_google_redirect_chain():
    auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True, ttl_seconds=100)
    auth.origin = "https://proj.supabase.example"
    e = Env(auth=auth)
    csp = e.browser().get("/signin").csp
    assert f"form-action 'self' https://proj.supabase.example {DEFAULT.site.google_origin};" in csp
    plain = Env().browser().get("/signin").csp
    assert "form-action 'self';" in plain and "google" not in plain


# --- real pages (those that exist on this base) ---

def real_views():
    from equanta.web.views import home, portfolio as pv, signin
    return fake_views(home=home.render, portfolio=pv.render, signin=signin.render)


def test_real_pages_work_through_the_site():
    e = Env(views=real_views())
    b = e.browser()
    sign = b.get("/signin")
    assert sign.status == 200 and DISCLAIMER in sign.body
    b.login()
    for path in ("/dashboard", "/portfolio"):
        r = b.get(path)
        assert r.status == 200 and "Traceback" not in r.body, path
        assert DISCLAIMER in r.body and EMAIL[0].upper() in r.body
        assert all(f'nonce="{r.nonce}"' in s or "src=" in s for s in re.findall(r"<script\b[^>]*>", r.body))
        assert not re.search(r"<[^>]+\sstyle=", r.body), "inline style would be blocked by the CSP"
        assert not re.search(r"\son[a-z]+=", r.body), "inline handlers would be blocked by the CSP"
    assert "Alpha HVAC" in b.get("/portfolio").body


def test_real_pages_forms_post_where_the_site_listens():
    e = Env(views=real_views())
    b = e.signed_in()
    b.post("/listing/1/remove")
    page = b.get("/portfolio").body
    actions = set(re.findall(r'<form[^>]*action="([^"]+)"', page))
    assert "/listing/1/restore" in actions
    assert actions <= {"/listing/1/restore", "/signout", "/signin"}, actions


# --- form size limits come from config ---

def test_form_field_limit_comes_from_config():
    from dataclasses import replace
    e = Env(cfg=replace(DEFAULT, site=replace(DEFAULT.site, form_max_fields=3)))
    b = e.signed_in()
    csrf = b.token()
    ok = b.post("/listing/1/status", {"status": "contacted", "note": "x"}, csrf=csrf)
    assert ok.status == 303
    many = b.post("/listing/1/status", {"status": "contacted", "note": "x", "a": "1", "b": "2"}, csrf=csrf)
    assert many.status == 400
    assert b.get("/listing/1", query="a=1&b=2&c=3&d=4").status == 200  # a long query string is just ignored


# --- the browser's Origin header on real forms ---

def every_real_page(e):
    """Bodies of every kind of page the real views draw, signed out and in."""
    b = e.browser()
    pages = [b.get("/signin"), b.login(password="wrong-password-1"), b.get("/nope"), b.get("/export")]
    pages.append(b.request("PUT", "/signin"))
    pages.append(b.post("/signout", csrf="bad"))
    b.login()
    for path in ("/", "/portfolio", "/listing/1", "/listing/404", "/settings"):
        pages.append(b.get(path))
    pages.append(b.post("/settings/keys", {"label": "k"}))
    pages.append(b.post("/listing/1/status", {"status": "bogus"}))
    pages.append(b.post("/settings/delete-all", {"confirm": "no"}))
    return pages


def test_no_real_page_sends_a_referrer_meta_that_hides_the_origin():
    from equanta.web.site import _RealViews
    pages = every_real_page(Env(views=_RealViews()))
    assert len(pages) > 10
    for r in pages:
        for tag in re.findall(r"<meta\b[^>]*>", r.body):
            if re.search(r'name="referrer"', tag):
                assert re.search(r'content="(same-origin|strict-origin)"', tag), tag


def test_real_forms_post_the_way_chrome_posts_them():
    from equanta.web.site import _RealViews
    e = Env(views=_RealViews())
    b = e.browser()
    page = b.get("/signin")
    assert b.origin_sent() == b.origin  # the page leaves Chrome's Origin alone
    assert b.post("/signin", {"email": EMAIL, "password": PASSWORD}, csrf=page.csrf()).status == 303
    for path, form in (("/listing/1/status", {"status": "contacted"}), ("/settings/keys", {"label": "k"}),
                       ("/listing/1/remove", {}), ("/signout", {})):
        b.get("/settings")
        assert b.post(path, form).status in (200, 303), path


def test_a_page_that_hides_the_referrer_would_break_every_form():
    # what the old meta did: the browser sends Origin: null and the site refuses it
    def hiding(*a, **kw):
        return _signin(*a, **kw).replace("<main", '<meta name="referrer" content="no-referrer"><main')
    e = Env(views=fake_views(signin=hiding))
    b = e.browser()
    csrf = b.get("/signin").csrf()
    assert b.origin_sent() == "null"
    assert b.post("/signin", {"email": EMAIL, "password": PASSWORD}, csrf=csrf).status == 403


def test_origin_null_is_refused_and_the_real_origin_passes(env, me):
    me.get("/settings")
    assert me.post("/listing/1/status", {"status": "contacted"}, headers={"Origin": "null"}).status == 403
    assert me.post("/listing/1/status", {"status": "contacted"}, headers={"Origin": me.origin}).status == 303


# --- secrets never leak ---

def test_no_token_or_password_in_any_body_or_location(env):
    b = env.browser()
    steps = [b.get("/signin"), b.login(password="wrong-password-1"), b.login()]
    tokens = [b.jar["eq_at"], b.jar["eq_rt"]]
    for path in all_paths():
        steps.append(b.get(path))
    steps.append(b.post("/listing/1/status", {"status": "nda", "note": "x"}))
    steps.append(b.post("/settings/keys", {"label": "k"}))
    steps.append(b.post("/listing/1/remove"))
    steps.append(b.post("/signout"))
    for r in steps:
        for secret in (*tokens, PASSWORD, "wrong-password-1"):
            assert secret not in r.body and secret not in (r.location or ""), (r.status, secret)
            assert not any(secret in v for k, v in r.headers if k.lower() not in ("set-cookie",)), (r.status, secret)
    assert tokens[0] not in b.log[-1].body


def test_csrf_secret_is_not_in_pages(env):
    b = env.browser()
    r = b.get("/signin")
    assert SECRET.decode() not in r.body
    assert r.csrf() != b.jar["eq_csrf"]  # the form carries the HMAC, never the cookie value


# --- allowed users ---

def test_allowed_users_by_email_and_by_id():
    for allow in ({"Alice@Mail.test"}, {"alice"}):
        e = Env(allowed_users=allow)
        assert e.signed_in().get("/dashboard").status == 200


def test_anyone_else_is_refused_at_signin():
    e = Env(allowed_users={"someone-else@mail.test"})
    b = e.browser()
    r = b.login()
    assert r.status == 403 and "eq_at" not in b.jar and "eq_rt" not in b.jar
    assert not any(c.startswith(("eq_at", "eq_rt")) for c in r.set_cookies)
    assert not e.auth._access  # the login was ended


def test_a_session_for_a_user_not_on_the_list_is_signed_out():
    e = Env(allowed_users={"someone-else@mail.test"})
    s = e.auth.password(EMAIL, PASSWORD)
    b = e.browser()
    b.jar.update({"eq_at": s.access_token, "eq_rt": s.refresh_token, "eq_ses": e.life(token=s.access_token)})
    r = b.get("/portfolio")
    assert r.status == 403 and NOT_ALLOWED_TEXT in r.body
    assert e.auth.user(s.access_token) is None
    assert "eq_at" not in b.jar and "eq_rt" not in b.jar


NOT_ALLOWED_TEXT = "not set up"


# --- too many wrong passwords ---

class CountingAuth(MemoryAuth):
    def __init__(self, **kw):
        super().__init__(EMAIL, PASSWORD, user_id="alice", ttl_seconds=100, **kw)
        self.tries: list[str] = []

    def password(self, email, password):
        self.tries.append(email)
        return super().password(email, password)


MAX = DEFAULT.site.signin_max_failures
WINDOW = DEFAULT.site.signin_lockout_seconds


def limited_env(**kw):
    clock = Clock()
    auth = CountingAuth(clock=clock)
    e = Env(auth=auth, clock=clock, **kw)
    return e, auth


def wrong(b, n, email=EMAIL):
    return [b.login(email=email, password="wrong-pass-9999") for _ in range(n)]


def test_wrong_password_is_still_a_plain_401_until_the_limit():
    e, auth = limited_env()
    rs = wrong(e.browser(), MAX)
    assert [r.status for r in rs] == [401] * MAX and all(BAD_TEXT in r.body for r in rs)
    assert len(auth.tries) == MAX


def test_after_the_limit_signin_is_locked_and_auth_is_not_asked():
    e, auth = limited_env()
    b = e.browser()
    wrong(b, MAX)
    asked = len(auth.tries)
    r = b.login()  # even the right password
    minutes = WINDOW // 60
    assert r.status == 429 and f"Too many tries. Wait {minutes} minutes and try again." in r.body
    assert len(auth.tries) == asked
    assert not any(c.startswith(("eq_at", "eq_rt")) for c in r.set_cookies)
    assert b.get("/portfolio").location == "/signin"


def test_lockout_wording_counts_down_and_says_one_minute():
    e, _ = limited_env()
    b = e.browser()
    wrong(b, MAX)
    e.clock.now += 60
    assert f"Wait {WINDOW // 60 - 1} minutes" in b.login().body
    e.clock.now += WINDOW - 60 - 30  # 30 seconds left
    assert "Wait 1 minute and try again." in b.login().body


def test_lockout_window_expires_and_attempts_during_it_do_not_extend_it():
    e, auth = limited_env()
    b = e.browser()
    wrong(b, MAX)
    e.clock.now += WINDOW - 1
    assert b.login().status == 429  # still locked; this try is not counted
    e.clock.now += 1
    assert b.login().status == 303  # the window is over
    assert auth.tries[-1] == EMAIL


def test_the_count_starts_again_after_the_window():
    e, _ = limited_env()
    b = e.browser()
    wrong(b, MAX - 1)
    e.clock.now += WINDOW  # those old tries no longer count
    wrong(b, MAX - 1)
    assert b.login().status == 303


def test_a_success_clears_that_emails_count():
    e, _ = limited_env()
    wrong(e.browser(), MAX - 1)
    assert e.browser().login().status == 303
    b = e.browser()
    b.addr = "198.51.100.9"  # the address count is separate, so use a new address here
    wrong(b, MAX - 1)
    assert b.login().status == 303


def test_the_pair_is_counted_whatever_the_emails_case_or_spacing():
    e, auth = limited_env()
    b = e.browser()
    for i in range(MAX):
        b.login(email=EMAIL.upper() if i % 2 else f" {EMAIL} ", password="wrong-pass-9999")
    asked = len(auth.tries)
    assert b.login().status == 429 and len(auth.tries) == asked


def test_a_stranger_cannot_lock_the_owner_out():
    e, auth = limited_env()
    stranger = e.browser()
    stranger.addr = "198.51.100.66"
    wrong(stranger, MAX)
    assert stranger.login().status == 429  # the stranger is locked
    asked = len(auth.tries)
    owner = e.browser()  # another address
    assert owner.login().status == 303 and len(auth.tries) == asked + 1


def test_many_addresses_on_one_email_trip_the_email_only_limit():
    per_email = DEFAULT.site.signin_max_failures_per_email
    e, auth = limited_env()
    for i in range(per_email):
        b = e.browser()
        b.addr = f"10.{i // 200}.{i % 200}.7"  # a new address every time, so no pair or address limit trips
        b.login(email=EMAIL.upper() if i % 2 else f" {EMAIL} ", password="wrong-pass-9999")
    asked = len(auth.tries)
    owner = e.browser()
    owner.addr = "192.0.2.77"
    assert owner.login().status == 429 and len(auth.tries) == asked


def test_the_address_is_counted_whatever_the_email():
    e, auth = limited_env()
    b = e.browser()
    for i in range(MAX):
        b.login(email=f"guess{i}@mail.test", password="wrong-pass-9999")
    asked = len(auth.tries)
    assert b.login().status == 429 and len(auth.tries) == asked
    other = e.browser()
    other.addr = "198.51.100.9"
    assert other.login().status == 303  # another address and another email is fine


def test_right_passwords_are_not_counted():
    e, _ = limited_env()
    b = e.browser()
    for _ in range(MAX * 3):
        assert b.login().status == 303


def test_an_auth_outage_is_not_counted():
    from equanta.web.auth import AuthError
    e, auth = limited_env()
    b = e.browser()
    real = auth.password
    auth.password = lambda *a: (_ for _ in ()).throw(AuthError(None, reason="down"))
    for _ in range(MAX * 2):
        assert b.login().status != 429
    auth.password = real
    assert b.login().status == 303


def test_an_email_over_the_limit_is_refused_before_counting_or_asking_auth():
    cap = DEFAULT.site.signin_email_max_chars
    e, auth = limited_env()
    b = e.browser()
    long = "a" * (cap - len("@x.test") + 1) + "@x.test"
    assert len(long) == cap + 1
    for _ in range(MAX * 2):
        r = b.login(email=long, password="x")
        assert r.status == 400 and "That email address is too long." in r.body
    assert auth.tries == []
    assert b.login().status == 303  # nothing was counted against this address
    edge = "a" * (cap - len("@x.test")) + "@x.test"
    assert b.login(email=edge, password="x").status == 401  # exactly at the limit goes through
    assert auth.tries[-1] == edge


def test_forwarded_for_is_ignored_by_default():
    e, auth = limited_env()
    b = e.browser()
    for i in range(MAX):
        b.post("/signin", {"email": f"guess{i}@mail.test", "password": "x"},
               headers={"X-Forwarded-For": f"10.0.0.{i}"})
    asked = len(auth.tries)
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"X-Forwarded-For": "10.9.9.9"})
    assert r.status == 429 and len(auth.tries) == asked  # a faked header does not reset the count


def hops_env(hops):
    from dataclasses import replace
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, trusted_proxy_hops=hops))
    return limited_env(cfg=cfg)


def test_the_entry_the_trusted_proxy_added_is_used_and_a_faked_first_hop_does_not_help():
    e, auth = hops_env(1)
    b = e.browser()
    for i in range(MAX):  # the client forges a new first entry every time; the proxy appends the real one last
        b.post("/signin", {"email": f"guess{i}@mail.test", "password": "x"},
               headers={"X-Forwarded-For": f"10.{i}.0.1, 172.16.0.9, 10.1.1.1"})
    asked = len(auth.tries)
    forged = b.post("/signin", {"email": EMAIL, "password": PASSWORD},
                    headers={"X-Forwarded-For": "10.77.7.7, 10.1.1.1"})
    assert forged.status == 429 and len(auth.tries) == asked
    other = b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"X-Forwarded-For": "10.2.2.2"})
    assert other.status == 303  # a different last entry is a different client


def test_two_trusted_hops_take_the_second_entry_from_the_end():
    e, auth = hops_env(2)
    b = e.browser()
    for i in range(MAX):
        b.post("/signin", {"email": f"guess{i}@mail.test", "password": "x"},
               headers={"X-Forwarded-For": f"10.{i}.0.1, 10.1.1.1, 172.16.0.{i}"})
    asked = len(auth.tries)
    same = b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"X-Forwarded-For": "1.1.1.1, 10.1.1.1, 172.16.0.99"})
    assert same.status == 429 and len(auth.tries) == asked


def test_fewer_entries_than_hops_falls_back_to_the_connection_address():
    e, auth = hops_env(3)
    b = e.browser()
    for i in range(MAX):
        b.post("/signin", {"email": f"guess{i}@mail.test", "password": "x"}, headers={"X-Forwarded-For": f"10.0.0.{i}, 10.0.1.1"})
    asked = len(auth.tries)
    assert b.post("/signin", {"email": EMAIL, "password": PASSWORD}).status == 429 and len(auth.tries) == asked


def test_a_trusted_entry_that_is_not_an_address_falls_back():
    e, auth = hops_env(1)
    b = e.browser()
    for i in range(MAX):
        b.post("/signin", {"email": f"guess{i}@mail.test", "password": "x"}, headers={"X-Forwarded-For": "<script>"})
    assert b.post("/signin", {"email": EMAIL, "password": PASSWORD}, headers={"X-Forwarded-For": ""}).status == 429


def make_limiter(max_tracked=1000, clock=None):
    from equanta.web.site import _Limiter
    clock = clock or Clock()
    return _Limiter(WINDOW, max_tracked, clock), clock


def key(n):
    from equanta.web.site import _digest
    return _digest("k", str(n))


def test_the_limiter_forgets_old_keys():
    lim, clock = make_limiter()
    for i in range(50):
        lim.attempt([(key(i), MAX)])
    assert len(lim._hits) == 50
    clock.now += WINDOW
    lim.attempt([(key("fresh"), MAX)])
    assert list(lim._hits) == [key("fresh")]


def test_the_limiter_sweeps_at_most_once_per_window():
    from equanta.web.site import _Limiter
    sweeps = []

    class Counting(_Limiter):
        def _sweep(self, now):
            sweeps.append(now)
            super()._sweep(now)

    clock = Clock()
    lim = Counting(WINDOW, 1000, clock)
    for i in range(100):
        lim.attempt([(key(i), MAX)])
    assert sweeps == []
    clock.now += WINDOW
    for i in range(100):
        lim.attempt([(key(i), MAX)])
    assert len(sweeps) == 1
    clock.now += WINDOW - 1
    lim.attempt([(key(1), MAX)])
    assert len(sweeps) == 1


def test_the_limiter_keeps_at_most_max_tracked_and_drops_the_oldest():
    lim, _ = make_limiter(max_tracked=10)
    for i in range(50):
        lim.attempt([(key(i), MAX)])
    assert len(lim._hits) == 10
    assert list(lim._hits) == [key(i) for i in range(40, 50)]


def test_the_limiter_table_holds_hashes_not_emails():
    e, _ = limited_env()
    e.browser().login(email=EMAIL, password="wrong-pass-9999")
    from equanta.web import site as site_module
    seen = []
    real = site_module._Limiter.attempt

    def spy(self, limits):
        seen.extend(k for k, _ in limits)
        return real(self, limits)

    site_module._Limiter.attempt = spy
    try:
        e.browser().login(email=EMAIL, password="wrong-pass-9999")
    finally:
        site_module._Limiter.attempt = real
    assert len(seen) == 3 and all(isinstance(k, bytes) and len(k) == 32 for k in seen)
    assert EMAIL.encode() not in b"".join(seen)


def test_the_limiter_counts_exactly_the_limit_across_threads():
    import threading
    lim, _ = make_limiter()
    n = MAX * 8
    start = threading.Barrier(n)
    out = []

    def go():
        start.wait(timeout=5)
        out.append(lim.attempt([(key("same"), MAX)])[0])

    threads = [threading.Thread(target=go) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert out.count(0) == MAX and len(out) == n


def test_parallel_wrong_posts_cannot_all_pass_the_check():
    import threading
    e, auth = limited_env()
    n = MAX + 4
    entered, release = [], threading.Event()
    lock = threading.Lock()

    def slow_password(email, password):  # a slow auth call: tries overlap
        with lock:
            entered.append(email)
        release.wait(timeout=5)
        return None

    auth.password = slow_password
    browsers = [e.browser() for _ in range(n)]
    tokens = [b.token() for b in browsers]
    results = []

    def go(b, tok):
        results.append(b.request("POST", "/signin", {"email": EMAIL, "password": "x", "csrf": tok}).status)

    threads = [threading.Thread(target=go, args=(b, t)) for b, t in zip(browsers, tokens)]
    for t in threads:
        t.start()
    deadline = time.time() + 5
    while len(results) < n - MAX and time.time() < deadline:  # the locked ones answer at once
        time.sleep(0.005)
    try:
        assert results.count(429) == n - MAX
        assert len(entered) == MAX  # only the allowed tries reached the password check
    finally:
        release.set()
        for t in threads:
            t.join(timeout=5)
    assert sorted(results) == sorted([401] * MAX + [429] * (n - MAX))


def test_a_locked_signin_with_the_real_page_renders_the_message():
    from equanta.web.site import _RealViews
    e, _ = limited_env(views=_RealViews())
    b = e.browser()
    wrong(b, MAX)
    r = b.login()
    assert r.status == 429 and "Too many tries." in r.body and 'name="password"' in r.body


ODD_EMAIL = 'a"><b>x</b>@x.test'
ODD_ESCAPED = "a&quot;&gt;&lt;b&gt;x&lt;/b&gt;@x.test"
SECRET_PASSWORD = "Pw-never-echoed-4417"


def _echo_is_safe(r):
    assert f'value="{ODD_ESCAPED}"' in r.body and ODD_EMAIL not in r.body and "<b>x</b>" not in r.body
    assert SECRET_PASSWORD not in r.body


def test_a_refused_signin_403_echoes_the_email_escaped_and_never_the_password():
    from equanta.web.site import _RealViews
    auth = MemoryAuth(ODD_EMAIL, SECRET_PASSWORD, user_id="alice", ttl_seconds=100)
    e = Env(auth=auth, views=_RealViews(), allowed_users={"someone-else@mail.test"})
    r = e.browser().login(email=ODD_EMAIL, password=SECRET_PASSWORD)
    assert r.status == 403
    _echo_is_safe(r)


def test_a_locked_signin_429_echoes_the_email_escaped_and_never_the_password():
    from equanta.web.site import _RealViews
    clock = Clock()
    auth = CountingAuth(clock=clock)
    e = Env(auth=auth, clock=clock, views=_RealViews())
    b = e.browser()
    wrong(b, MAX, email=ODD_EMAIL)
    r = b.login(email=ODD_EMAIL, password=SECRET_PASSWORD)
    assert r.status == 429 and "Too many tries." in r.body
    _echo_is_safe(r)


def test_google_sign_in_is_not_counted_as_a_password_try():
    e, auth = limited_env()
    b = e.browser()
    wrong(b, MAX - 1)
    assert b.get("/auth/callback", query="code=abc").status in (302, 303, 400)
    assert b.login().status == 303


# --- sign-in down ---

class DownAuth(MemoryAuth):
    def __init__(self, **kw):
        super().__init__(EMAIL, PASSWORD, user_id="alice", ttl_seconds=100)
        self.down = set(kw.get("down", ("password", "user", "refresh", "google_finish")))

    def _maybe(self, what):
        if what in self.down:
            raise AuthError(503, "unexpected_failure", "SECRET-DETAIL")

    def password(self, email, password):
        self._maybe("password")
        return super().password(email, password)

    def user(self, token):
        self._maybe("user")
        return super().user(token)

    def refresh(self, token):
        self._maybe("refresh")
        return super().refresh(token)


def _leaks_503(body):
    # A bare "503" can sit inside a random token, so look for the real leak forms.
    return bool(re.search(r"(status|code|error|http)\W{0,3}503|503\W{0,3}(error|unavailable|service)"
                          r"|RestError|AuthError|unexpected_failure", body, re.I))


def test_auth_down_is_a_plain_502_page():
    e = Env(auth=DownAuth())
    b = e.browser()
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD})
    assert r.status == 502 and "Sign-in is unavailable right now" in r.body
    assert "SECRET-DETAIL" not in r.body and not _leaks_503(r.body)
    b.jar.update({"eq_at": "sometoken", "eq_ses": e.life()})
    r = b.get("/portfolio")
    assert r.status == 502 and "Sign-in is unavailable right now" in r.body
    # the sign-in form still shows, even with a leftover cookie, and static files need no sign-in
    assert b.get("/signin").status == 200 and b.get("/static/style.css").status == 200


# --- Google ---

@pytest.fixture
def goog():
    auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True, ttl_seconds=100)
    return Env(auth=auth)


def start_google(b):
    r = b.post("/signin/google")
    assert r.status == 303
    return r


def test_google_start_sets_a_short_lived_verifier_cookie_and_redirects(goog):
    b = goog.browser()
    b.get("/signin")
    r = start_google(b)
    assert r.location.startswith("http://localhost/auth/callback?code=")
    c = next(c for c in r.set_cookies if c.startswith("eq_pkce="))
    assert "HttpOnly" in c and "SameSite=Lax" in c and f"Max-Age={DEFAULT.site.google_verifier_seconds}" in c
    verifier = b.jar["eq_pkce"]
    assert verifier not in r.location and verifier not in r.body


def test_google_round_trip_signs_in(goog):
    b = goog.browser()
    b.get("/signin")
    r = start_google(b)
    code_path = r.location.removeprefix("http://localhost")
    path, _, query = code_path.partition("?")
    done = b.get(path, query=query)
    assert (done.status, done.location) == (303, "/dashboard")
    assert "eq_pkce" not in b.jar and "eq_at" in b.jar
    assert any("HttpOnly" in c for c in done.set_cookies if c.startswith("eq_at"))
    assert b.get("/dashboard").status == 200
    # the code works once
    b2 = goog.browser()
    b2.jar["eq_pkce"] = "x" * 43
    assert b2.get(path, query=query).status == 401


def test_google_callback_without_the_verifier_cookie_is_refused(goog):
    b = goog.browser()
    b.get("/signin")
    r = start_google(b)
    path, _, query = r.location.removeprefix("http://localhost").partition("?")
    b.jar.pop("eq_pkce")
    done = b.get(path, query=query)
    assert done.status == 400 and "eq_at" not in b.jar


def test_google_callback_with_a_wrong_verifier_is_refused(goog):
    b = goog.browser()
    b.get("/signin")
    r = start_google(b)
    path, _, query = r.location.removeprefix("http://localhost").partition("?")
    b.jar["eq_pkce"] = "w" * 43
    done = b.get(path, query=query)
    assert done.status == 401 and "eq_at" not in b.jar and "eq_pkce" not in b.jar


@pytest.mark.parametrize("query", ["", "error=access_denied&error_description=No", "code=", "code=a b", "code=" + "a" * 5000])
def test_google_callback_odd_queries(goog, query):
    b = goog.browser()
    b.jar["eq_pkce"] = "v" * 43
    r = b.get("/auth/callback", query=query)
    assert r.status == 400 and "eq_at" not in b.jar


def test_google_off_refuses_the_start(env):
    b = env.browser()
    b.get("/signin")
    r = b.post("/signin/google")
    assert r.status == 400 and "not set up" in r.body and "eq_pkce" not in b.jar


def test_google_start_needs_csrf(goog):
    b = goog.browser()
    b.get("/signin")
    assert b.post("/signin/google", csrf="bad").status == 403


def test_google_return_uses_the_public_origin():
    auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True, ttl_seconds=100)
    e = Env(auth=auth, public_origin="https://equanta.example/")
    b = e.browser()
    b.get("/signin")
    r = b.post("/signin/google", headers={"Origin": "https://equanta.example"})
    assert r.location.startswith("https://equanta.example/auth/callback?code=")


def test_google_user_not_allowed_is_signed_out():
    auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True, ttl_seconds=100)
    e = Env(auth=auth, allowed_users={"nobody@mail.test"})
    b = e.browser()
    b.get("/signin")
    r = start_google(b)
    path, _, query = r.location.removeprefix("http://localhost").partition("?")
    done = b.get(path, query=query)
    assert done.status == 403 and "eq_at" not in b.jar


# --- errors ---

def test_a_view_that_crashes_gives_a_generic_500(env):
    def boom(*a, **k):
        raise RuntimeError("secret internal detail /Users/x/.ssh token=abc")
    e = Env(views=fake_views(home=boom))
    b = e.signed_in()
    r = b.get("/dashboard")
    assert r.status == 500 and "secret" not in r.body and "RuntimeError" not in r.body and "Traceback" not in r.body
    assert "Something went wrong" in r.body


def test_store_down_is_a_502_without_details(env):
    class Down:
        label = "online"

        def read(self):
            raise RestError(503, "PGRST000")

        def change(self):
            raise RestError(503, "PGRST000")
    e = Env()
    e.stores["alice"] = Down()
    b = e.signed_in()
    for path in ("/dashboard", "/portfolio", "/listing/1", "/export"):
        r = b.get(path)
        assert r.status == 502 and "PGRST000" not in r.body and not _leaks_503(r.body), path
    r = b.post("/listing/1/status", {"status": "nda"})
    assert r.status == 502 and "PGRST000" not in r.body


def test_unexpected_store_error_is_a_generic_500():
    class Weird:
        label = "x"

        def read(self):
            raise ValueError("/secret/path/portfolio.json is broken")
    e = Env()
    e.stores["alice"] = Weird()
    r = e.signed_in().get("/dashboard")
    assert r.status == 500 and "/secret/path" not in r.body


def test_unknown_path_and_wrong_method(env, me):
    assert me.get("/nope").status == 404
    assert me.get("/portfolio/").status == 404
    r = me.request("POST", "/portfolio", {})
    assert r.status == 405 and r.header("Allow") == "GET"
    r = me.get("/listing/1/remove")
    assert r.status == 405 and r.header("Allow") == "POST"
    assert me.request("DELETE", "/portfolio").status == 405


def test_head_is_like_get_without_a_body(env):
    r = env.browser().request("HEAD", "/signin")
    assert r.status == 200 and r.raw == b"" and int(r.header("Content-Length")) > 0


def _site_args(**kw):
    base = dict(secret=SECRET)
    if kw.get("secure_cookies"):  # a live site must say where early-access emails are kept
        base["early_access"] = MemoryEarlyAccess(DEFAULT.site.early_access_max_rows)
        base["do_not_email"] = MemoryDoNotEmail()
        base["used_once"] = MemoryUsedOnce(DEFAULT.site.signin_max_tracked)
        base["owners"] = [EMAIL]
        base["usage"] = MemoryUsage()  # and where usage counts are kept
    base.update(kw)
    return make_site(DEFAULT, lambda u: MemoryStore(), MemoryAuth(EMAIL, PASSWORD, ttl_seconds=100),
                     MemoryKeyStore(), **base)


def test_a_short_secret_is_refused():
    with pytest.raises(ValueError, match="secret"):
        _site_args(secret=b"short", secure_cookies=False)
    with pytest.raises(ValueError, match="secret"):
        _site_args(secret="text" * 10, secure_cookies=False)


def test_a_live_site_needs_its_own_address():
    with pytest.raises(ValueError, match="public_origin"):
        _site_args(secure_cookies=True, allowed_users=[EMAIL])
    with pytest.raises(ValueError, match="public_origin"):
        _site_args(secure_cookies=True, allowed_users=[EMAIL], public_origin="")


@pytest.mark.parametrize("bad", ["http://equanta.example", "equanta.example", "https://equanta.example/",
                                 "https://equanta.example/app", "https://u@equanta.example", "https://equanta.example?x=1",
                                 "https://equanta.example#top", "https://equanta.example:abc", "https://", "ftp://equanta.example",
                                 " https://equanta.example", "https://equanta.example:99999"])
def test_a_live_sites_address_must_be_a_plain_https_origin(bad):
    with pytest.raises(ValueError, match="public_origin"):
        _site_args(secure_cookies=True, allowed_users=[EMAIL], public_origin=bad)


@pytest.mark.parametrize("good", ["https://equanta.example", "https://equanta.example:8443", "https://sub.equanta.example"])
def test_a_live_sites_address_can_be_host_or_host_and_port(good):
    _site_args(secure_cookies=True, allowed_users=[EMAIL], public_origin=good)


def test_a_live_site_needs_the_account_lock():
    with pytest.raises(ValueError, match="allowed_users"):
        _site_args(secure_cookies=True, public_origin="https://equanta.example")
    # an empty list is a lock too (nobody gets in); only "not given" is refused
    _site_args(secure_cookies=True, public_origin="https://equanta.example", allowed_users=[])


def test_the_preview_needs_neither():
    _site_args(secure_cookies=False)


def test_nothing_is_printed(env, me, capsys):
    me.get("/")
    me.post("/listing/1/remove", csrf="bad")
    me.get("/nope")
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


# --- screening on the site: the pages are told only when it is off ---

def test_the_pages_get_the_screening_off_flag_only_when_the_site_has_no_reader():
    seen = {}

    def marketing(*, csrf, nonce, state="", error="", screening=True, cfg=None):
        seen["marketing"] = screening
        return _marketing(csrf=csrf, nonce=nonce)

    def settings(cfg, keys, new_key, *, notes=None, notice="", nonce, csrf, account, tag="", owner=False, screening=True, **_wishes):
        seen["settings"] = screening
        return _settings(cfg, keys, new_key, nonce=nonce, csrf=csrf, account=account)

    def home(results, cfg, today, *, nonce, csrf, account, tag="", screening=True):
        seen["home"] = screening
        return _home(results, cfg, today, nonce=nonce, csrf=csrf, account=account)

    def portfolio_page(results, removed, cfg, today, *, nonce, csrf, account, tag="", undo=None, screening=True):
        seen["portfolio"] = screening
        return _portfolio(results, removed, cfg, today, nonce=nonce, csrf=csrf, account=account)

    for on in (True, False):
        env = Env(views=fake_views(marketing=marketing, settings=settings, home=home, portfolio=portfolio_page),
                  screening=on)
        env.browser().get("/")
        b = env.signed_in()
        b.get("/settings")
        b.get("/dashboard")
        b.get("/portfolio")
        assert seen == {"marketing": on, "settings": on, "home": on, "portfolio": on}, on


def test_the_real_pages_follow_the_flag_end_to_end():
    from equanta.web.site import _RealViews
    on = Env(views=_RealViews())
    off = Env(views=_RealViews(), screening=False)
    assert "through Anthropic" in on.browser().get("/").body
    assert "through Anthropic" not in off.browser().get("/").body
    assert "Screening on the site: off" in off.signed_in().get("/settings").body
    assert "Screening on the site" not in on.signed_in().get("/settings").body
    for path in ("/dashboard", "/portfolio"):  # empty portfolios show the next step
        for env, mac_only in ((on, False), (off, True)):
            b = env.signed_in()
            with env.store_for("alice").change() as data:
                data["listings"].clear()
            body = b.get(path).body
            assert ("Claude on your Mac (the Equanta connector)" in body and "from the extension" not in body) is mac_only, (path, mac_only)


# --- keep me signed in ---

def _cookie(resp, name):
    return next((c for c in resp.set_cookies if c.startswith(f"{name}=")), None)


def _has_age(cookie):
    return cookie is not None and "Max-Age=" in cookie


AGE = f"Max-Age={DEFAULT.site.cookie_max_age_seconds}"


def _clock_of(resp):
    """(keep, signed in, last seen) from the clock cookie a response sent, checked against the signature."""
    value = _cookie(resp, "eq_ses").partition("=")[2].split(";")[0]
    keep, start, seen, uid, sid, mac = value.split(".")
    assert value == life_cookie(SECRET, keep == "1", int(start), int(seen), uid, sid)
    return keep == "1", int(start), int(seen)


def _kept(env, b):
    value = b.jar["eq_ses"]
    keep, start, seen, uid, sid, mac = value.split(".")
    assert value == life_cookie(SECRET, keep == "1", int(start), int(seen), uid, sid)
    return keep == "1"


def test_ticked_box_keeps_the_long_cookies(env):
    b = env.browser()
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "1"})
    assert r.status == 303
    for name in ("eq_at", "eq_rt", "eq_csrf"):
        assert AGE in _cookie(r, name)
    assert _clock_of(r) == (True, env.clock(), env.clock()) and AGE in _cookie(r, "eq_ses")


def test_unticked_box_gives_browser_session_cookies(env):
    b = env.browser()
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "0"})
    assert r.status == 303
    for name in ("eq_at", "eq_rt", "eq_csrf", "eq_ses"):
        c = _cookie(r, name)
        assert c and "Max-Age" not in c and "Expires" not in c and "HttpOnly" in c
    assert _clock_of(r) == (False, env.clock(), env.clock())  # not kept
    assert b.get("/dashboard").status == 200


def _raw_signin(b, body, path="/signin"):
    """Post a raw body, as a browser sends it: a ticked box and the hidden 0 give keep=1&keep=0."""
    return b.post(path, None, raw=f"csrf={b.token()}&{body}".encode())


def test_a_ticked_box_sends_both_values_and_counts_as_kept(env):
    b = env.browser()
    r = _raw_signin(b, f"email={EMAIL}&password={PASSWORD}&keep=1&keep=0")
    assert r.status == 303 and AGE in _cookie(r, "eq_at") and AGE in _cookie(r, "eq_rt")
    assert _clock_of(r)[0] is True


def test_an_unticked_box_sends_only_the_zero(env):
    b = env.browser()
    r = _raw_signin(b, f"email={EMAIL}&password={PASSWORD}&keep=0")
    assert r.status == 303 and not _has_age(_cookie(r, "eq_at")) and _clock_of(r)[0] is False


def test_google_start_reads_both_values_too(goog):
    b = goog.browser()
    r = _raw_signin(b, "keep=1&keep=0", "/signin/google")
    assert r.status == 303 and _cookie(r, "eq_pkeep").startswith("eq_pkeep=1;")
    r = _raw_signin(goog.browser(), "keep=0", "/signin/google")
    assert _cookie(r, "eq_pkeep").startswith("eq_pkeep=0;")


def test_no_keep_field_is_the_old_behaviour(env):
    b = env.browser()
    r = b.login()
    assert AGE in _cookie(r, "eq_at") and _clock_of(r)[0] is True


def test_a_later_ticked_login_replaces_the_marker(env):
    b = env.browser()
    b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "0"})
    assert _kept(env, b) is False
    b.post("/signout")
    assert "eq_ses" not in b.jar
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "1"})
    assert AGE in _cookie(r, "eq_at") and _kept(env, b) is True


def test_refresh_keeps_the_long_cookies_when_ticked(env):
    b = env.browser()
    b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "1"})
    env.clock.now += 101
    r = b.get("/portfolio")
    assert r.status == 200
    left = f"Max-Age={DEFAULT.site.cookie_max_age_seconds - 101}"  # what is left of the cap, not a fresh 30 days
    assert left in _cookie(r, "eq_at") and left in _cookie(r, "eq_rt")


def test_refresh_keeps_a_session_cookie_when_unticked(env):
    b = env.browser()
    b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "0"})
    old = b.jar["eq_at"]
    env.clock.now += 101
    r = b.get("/portfolio")
    assert r.status == 200 and b.jar["eq_at"] != old
    for name in ("eq_at", "eq_rt"):
        assert _cookie(r, name) and not _has_age(_cookie(r, name))


def test_a_refresh_renews_the_marker_with_the_session_cookies(env):
    b = env.browser()
    b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "1"})
    env.clock.now += 101
    r = b.get("/portfolio")
    left = f"Max-Age={DEFAULT.site.cookie_max_age_seconds - 101}"
    assert _clock_of(r) == (True, env.clock() - 101, env.clock()) and left in _cookie(r, "eq_ses")


def test_secure_site_marker_and_choice_cookies_are_host_locked():
    e = Env(secure_cookies=True, auth=MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True,
                                                 clock=Clock(), ttl_seconds=100))
    b = e.browser()
    r = b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "0"})
    assert r.status == 303
    g = e.browser()
    g.get("/signin")
    start = g.post("/signin/google", {"keep": "0"}, headers={"Origin": "https://site.test"})
    assert start.status == 303
    for name, resp in (("__Host-eq_ses", r), ("__Host-eq_pkeep", start), ("__Host-eq_pkce", start)):
        c = _cookie(resp, name)
        assert c, name
        assert "; Secure" in c and "HttpOnly" in c and "Path=/" in c and "Domain" not in c


def test_signout_clears_the_marker_too(env):
    b = env.browser()
    b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": "0"})
    r = b.post("/signout")
    assert "Max-Age=0" in _cookie(r, "eq_ses") and "eq_ses" not in b.jar


def _google_round_trip(goog, keep, extra=""):
    b = goog.browser()
    b.get("/signin")
    r = b.post("/signin/google", {} if keep is None else {"keep": keep})
    assert r.status == 303
    path, _, query = r.location.removeprefix("http://localhost").partition("?")
    return b, r, b.get(path, query=query + extra)


def test_google_start_remembers_the_choice_in_a_short_cookie(goog):
    for keep in ("1", "0"):
        b, start, _ = _google_round_trip(goog, keep)
        c = _cookie(start, "eq_pkeep")
        assert c.startswith(f"eq_pkeep={keep};") and "HttpOnly" in c
        assert f"Max-Age={DEFAULT.site.google_verifier_seconds}" in c


def test_google_ticked_gives_long_cookies(goog):
    b, _, done = _google_round_trip(goog, "1")
    assert done.status == 303
    assert AGE in _cookie(done, "eq_at") and AGE in _cookie(done, "eq_rt")
    assert "eq_pkeep" not in b.jar and _kept(goog, b) is True


def test_google_unticked_gives_session_cookies(goog):
    b, _, done = _google_round_trip(goog, "0")
    assert done.status == 303
    for name in ("eq_at", "eq_rt", "eq_ses"):
        assert _cookie(done, name) and not _has_age(_cookie(done, name))
    assert "eq_pkeep" not in b.jar  # used once
    goog.clock.now += 101  # a refresh later stays a session cookie
    assert not _has_age(_cookie(b.get("/portfolio"), "eq_at"))


def test_google_without_the_choice_cookie_takes_the_shorter_life(goog):
    # the choice cookie lives as long as the verifier; if it is missing, take the shorter lifetime
    b = goog.browser()
    b.get("/signin")
    r = b.post("/signin/google", {"keep": "1"})
    b.jar.pop("eq_pkeep")
    path, _, query = r.location.removeprefix("http://localhost").partition("?")
    done = b.get(path, query=query)
    assert done.status == 303 and not _has_age(_cookie(done, "eq_at"))


def test_google_callback_ignores_a_choice_in_the_query(goog):
    # only the cookie counts: ?keep=1 in the address never lengthens a session
    _, _, done = _google_round_trip(goog, "0", extra="&keep=1")
    assert done.status == 303 and not _has_age(_cookie(done, "eq_at"))


def test_error_page_has_a_way_back(env):
    r = env.browser().get("/nope")
    assert 'href="/"' in r.body


def test_google_cancelled_says_so_and_clears_the_cookies(goog):
    b = goog.browser()
    b.get("/signin")
    b.post("/signin/google", {"keep": "1"})
    r = b.get("/auth/callback", query="error=access_denied&error_description=User+denied")
    assert r.status == 400 and "was cancelled" in r.body and "eq_at" not in b.jar
    assert "eq_pkce" not in b.jar and "eq_pkeep" not in b.jar


def test_google_signup_disabled_says_the_account_is_not_set_up(goog):
    r = goog.browser().get("/auth/callback", query="error=access_denied&error_code=signup_disabled")
    assert r.status == 403 and "not set up to use Equanta" in r.body


@pytest.mark.parametrize("query", [
    "error=access_denied&error_code=bad_oauth_callback",  # an error code means it did not just get cancelled
    "error=server_error", "error_code=flow_state_not_found",
])
def test_google_other_errors_say_expired_or_used(goog, query):
    b = goog.browser()
    b.jar["eq_pkce"] = "v" * 43
    r = b.get("/auth/callback", query=query)
    assert r.status == 400 and "expired or was already used" in r.body and "cancelled" not in r.body


def test_posting_a_password_to_google_start_uses_none_of_it(goog):
    calls = []
    real = goog.auth.password
    goog.auth.password = lambda *a: calls.append(a) or real(*a)
    b = goog.browser()
    b.get("/signin")
    for _ in range(DEFAULT.site.signin_max_failures + 3):  # past the lockout, if it were counted
        r = b.post("/signin/google", {"email": EMAIL, "password": "hunter2-secret", "keep": "1"})
        assert r.status == 303 and "hunter2" not in (r.location or "") and "hunter2" not in r.body
        assert not any("hunter2" in c for c in r.set_cookies)
    assert calls == []
    assert b.login().status == 303  # no wrong try was counted against this email or address


def test_google_used_link_says_expired_or_used(goog):
    b, _, done = _google_round_trip(goog, "1")
    assert done.status == 303
    b2 = goog.browser()
    b2.jar["eq_pkce"] = "x" * 43
    r = b2.get("/auth/callback", query="code=abc123")
    assert r.status == 401 and "expired or was already used" in r.body


def test_signin_failure_page_keeps_the_form_and_the_way_back(env):
    r = env.browser().post("/signin", {"email": EMAIL, "password": "wrong", "keep": "0"})
    assert r.status == 401 and "do not match" in r.body and "eq_at" not in r.set_cookies.__str__()


def test_a_wrong_password_hands_the_email_back_and_never_the_password(env):
    r = env.browser().post("/signin", {"email": EMAIL, "password": "wrong-pass-9", "keep": "0"})
    assert r.status == 401 and f"<p class='typed'>{EMAIL}</p>" in r.body
    assert "wrong-pass-9" not in r.body and PASSWORD not in r.body


def test_a_fresh_sign_in_page_has_no_email_to_hand_back(env):
    assert "<p class='typed'></p>" in env.browser().get("/signin").body
