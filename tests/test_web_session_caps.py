"""Sign-ins must not last forever: an absolute cap, an idle limit, and a signed clock nobody can move.

A fake clock drives everything. Config numbers are read from DEFAULT, never written out here.
"""

from dataclasses import replace

import pytest

from conftest import DEFAULT
from equanta.config import ConfigError, parse_config
from equanta.web.auth import AuthError, MemoryAuth
from test_web_auth_limits import Spy
from test_web_site import EMAIL, PASSWORD, SECRET, Clock, Env, life_cookie

SITE = DEFAULT.site
CAP, IDLE, DAY_CAP = SITE.cookie_max_age_seconds, SITE.signin_idle_seconds, SITE.signin_session_cap_seconds
STEP = 101  # past the fake access token's life (100 s), so each visit refreshes the tokens
DAY = 86400


class Recorder(MemoryAuth):
    """MemoryAuth that remembers which tokens it was asked to sign out."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.signed_out: list[str] = []

    def sign_out(self, access_token):
        self.signed_out.append(access_token)
        super().sign_out(access_token)


def make(**kw):
    clock = Clock()
    auth = Recorder(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
    return Env(clock=clock, auth=auth, **kw), auth


def sign_in(env, keep):
    b = env.browser()
    assert b.post("/signin", {"email": EMAIL, "password": PASSWORD, "keep": keep}).status == 303
    return b


def clock_of(b):
    keep, start, seen, *_ = b.jar["eq_ses"].split(".")
    return keep == "1", int(start), int(seen)


def ended_page(b, r, flag):
    """The redirect goes to /signin with the fixed word, and the page it shows says why."""
    assert (r.status, r.location) == (303, f"/signin?expired={flag}")
    assert not any(k in b.jar for k in ("eq_at", "eq_rt", "eq_ses"))  # cookies cleared
    return b.follow(r).body


# --- kept sign-ins: 30 days from sign-in, 7 days idle ---

def test_a_kept_signin_ends_at_the_cap_even_with_daily_visits():
    env, auth = make()
    b = sign_in(env, "1")
    start = env.clock()
    for _ in range(CAP // DAY - 1):  # a visit every day keeps the idle limit away
        env.clock.now += DAY
        assert b.get("/portfolio").status == 200
    assert clock_of(b)[1] == start  # the sign-in time never moved, through every refresh
    env.clock.now = start + CAP
    r = b.get("/portfolio")
    assert "You were signed out after 30 days. Sign in again." in ended_page(b, r, "cap")


def test_one_second_before_the_cap_is_still_signed_in():
    env, _ = make()
    b = sign_in(env, "1")
    start = env.clock()
    while env.clock() + DAY < start + CAP - 1:  # daily visits, so the idle limit never fires
        env.clock.now += DAY
        assert b.get("/portfolio").status == 200
    env.clock.now = start + CAP - 1
    assert b.get("/portfolio").status == 200
    env.clock.now = start + CAP
    assert b.get("/portfolio").location == "/signin?expired=cap"


def test_a_refresh_never_lengthens_the_cap():
    env, _ = make()
    b = sign_in(env, "1")
    start = env.clock()
    env.clock.now += 6 * DAY
    r = b.get("/portfolio")
    assert r.status == 200
    assert clock_of(b) == (True, start, env.clock())  # signed in time kept, last seen moved
    for name in ("eq_at", "eq_rt", "eq_ses"):  # cookies carry what is left of the cap, not a fresh one
        c = next(c for c in r.set_cookies if c.startswith(f"{name}="))
        assert f"Max-Age={CAP - 6 * DAY}" in c


def test_a_kept_signin_ends_after_the_idle_limit():
    env, auth = make()
    b = sign_in(env, "1")
    env.clock.now += IDLE
    r = b.get("/portfolio")
    assert "You were signed out after 7 days without a visit. Sign in again." in ended_page(b, r, "idle")


def test_a_visit_inside_the_idle_limit_restarts_the_idle_count():
    env, _ = make()
    b = sign_in(env, "1")
    for _ in range(3):
        env.clock.now += IDLE - 1
        assert b.get("/portfolio").status == 200


def test_a_visit_with_no_refresh_still_moves_last_seen():
    env, _ = make()
    b = sign_in(env, "1")
    env.clock.now += 50  # the access token (100 s) is still good, so no refresh
    r = b.get("/portfolio")
    assert r.status == 200 and clock_of(b)[2] == env.clock()
    assert any(c.startswith("eq_ses=") for c in r.set_cookies) and not any(c.startswith("eq_rt=") for c in r.set_cookies)


# --- unticked sign-ins: browser-session cookies, 24 hours on the server ---

def test_an_unticked_signin_has_no_idle_limit_but_ends_at_its_day_cap():
    env, _ = make()
    b = sign_in(env, "0")
    start = env.clock()
    env.clock.now = start + DAY_CAP - 1
    assert b.get("/portfolio").status == 200
    env.clock.now = start + DAY_CAP
    r = b.get("/portfolio")  # a browser that restored its cookies cannot keep it going
    assert "You were signed out after 24 hours. Sign in again." in ended_page(b, r, "day")


def test_an_unticked_refresh_stays_a_session_cookie_and_keeps_the_start():
    env, _ = make()
    b = sign_in(env, "0")
    start = env.clock()
    env.clock.now += STEP
    r = b.get("/portfolio")
    assert clock_of(b) == (False, start, env.clock())
    assert all("Max-Age" not in c for c in r.set_cookies if c.startswith(("eq_at=", "eq_rt=", "eq_ses=")))


# --- the server ends the login too ---

def test_a_session_ended_by_the_cap_is_revoked_at_the_service():
    env, auth = make()
    b = sign_in(env, "1")
    rt = b.jar["eq_rt"]
    env.clock.now += CAP
    b.get("/portfolio")
    assert auth.signed_out  # the service was told to end it
    assert auth.refresh(rt) is None  # and the old refresh token is dead


def test_an_expired_access_token_is_traded_for_a_fresh_one_before_sign_out():
    # the service refuses to sign out with a token that has run out
    env, auth = make()
    b = sign_in(env, "1")
    at = b.jar["eq_at"]
    env.clock.now += IDLE  # the access token ran out long ago
    b.get("/portfolio")
    assert auth.signed_out and auth.signed_out[-1] != at


def test_signout_ends_the_login_at_the_service_not_just_in_the_cookie():
    env, auth = make()
    b = sign_in(env, "1")
    at, rt = b.jar["eq_at"], b.jar["eq_rt"]
    assert b.post("/signout").status == 303
    assert auth.signed_out
    assert auth.user(at) is None and auth.refresh(rt) is None
    b.jar.update({"eq_at": at, "eq_rt": rt})  # a thief with the old cookies gets nowhere
    assert b.get("/portfolio").location == "/signin?expired=1"


def test_signout_with_an_expired_access_token_still_signs_out_with_a_live_one():
    env, auth = make()
    b = sign_in(env, "1")
    at = b.jar["eq_at"]
    env.clock.now += STEP
    b.post("/signout")
    assert auth.signed_out and auth.signed_out[-1] != at


def test_signout_still_clears_cookies_when_the_service_is_down():
    clock = Clock()
    auth = Spy(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
    env = Env(clock=clock, auth=auth)
    b = sign_in(env, "1")
    auth.error = AuthError(500)
    r = b.post("/signout")
    assert (r.status, r.location) == (303, "/")
    assert not any(k in b.jar for k in ("eq_at", "eq_rt", "eq_ses"))


# --- the clock cannot be moved by the browser ---

def planted(env, ses):
    """A browser holding a real login but this clock cookie."""
    b = sign_in(env, "1")
    b.jar["eq_ses"] = ses
    return b


@pytest.mark.parametrize("how", ["flip_keep", "later_start", "later_seen", "no_mac", "bad_mac", "empty", "junk"])
def test_a_changed_clock_cookie_ends_the_signin(how):
    env, auth = make()
    b = sign_in(env, "0")  # unticked, so it has a 24 hour cap
    env.clock.now += 2 * DAY_CAP  # past every cap
    keep, start, seen, uid, sid, mac = b.jar["eq_ses"].split(".")
    forged = {
        "flip_keep": f"1.{start}.{seen}.{uid}.{sid}.{mac}",  # try to turn it into a kept sign-in
        "later_start": f"0.{env.clock()}.{env.clock()}.{uid}.{sid}.{mac}",  # try to move the sign-in time forward
        "later_seen": f"0.{start}.{env.clock()}.{uid}.{sid}.{mac}",
        "no_mac": f"0.{start}.{seen}.{uid}.{sid}",
        "bad_mac": f"0.{start}.{seen}.{uid}.{sid}.{'0' * 64}",
        "empty": "",
        "junk": "<script>",
    }[how]
    b.jar["eq_ses"] = forged
    r = b.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=1")
    assert "eq_at" not in b.jar and auth.signed_out  # ended, and revoked at the service


def test_a_clock_signed_with_another_secret_is_refused():
    env, _ = make()
    b = sign_in(env, "1")
    b.jar["eq_ses"] = life_cookie(b"another-secret-0123456789abcdef", True, env.clock(), env.clock())
    assert b.get("/portfolio").location == "/signin?expired=1"


# --- the clock is bound to the user and the login ---

def test_a_fresh_clock_from_another_signin_of_the_same_user_does_not_fit_old_tokens():
    # the attack: old tokens near the cap, plus the fresh clock cookie of a later sign-in
    env, auth = make()
    old = sign_in(env, "1")
    old_tokens = {"eq_at": old.jar["eq_at"], "eq_rt": old.jar["eq_rt"]}
    env.clock.now += 6 * DAY
    newer = sign_in(env, "1")
    thief = env.browser()
    thief.jar.update(old_tokens)
    thief.jar["eq_ses"] = newer.jar["eq_ses"]
    r = thief.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=1")
    assert not any(k in thief.jar for k in ("eq_at", "eq_rt", "eq_ses"))
    assert auth.refresh(old_tokens["eq_rt"]) is None  # the old login is ended at the service
    assert newer.get("/portfolio").status == 200  # the newer sign-in is not touched


def test_a_fresh_clock_of_another_user_does_not_fit_these_tokens():
    env, auth = make()
    b = sign_in(env, "1")
    token = b.jar["eq_at"]
    b.jar["eq_ses"] = env.life(token=token, uid="bob")  # fresh, correctly signed, but for someone else
    r = b.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=1")
    assert auth.user(token) is None and "eq_at" not in b.jar


def test_a_clock_for_the_right_user_but_no_session_does_not_fit_a_login_with_one():
    env, _ = make()
    b = sign_in(env, "1")
    b.jar["eq_ses"] = env.life(uid="alice")  # session id left empty
    assert b.get("/portfolio").location == "/signin?expired=1"


def test_a_matching_clock_still_fits_after_refreshes():
    # a refresh keeps the login's session id, so the clock carries on through refreshes
    env, _ = make()
    b = sign_in(env, "1")
    for _ in range(3):
        env.clock.now += STEP
        assert b.get("/portfolio").status == 200


def test_the_binding_is_checked_when_the_access_token_is_still_good_too():
    env, auth = make()
    b = sign_in(env, "1")
    env.clock.now += 5  # no refresh: the access token is good
    b.jar["eq_ses"] = env.life(uid="bob", token=b.jar["eq_at"])
    assert b.get("/portfolio").location == "/signin?expired=1"


def test_the_cap_is_checked_before_any_service_call_when_the_clock_is_old():
    clock = Clock()
    auth = Spy(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
    env = Env(clock=clock, auth=auth)
    b = sign_in(env, "1")
    auth.calls.clear()
    env.clock.now += CAP
    b.get("/portfolio")
    assert "user" not in auth.calls  # no look-up of a login already past its cap


def test_session_id_comes_only_from_a_token_shaped_claim():
    import base64
    import json
    from equanta.web.auth import session_id_of
    assert session_id_of("plain-token") == "" and session_id_of(None) == "" and session_id_of("a.b.c") == ""

    def tok(claims):
        return "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".s"

    assert session_id_of(tok({"session_id": "abc-123"})) == "abc-123"
    for bad in ({"session_id": 5}, {"session_id": "a b"}, {"session_id": "x" * 65}, {}, [1]):
        assert session_id_of(tok(bad)) == ""


def test_ending_a_session_with_the_auth_budget_used_up_still_clears_the_cookies():
    cfg = replace(DEFAULT, site=replace(SITE, auth_max_per_window=1, auth_window_seconds=2 * CAP))
    env, auth = make(cfg=cfg)
    b = sign_in(env, "1")
    start = env.clock()
    assert b.get("/portfolio").status == 200  # spends the one check in the window
    env.clock.now = start + CAP
    auth.signed_out.clear()
    r = b.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=cap")
    assert not any(k in b.jar for k in ("eq_at", "eq_rt", "eq_ses"))
    assert auth.signed_out == []  # the server call was skipped, the cookies were not


@pytest.mark.parametrize("old", ["0", "1", None])
def test_a_signin_from_before_this_change_is_ended_with_the_general_message(old):
    # the old format: "0" or "1" in eq_ses, or no clock at all
    env, auth = make()
    b = sign_in(env, "1")
    if old is None:
        b.jar.pop("eq_ses")
    else:
        b.jar["eq_ses"] = old
    r = b.get("/portfolio")
    assert "Your session ended, sign in again." in ended_page(b, r, "1")
    assert auth.signed_out


def test_an_old_format_signin_is_not_refreshed_or_revived():
    env, auth = make()
    b = sign_in(env, "1")
    b.jar["eq_ses"] = "0"
    rt = b.jar["eq_rt"]
    env.clock.now += STEP
    b.get("/portfolio")
    assert auth.refresh(rt) is None  # revoked, not just dropped
    assert b.get("/portfolio").location == "/signin"  # and nothing is left to carry on with


# --- the page and the words ---

@pytest.mark.parametrize("flag,words", [("cap", "30 days"), ("idle", "7 days without a visit"), ("day", "24 hours"),
                                        ("1", "Your session ended")])
def test_the_signin_page_shows_a_fixed_message_for_each_reason(flag, words):
    env, _ = make()
    assert words in env.browser().get("/signin", query=f"expired={flag}").body


@pytest.mark.parametrize("flag", ["2", "", "CAP", "cap%20", "%3Cscript%3E", "old"])
def test_an_unknown_reason_shows_no_message(flag):
    env, _ = make()
    body = env.browser().get("/signin", query=f"expired={flag}").body
    assert "signed out" not in body and "session ended" not in body and "<script>" not in body


def test_the_message_numbers_come_from_the_config():
    cfg = replace(DEFAULT, site=replace(SITE, cookie_max_age_seconds=3 * DAY, signin_idle_seconds=2 * DAY,
                                         signin_session_cap_seconds=6 * 3600))
    env = Env(cfg=cfg)
    body = lambda flag: env.browser().get("/signin", query=f"expired={flag}").body  # noqa: E731
    assert "after 3 days." in body("cap")
    assert "after 2 days without a visit" in body("idle")
    assert "after 6 hours." in body("day")


def test_the_caps_come_from_the_config():
    cfg = replace(DEFAULT, site=replace(SITE, cookie_max_age_seconds=3 * DAY, signin_idle_seconds=2 * DAY,
                                         signin_session_cap_seconds=6 * 3600))
    env, _ = make(cfg=cfg)
    b = sign_in(env, "0")
    env.clock.now += 6 * 3600
    assert b.get("/portfolio").location == "/signin?expired=day"
    b = sign_in(env, "1")
    env.clock.now += 2 * DAY
    assert b.get("/portfolio").location == "/signin?expired=idle"


def test_the_signin_page_with_stale_cookies_says_why_and_clears_them():
    env, _ = make()
    b = sign_in(env, "1")
    env.clock.now += CAP
    r = b.get("/signin")
    assert r.status == 200 and "You were signed out after 30 days" in r.body
    assert "eq_at" not in b.jar and b.get("/signin").status == 200


def test_the_page_asked_for_is_still_remembered_after_a_cap():
    env, _ = make()
    b = sign_in(env, "1")
    env.clock.now += CAP
    b.get("/listing/1")
    assert b.login().location == "/listing/1"


def test_the_front_page_sends_an_ended_signin_to_the_signin_page_with_the_reason():
    env, _ = make()
    b = sign_in(env, "1")
    env.clock.now += CAP
    r = b.get("/")
    assert (r.status, r.location) == (303, "/signin?expired=cap")
    assert r.header("Vary") == "Cookie" and r.header("Cache-Control") == "private, no-store"
    assert "You were signed out after 30 days" in b.follow(r).body
    assert "eq_at" not in b.jar


def test_privacy_and_sample_stay_public_when_a_signin_has_ended():
    from equanta.web.site import _RealViews
    env = Env(views=_RealViews())
    for path in ("/privacy", "/sample"):
        b = sign_in(env, "1")
        env.clock.now += CAP
        assert b.get(path).status == 200
        assert "eq_at" not in b.jar  # cleared on the way


# --- the privacy page words the limits ---

def test_the_privacy_page_gets_the_limits_from_the_config():
    env, _ = make()
    body = env.browser().get("/privacy").body
    assert "limits=30 days after you sign in if you keep it, 7 days without a visit, or 24 hours if you do not" in body
    cfg = replace(DEFAULT, site=replace(SITE, cookie_max_age_seconds=3 * DAY, signin_idle_seconds=2 * DAY,
                                         signin_session_cap_seconds=6 * 3600))
    body = Env(cfg=cfg).browser().get("/privacy").body
    assert "limits=3 days after you sign in if you keep it, 2 days without a visit, or 6 hours if you do not" in body


def test_the_privacy_page_says_what_eq_ses_holds():
    import html
    import re
    from equanta.web.views import privacy
    doc = privacy.render(nonce="n" * 16, contact="", limits="30 days after you sign in if you keep it")
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", doc)))
    assert ('eq_ses holds your "Keep me signed in" choice and the times you signed in and last visited, '
            "signed so they can't be changed. The site uses it to end sign-ins after the limits "
            "(30 days after you sign in if you keep it).") in t
    # with no limits given, the sentence still stands and no empty brackets show
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", privacy.render(nonce="n" * 16, contact="")))
    assert "limits ()" not in t


# --- the numbers are validated ---

def base():
    import tomllib
    from conftest import ROOT
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


@pytest.mark.parametrize("key", ["signin_idle_seconds", "signin_session_cap_seconds"])
@pytest.mark.parametrize("bad", [0, -1, "3", True, 1.5])
def test_new_site_numbers_are_validated(key, bad):
    data = base()
    data["site"][key] = bad
    with pytest.raises(ConfigError, match=f"site.{key}"):
        parse_config(data)


def test_the_idle_limit_may_not_pass_the_cap():
    data = base()
    data["site"]["signin_idle_seconds"] = data["site"]["cookie_max_age_seconds"] + 1
    with pytest.raises(ConfigError, match="signin_idle_seconds"):
        parse_config(data)


def test_the_shipped_numbers_are_the_owners_choice():
    assert (CAP, IDLE, DAY_CAP) == (30 * DAY, 7 * DAY, DAY)


def test_the_privacy_page_csrf_lifetime_comes_from_the_config():
    from equanta.web.views import privacy
    env, _ = make()
    assert "csrf=30 days" in env.browser().get("/privacy").body
    cfg = replace(DEFAULT, site=replace(SITE, cookie_max_age_seconds=3 * DAY, signin_idle_seconds=2 * DAY))
    assert "csrf=3 days" in Env(cfg=cfg).browser().get("/privacy").body
    doc = privacy.render(nonce="n" * 16, contact="", csrf_lasts="3 days")
    assert "no personal data, and it lasts 3 days." in " ".join(doc.split())
    assert "lasts 30 days" not in " ".join(doc.split())  # no number is written into the page itself


def test_a_signed_in_head_request_to_the_front_page_is_the_same_redirect_without_a_body():
    env, _ = make()
    b = sign_in(env, "1")
    r = b.request("HEAD", "/")
    assert (r.status, r.location) == (303, "/dashboard")
    assert r.body == "" and r.header("Cache-Control") == "private, no-store" and r.header("Vary") == "Cookie"
