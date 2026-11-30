"""Which events the counters count (and which they do not), and the pages whose address holds a private code."""

import datetime
from dataclasses import replace

import pytest

import equanta.web.site as site_mod
from conftest import DEFAULT
from equanta.web.auth import MemoryAuth
from equanta.web.counters import MemoryCounterStore, SiteCounters
from equanta.web.early_access import MemoryDoNotEmail
from test_web_account_delete import PHRASE, populated
from test_web_early_access import STORED, WHO, make, send
from test_web_site import EMAIL, PASSWORD, Env

NOON = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
PATH = "/_vercel/insights/script.js"
ON = replace(DEFAULT, site=replace(DEFAULT.site, analytics_enabled=True, analytics_script_path=PATH))
STATE = "A" * 43
CONNECT = f"port=49321&state={STATE}"


def counted():
    store = MemoryCounterStore()
    return SiteCounters(store, DEFAULT.usage.keep_months, lambda: NOON), store


def counts(store):
    return {k: n for (_, k, n) in store.rows("0000-00-00")}


# --- early-access sign-ups: only a row that was really stored ---

def test_a_new_sign_up_counts_once():
    c, store = counted()
    env, early = make(counters=c)
    assert send(env.browser(), {"email": WHO}).status == 303
    assert counts(store) == {"early_access_signup": 1}


def test_a_repeat_sign_up_is_not_counted_again():
    c, store = counted()
    env, early = make(counters=c)
    b = env.browser()
    assert send(b, {"email": WHO}).status == 303
    assert send(b, {"email": WHO}).status == 303
    assert counts(store) == {"early_access_signup": 1}


def test_an_unsubscribed_address_is_not_counted():
    c, store = counted()
    dne = MemoryDoNotEmail()
    env, early = make(counters=c, do_not_email=dne)
    dne.add(env.app.unsub_key(STORED), "2026-11-01T00:00:00+00:00")
    r = send(env.browser(), {"email": WHO})
    assert r.status == 303 and r.location == "/?requested=1#access-hero"  # the visitor sees the same success
    assert counts(store) == {} and early.all() == []


def test_the_hidden_field_trap_and_a_bad_address_are_not_counted():
    c, store = counted()
    env, _ = make(counters=c)
    b = env.browser()
    assert send(b, {"email": WHO, "company": "Acme"}).status == 303
    assert send(b, {"email": "nope"}).status == 400
    assert counts(store) == {}


def test_a_sign_up_that_failed_to_store_is_not_counted():
    class Down:
        def add(self, email, when, key):
            raise RuntimeError("SECRET")

        def full(self):
            return False

        def has_key(self, key):
            return False

    c, store = counted()
    env, _ = make(counters=c, early_access=Down())
    assert send(env.browser(), {"email": WHO}).status == 502
    assert counts(store) == {"error_5xx": 1}


# --- accounts deleted ---

def test_deleting_an_account_counts_once():
    c, store = counted()
    env = populated(counters=c)
    me = env.signed_in()
    assert me.post("/settings/delete-account", {"confirm": PHRASE}).status == 303
    assert counts(store) == {"sign_in_ok": 1, "account_deleted": 1}


def test_a_refused_deletion_is_not_counted():
    c, store = counted()
    env = populated(counters=c)
    me = env.signed_in()
    assert me.post("/settings/delete-account", {"confirm": "nope"}).status == 400
    assert "account_deleted" not in counts(store)


# --- Google sign-in ---

def google_env(**kw):
    auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True, ttl_seconds=100)
    return Env(auth=auth, **kw)


def google_return(b):
    b.get("/signin")
    r = b.post("/signin/google")
    path, _, query = r.location.removeprefix("http://localhost").partition("?")
    return path, query


def test_google_sign_in_counts_ok():
    c, store = counted()
    b = google_env(counters=c).browser()
    path, query = google_return(b)
    assert b.get(path, query=query).status == 303
    assert counts(store) == {"sign_in_ok": 1}


def test_google_sign_in_counts_failed_for_a_wrong_verifier():
    c, store = counted()
    b = google_env(counters=c).browser()
    path, query = google_return(b)
    b.jar["eq_pkce"] = "w" * 43
    assert b.get(path, query=query).status == 401
    assert counts(store) == {"sign_in_failed": 1}


def test_google_sign_in_counts_failed_for_an_account_that_may_not_use_the_site():
    c, store = counted()
    b = google_env(counters=c, allowed_users=["someone.else@mail.test"]).browser()
    path, query = google_return(b)
    assert b.get(path, query=query).status == 403
    assert counts(store) == {"sign_in_failed": 1}


def test_a_callback_with_no_verifier_is_bad_input_not_a_failed_sign_in():
    c, store = counted()
    b = google_env(counters=c).browser()
    path, query = google_return(b)
    b.jar.pop("eq_pkce")
    assert b.get(path, query=query).status == 400
    assert counts(store) == {}


def test_locked_out_and_bad_form_sign_ins_are_not_counted():
    c, store = counted()
    env = Env(counters=c)
    b = env.browser()
    assert b.post("/signin", {"email": "x" * (DEFAULT.site.signin_email_max_chars + 1), "password": "p"}).status == 400
    for _ in range(DEFAULT.site.signin_max_failures):
        assert b.login(password="wrong").status == 401
    assert b.login(password="wrong").status == 429  # locked: not counted
    assert counts(store) == {"sign_in_failed": DEFAULT.site.signin_max_failures}
    assert b.post("/signin", {"email": EMAIL, "password": PASSWORD}, csrf="bad").status == 403  # a bad CSRF token
    assert counts(store) == {"sign_in_failed": DEFAULT.site.signin_max_failures}


# --- pages whose address holds a private code ---

def real_env(**kw):
    return Env(views=site_mod._RealViews(), **kw)


@pytest.mark.parametrize("query, status", [(CONNECT, 200), ("port=1&state=x", 400), ("state=" + STATE, 400)])
def test_the_connect_page_sends_only_its_origin_as_referrer(query, status):
    r = real_env().signed_in().get("/connect/mac", query=query)
    assert r.status == status and r.header("Referrer-Policy") == "origin"


def test_a_signed_out_visit_to_the_connect_page_leaks_nothing_either():
    r = real_env().browser().get("/connect/mac", query=CONNECT)
    assert (r.status, r.location) == (303, "/signin") and r.header("Referrer-Policy") == "origin"


def test_the_connect_replies_after_a_post_have_no_query_so_they_keep_the_sites_own_policy():
    # the approve reply's address is plain /connect/mac (the values travel in the body), so nothing can leak
    b = real_env().signed_in()
    assert b.get("/connect/mac", query=CONNECT).status == 200
    form = {"port": "49321", "state": STATE}
    ok = b.post("/connect/mac", form)
    assert ok.status == 200 and ok.header("Referrer-Policy") == "same-origin"
    assert b.post("/connect/mac", form).status == 409  # a repeat
    assert b.post("/connect/mac", {"port": "1", "state": "x"}).status == 400


@pytest.mark.parametrize("query", ["error=access_denied", "code=abc", "code=" + "a" * 5000])
def test_the_google_callback_error_replies_send_only_the_origin(query):
    b = google_env().browser()
    b.jar["eq_pkce"] = "v" * 43
    r = b.get("/auth/callback", query=query)
    assert r.status in (400, 401) and r.header("Referrer-Policy") == "origin"


def test_a_form_on_those_pages_still_posts_with_a_good_origin():
    # "no-referrer" would make Chrome send Origin: null for a same-origin form post and the site refuses that;
    # "origin" keeps the real Origin. The test browser mirrors the page's policy, as Chrome does.
    b = google_env().browser()
    b.jar["eq_pkce"] = "v" * 43
    b.page = b.get("/auth/callback")  # the page now on screen (no code: bad input)
    assert b.page.status == 400 and b.origin_sent() == b.origin
    assert b.post("/signin", {"email": EMAIL, "password": "wrong"}).status == 401  # not a CSRF refusal (403)
    me = real_env().signed_in()
    me.get("/connect/mac", query=CONNECT)
    assert me.origin_sent() == me.origin
    assert me.post("/connect/mac", {"port": "49321", "state": STATE}).status == 200


def test_the_test_browser_sends_a_null_origin_after_a_no_referrer_page():
    # guards the guard: a page that really says no-referrer makes the test browser behave like Chrome
    env = real_env()
    b = env.browser()
    b.get(f"/unsubscribe/{'0' * 64}/{'0' * 64}")
    page = b.log[-1]
    b.page = page
    assert page.header("Referrer-Policy") == "no-referrer" and b.origin_sent() == "null"


def test_the_google_callback_never_gets_the_analytics_script():
    b = google_env(cfg=ON).browser()
    b.jar["eq_pkce"] = "v" * 43
    r = b.get("/auth/callback")
    assert r.status == 400 and r.header("Content-Type").startswith("text/html")
    assert "window.va" not in r.body and PATH not in r.body
    sign_in = b.get("/signin")
    assert PATH in sign_in.body  # the ordinary sign-in page still has it
