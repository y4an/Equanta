"""A personal key stops working when its owner is no longer on the allow-list."""

import json
from wsgiref.util import setup_testing_defaults

import pytest

from conftest import DEFAULT
from equanta.store import MemoryStore
from equanta.web.allowed import AllowedUsers
from equanta.web.api import make_app
from equanta.web.auth import AuthError, MemoryAuth
from equanta.web.keys import MemoryKeyStore, hash_key
from equanta.web.site import make_site
from equanta.web.usage import MemoryUsage
from test_web_account_delete import UID, admin, http_error
from test_web_site import Clock

EMAIL = "alice@mail.test"
KEY = "eq_alicekey"


class Lookup:
    """Stands in for the sign-in admin: user id -> email. Counts calls."""

    def __init__(self, emails, error=None):
        self.emails, self.error, self.calls = dict(emails), error, 0

    def __call__(self, user_id):
        self.calls += 1
        if self.error:
            raise self.error
        return self.emails.get(user_id)


# --- the gate on its own ---

def gate(allowed, lookup, clock=None, ttl=60):
    return AllowedUsers(allowed, lookup, ttl, 100, clock or Clock())


def test_no_list_allows_everyone_without_a_lookup():
    look = Lookup({})
    assert gate(None, look).allows("anyone") is True and look.calls == 0


def test_a_user_id_on_the_list_needs_no_lookup():
    look = Lookup({})
    assert gate({"alice"}, look).allows("Alice") is True and look.calls == 0


def test_an_email_on_the_list_is_found_by_lookup_case_insensitively():
    look = Lookup({"u1": "Alice@Mail.test"})
    assert gate({EMAIL}, look).allows("u1") is True


def test_a_user_whose_email_is_not_listed_is_refused():
    assert gate({EMAIL}, Lookup({"u1": "bob@mail.test"})).allows("u1") is False


def test_a_user_who_no_longer_exists_is_refused():
    assert gate({EMAIL}, Lookup({})).allows("u1") is False


def test_no_lookup_available_fails_closed():
    assert gate({EMAIL}, None).allows("u1") is False


def test_answers_are_kept_for_a_short_time_then_asked_again():
    clock, look = Clock(), Lookup({"u1": EMAIL})
    g = gate({EMAIL}, look, clock, ttl=60)
    assert g.allows("u1") and g.allows("u1") and look.calls == 1
    clock.now += 61
    assert g.allows("u1") and look.calls == 2


def test_a_removal_shows_after_the_cache_expires():
    clock, look = Clock(), Lookup({"u1": EMAIL})
    allowed = {EMAIL}
    g = gate(allowed, look, clock, ttl=60)
    assert g.allows("u1")
    allowed.discard(EMAIL)  # the list is read live, so a change shows once the kept answer is stale
    clock.now += 61
    assert g.allows("u1") is False


def test_a_failed_lookup_is_an_error_and_is_not_kept():
    look = Lookup({"u1": EMAIL}, error=AuthError(500))
    g = gate({EMAIL}, look)
    with pytest.raises(AuthError):
        g.allows("u1")
    look.error = None
    assert g.allows("u1") is True


def test_the_table_stays_bounded():
    look = Lookup({f"u{i}": EMAIL for i in range(10)})
    g = AllowedUsers({EMAIL}, look, 60, 3, Clock())
    for i in range(10):
        g.allows(f"u{i}")
    assert len(g._seen) <= 3


# --- the API ---

class World:
    def __init__(self, lookup=None, allowed=(EMAIL,)):
        self.clock = Clock()
        self.keys = MemoryKeyStore()
        self.keys.add("alice", hash_key(KEY), "laptop")
        self.stores = {}
        self.auth = MemoryAuth(EMAIL, "pw-123456", user_id="alice", clock=self.clock, ttl_seconds=100)
        self.lookup = lookup or Lookup({"alice": EMAIL})
        self.site = make_site(DEFAULT, lambda u: self.stores.setdefault(u, MemoryStore()), self.auth, self.keys,
                              secret=b"s" * 32, secure_cookies=False, allowed_users=list(allowed), clock=self.clock,
                              account_remover=type("R", (), {"delete_user": lambda s, u: None,
                                                             "email_for": staticmethod(self.lookup)})())
        self.api = make_app(DEFAULT, lambda u: self.stores.setdefault(u, MemoryStore()), self.keys, MemoryUsage(),
                            None, guard=self.site)

    def get(self, path="/api/listings", key=KEY):
        env = {}
        setup_testing_defaults(env)
        env.update(REQUEST_METHOD="GET", PATH_INFO=path, REMOTE_ADDR="203.0.113.7")
        if key:
            env["HTTP_AUTHORIZATION"] = f"Bearer {key}"
        seen = {}
        out = b"".join(self.api(env, lambda s, h, e=None: seen.update(status=int(s.split()[0]), headers=dict(h))))
        return seen["status"], json.loads(out), seen["headers"]


def test_an_allowed_key_works():
    assert World().get()[0] == 200


def test_a_key_of_a_removed_user_is_refused_and_revoked():
    w = World()
    assert w.get()[0] == 200
    w.site.allowed.discard(EMAIL)
    w.clock.now += DEFAULT.site.allow_check_seconds + 1
    status, body, _ = w.get()
    assert status == 403 and body["error"] and "disclaimer" in body
    assert w.keys.list("alice") == []
    assert w.get()[0] == 401  # the key is gone for good


def test_a_deleted_sign_in_user_is_refused():
    w = World(lookup=Lookup({}))
    assert w.get()[0] == 403


def test_sign_in_outage_is_a_retry_message_and_keeps_the_keys():
    w = World(lookup=Lookup({}, error=AuthError(500)))
    status, body, _ = w.get()
    assert status == 503 and "try again" in body["error"].lower()
    assert len(w.keys.list("alice")) == 1


def test_a_sign_in_rate_limit_is_a_retry_message_too():
    w = World(lookup=Lookup({}, error=AuthError(429)))
    assert w.get()[0] == 503 and len(w.keys.list("alice")) == 1


def test_the_lookup_is_not_asked_for_every_request():
    w = World()
    for _ in range(5):
        assert w.get()[0] == 200
    assert w.lookup.calls == 1


def test_a_missing_key_never_reaches_the_lookup():
    w = World()
    assert w.get(key=None)[0] == 401 and w.lookup.calls == 0


def test_a_session_for_a_removed_user_revokes_their_keys():
    w = World(allowed=("someone.else@mail.test",))
    s = w.auth.password(EMAIL, "pw-123456")
    from test_web_site import Browser, life_cookie
    from equanta.web.auth import session_id_of
    b = Browser(w.site, host="localhost", scheme="http")
    b.jar.update({"eq_at": s.access_token, "eq_rt": s.refresh_token,
                  "eq_ses": life_cookie(b"s" * 32, True, w.clock(), w.clock(), "alice", session_id_of(s.access_token))})
    assert b.get("/portfolio").status == 403
    assert w.keys.list("alice") == []


def test_a_removed_users_keys_are_revoked_not_deleted_so_a_bad_list_can_be_undone():
    from equanta.web.supabase import SupabaseKeys
    from test_web_supabase import FakeRest
    rest = FakeRest()
    keys = SupabaseKeys(rest)
    keys.add("alice", hash_key(KEY), "laptop")
    keys.add("bob", hash_key("eq_bobkey"), "phone")
    keys.revoke_all("alice")
    rows = {r["user_id"]: r for r in rest.tables["api_keys"]}
    assert len(rest.tables["api_keys"]) == 2  # no row is deleted
    assert rows["alice"]["revoked_at"] and rows["bob"].get("revoked_at") is None
    assert keys.user_for(hash_key(KEY)) is None and keys.user_for(hash_key("eq_bobkey")) == "bob"
    patch = [c for c in rest.calls if c[0] == "PATCH"][-1]
    assert patch[2]["user_id"] == "eq.alice" and patch[2]["revoked_at"] == "is.null"


def test_the_api_revokes_and_does_not_delete_when_the_list_says_no():
    w = World()
    calls = []
    w.keys.delete_user = lambda uid: calls.append(("delete", uid))
    w.site.allowed.discard(EMAIL)
    w.clock.now += DEFAULT.site.allow_check_seconds + 1
    assert w.get()[0] == 403
    assert calls == [] and w.keys.list("alice") == []


def test_the_api_still_says_403_when_the_key_store_is_down(caplog):
    w = World()

    def down(uid):
        raise RuntimeError("SECRET-DB-DETAIL")

    w.keys.revoke_all = down
    w.site.allowed.discard(EMAIL)
    w.clock.now += DEFAULT.site.allow_check_seconds + 1
    assert w.get()[0] == 403
    assert "SECRET-DB-DETAIL" not in caplog.text


def test_a_removed_user_is_signed_out_even_when_the_key_store_is_down(caplog):
    w = World(allowed=("someone.else@mail.test",))
    s = w.auth.password(EMAIL, "pw-123456")
    from test_web_site import Browser, life_cookie
    from equanta.web.auth import session_id_of

    def down(uid):
        raise RuntimeError("SECRET-DB-DETAIL")

    w.keys.revoke_all = down
    b = Browser(w.site, host="localhost", scheme="http")
    b.jar.update({"eq_at": s.access_token, "eq_rt": s.refresh_token,
                  "eq_ses": life_cookie(b"s" * 32, True, w.clock(), w.clock(), "alice", session_id_of(s.access_token))})
    r = b.get("/portfolio")
    assert r.status == 403  # not a 502 that repeats on every click
    assert sum("Max-Age=0" in c for c in r.set_cookies) >= 2  # the session cookies are cleared
    assert "SECRET-DB-DETAIL" not in caplog.text and "RuntimeError" in caplog.text


# --- the sign-in admin lookup ---

def test_admin_reads_the_email_with_the_service_key():
    a, op = admin(json.dumps({"id": UID, "email": "Alice@Mail.test"}).encode())
    assert a.email_for(UID) == "Alice@Mail.test"
    req, _ = op.calls[0]
    assert req.get_method() == "GET" and req.full_url.endswith(f"/auth/v1/admin/users/{UID}")


def test_admin_says_none_for_a_user_that_is_gone():
    a, _ = admin(http_error(404, {"error_code": "user_not_found"}))
    assert a.email_for(UID) is None


@pytest.mark.parametrize("uid", ["alice", "", None, UID + "/x"])
def test_admin_says_none_for_an_odd_id_without_a_call(uid):
    a, op = admin()
    assert a.email_for(uid) is None and op.calls == []


@pytest.mark.parametrize("err", [http_error(429, {"error_code": "over_request_rate_limit"}), http_error(500), http_error(401)])
def test_admin_errors_are_auth_errors(err):
    a, _ = admin(err)
    with pytest.raises(AuthError):
        a.email_for(UID)


def test_admin_reply_without_an_email_is_an_error():
    a, _ = admin(b'{"id": "x"}')
    with pytest.raises(AuthError):
        a.email_for(UID)


def test_memory_auth_knows_its_one_email():
    auth = MemoryAuth(EMAIL, "pw-123456", user_id="alice", ttl_seconds=100)
    assert auth.email_for("alice") == EMAIL and auth.email_for("bob") is None
    auth.delete_user("alice")
    assert auth.email_for("alice") is None
