"""The used-once list: memory and Supabase versions, and what the Connect page does with it."""

import logging

import pytest

from conftest import DEFAULT, leaks_key
from equanta.web.supabase import RestError, SupabaseUsedOnce
from equanta.web.used_once import MemoryUsedOnce
from test_site_connect import Env, approve
from test_web_supabase import FakeRest

NOW = 1_800_000_000.0  # 2027-01-15T08:00:00 UTC


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


def memory(clock):
    return MemoryUsedOnce(DEFAULT.site.signin_max_tracked, clock)


def supabase(clock):
    return SupabaseUsedOnce(FakeRest(), clock)


@pytest.fixture(params=[memory, supabase])
def store(request):
    clock = Clock()
    s = request.param(clock)
    s.test_clock = clock
    return s


# --- both versions behave the same ---

def test_first_claim_wins_and_a_repeat_is_refused(store):
    assert store.claim("a", NOW + 300) is True
    assert store.claim("a", NOW + 300) is False
    assert store.claim("b", NOW + 300) is True


def test_an_expired_pair_can_be_claimed_again(store):
    assert store.claim("a", NOW + 300)
    store.test_clock.now = NOW + 299
    assert store.claim("a", NOW + 600) is False  # not expired yet
    store.test_clock.now = NOW + 301  # the database drops rows strictly older than now
    assert store.claim("a", NOW + 600) is True
    assert store.claim("a", NOW + 600) is False


def test_memory_version_is_bounded():
    s = MemoryUsedOnce(3, Clock())
    for i in range(8):
        assert s.claim(str(i), NOW + 300)
    assert len(s._used) <= 3
    assert s.claim("7", NOW + 300) is False  # the newest are kept


# --- the Supabase calls ---

def test_supabase_claim_inserts_with_ignore_duplicates():
    rest = FakeRest()
    assert SupabaseUsedOnce(rest, Clock()).claim("abc", NOW + 300)
    method, table, query, body, prefer = rest.calls[-1]
    assert (method, table, query) == ("POST", "connect_used", {"on_conflict": "pair"})
    assert body == {"pair": "abc", "expires_at": "2027-01-15T08:05:00+00:00"}
    assert prefer == "resolution=ignore-duplicates,return=representation"


def test_supabase_claim_deletes_expired_rows_first():
    rest = FakeRest()
    SupabaseUsedOnce(rest, Clock()).claim("abc", NOW + 300)
    method, table, query, body, prefer = rest.calls[0]
    assert (method, table) == ("DELETE", "connect_used")
    assert query == {"expires_at": "lt.2027-01-15T08:00:00+00:00"} and body is None


def test_the_expiry_timestamps_are_sent_url_encoded(monkeypatch):
    """Through the real Rest: a '+' left raw in a query string would be read as a space."""
    from equanta.web import supabase as sb
    from equanta.web.supabase import Rest

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        @staticmethod
        def read():
            return b"[]"

    sent = []

    class Opener:
        @staticmethod
        def open(req, timeout):
            sent.append((req.get_method(), req.full_url, req.data))
            return Reply()

    monkeypatch.setattr(sb, "_OPENER", Opener())
    SupabaseUsedOnce(Rest("https://project.supabase.co", "service-key", 5), Clock()).claim("abc", NOW + 300)
    method, url, _ = sent[0]
    assert method == "DELETE"
    assert url.endswith("/rest/v1/connect_used?expires_at=lt.2027-01-15T08%3A00%3A00%2B00%3A00")
    assert "+00:00" not in url


def test_supabase_failure_raises():
    class Down(FakeRest):
        def request(self, method, table, query, body=None, prefer=None):
            raise RestError(503, "PGRST000")

    with pytest.raises(RestError):
        SupabaseUsedOnce(Down(), Clock()).claim("abc", NOW + 300)


# --- the Connect page with a Supabase list ---

def live_env(rest=None):
    box = {}
    env = Env(used_once=SupabaseUsedOnce(rest or FakeRest(), lambda: box["env"].clock.now))
    box["env"] = env
    return env


def test_connect_with_the_supabase_list_refuses_a_repeat():
    env = live_env()
    me = env.me()
    assert approve(me).status == 200
    again = approve(me)
    assert again.status == 409 and "Already approved" in again.body and 'name="key"' not in again.body
    assert len(env.keys.list("alice")) == 1


def test_connect_with_the_supabase_list_allows_it_again_after_the_wait():
    env = live_env()
    me = env.me()
    assert approve(me).status == 200 and approve(me).status == 409
    env.clock.now += DEFAULT.online.login_wait_seconds + 1
    assert approve(me).status == 200
    assert len(env.keys.list("alice")) == 2


def test_a_failing_list_makes_no_key_and_shows_a_plain_error(caplog):
    class Down(FakeRest):
        def request(self, method, table, query, body=None, prefer=None):
            raise RestError(503, "PGRST000", reason="SECRET-DB-DETAIL")

    env = live_env(Down())
    me = env.me()
    with caplog.at_level(logging.WARNING):
        r = approve(me)
    assert r.status == 502 and "Connecting is unavailable" in r.body and "Nothing was approved" in r.body
    assert 'name="key"' not in r.body and not leaks_key(r.body) and "127.0.0.1" not in r.csp
    assert env.keys.list("alice") == []
    assert "SECRET-DB-DETAIL" not in r.body and "SECRET-DB-DETAIL" not in caplog.text
    assert "RestError status 503 code PGRST000" in caplog.text


def test_a_list_that_cleans_up_but_cannot_insert_makes_no_key(caplog):
    # the DELETE works and the POST fails: a half-working database must still mint nothing
    class InsertFails(FakeRest):
        def request(self, method, table, query, body=None, prefer=None):
            if method == "POST":
                self.tried_post = True
                raise RestError(500, "XX000")
            return super().request(method, table, query, body, prefer)

    rest = InsertFails()
    env = live_env(rest)
    me = env.me()
    with caplog.at_level(logging.WARNING):
        r = approve(me)
    assert [c[0] for c in rest.calls] == ["DELETE"] and rest.tried_post  # the clean-up ran, then the insert failed
    assert r.status == 502 and "Connecting is unavailable" in r.body
    assert 'name="key"' not in r.body and not leaks_key(r.body)
    assert env.keys.list("alice") == []
    assert "RestError status 500 code XX000" in caplog.text


def test_a_live_site_needs_a_used_once_list():
    from equanta.store import MemoryStore
    from equanta.web.auth import MemoryAuth
    from equanta.web.early_access import MemoryEarlyAccess
    from equanta.web.keys import MemoryKeyStore
    from equanta.web.site import make_site
    from test_web_site import EMAIL, PASSWORD, SECRET
    args = dict(secret=SECRET, secure_cookies=True, public_origin="https://site.test", allowed_users=[EMAIL], owners=[EMAIL],
                early_access=MemoryEarlyAccess(10))
    auth = MemoryAuth(EMAIL, PASSWORD, ttl_seconds=100)
    with pytest.raises(ValueError, match="used_once"):
        make_site(DEFAULT, lambda u: MemoryStore(), auth, MemoryKeyStore(), **args)
    from equanta.web.early_access import MemoryDoNotEmail
    from equanta.web.usage import MemoryUsage
    make_site(DEFAULT, lambda u: MemoryStore(), auth, MemoryKeyStore(), **args, used_once=MemoryUsedOnce(10),
              do_not_email=MemoryDoNotEmail(), usage=MemoryUsage())
