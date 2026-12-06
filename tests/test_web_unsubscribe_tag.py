"""The tag in an unsubscribe link, the sign-up timing, and the sign-up race.

A forged one-click POST is never rate-limited (a real opt-out must never fail), so the tag lets the
server drop it without asking a store. A forged link gets the same page as a real one.
"""

import logging
import re

import pytest

from conftest import DEFAULT
from equanta.web.early_access import (FileDoNotEmail, FileEarlyAccess, MemoryDoNotEmail, MemoryEarlyAccess,
                                      unsubscribe_tag)
from test_web_early_access import ROWS, STORED, WHO, make, send
from test_web_unsubscribe import KEY, LIMIT, PATH, SECRET, TAG, LoggedEarly, EVENTS, listed, norm, one_click, plain

CALLS: list[str] = []


class CountedEarly(MemoryEarlyAccess):
    def add(self, email, when, key):
        CALLS.append("early.add")
        return super().add(email, when, key)

    def has_key(self, key):
        CALLS.append("early.has_key")
        return super().has_key(key)

    def remove_key(self, key):
        CALLS.append("early.remove_key")
        return super().remove_key(key)

    def full(self):
        CALLS.append("early.full")
        return super().full()

    def all(self):
        CALLS.append("early.all")
        return super().all()

    def recipients(self):
        CALLS.append("early.recipients")
        return super().recipients()


class CountedDne(MemoryDoNotEmail):
    def add(self, key, when):
        CALLS.append("dne.add")
        super().add(key, when)

    def has(self, key):
        CALLS.append("dne.has")
        return super().has(key)


def counted():
    env, store = listed(early_access=CountedEarly(ROWS), do_not_email=CountedDne())
    CALLS.clear()
    return env, store


def shape(r, tag=TAG):
    # status and page, with the link's own key and tag and the nonce taken out
    return r.status, norm(plain(r)).replace(KEY, "K").replace(tag, "T")


FORGED = {
    "all zeros": "0" * 32,
    "last character changed": TAG[:-1] + ("0" if TAG[-1] != "0" else "1"),
    "tag of another key": unsubscribe_tag(SECRET, "1" * 64),
    "tag made with another secret": unsubscribe_tag(b"another-secret-of-32-bytes-long!!", KEY),
    "the key's own start": KEY[:32],
}


# --- a forged tag costs no store call and looks like a real link ---

def _invalid_page(r):
    assert r.status == 400
    text = plain(r)
    assert "This unsubscribe link isn't valid" in text
    assert f"To stop emails, write to {DEFAULT.site.contact_email}." in text
    assert "<footer" in r.body and "/privacy" in r.body and f"mailto:{DEFAULT.site.contact_email}" in r.body
    assert "unsubscribed" not in text.lower() and "Yes, unsubscribe" not in text
    assert r.header("Cache-Control") == "no-store" and r.header("Referrer-Policy") == "no-referrer"
    assert r.set_cookies == []


@pytest.mark.parametrize("how", FORGED)
@pytest.mark.parametrize("post", ["one_click", "form"])
def test_a_wrong_tag_post_says_the_link_is_not_valid_and_makes_no_store_call(how, post, caplog):
    caplog.set_level(logging.DEBUG)
    env, store = counted()
    bad = f"/unsubscribe/{KEY}/{FORGED[how]}"
    send_post = (lambda b, p: one_click(b, path=p)) if post == "one_click" else (
        lambda b, p: b.request("POST", p, raw=b""))
    r = send_post(env.browser(), bad)
    _invalid_page(r)
    assert CALLS == []  # nothing was looked up, written or deleted
    assert [e for e, _ in store.all()] == [STORED]  # the real row is untouched
    # one warning, with no key, tag or address in it
    lines = [x.getMessage() for x in caplog.records if x.levelno >= logging.WARNING]
    assert lines == ["unsubscribe tag mismatch"]
    for text in (caplog.text, r.body):
        assert KEY not in text and FORGED[how] not in text and STORED not in text and "example.com" not in text.replace(
            DEFAULT.site.contact_email, "")


def test_many_forged_posts_from_one_address_all_get_the_400_page_and_touch_nothing():
    env, store = counted()
    b = env.browser()
    for i in range(LIMIT * 3):
        _invalid_page(one_click(b, path=f"/unsubscribe/{i:064x}/{i:032x}"))
    assert CALLS == [] and [e for e, _ in store.all()] == [STORED]


@pytest.mark.parametrize("how", FORGED)
def test_a_wrong_tag_get_shows_the_same_honest_400_page_and_reads_nothing(how):
    env, _ = counted()
    r = env.browser().get(f"/unsubscribe/{KEY}/{FORGED[how]}")
    _invalid_page(r)
    assert CALLS == []
    # the same page whatever the key or tag
    other = env.browser().get(f"/unsubscribe/{'2' * 64}/{'3' * 32}")
    assert (r.status, norm(r.body)) == (other.status, norm(other.body))


def test_a_link_with_no_tag_is_a_404_and_touches_nothing():
    env, store = counted()
    for method in ("GET", "POST"):
        r = env.browser().request(method, f"/unsubscribe/{KEY}", raw=b"" if method == "POST" else None,
                                  headers={"origin": None} if method == "POST" else None)
        assert r.status == 404 and "unsubscribed" not in r.body.lower()
    assert CALLS == [] and [e for e, _ in store.all()] == [STORED]


def test_a_valid_tag_works_for_get_and_post():
    env, store = counted()
    assert env.browser().get(PATH).status == 200 and CALLS == []  # a page view reads nothing
    r = one_click(env.browser())
    assert r.status == 200 and "You're unsubscribed." in plain(r)
    assert store.all() == [] and env.dne.has(KEY)


def test_the_form_on_the_page_posts_to_the_same_link_with_its_tag():
    env, store = listed()
    page = env.browser().get(PATH)
    action = re.search(r'<form method="post" action="([^"]+)">', page.body).group(1)
    assert action == PATH
    assert env.browser().request("POST", action, raw=b"").status == 200 and store.all() == []


def test_links_made_with_an_old_secret_are_refused_honestly_and_remove_nothing():
    # documented limit: after a secret change every mailed link stops working (see the README), and the
    # page says so instead of claiming the person was removed
    from equanta.web.site import make_site
    from test_web_site import Browser
    env, store = listed()
    other = make_site(env.cfg, env.store_for, env.auth, env.keys, secret=b"another-secret-of-32-bytes-long!!",
                      secure_cookies=False, views=env.views, today=lambda: "2026-11-27", clock=env.clock,
                      early_access=store, do_not_email=env.dne)
    r = one_click(Browser(other), path=PATH)
    _invalid_page(r)
    assert [e for e, _ in store.all()] == [STORED]
    _invalid_page(Browser(other).get(PATH))


def test_a_valid_tag_lists_the_key_even_when_no_row_holds_it():
    env, store = counted()
    store.remove_key(KEY)  # the row was removed by hand
    CALLS.clear()
    r = one_click(env.browser())
    assert r.status == 200 and "You're unsubscribed." in plain(r)
    assert env.dne.has(KEY) is True  # the tag proves we made the key
    assert CALLS.index("dne.add") < CALLS.index("early.remove_key")  # listed first, then the row is deleted


# --- sign-up: a listed address gets comparable store work ---

def _sign_up_calls(env, who):
    CALLS.clear()
    r = send(env.browser(), {"email": who})
    assert r.status == 303 and r.location == "/?requested=1#access-hero"
    return list(CALLS)


def test_a_listed_address_still_does_store_round_trips_like_any_other_sign_up():
    env, store = counted()
    one_click(env.browser())
    listed_calls = _sign_up_calls(env, WHO)
    fresh_calls = _sign_up_calls(env, "someone.new@example.com")
    assert "dne.add" in listed_calls and "early.has_key" in listed_calls
    assert len(listed_calls) >= len(fresh_calls) > 1
    assert "early.full" in listed_calls
    assert [e for e, _ in store.all()] == ["someone.new@example.com"]  # the listed address was still not kept


def test_with_supabase_a_listed_and_an_unlisted_sign_up_make_the_same_kinds_of_calls():
    from equanta.web.supabase import SupabaseDoNotEmail, SupabaseEarlyAccess
    from test_web_supabase import FakeRest
    rest = FakeRest()
    env, store = listed(early_access=SupabaseEarlyAccess(rest, 10, ROWS), do_not_email=SupabaseDoNotEmail(rest))
    one_click(env.browser())
    rest.calls.clear()
    send(env.browser(), {"email": WHO})
    listed_kinds = sorted(c[0] for c in rest.calls)
    rest.calls.clear()
    send(env.browser(), {"email": "someone.new@example.com"})
    fresh_kinds = sorted(c[0] for c in rest.calls)
    assert listed_kinds == fresh_kinds == ["GET", "GET", "GET", "POST"]  # four round trips each


# --- sign-up: the race with an unsubscribe ---

class UnsubscribeLandsDuringAdd:
    """Wraps a store. The moment a row is added, an unsubscribe lists its key (as if it landed between
    the sign-up's check and its add)."""

    def __init__(self, inner, dne):
        self._inner, self._dne = inner, dne

    def add(self, email, when, key):
        out = self._inner.add(email, when, key)
        self._dne.add(key, when)
        return out

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _stores(kind, tmp_path):
    from equanta.web.supabase import SupabaseDoNotEmail, SupabaseEarlyAccess
    from test_web_supabase import FakeRest
    if kind == "memory":
        return MemoryEarlyAccess(ROWS), MemoryDoNotEmail()
    if kind == "file":
        return FileEarlyAccess(tmp_path, ROWS), FileDoNotEmail(tmp_path)
    rest = FakeRest()
    return SupabaseEarlyAccess(rest, 10, ROWS), SupabaseDoNotEmail(rest)


@pytest.mark.parametrize("kind", ["memory", "file", "supabase"])
def test_a_row_whose_key_got_listed_during_the_sign_up_is_removed(kind, tmp_path):
    inner, dne = _stores(kind, tmp_path)
    env, _ = make(early_access=UnsubscribeLandsDuringAdd(inner, dne), do_not_email=dne)
    r = send(env.browser(), {"email": WHO})
    assert r.status == 303 and r.location == "/?requested=1#access-hero"  # the visitor sees the usual thank-you
    assert dne.has(KEY) and inner.all() == [] and inner.has_key(KEY) is False


@pytest.mark.parametrize("kind", ["memory", "file", "supabase"])
def test_a_stray_row_with_a_listed_key_goes_when_that_address_signs_up_again(kind, tmp_path):
    inner, dne = _stores(kind, tmp_path)
    inner.add(STORED, "t", KEY)  # left behind by an earlier race or a hand edit
    dne.add(KEY, "t")
    env, _ = make(early_access=inner, do_not_email=dne)
    assert send(env.browser(), {"email": WHO}).status == 303
    assert inner.all() == []


def test_if_the_recheck_cannot_remove_the_row_the_visitor_is_asked_to_try_again():
    class RemoveDown(UnsubscribeLandsDuringAdd):
        def remove_key(self, key):
            raise RuntimeError(f"SECRET-DB-DETAIL {STORED} {key}")

    dne = MemoryDoNotEmail()
    env, _ = make(early_access=RemoveDown(MemoryEarlyAccess(ROWS), dne), do_not_email=dne)
    r = send(env.browser(), {"email": WHO})
    assert r.status == 502 and "try again" in r.body.lower() and "SECRET-DB-DETAIL" not in r.body


def test_the_sign_up_without_a_race_does_not_remove_its_own_row():
    EVENTS.clear()
    env, store = make(early_access=LoggedEarly(ROWS))
    send(env.browser(), {"email": WHO})
    assert "early.remove" not in EVENTS and [e for e, _ in store.all()] == [STORED]



# --- a store failure or the size cap on the listed path ---

def _refunded(env):
    """The sign-up allowance is unused: the same address can try as often as the limit allows, over again."""
    from test_web_early_access import send as _send
    limit = DEFAULT.site.early_access_max_per_window
    return [_send(env.browser(), {"email": WHO}).status for _ in range(limit + 2)]


@pytest.mark.parametrize("broken", ["has_key", "add", "remove_key", "full"])
def test_a_store_failure_in_the_listed_path_is_a_502_and_is_refunded(broken, caplog):
    caplog.set_level(logging.DEBUG)

    class Flaky(CountedEarly):
        down = False

        def _maybe(self, name):
            if self.down and name == broken:
                raise RuntimeError(f"SECRET-DB-DETAIL {STORED}")

        def has_key(self, key):
            self._maybe("has_key")
            return super().has_key(key)

        def remove_key(self, key):
            self._maybe("remove_key")
            return super().remove_key(key)

        def full(self):
            self._maybe("full")
            return super().full()

    class FlakyDne(CountedDne):
        down = False

        def add(self, key, when):
            if self.down and broken == "add":
                raise RuntimeError(f"SECRET-DB-DETAIL {STORED}")
            super().add(key, when)

    early, dne = Flaky(ROWS), FlakyDne()
    env, _ = listed(early_access=early, do_not_email=dne)
    one_click(env.browser())
    early.add(STORED, "t", KEY)  # a stray row, so the removal runs too
    early.down = dne.down = True
    # more tries than one address is allowed: a failed try never uses up the allowance
    for _ in range(DEFAULT.site.early_access_max_per_window + 2):
        r = send(env.browser(), {"email": WHO})
        assert r.status == 502 and "try again" in r.body.lower()
    assert "SECRET-DB-DETAIL" not in r.body + caplog.text and STORED not in caplog.text


def test_a_listed_address_at_the_size_cap_gets_the_same_503_as_a_new_one_and_is_refunded():
    small = 2
    early, dne = MemoryEarlyAccess(small), MemoryDoNotEmail()
    env, _ = make(early_access=early, do_not_email=dne)
    dne.add(unsubscribe_key_for(STORED), "t")
    early.add("a@example.com", "t", "1" * 64)
    early.add("b@example.com", "t", "2" * 64)
    assert early.full()
    listed_try = send(env.browser(), {"email": WHO})
    new_try = send(env.browser(), {"email": "someone.new@example.com"})
    assert (listed_try.status, listed_try.header("Cache-Control")) == (new_try.status, new_try.header("Cache-Control")) == (
        503, new_try.header("Cache-Control"))
    assert [e for e, _ in early.all()] == ["a@example.com", "b@example.com"]
    # refunded: trying again is not rate-limited
    for _ in range(DEFAULT.site.early_access_max_per_window + 2):
        assert send(env.browser(), {"email": WHO}).status == 503


def unsubscribe_key_for(email):
    from equanta.web.early_access import unsubscribe_key
    return unsubscribe_key(SECRET, email)


@pytest.mark.parametrize("kind", ["memory", "file", "supabase"])
def test_every_store_says_when_it_is_full(kind, tmp_path):
    from equanta.web.early_access import FileEarlyAccess as _F
    from equanta.web.supabase import SupabaseEarlyAccess
    from test_web_supabase import FakeRest
    stores = {"memory": lambda: MemoryEarlyAccess(2), "file": lambda: _F(tmp_path, 2),
              "supabase": lambda: SupabaseEarlyAccess(FakeRest(), 10, 2)}
    store = stores[kind]()
    assert store.full() is False
    store.add("a@example.com", "t", "1" * 64)
    assert store.full() is False
    store.add("b@example.com", "t", "2" * 64)
    assert store.full() is True


def test_the_wrong_tag_page_is_the_styled_one_whoever_is_signed_in_and_writes_nothing():
    env, store = counted()
    path = f"/unsubscribe/{KEY}/{'0' * 32}"
    out, inn = env.browser().get(path), env.signed_in().get(path)
    for r in (out, inn):
        _invalid_page(r)
    assert norm(inn.body) == norm(out.body)
    assert CALLS == [] and [e for e, _ in store.all()] == [STORED]
