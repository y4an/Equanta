"""The "Connect this Mac" handoff: the page, the key, the form that posts it to the Mac.

These use the real pages (not the fake ones in test_web_site), because what the
page holds is the point: the key may only sit in one hidden input of one page.
"""

import re

import pytest

from conftest import DEFAULT
from equanta.web.auth import MemoryAuth
from equanta.web.keys import MemoryKeyStore, authenticate, hash_key
from equanta.web.site import make_site
from equanta.store import MemoryStore

from test_web_site import EMAIL, PASSWORD, SECRET, Browser, Clock, seed

PORT = 49321
STATE = "A" * 43  # what secrets.token_urlsafe(32) gives: 43 url-safe characters
OK = f"port={PORT}&state={STATE}"
FORM = {"port": str(PORT), "state": STATE}
BAD_LINK = "This connect link is not valid. Run `equanta login` again."
KEY = re.compile(r'name="key" value="(eq_[A-Za-z0-9_-]+)"')


class Env:
    def __init__(self):
        clock = Clock()
        self.auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
        self.keys = MemoryKeyStore(today=lambda: "2026-11-27")
        self.stores = {}
        self.app = make_site(DEFAULT, lambda uid: self.stores.setdefault(uid, MemoryStore()), self.auth, self.keys,
                             secret=SECRET, secure_cookies=False, today=lambda: "2026-11-27", clock=clock)
        seed(self.stores.setdefault("alice", MemoryStore()))

    def browser(self):
        return Browser(self.app)

    def me(self):
        b = self.browser()
        assert b.login().status == 303
        return b


@pytest.fixture
def env():
    return Env()


@pytest.fixture
def me(env):
    return env.me()


def approve(b, form=None, **kw):
    # the csrf value is read from the ask page, like a real browser would
    token = b.get("/connect/mac", query=OK).csrf()
    return b.post("/connect/mac", form if form is not None else FORM, csrf=token, **kw)


def test_connect_page_needs_sign_in(env):
    b = env.browser()
    r = b.get("/connect/mac", query=OK)
    assert (r.status, r.location) == (303, "/signin")
    r = b.post("/connect/mac", FORM)
    assert (r.status, r.location) == (303, "/signin")
    assert env.keys.list("alice") == []


def test_connect_page_asks_before_doing_anything(env, me):
    r = me.get("/connect/mac", query=OK)
    assert r.status == 200
    assert "Connect this Mac to Equanta?" in r.body and "Approve" in r.body
    # a normal post form back to this site, carrying the checked port and state
    assert re.search(r'<form[^>]*method="post"[^>]*action="/connect/mac"', r.body)
    assert f'name="port" value="{PORT}"' in r.body and f'name="state" value="{STATE}"' in r.body
    assert r.csrf()
    assert env.keys.list("alice") == []  # asking creates nothing
    assert "127.0.0.1" not in r.csp  # the ask page has the ordinary policy


@pytest.mark.parametrize("query", [
    "", f"port={PORT}", f"state={STATE}",
    f"port=1023&state={STATE}", f"port=65536&state={STATE}", f"port=0&state={STATE}", f"port=-1&state={STATE}",
    f"port=80&state={STATE}", f"port=abc&state={STATE}", f"port=%2B{PORT}&state={STATE}", f"port=%20{PORT}&state={STATE}",
    f"port={PORT}.0&state={STATE}", f"port=%D9%A4%D9%A9%D9%A3%D9%A2%D9%A1&state={STATE}", f"port=&state={STATE}",
    f"port={PORT}&state=", f"port={PORT}&state={'A' * 31}", f"port={PORT}&state={'A' * 65}",
    f"port={PORT}&state={'A' * 31}!", f"port={PORT}&state={'A' * 30}%0A%0A", f"port={PORT}&state={'A' * 31}%20",
    f"port={PORT}&state=%22%3E%3Cscript%3E{'A' * 32}", f"port={PORT}&state=" + "%C3%A9" * 32,
])
def test_connect_page_refuses_bad_port_or_state(env, me, query):
    r = me.get("/connect/mac", query=query)
    assert r.status == 400 and BAD_LINK in r.body
    assert "Approve" not in r.body and 'name="key"' not in r.body


def test_connect_page_accepts_the_edges(env, me):
    for port in (1024, 65535):
        assert me.get("/connect/mac", query=f"port={port}&state={'a' * 32}").status == 200
    assert me.get("/connect/mac", query=f"port={PORT}&state={'-_Zz09' * 10 + 'ab'}").status == 200  # 62 chars
    assert me.get("/connect/mac", query=f"port={PORT}&state={'a' * 64}").status == 200


def test_approve_needs_csrf(env, me):
    for csrf in (None, "bad", "0" * 64):
        r = me.post("/connect/mac", FORM, csrf=csrf)
        assert r.status == 403 and 'name="key"' not in r.body
    r = me.post("/connect/mac", FORM, headers={"Origin": "http://evil.test"})
    assert r.status == 403 and 'name="key"' not in r.body
    assert env.keys.list("alice") == []


def test_approve_refuses_bad_port_or_state_and_makes_no_key(env, me):
    for form in ({"port": "80", "state": STATE}, {"port": str(PORT), "state": "short"}, {"port": str(PORT)},
                 {"state": STATE}, {}):
        r = approve(me, form)
        assert r.status == 400 and BAD_LINK in r.body and 'name="key"' not in r.body, form
    assert env.keys.list("alice") == []


def test_approve_creates_one_mac_key_and_posts_to_loopback(env, me):
    r = approve(me)
    assert r.status == 200 and r.location is None
    raw = KEY.search(r.body).group(1)
    assert authenticate(f"Bearer {raw}", env.keys) == "alice"
    assert env.keys.list("alice") == [(hash_key(raw)[:16], "Mac (2026-11-27)", "2026-11-27")]
    # one form, going to the loopback listener and nowhere else, with the state echoed
    forms = re.findall(r"<form\b[^>]*>", r.body)
    assert len(forms) == 1
    assert 'action="http://127.0.0.1:%d/callback"' % PORT in forms[0] and 'method="post"' in forms[0]
    assert "data-autosubmit" in forms[0]
    assert f'<input type="hidden" name="state" value="{STATE}">' in r.body
    assert "csrf" not in re.search(r"<form\b.*?</form>", r.body, re.S).group(0)  # the site's token stays home
    # the fallback button is visible and there is no inline script handler
    assert "Finish connecting" in r.body
    assert not re.search(r"\son[a-z]+=", r.body) and "javascript:" not in r.body
    # the key is in that one hidden input only
    assert r.body.count(raw) == 1
    assert raw not in (r.location or "") and not any(raw in c for c in r.set_cookies)
    assert raw not in repr(r.headers)
    assert raw not in repr(vars(env.keys))


def test_the_key_never_shows_on_another_page(env, me):
    raw = KEY.search(approve(me).body).group(1)
    for path in ("/", "/portfolio", "/settings", "/listing/1"):
        assert raw not in me.get(path).body
    assert raw not in me.get("/connect/mac", query=OK).body
    assert any(hash_key(raw)[:16] in me.get("/settings").body for _ in (0,))  # listed by id only


def test_each_approval_is_its_own_key(env, me):
    a = KEY.search(approve(me).body).group(1)
    b = KEY.search(approve(me).body).group(1)
    assert a != b and len(env.keys.list("alice")) == 2


def test_approve_stops_at_the_key_limit(env, me):
    for i in range(DEFAULT.site.keys_max):
        env.keys.add("alice", hash_key(f"eq_fill{i}"), f"k{i}")
    r = approve(me)
    assert r.status == 409 and 'name="key"' not in r.body and "Settings" in r.body
    assert len(env.keys.list("alice")) == DEFAULT.site.keys_max


def test_a_key_that_fails_to_save_is_never_shown(env, me):
    def boom(*a, **k):
        raise OSError("disk")
    env.keys.add = boom
    r = approve(me)
    assert r.status == 500 and 'name="key"' not in r.body and "eq_" not in r.body
    assert "127.0.0.1" not in r.csp  # the error page does not get the loopback allowance


def test_handoff_csp_allows_only_that_port(env, me):
    r = approve(me)
    csp = r.csp
    assert f"form-action 'self' http://127.0.0.1:{PORT};" in csp
    assert csp.count("127.0.0.1") == 1 and "localhost" not in csp
    assert "unsafe" not in csp and "*" not in csp
    # everything else in the policy is the ordinary one
    ordinary = me.get("/settings").csp
    swap = lambda c: re.sub(r"'nonce-[^']+'", "N", c).replace(f" http://127.0.0.1:{PORT}", "")
    assert swap(csp) == swap(ordinary)
    # the port in the policy is the one that was approved, not another
    other = approve(me, {"port": "50000", "state": STATE})
    assert "form-action 'self' http://127.0.0.1:50000;" in other.csp and f":{PORT}" not in other.csp


def test_other_pages_csp_unchanged(env, me):
    before = {p: me.get(p).csp for p in ("/", "/portfolio", "/settings", "/signin", "/nope")}
    me.get("/connect/mac", query=OK)
    approve(me)
    for p, old in before.items():
        new = me.get(p).csp
        # the nonce is fresh every time; the rest is byte for byte the same
        assert re.sub(r"'nonce-[^']+'", "N", new) == re.sub(r"'nonce-[^']+'", "N", old), p
        assert "127.0.0.1" not in new
    for path in ("/connect/mac",):  # the ask page and its error page are ordinary too
        assert "127.0.0.1" not in me.get(path, query=OK).csp and "127.0.0.1" not in me.get(path).csp
    # form-action text, exactly, on an ordinary page
    assert "form-action 'self'; base-uri 'none'" in me.get("/settings").csp


def test_handoff_is_no_store(env, me):
    r = approve(me)
    assert r.header("Cache-Control") == "no-store"
    assert r.header("Referrer-Policy") == "same-origin"
    assert me.get("/connect/mac", query=OK).header("Cache-Control") == "no-store"


def test_the_script_submits_the_form_by_its_data_attribute():
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "src" / "equanta" / "web" / "static" / "app.js").read_text("utf-8")
    assert "[data-autosubmit]" in js and ".submit()" in js


def test_settings_points_at_equanta_login(env, me):
    body = me.get("/settings").body
    assert "run <code>equanta login</code> in Terminal" in body
    assert "Connect the Mac" in body
