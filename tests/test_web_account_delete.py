"""Delete my account: the Settings route, the stores' delete methods and the Supabase admin call."""

import io
import json
import logging
import re
import urllib.error

import pytest

from conftest import DEFAULT
from equanta.store import FileStore, MemoryStore
from equanta.web.auth import AuthError, MemoryAuth, SupabaseAdmin
from equanta.web.early_access import MemoryEarlyAccess
from equanta.web.keys import MemoryKeyStore, hash_key
from equanta.web.supabase import RestError, SupabaseKeys, SupabaseStore, SupabaseUsage
from equanta.web.usage import MemoryUsage
from equanta.web.views.common import DELETE_ACCOUNT_PHRASE
from test_web_site import EMAIL, PASSWORD, Env, names_in, seed
from test_web_supabase import FakeRest

PHRASE = "delete+my+account"  # as a form posts it
URL = "https://project-ref.supabase.co"
SERVICE = "service-ROLE-secret-value-111"


def populated(**kw):
    """A site where alice (the test account, also the owner) and bob both hold every kind of data."""
    env = Env(**kw)
    for uid in ("alice", "bob"):
        env.keys.add(uid, hash_key(f"eq_{uid}_live"), "laptop")
        env.keys.add(uid, hash_key(f"eq_{uid}_other"), "phone")
        if env.usage is not None:
            env.usage.bump(uid, "2026-11")
    seed(env.store_for("bob"), ["Bob Co"])
    return env


def alice_is_gone(env):
    assert env.keys.list("alice") == []
    assert env.usage.count("alice", "2026-11") == 0
    assert env.store_for("alice").read()["listings"] == []
    assert env.auth.password(EMAIL, PASSWORD) is None


def bob_is_intact(env):
    assert len(env.keys.list("bob")) == 2
    assert env.usage is None or env.usage.count("bob", "2026-11") >= 1
    assert names_in(env.store_for("bob")) == ["Bob Co"]


def nothing_deleted(env):
    assert len(env.keys.list("alice")) == 2
    assert env.usage is None or env.usage.count("alice", "2026-11") >= 1
    assert len(names_in(env.store_for("alice"))) == 3
    assert env.auth.password(EMAIL, PASSWORD) is not None
    bob_is_intact(env)


# --- the route refuses ---

def test_without_csrf_nothing_is_deleted():
    env = populated()
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE}, csrf=None)
    assert r.status == 403
    r = me.post("/settings/delete-account", {"confirm": PHRASE}, csrf="0" * 64)
    assert r.status == 403
    nothing_deleted(env)


def test_a_wrong_phrase_deletes_nothing_and_says_so():
    env = populated()
    me = env.signed_in()
    for word in ("", "delete", "Delete+my+account", "DELETE+MY+ACCOUNT", "delete+my+account+", "+delete+my+account",
                 "delete+my+accounts", "yes"):
        r = me.post("/settings/delete-account", {"confirm": word})
        assert r.status == 400, word
        assert "Nothing was deleted" in r.body and DELETE_ACCOUNT_PHRASE in r.body
    assert me.post("/settings/delete-account", csrf=me.token()).status == 400  # no confirm field at all
    nothing_deleted(env)
    assert me.get("/portfolio").status == 200  # still signed in


def test_the_delete_all_word_is_not_enough():
    env = populated()
    me = env.signed_in()
    assert me.post("/settings/delete-account", {"confirm": "delete"}).status == 400
    nothing_deleted(env)


def test_signed_out_deletes_nothing():
    env = populated()
    b = env.browser()
    b.get("/signin")  # gets the csrf cookie a form would carry
    r = b.post("/settings/delete-account", {"confirm": PHRASE})
    assert (r.status, r.location) == (303, "/signin")
    r = b.post("/settings/delete-account", {"confirm": PHRASE}, csrf=None)
    assert r.status == 403
    nothing_deleted(env)


def test_only_post_is_accepted():
    env = populated()
    me = env.signed_in()
    r = me.get("/settings/delete-account")
    assert r.status == 405 and r.header("Allow") == "POST"
    nothing_deleted(env)


# --- it deletes ---

def test_it_deletes_everything_of_this_user_and_signs_out():
    env = populated()
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert (r.status, r.location) == (303, "/account-deleted")
    alice_is_gone(env)
    bob_is_intact(env)
    # the session cookies are cleared in the reply itself
    cleared = {c.split("=")[0] for c in r.set_cookies if "Max-Age=0" in c}
    assert {"eq_at", "eq_rt"} <= cleared
    assert "eq_at" not in me.jar and "eq_rt" not in me.jar
    assert me.get("/portfolio").location == "/signin"
    assert me.login().status != 303  # the account no longer signs in


def test_the_confirmation_page_is_plain_and_says_what_is_and_is_not_touched():
    env = populated()
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    page = me.follow(r)
    assert page.status == 200
    assert "Your account is deleted" in page.body
    assert "~/Equanta" in page.body and "not touched" in page.body
    assert "rm -r ~/Equanta" in page.body and "Bin" in page.body
    assert "early-access list is separate" in page.body
    assert EMAIL not in page.body


def test_the_confirmation_page_leads_plain_and_keeps_the_mac_steps_in_a_closed_block():
    env = populated()
    me = env.signed_in()
    page = me.follow(me.post("/settings/delete-account", {"confirm": PHRASE}))
    body = page.body
    assert page.status == 200
    assert "Your account is deleted. You are signed out." in body
    assert "your saved listings, your keys, your usage counts and your sign-in" in body
    head, _, rest = body.partition("<details")
    assert rest and "Also clear Equanta from your Mac" in rest.partition("</summary>")[0]
    inside = rest.partition("</details>")[0]
    for command in ("~/Equanta", "--dir", "rm -r ~/Equanta", "Keychain", "equanta logout", "online-backup.json"):
        assert command in inside and command not in head.partition("<main")[2]  # the jargon lives only in the block
    assert "<details open" not in body  # closed until opened
    assert "early-access list is separate" in body
    assert "<footer" in body and "/privacy" in body and "/pricing" in body and "/signin" in body
    assert "mailto:" in body.partition("<footer")[2]


def test_the_confirmation_page_looks_signed_out_even_with_a_live_session():
    env = populated()
    out = env.browser().get("/account-deleted")
    inn = env.signed_in().get("/account-deleted")
    nonce = lambda b: re.sub(r'nonce="[^"]+"', 'nonce="N"', b)
    assert inn.status == 200 and inn.set_cookies == []
    assert nonce(inn.body) == nonce(out.body)
    assert 'id="usermenu"' not in inn.body and "/portfolio" not in inn.body.partition("<main")[0]


def test_the_confirmation_page_is_public_and_changes_nothing():
    env = populated()
    page = env.browser().get("/account-deleted")
    assert page.status == 200
    nothing_deleted(env)


def test_it_acts_on_the_signed_in_user_only_whatever_the_form_says():
    env = populated()
    me = env.signed_in()
    me.post("/settings/delete-account", {"confirm": PHRASE, "user_id": "bob", "uid": "bob", "user": "bob"})
    alice_is_gone(env)
    bob_is_intact(env)


def test_the_owner_deletes_their_own_account_the_same_way_and_the_early_access_list_stays():
    early = MemoryEarlyAccess(DEFAULT.site.early_access_max_rows)
    early.add("fan@example.test", "2026-11-01T00:00:00+00:00", "a" * 43)
    early.add(EMAIL, "2026-11-01T00:00:00+00:00", "b" * 43)  # even the owner's own sign-up on the list stays
    env = populated(early_access=early)
    me = env.signed_in()
    assert me.get("/settings/early-access.csv").status == 200  # alice is an owner
    assert me.post("/settings/delete-account", {"confirm": PHRASE}).status == 303
    alice_is_gone(env)
    bob_is_intact(env)
    assert [e for e, _ in early.all()] == ["fan@example.test", EMAIL]


def test_it_works_on_a_live_site_with_secure_cookies():
    env = populated(secure_cookies=True)
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert (r.status, r.location) == (303, "/account-deleted")
    assert any(c.startswith("__Host-eq_at=") and "Max-Age=0" in c for c in r.set_cookies)
    alice_is_gone(env)
    bob_is_intact(env)


def test_a_repeat_is_safe():
    env = populated()
    env.auth.delete_user("alice")
    env.keys.delete_user("alice")
    env.store_for("alice").delete()
    env.usage.delete_user("alice")  # all of it twice: nothing to find, nothing breaks
    env.auth.delete_user("alice")
    alice_is_gone(env)
    bob_is_intact(env)


def test_settings_offers_the_delete_account_form(monkeypatch):
    from equanta.web.views import settings
    out = settings.render(DEFAULT, [], None, nonce="n", csrf="tok", account="a@b.test")
    assert 'action="/settings/delete-account"' in out and 'name="csrf" value="tok"' in out
    assert f'pattern="{DELETE_ACCOUNT_PHRASE}"' in out and f'data-word="{DELETE_ACCOUNT_PHRASE}"' in out
    assert "not touched" in out
    # Delete all data says exactly what it clears and that the account stays
    assert "Your account, keys and sign-in stay" in out


# --- failure in the middle ---

class FlakyUsage(MemoryUsage):
    """Fails the first `fails` calls to delete_user, like a database that is briefly down."""

    def __init__(self, fails=1):
        super().__init__()
        self.fails = fails

    def delete_user(self, user_id):
        if self.fails:
            self.fails -= 1
            raise RestError(503, "PGRST000")
        super().delete_user(user_id)


class FlakyAuth(MemoryAuth):
    def __init__(self, *a, fails=1, **k):
        super().__init__(*a, **k)
        self.fails = fails

    def delete_user(self, user_id):
        if self.fails:
            self.fails -= 1
            raise AuthError(500, "unexpected_failure")
        super().delete_user(user_id)


def test_a_failure_in_the_middle_is_a_502_and_a_retry_finishes(caplog):
    flaky = FlakyUsage()
    env = populated(usage=flaky)
    env.usage.bump("alice", "2026-11")
    env.usage.bump("bob", "2026-11")
    me = env.signed_in()
    with caplog.at_level(logging.WARNING):
        r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert r.status == 502 and "Please try again" in r.body
    # keys and portfolio went first; the account still signs in, so there is no orphan and it can be retried
    assert env.keys.list("alice") == [] and env.store_for("alice").read()["listings"] == []
    assert env.auth.password(EMAIL, PASSWORD) is not None
    assert "eq_at" in me.jar  # still signed in
    # the log says the type, status and code only
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "RestError status 503 code PGRST000" in logged
    for secret in (EMAIL, PASSWORD, "alice", "eq_alice", hash_key("eq_alice_live")):
        assert secret not in logged
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert (r.status, r.location) == (303, "/account-deleted")
    alice_is_gone(env)
    assert env.usage.count("bob", "2026-11") == 2  # bob's count (bumped twice) is untouched


def test_a_failure_removing_the_sign_in_user_leaves_it_able_to_retry(caplog):
    clock = Env().clock
    auth = FlakyAuth(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
    env = populated(auth=auth, clock=clock)
    me = env.signed_in()
    with caplog.at_level(logging.WARNING):
        r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert r.status == 502 and "Please try again" in r.body
    assert "AuthError status 500 code unexpected_failure" in " ".join(rec.getMessage() for rec in caplog.records)
    # all the data is gone but the sign-in user is last, and still there
    assert env.keys.list("alice") == [] and env.store_for("alice").read()["listings"] == []
    assert env.auth.password(EMAIL, PASSWORD) is not None
    assert "eq_at" in me.jar
    assert me.post("/settings/delete-account", {"confirm": PHRASE}).status == 303
    alice_is_gone(env)
    bob_is_intact(env)


def test_an_unexpected_error_is_a_502_and_never_leaks(caplog):
    env = populated()
    me = env.signed_in()

    def boom(user_id):
        raise RuntimeError(f"secret {EMAIL} {user_id}")

    env.keys.delete_user = boom
    with caplog.at_level(logging.WARNING):
        r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert r.status == 502 and "Please try again" in r.body
    assert "secret" not in r.body
    # the signed-in bar shows the user their own address; nothing else on the page may
    assert EMAIL not in r.body.split("</header>", 1)[1]
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "RuntimeError" in logged and "secret" not in logged and EMAIL not in logged
    nothing_deleted(env)


def test_without_what_it_needs_the_route_refuses_and_deletes_nothing():
    class NoDelete:  # a sign-in object that cannot remove users
        google_enabled = False

        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            if name == "delete_user":
                raise AttributeError(name)
            return getattr(self._inner, name)

    clock = Env().clock
    inner = MemoryAuth(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100)
    env = populated(auth=NoDelete(inner), clock=clock)
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert r.status == 501 and "nothing was deleted" in r.body
    nothing_deleted(env)
    env2 = populated(usage=None)
    r = env2.signed_in().post("/settings/delete-account", {"confirm": PHRASE})
    assert r.status == 501
    nothing_deleted(env2)


# --- the stores ---

def test_memory_stores_delete_only_this_user():
    keys = MemoryKeyStore()
    keys.add("a", "h1", "x")
    keys.add("a", "h2", "y")
    keys.add("b", "h3", "z")
    keys.delete_user("a")
    keys.delete_user("a")
    assert keys.user_for("h1") is None and keys.user_for("h2") is None and keys.user_for("h3") == "b"
    usage = MemoryUsage()
    usage.bump("a", "2026-10")
    usage.bump("a", "2026-11")
    usage.bump("b", "2026-11")
    usage.delete_user("a")
    usage.delete_user("a")
    assert usage.count("a", "2026-10") == usage.count("a", "2026-11") == 0 and usage.count("b", "2026-11") == 1
    store = MemoryStore()
    seed(store, ["One"])
    store.delete()
    store.delete()
    assert store.read()["listings"] == []


def test_file_store_delete_moves_the_file_aside_and_never_overwrites(tmp_path):
    store = FileStore(tmp_path)
    seed(store, ["One"])
    store.delete()
    assert not store.path.exists() and store.read()["listings"] == []
    (first,) = list(tmp_path.glob("portfolio.deleted-*.json"))
    assert "One" in first.read_text()  # the user's own file is kept
    store.delete()  # nothing to move: no error, no new file
    assert list(tmp_path.glob("portfolio.deleted-*.json")) == [first]
    seed(store, ["Two"])
    store.delete()
    seed(store, ["Three"])
    store.delete()
    backups = sorted(tmp_path.glob("portfolio.deleted-*.json"))
    assert len(backups) == 3 and "One" in first.read_text()  # an older backup is untouched
    assert sorted(t for f in backups for t in ("One", "Two", "Three") if t in f.read_text()) == ["One", "Three", "Two"]


def _filled_rest():
    rest = FakeRest()
    for uid in ("alice", "bob"):
        with SupabaseStore(rest, uid).change() as data:
            from equanta import portfolio
            portfolio.add(data, {"name": f"{uid} Co"})
        keys = SupabaseKeys(rest)
        keys.add(uid, f"{uid}-live", "a")
        keys.add(uid, f"{uid}-revoked", "b")
        keys.revoke(uid, f"{uid}-revoked")  # a revoked key keeps its row and its date
        usage = SupabaseUsage(rest)
        usage.bump(uid, "2026-10")
        usage.bump(uid, "2026-11")
    return rest


def test_supabase_delete_removes_every_row_of_this_user_and_no_one_elses():
    rest = _filled_rest()
    assert len(rest.tables["api_keys"]) == 4
    SupabaseStore(rest, "alice").delete()
    SupabaseKeys(rest).delete_user("alice")
    SupabaseUsage(rest).delete_user("alice")
    for table in ("portfolios", "api_keys", "usage"):
        owners = {r["user_id"] for r in rest.tables[table]}
        assert owners == {"bob"}, table
    assert len(rest.tables["api_keys"]) == 2 and len(rest.tables["usage"]) == 2  # bob's, revoked key included
    # again: nothing left, no error
    SupabaseStore(rest, "alice").delete()
    SupabaseKeys(rest).delete_user("alice")
    SupabaseUsage(rest).delete_user("alice")
    assert {r["user_id"] for r in rest.tables["api_keys"]} == {"bob"}


def test_every_supabase_delete_carries_the_users_filter():
    rest = _filled_rest()
    rest.calls.clear()
    SupabaseStore(rest, "alice").delete()
    SupabaseKeys(rest).delete_user("alice")
    SupabaseUsage(rest).delete_user("alice")
    deletes = [c for c in rest.calls if c[0] == "DELETE"]
    assert [(c[1], c[2]) for c in deletes] == [("portfolios", {"user_id": "eq.alice"}),
                                               ("api_keys", {"user_id": "eq.alice"}),
                                               ("usage", {"user_id": "eq.alice"})]


def test_the_schema_has_no_other_table_holding_a_user_id():
    # a new table with user data must be added to Delete my account; this makes that a conscious step
    import re
    from pathlib import Path
    sql = (Path(__file__).resolve().parent.parent / "src" / "equanta" / "web" / "schema.sql").read_text()
    blocks = re.findall(r"create table if not exists (\w+) \((.*?)\n\);", sql, re.S)
    assert {name for name, body in blocks if "user_id" in body} == {
        "portfolios", "api_keys", "usage", "digest_prefs", "digest_sent"}  # the last two: the weekly email, removed with the account


# --- the Supabase Auth admin call ---

class Opener:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append((req, timeout))
        r = self.replies.pop(0)
        if isinstance(r, BaseException):
            raise r

        class Resp:
            def read(self, n=-1):
                return r

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return Resp()


def http_error(status, body=b""):
    body = body if isinstance(body, bytes) else json.dumps(body).encode()
    return urllib.error.HTTPError(URL + "/x", status, "msg", {}, io.BytesIO(body))


def admin(*replies):
    op = Opener(*replies)
    return SupabaseAdmin(URL, SERVICE, opener=op, timeout=DEFAULT.online.auth_timeout_seconds,
                         max_response_bytes=DEFAULT.online.auth_max_response_bytes), op


UID = "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f"


def test_admin_deletes_with_the_service_key_on_the_admin_path():
    a, op = admin(b"{}")
    a.delete_user(UID)
    req, timeout = op.calls[0]
    assert req.get_method() == "DELETE"
    assert req.full_url == f"{URL}/auth/v1/admin/users/{UID}"
    assert req.get_header("Authorization") == f"Bearer {SERVICE}" and req.get_header("Apikey") == SERVICE
    assert timeout == DEFAULT.online.auth_timeout_seconds
    assert req.data is None  # no soft-delete flag: the user is removed for good


def test_admin_accepts_an_empty_reply():
    a, _ = admin(b"")
    a.delete_user(UID)


def test_admin_treats_a_user_already_gone_as_done():
    a, _ = admin(http_error(404, {"code": 404, "error_code": "user_not_found", "msg": "User not found"}))
    a.delete_user(UID)


@pytest.mark.parametrize("err", [http_error(404, b"not json"), http_error(401, {"error_code": "bad_jwt"}),
                                 http_error(500, {"error_code": "unexpected_failure"}),
                                 http_error(403, {"error_code": "not_admin"})])
def test_admin_other_errors_are_auth_errors_with_status_and_code_only(err):
    a, _ = admin(err)
    with pytest.raises(AuthError) as info:
        a.delete_user(UID)
    text = str(info.value)
    assert SERVICE not in text and URL not in text and UID not in text


def test_admin_error_keeps_status_and_code():
    a, _ = admin(http_error(500, {"error_code": "unexpected_failure", "msg": f"boom {SERVICE}"}))
    with pytest.raises(AuthError) as info:
        a.delete_user(UID)
    assert (info.value.status, info.value.code) == (500, "unexpected_failure")
    assert SERVICE not in str(info.value)


def test_admin_network_failure_keeps_only_the_type():
    a, _ = admin(urllib.error.URLError(OSError(f"cannot reach {URL} with {SERVICE}")))
    with pytest.raises(AuthError) as info:
        a.delete_user(UID)
    assert SERVICE not in str(info.value) and URL not in str(info.value)


@pytest.mark.parametrize("uid", ["", ".", "..", "...", None])
def test_admin_refuses_odd_user_ids_before_calling(uid):
    a, op = admin()
    with pytest.raises(AuthError):
        a.delete_user(uid)
    assert op.calls == []


@pytest.mark.parametrize("uid", ["x/../../token?grant_type=password#", "alice", UID + "/x", UID[:-1], UID + "0", " " + UID,
                                 UID.replace("-", ""), "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5g"])
def test_admin_refuses_anything_but_a_uuid_before_any_call(uid):
    a, op = admin(b"{}")
    with pytest.raises(AuthError):
        a.delete_user(uid)
    assert op.calls == []


def test_admin_lowercases_a_uuid_for_the_path():
    a, op = admin(b"{}")
    a.delete_user(UID.upper())
    assert op.calls[0][0].full_url == f"{URL}/auth/v1/admin/users/{UID}"


@pytest.mark.parametrize("url", ["http://project.supabase.co", "ftp://x.test", "https://u:p@x.test", "https://x.test?a=1"])
def test_admin_refuses_bad_urls(url):
    with pytest.raises(ValueError) as info:
        SupabaseAdmin(url, SERVICE, timeout=5, max_response_bytes=1000)
    assert SERVICE not in str(info.value)


def test_admin_refuses_an_odd_key():
    with pytest.raises(ValueError):
        SupabaseAdmin(URL, "bad key\n", timeout=5, max_response_bytes=1000)


def test_memory_auth_delete_user_ends_every_login_and_blocks_sign_in():
    a = MemoryAuth(EMAIL, PASSWORD, user_id="u1", ttl_seconds=100)
    s = a.password(EMAIL, PASSWORD)
    a.delete_user("someone-else")  # another id changes nothing
    assert a.user(s.access_token) is not None
    a.delete_user("u1")
    assert a.user(s.access_token) is None and a.refresh(s.refresh_token) is None
    assert a.password(EMAIL, PASSWORD) is None
    a.delete_user("u1")  # a repeat is fine


# --- the review's fixes ---

class RaceRemover:
    """Stands in for the sign-in remover: just before the user goes, a stale key and portfolio are saved (a race)."""

    env = None
    inner = None

    def delete_user(self, user_id):
        self.env.keys.add(user_id, hash_key("eq_late_key"), "late")
        seed(self.env.store_for(user_id), ["Late Co"])
        self.env.usage.bump(user_id, "2026-11")
        self.inner.delete_user(user_id)


def test_a_key_or_listing_saved_during_the_delete_is_gone_afterwards():
    remover = RaceRemover()
    env = populated(account_remover=remover)
    remover.env, remover.inner = env, env.auth
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert (r.status, r.location) == (303, "/account-deleted")
    assert env.keys.user_for(hash_key("eq_late_key")) is None
    alice_is_gone(env)
    bob_is_intact(env)


def test_a_failed_second_sweep_is_logged_and_still_ends_on_the_confirmation_page(caplog):
    env = populated()
    me = env.signed_in()
    calls = []
    real = env.keys.delete_user

    def flaky(user_id):
        calls.append(user_id)
        if len(calls) == 2:  # the second pass, after the sign-in user is gone
            raise RestError(503, "PGRST000")
        real(user_id)

    env.keys.delete_user = flaky
    with caplog.at_level(logging.WARNING):
        r = me.post("/settings/delete-account", {"confirm": PHRASE})
    assert (r.status, r.location) == (303, "/account-deleted")
    assert len(calls) == 2
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "RestError status 503 code PGRST000" in logged and EMAIL not in logged and "alice" not in logged
    assert env.auth.password(EMAIL, PASSWORD) is None  # the account is gone


def test_the_second_sweep_runs_after_the_user_is_removed():
    order = []

    class Spy(MemoryAuth):
        def delete_user(self, user_id):
            order.append("auth")
            super().delete_user(user_id)

    clock = Env().clock
    env = populated(auth=Spy(EMAIL, PASSWORD, user_id="alice", clock=clock, ttl_seconds=100), clock=clock)
    real_keys, real_usage = env.keys.delete_user, env.usage.delete_user
    env.keys.delete_user = lambda u: (order.append("keys"), real_keys(u))
    env.usage.delete_user = lambda u: (order.append("usage"), real_usage(u))
    env.signed_in().post("/settings/delete-account", {"confirm": PHRASE})
    assert order == ["keys", "usage", "auth", "keys", "usage"]


def test_a_second_browsers_session_ends_when_the_account_is_deleted():
    env = populated()
    first, second = env.signed_in(), env.signed_in()
    assert second.get("/portfolio").status == 200
    first.post("/settings/delete-account", {"confirm": PHRASE})
    r = second.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=1")
    assert not any(k in second.jar for k in ("eq_at", "eq_rt"))  # its stale cookies are cleared too
    assert env.keys.list("alice") == []


def test_account_deleted_page_sets_no_cookie_and_is_not_cached():
    env = populated()
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": PHRASE})
    page = me.follow(r)
    assert page.status == 200 and page.set_cookies == []
    assert page.header("Cache-Control") == "no-store" and page.header("Referrer-Policy") == "no-referrer"
    fresh = env.browser().get("/account-deleted")
    assert fresh.status == 200 and fresh.set_cookies == []


class _Resp:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class RoutedOpener:
    """Plays Supabase Auth for the site: sign-in works, GET /user answers what the test says."""

    def __init__(self, user_reply):
        self.user_reply = user_reply

    def open(self, req, timeout=None):
        path = req.full_url[len(URL):]
        if path.startswith("/auth/v1/token?grant_type=password"):
            return _Resp({"access_token": "AT-1", "refresh_token": "RT-1", "expires_at": 4_000_000_000,
                          "user": {"id": "uid-1", "email": EMAIL}})
        if path == "/auth/v1/user":
            raise self.user_reply
        if path.startswith("/auth/v1/token?grant_type=refresh_token"):
            raise http_error(400, {"error_code": "refresh_token_not_found"})
        if path.startswith("/auth/v1/logout"):
            return _Resp({})
        raise AssertionError(path)


@pytest.mark.parametrize("status,code", [(403, "user_banned"), (404, "user_not_found")])
def test_a_deleted_user_with_a_stale_session_is_signed_out_cleanly(status, code):
    from equanta.web.auth import SupabaseAuth
    reply = http_error(status, {"code": status, "error_code": code})
    auth = SupabaseAuth(URL, "anon-key", opener=RoutedOpener(reply), timeout=5, max_response_bytes=100000)
    env = Env(auth=auth)
    b = env.browser()
    assert b.login().status == 303 and "eq_at" in b.jar
    r = b.get("/portfolio")
    assert (r.status, r.location) == (303, "/signin?expired=1")
    assert "eq_at" not in b.jar and "eq_rt" not in b.jar
    cleared = {c.split("=")[0] for c in r.set_cookies if "Max-Age=0" in c}
    assert {"eq_at", "eq_rt"} <= cleared


def test_any_other_404_still_means_sign_in_is_down():
    from equanta.web.auth import SupabaseAuth
    reply = http_error(404, {"error_code": "no_such_route"})
    auth = SupabaseAuth(URL, "anon-key", opener=RoutedOpener(reply), timeout=5, max_response_bytes=100000)
    with pytest.raises(AuthError):
        auth.user("AT-1")


def test_a_live_site_without_usage_or_a_way_to_remove_users_does_not_start():
    from equanta.web.early_access import MemoryDoNotEmail
    from equanta.web.site import make_site
    from equanta.web.used_once import MemoryUsedOnce
    from test_web_site import SECRET, _site_args

    with pytest.raises(ValueError, match="usage"):
        _site_args(secure_cookies=True, public_origin="https://site.test", allowed_users=[EMAIL], usage=None)

    class Plain:  # a sign-in object with no delete_user
        google_enabled = False

    live = dict(secret=SECRET, secure_cookies=True, public_origin="https://site.test", allowed_users=[EMAIL],
                owners=[EMAIL], usage=MemoryUsage(), early_access=MemoryEarlyAccess(10),
                used_once=MemoryUsedOnce(10), do_not_email=MemoryDoNotEmail())
    with pytest.raises(ValueError, match="account_remover"):
        make_site(DEFAULT, lambda u: MemoryStore(), Plain(), MemoryKeyStore(), **live)
    make_site(DEFAULT, lambda u: MemoryStore(), Plain(), MemoryKeyStore(), **live, account_remover=MemoryAuth(
        EMAIL, PASSWORD, ttl_seconds=100))
