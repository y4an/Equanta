"""The "Connect this Mac" handoff: the page, the key, the form that posts it to the Mac.

These use the real pages (not the fake ones in test_web_site), because what the
page holds is the point: the key may only sit in one hidden input of one page.
"""

import http.client
import re
import threading
import urllib.parse
from dataclasses import replace
from html.parser import HTMLParser

import pytest

from conftest import DEFAULT, leaks_key
from equanta.login import DONE_PATH, Listener
from equanta.web.auth import MemoryAuth
from equanta.web.keys import MemoryKeyStore, authenticate, hash_key
from equanta.web.site import make_site
from equanta.store import MemoryStore

from test_web_site import EMAIL, PASSWORD, SECRET, Browser, Clock, seed

PORT = 49321
STATE = "A" * 43  # what secrets.token_urlsafe(32) gives: 43 url-safe characters
OK = f"port={PORT}&state={STATE}"
FORM = {"port": str(PORT), "state": STATE}
BAD_LINK = "This connect link isn&#x27;t complete or isn&#x27;t valid."  # apostrophes are escaped in the page
BAD_LINK_NEXT = "On your Mac, run <code>equanta login</code> again to get a new one."  # backticks shown as code
KEY = re.compile(r'name="key" value="(eq_[A-Za-z0-9_-]+)"')


class Env:
    def __init__(self, cfg=DEFAULT, **site_options):
        self.clock = clock = Clock()
        site_options.setdefault("owners", [EMAIL])
        self.auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
        self.keys = MemoryKeyStore(today=lambda: "2026-11-27")
        self.stores = {}
        self.app = make_site(cfg, lambda uid: self.stores.setdefault(uid, MemoryStore()), self.auth, self.keys,
                             secret=SECRET, secure_cookies=False, today=lambda: "2026-11-27", clock=clock, **site_options)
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
    b = KEY.search(approve(me, {"port": str(PORT), "state": "B" * 43}).body).group(1)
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
    assert r.status == 500 and 'name="key"' not in r.body and not leaks_key(r.body)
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
    other = approve(me, {"port": "50000", "state": "C" * 43})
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


def test_handoff_csp_keeps_self_so_the_listener_can_redirect_back(env, me):
    # Chrome checks form-action on the listener's redirect; 'self' covers <site>/settings?done=mac
    assert f"form-action 'self' http://127.0.0.1:{PORT};" in approve(me).csp


def test_approving_twice_with_the_same_state_makes_one_key(env, me):
    first = approve(me)
    assert first.status == 200 and KEY.search(first.body)
    again = approve(me)
    assert again.status == 409 and "Already approved. Run <code>equanta login</code> again." in again.body
    assert 'name="key"' not in again.body and not leaks_key(again.body) and "127.0.0.1" not in again.csp
    assert len(env.keys.list("alice")) == 1


def test_a_used_state_is_forgotten_after_the_login_wait(env, me):
    assert approve(me).status == 200
    assert approve(me).status == 409
    env.clock.now += DEFAULT.online.login_wait_seconds
    assert approve(me).status == 200
    assert len(env.keys.list("alice")) == 2


def test_the_used_state_table_stays_bounded():
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, signin_max_tracked=3))
    e = Env(cfg)
    me = e.me()
    for i in range(8):
        assert approve(me, {"port": str(PORT), "state": f"{i:043d}"}).status == 200
        e.keys._keys.clear()  # keep the key limit out of the way
    assert len(e.app.used_once._used) <= 3
    # the newest are still remembered
    assert approve(me, {"port": str(PORT), "state": f"{7:043d}"}).status == 409


def test_a_refused_approval_does_not_use_up_the_state(env, me):
    assert approve(me, {"port": "80", "state": STATE}).status == 400  # bad port
    assert approve(me).status == 200


def test_the_ask_page_waits_before_approve_works(env, me):
    r = me.get("/connect/mac", query=OK)
    assert 'data-confirm="ap"' in r.body and "data-yes" in r.body and "data-no" in r.body
    assert f'data-confirm-seconds="{DEFAULT.app.confirm_seconds}"' in r.body
    assert re.search(r'<form[^>]*id="ap"[^>]*method="post"[^>]*action="/connect/mac"', r.body)


def test_the_handoff_says_how_to_undo_it(env, me):
    r = approve(me)
    assert "If this didn't finish, revoke the Mac (2026-11-27) key in Settings." in r.body


def test_settings_shows_a_fixed_notice_after_the_mac_connects(env, me):
    assert "This Mac is connected." in me.get("/settings", query="done=mac").body
    assert "This Mac is connected." not in me.get("/settings").body
    assert "This Mac is connected." not in me.get("/settings", query="done=%3Cb%3Ex").body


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


def test_settings_mac_and_key_instructions_agree(env, me):
    # the Mac uses `equanta login` with nothing to copy; only the extension takes a pasted key
    body = me.get("/settings").body
    assert "Run <code>equanta login</code> in Terminal." in body and "There is nothing to copy." in body
    assert "Add it to Claude on your Mac" not in body
    assert "paste it in there" in body


def test_bad_connect_link_shows_code_not_backticks(env, me):
    r = me.get("/connect/mac", query="port=1&state=x")
    assert r.status == 400 and "`" not in r.body and "<code>equanta login</code>" in r.body
    assert BAD_LINK in r.body and BAD_LINK_NEXT in r.body and r.body.index(BAD_LINK) < r.body.index(BAD_LINK_NEXT)


def test_notice_text_is_escaped_around_code():
    from equanta.web.views.common import with_code
    assert with_code("Run `a<b>` now & <i>") == "Run <code>a&lt;b&gt;</code> now &amp; &lt;i&gt;"
    assert with_code("no ticks") == "no ticks" and with_code("one ` tick") == "one ` tick"


# --- the whole handoff: the site's approval page, then a real listener ---

class _HandoffForm(HTMLParser):
    # reads the form like a browser: its action and its hidden inputs
    def __init__(self):
        super().__init__()
        self.action, self.fields = None, {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.action = a["action"]
        elif tag == "input" and a.get("type") == "hidden":
            self.fields[a["name"]] = a["value"]


@pytest.mark.parametrize("origin", ["https://equanta.example", "null"])
def test_handoff_form_from_the_site_is_accepted_by_a_real_listener(env, me, origin):
    site = "https://equanta.example"
    state = "s" * 43
    listener = Listener(site, state)
    got = {}
    thread = threading.Thread(target=lambda: got.update(key=listener.wait(5)))
    thread.start()
    try:
        page = approve(me, {"port": str(listener.port), "state": state}).body
        parsed = _HandoffForm()
        parsed.feed(page)
        target = urllib.parse.urlsplit(parsed.action)
        assert (target.hostname, target.port, target.path) == ("127.0.0.1", listener.port, "/callback")
        assert set(parsed.fields) == {"key", "state"}

        conn = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
        try:
            conn.request("POST", target.path, body=urllib.parse.urlencode(parsed.fields),
                         headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": origin})
            r = conn.getresponse()
            r.read()
        finally:
            conn.close()
    finally:
        thread.join(10)
        listener.close()
    assert r.status == 303
    assert r.getheader("Location") == f"{site}/settings?done=mac" == site + DONE_PATH
    assert got["key"] == parsed.fields["key"]
    assert authenticate(f"Bearer {got['key']}", env.keys) == "alice"


def test_two_approvals_at_the_same_moment_cannot_pass_the_key_limit(env, me):
    # both pass the page's own count, then both store: the store itself refuses the one over the limit
    limit = DEFAULT.site.keys_max
    for i in range(limit - 1):
        env.keys.add("alice", hash_key(f"eq_fill{i}"), f"k{i}")
    real_add = env.keys.add

    def racing_add(uid, key_hash, label, limit=None):
        real_add("alice", hash_key("eq_other_request"), "Mac (other)", limit=limit)  # the other approval stored first
        real_add(uid, key_hash, label, limit=limit)

    env.keys.add = racing_add
    r = approve(me)
    assert r.status == 409 and "Too many keys" in r.body and 'name="key"' not in r.body and not leaks_key(r.body)
    assert "127.0.0.1" not in r.csp
    labels = [label for _, label, _ in env.keys.list("alice")]
    assert len(labels) == limit and "Mac (2026-11-27)" not in labels  # this request's key was never stored


def test_the_key_is_stored_with_the_limit_so_the_store_can_check_it(env, me):
    seen = {}
    real_add = env.keys.add

    def spy(uid, key_hash, label, limit=None):
        seen["limit"] = limit
        real_add(uid, key_hash, label, limit=limit)

    env.keys.add = spy
    assert approve(me).status == 200
    assert seen["limit"] == DEFAULT.site.keys_max


def test_a_key_under_the_limit_is_kept(env, me):
    for i in range(DEFAULT.site.keys_max - 1):
        env.keys.add("alice", hash_key(f"eq_fill{i}"), f"k{i}")
    r = approve(me)
    assert r.status == 200 and KEY.search(r.body)
    assert len(env.keys.list("alice")) == DEFAULT.site.keys_max


def test_key_check_ignores_nonces_that_hold_eq_underscore_by_chance():
    # page nonces are random base64 text: "eq_" inside one is not a key
    assert not leaks_key('<script nonce="aaeq_bbbbbbbbbbbbbbbbbb">')
    assert leaks_key('value="eq_' + "A" * 43 + '"')


# --- the bar on the error pages marks Settings, where the Mac is connected from ---

CURRENT_SETTINGS = '<a href="/settings" aria-current="page">Settings</a>'


def test_connect_error_pages_mark_settings_in_the_bar(env, me):
    bad = me.get("/connect/mac", query="port=1&state=x")
    assert bad.status == 400 and CURRENT_SETTINGS in bad.body and bad.body.count('aria-current="page"') == 1
    for i in range(DEFAULT.site.keys_max):
        env.keys.add("alice", hash_key(f"eq_mark{i}"), f"k{i}")
    full = approve(me)
    assert full.status == 409 and CURRENT_SETTINGS in full.body and full.body.count('aria-current="page"') == 1


def test_other_error_pages_do_not_mark_settings(me):
    r = me.get("/nowhere-at-all")
    assert r.status == 404 and 'aria-current="page"' not in r.body
