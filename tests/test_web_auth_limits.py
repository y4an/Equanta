"""Junk cookies and junk keys must not each cost a sign-in or database call without limit."""

import io
import json
import tomllib
from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT
from equanta.config import ConfigError, parse_config
from equanta.store import MemoryStore
from equanta.web.api import make_app
from equanta.web.auth import AuthError, MemoryAuth
from equanta.web.keys import MemoryKeyStore, hash_key
from equanta.web.site import make_site
from equanta.web.usage import MemoryUsage
from test_web_site import EMAIL, PASSWORD, Browser, Clock, Env

LIMIT = 3
CFG = replace(DEFAULT, site=replace(DEFAULT.site, auth_max_per_window=LIMIT, auth_window_seconds=60))
GOOD_SHAPE = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"  # looks like a token, is not one


class Spy(MemoryAuth):
    """MemoryAuth that counts the calls the real sign-in service would be paid for."""

    def __init__(self, *a, error=None, **kw):
        super().__init__(*a, **kw)
        self.calls, self.error = [], error

    def user(self, access_token):
        self.calls.append("user")
        if self.error:
            raise self.error
        return super().user(access_token)

    def refresh(self, refresh_token):
        self.calls.append("refresh")
        if self.error:
            raise self.error
        return super().refresh(refresh_token)


def make(cfg=CFG, error=None):
    clock = Clock()
    auth = Spy(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100, error=error)
    return Env(cfg=cfg, clock=clock, auth=auth), auth


def junk(env, at=GOOD_SHAPE, rt=GOOD_SHAPE, addr=None):
    b = env.browser()
    b.jar.update({"eq_at": at, "eq_rt": rt, "eq_ses": env.life()})  # a good clock, so the tokens are looked at
    if addr:
        b.addr = addr
    return b


# --- cookies ---

@pytest.mark.parametrize("at,rt", [("x" * (DEFAULT.site.token_max_chars + 1),) * 2, ("bad value!",) * 2, ("a<b",) * 2])
def test_malformed_cookies_make_no_sign_in_call_and_are_cleared(at, rt):
    env, auth = make()
    b = junk(env, at, rt)
    for _ in range(LIMIT + 2):
        r = b.get("/portfolio")
        assert r.status == 303  # signed out, never "too many"
    assert auth.calls == []


def test_well_formed_junk_cookies_are_counted_per_address_then_refused():
    env, auth = make()
    b = junk(env)
    seen = []
    for _ in range(6):
        b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})  # a bot keeps sending them
        seen.append(b.get("/portfolio").status)
    assert 429 in seen and seen[0] == 303
    assert len(auth.calls) <= 2 * LIMIT  # one count may call twice; nothing past the limit reached sign-in
    r = b.get("/portfolio")
    assert r.status == 429 and int(r.header("Retry-After")) > 0
    assert "try again" in r.body.lower()


def test_another_address_is_not_held_back():
    env, auth = make()
    bot = junk(env)
    for _ in range(8):
        bot.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
        bot.get("/portfolio")
    me = env.browser()
    me.addr = "198.51.100.9"
    assert me.login().status == 303
    assert me.get("/portfolio").status == 200


def test_the_window_passes_and_the_address_is_free_again():
    env, auth = make()
    b = junk(env)
    for _ in range(8):
        b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
        b.get("/portfolio")
    env.clock.now += CFG.site.auth_window_seconds + 1
    b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
    assert b.get("/portfolio").status == 303


def test_a_signed_in_user_is_fine_under_the_limit():
    env, auth = make(cfg=DEFAULT)
    b = env.signed_in()
    for _ in range(10):
        assert b.get("/portfolio").status == 200


def test_a_sign_in_service_rate_limit_is_a_try_again_page_not_an_outage():
    env, auth = make(error=AuthError(429, "over_request_rate_limit"))
    r = junk(env).get("/portfolio")
    assert r.status == 429 and "try again" in r.body.lower()
    assert "unavailable" not in r.body.lower()
    assert int(r.header("Retry-After")) > 0


def test_a_real_outage_is_still_an_outage_page():
    env, auth = make(error=AuthError(500))
    assert junk(env).get("/portfolio").status == 502


def test_the_public_pages_do_not_depend_on_the_limit():
    env, auth = make()
    b = junk(env)
    for _ in range(8):
        b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
        b.get("/portfolio")
    b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
    assert b.get("/").status == 200
    assert b.get("/privacy").status == 200


# --- keys ---

class World:
    def __init__(self):
        self.clock = Clock()
        self.keys = MemoryKeyStore()
        self.keys.add("alice", hash_key("eq_" + GOOD_SHAPE), "laptop")
        self.lookups = 0
        real = self.keys.user_for

        def user_for(h):
            self.lookups += 1
            return real(h)

        self.keys.user_for = user_for
        auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", clock=self.clock, ttl_seconds=100)
        self.site = make_site(CFG, lambda u: MemoryStore(), auth, self.keys, secret=b"s" * 32, secure_cookies=False,
                              clock=self.clock)
        self.api = make_app(CFG, lambda u: MemoryStore(), self.keys, MemoryUsage(), None, guard=self.site)

    def get(self, key, addr="203.0.113.7"):
        env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/listings", "REMOTE_ADDR": addr,
               "wsgi.input": io.BytesIO(b""), "CONTENT_LENGTH": "0"}
        if key is not None:
            env["HTTP_AUTHORIZATION"] = f"Bearer {key}"
        seen = {}
        out = b"".join(self.api(env, lambda s, h, e=None: seen.update(status=int(s.split()[0]), headers=dict(h))))
        return seen["status"], json.loads(out), seen["headers"]


def test_a_malformed_key_is_refused_without_a_database_lookup():
    w = World()
    for bad in ("eq_", "eq_bad key!", "eq_" + "x" * (DEFAULT.site.token_max_chars + 1), "eq_a/b"):
        assert w.get(bad)[0] == 401
    assert w.lookups == 0


def test_well_formed_junk_keys_are_limited_per_address():
    w = World()
    codes = [w.get(f"eq_junk{i}")[0] for i in range(LIMIT + 3)]
    assert codes[:LIMIT] == [401] * LIMIT and set(codes[LIMIT:]) == {429}
    assert w.lookups == LIMIT
    status, body, headers = w.get(f"eq_junk{LIMIT + 9}")
    assert status == 429 and int(headers["Retry-After"]) > 0 and "try again" in body["error"].lower()
    assert w.get("eq_" + GOOD_SHAPE, addr="198.51.100.9")[0] == 200  # another address is fine


def test_a_good_key_works_under_the_limit():
    w = World()
    for _ in range(LIMIT):
        assert w.get("eq_" + GOOD_SHAPE)[0] == 200


def test_no_key_at_all_costs_nothing():
    w = World()
    for _ in range(LIMIT + 3):
        assert w.get(None)[0] == 401
    assert w.lookups == 0


# --- settings ---

@pytest.mark.parametrize("key", ["auth_max_per_window", "auth_window_seconds", "token_max_chars"])
@pytest.mark.parametrize("bad", [0, -1, 1.5, True, "5", None])
def test_auth_limit_settings_must_be_positive_whole_numbers(key, bad):
    with (ROOT / "config.toml").open("rb") as f:
        data = tomllib.load(f)
    data["site"][key] = bad
    with pytest.raises(ConfigError, match=f"site.{key}"):
        parse_config(data)


def test_token_limit_fits_a_cookie():
    assert DEFAULT.site.token_max_chars <= 4096  # RFC 6265 section 6.1: browsers must hold 4096 bytes per cookie


def test_the_sign_in_form_still_shows_when_the_limit_is_hit():
    env, auth = make()
    b = junk(env)
    for _ in range(8):
        b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
        b.get("/portfolio")
    b.jar.update({"eq_at": GOOD_SHAPE, "eq_rt": GOOD_SHAPE, "eq_ses": env.life()})
    assert b.get("/signin").status == 200
