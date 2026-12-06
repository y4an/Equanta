"""The unsubscribe routes: a confirm page for people, a one-click POST for mail providers.

A GET never removes anything (mail scanners fetch links). The key in the link is the
only authority, so the POST needs no cookie, no CSRF value and no same-site Origin.
"""

import html
import logging
import re

import pytest

from conftest import DEFAULT
from equanta.web.early_access import MemoryDoNotEmail, MemoryEarlyAccess, unsubscribe_key, unsubscribe_tag
from test_web_early_access import ROWS, STORED, WHO, make, send
from test_web_site import EMAIL, SECRET

KEY = unsubscribe_key(SECRET, STORED)
TAG = unsubscribe_tag(SECRET, KEY)
PATH = f"/unsubscribe/{KEY}/{TAG}"
LIMIT = DEFAULT.site.unsubscribe_max_per_window
WINDOW = DEFAULT.site.unsubscribe_window_seconds
ONE_CLICK = b"List-Unsubscribe=One-Click"
FORM = "application/x-www-form-urlencoded"


def listed(**kw):
    """A site whose early-access list already holds STORED, with the key the site derives.
    env.dne is its do-not-email list."""
    dne = kw.setdefault("do_not_email", MemoryDoNotEmail())
    env, store = make(**kw)
    env.dne = dne
    send(env.browser(), {"email": WHO})
    assert store.recipients() == [(STORED, KEY)]
    return env, store


def link(key, secret=SECRET):
    """The link for a key with its real tag."""
    return f"/unsubscribe/{key}/{unsubscribe_tag(secret, key)}"


def plain(r):
    # the page escapes apostrophes; people read them unescaped
    return html.unescape(r.body)


def norm(body):
    # the page nonce differs on every reply
    return re.sub(r'nonce="[^"]+"', 'nonce="N"', body)


def one_click(browser, path=PATH, **kw):
    """What a mail provider sends: no cookies, and no Origin unless asked."""
    headers = {"origin": None, **kw.pop("headers", {})}
    return browser.request("POST", path, raw=kw.pop("raw", ONE_CLICK), ctype=kw.pop("ctype", FORM),
                           headers=headers, **kw)


# --- the key is made when the email is added ---

def test_sign_up_stores_the_key_the_site_derives():
    env, store = listed()
    assert store.all()[0][0] == STORED


def test_a_repeat_sign_up_keeps_the_key():
    env, store = listed()
    send(env.browser(), {"email": WHO})
    assert store.recipients() == [(STORED, KEY)]


def test_the_key_depends_on_the_site_secret_but_stored_keys_outlive_it():
    env, store = listed()
    assert unsubscribe_key(b"another-secret-of-32-bytes-long!!", STORED) != KEY
    # the stored key is what the link needs: a site started with another secret still honours it
    assert store.remove_key(KEY) is True


# --- GET shows a page and removes nothing ---

def test_get_asks_are_you_sure_with_two_equal_buttons_and_removes_nothing():
    env, store = listed()
    r = env.browser().get(PATH)
    assert r.status == 200
    assert "<h1>Are you sure?</h1>" in r.body
    assert ("Your email address and the date you asked will be deleted from the early-access list. "
            "You won't get any more emails from us.") in plain(r)
    form = re.search(r'<form method="post" action="([^"]+)">(.*?)</form>', r.body, re.S)
    assert form and form.group(1) == PATH
    assert re.search(r'<button class="btn" type="submit">Yes, unsubscribe</button>', form.group(2))
    assert re.search(r'<a class="btn" href="/">Keep me on the list</a>', r.body)  # same class: equal weight
    assert store.all() == [(STORED, store.all()[0][1])]  # still there


def test_get_has_no_sign_in_no_cookie_and_no_hidden_extras():
    env, _ = listed()
    r = env.browser().get(PATH)
    assert r.set_cookies == []
    assert 'type="hidden"' not in r.body and "<input" not in r.body
    assert STORED not in r.body  # the page never looks the address up


def test_get_says_the_same_for_a_key_that_is_not_on_the_list():
    env, _ = listed()
    other = env.browser().get(link("0" * 64))
    mine = env.browser().get(PATH)
    assert (other.status, norm(other.body).replace("0" * 64, "K").replace(unsubscribe_tag(SECRET, "0" * 64), "T")) == (
        200, norm(mine.body).replace(KEY, "K").replace(TAG, "T"))


def test_keep_me_on_the_list_is_a_plain_link_that_changes_nothing():
    env, store = listed()
    b = env.browser()
    page = b.get(PATH)
    href = re.search(r'<a class="btn" href="([^"]+)">Keep me on the list</a>', page.body).group(1)
    assert href == "/"
    assert b.get(href).status == 200  # the home page; a GET
    assert [e for e, _ in store.all()] == [STORED]


def test_head_does_not_remove_either():
    env, store = listed()
    assert env.browser().request("HEAD", PATH).status == 200
    assert [e for e, _ in store.all()] == [STORED]


# --- POST removes at once ---

def test_post_from_the_page_removes_the_row_and_says_so():
    env, store = listed()
    b = env.browser()
    b.get(PATH)  # the page the form comes from
    r = b.request("POST", PATH, raw=b"")
    assert r.status == 200
    assert "You're unsubscribed." in plain(r)
    assert "We've deleted your email address from the early-access list." in plain(r)
    assert "copy the owner already downloaded" in plain(r)
    assert "scrambled code" in plain(r)  # what is kept is said plainly
    assert store.all() == [] and store.recipients() == []


def test_post_with_origin_null_removes():
    env, store = listed()
    r = env.browser().request("POST", PATH, raw=b"", headers={"origin": "null"})
    assert r.status == 200 and "You're unsubscribed." in plain(r)
    assert store.all() == []


def test_rfc_8058_one_click_post_removes_with_no_cookie_and_no_origin():
    env, store = listed()
    b = env.browser()
    assert b.jar == {}
    r = one_click(b)
    assert r.status == 200
    assert store.all() == []


def test_one_click_from_a_provider_in_any_content_type_removes():
    env, store = listed()
    r = one_click(env.browser(), ctype="text/plain", raw=b"List-Unsubscribe=One-Click\r\n")
    assert r.status == 200 and store.all() == []


def test_post_from_another_site_origin_still_removes_because_the_key_is_the_authority():
    env, store = listed()
    r = env.browser().request("POST", PATH, raw=b"", headers={"origin": "https://elsewhere.test"})
    assert r.status == 200 and store.all() == []


def test_only_this_row_goes():
    env, store = listed()
    send(env.browser(), {"email": "someone.else@example.com"})
    one_click(env.browser())
    assert [e for e, _ in store.all()] == ["someone.else@example.com"]


# --- the same answer every time, and strict keys ---

def test_unknown_used_and_valid_keys_get_the_same_reply():
    env, store = listed()
    replies = []
    for key in (KEY, KEY, "0" * 64):  # valid, then used, then never there
        r = one_click(env.browser(), path=link(key))
        replies.append((r.status, norm(plain(r)).replace(key, "K").replace(unsubscribe_tag(SECRET, key), "T"), r.header("Cache-Control"), r.header("Referrer-Policy")))
    assert replies[0] == replies[1] == replies[2]
    assert replies[0][0] == 200 and "You're unsubscribed." in replies[0][1]


@pytest.mark.parametrize("bad", ["", "abc", "0" * 63, "0" * 65, "A" * 64, "g" * 64, "0" * 63 + "/", "0" * 63 + "%2e",
                                 KEY + "/", "..", "%2e%2e", KEY, f"{KEY}/", f"{KEY}/{TAG}/", f"{KEY}/{TAG[:-1]}",
                                 f"{KEY}/{TAG}0", f"{KEY}/{TAG.upper()}", f"{KEY}/{'g' * 32}", f"{KEY}//{TAG}",
                                 f"{KEY}/{TAG}%2e", f"{KEY}/{KEY}"])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_malformed_key_is_a_404(bad, method):
    env, store = listed()
    r = env.browser().request(method, f"/unsubscribe/{bad}", raw=b"" if method == "POST" else None,
                              headers={"origin": None} if method == "POST" else None)
    assert r.status == 404
    assert "unsubscribed" not in r.body.lower()
    assert [e for e, _ in store.all()] == [STORED]


def test_other_methods_are_not_allowed_and_send_no_referrer_and_no_cookie():
    env, _ = listed()
    for method in ("PUT", "DELETE", "PATCH"):
        r = env.browser().request(method, PATH)
        assert r.status == 405 and r.header("Allow") == "GET, POST"
        assert r.header("Referrer-Policy") == "no-referrer" and r.set_cookies == []
        assert r.header("Cache-Control") == "no-store"


@pytest.mark.parametrize("path", ["/unsubscribe/nope", "/unsubscribe/", f"/unsubscribe/{KEY}/x", f"/unsubscribe/{KEY}"])
def test_the_404_for_this_path_sends_no_referrer_and_no_cookie(path):
    env, _ = listed()
    r = env.browser().get(path)
    assert r.status == 404
    assert r.header("Referrer-Policy") == "no-referrer" and r.set_cookies == []


@pytest.mark.parametrize("path", ["/unsubscribe/bad/bad", "/unsubscribe/nope", f"/unsubscribe/{KEY}"])
def test_the_404_is_the_styled_page_with_the_footer_and_the_contact_address(path):
    env, _ = listed()
    r = env.browser().get(path)
    text = plain(r)
    assert r.status == 404
    assert "This unsubscribe link isn't valid" in text and "Not found" not in text
    assert "old or copied wrong" in text and f"write to {DEFAULT.site.contact_email}" in text
    assert "<footer" in r.body and "/privacy" in r.body and f"mailto:{DEFAULT.site.contact_email}" in r.body
    assert r.header("Cache-Control") == "no-store"  # same as the other pages on this path


def test_the_404_here_looks_the_same_whoever_is_signed_in():
    env, _ = listed()
    out, inn = env.browser().get("/unsubscribe/bad/bad"), env.signed_in().get("/unsubscribe/bad/bad")
    assert (inn.status, norm(inn.body)) == (out.status, norm(out.body)) and inn.set_cookies == []


def test_a_404_elsewhere_is_unchanged():
    env, _ = listed()
    r = env.browser().get("/nothing-here")
    assert r.status == 404 and r.header("Referrer-Policy") == "same-origin"


# --- headers ---

@pytest.mark.parametrize("how", ["get", "post", "bad", "limited"])
def test_pages_are_never_cached_never_send_a_referrer_and_keep_the_csp(how):
    env, _ = listed()
    b = env.browser()
    if how == "get":
        r = b.get(PATH)
    elif how == "post":
        r = one_click(b)
    elif how == "bad":
        r = b.get("/unsubscribe/nope")
    else:
        for _ in range(LIMIT):
            b.get(PATH)
        r = b.get(PATH)
        assert r.status == 429
    assert r.header("Cache-Control") == "no-store"
    assert r.header("Referrer-Policy") == "no-referrer"
    assert [v for k, v in r.headers if k.lower() == "referrer-policy"] == ["no-referrer"]  # not sent twice
    assert "default-src 'none'" in r.csp and f"'nonce-{r.nonce}'" in r.csp
    assert "frame-ancestors 'none'" in r.csp


def test_other_pages_keep_their_referrer_policy():
    env, _ = listed()
    assert env.browser().get("/privacy").header("Referrer-Policy") == "same-origin"


# --- the CSRF exemption is for this one route ---

def test_the_exemption_is_narrow_other_posts_still_need_csrf_and_origin():
    env, store = make()
    b = env.browser()
    r = b.request("POST", "/early-access", raw=b"email=a%40example.com", headers={"origin": None})
    assert r.status == 403 and store.all() == []
    b.get("/")
    r = b.request("POST", "/early-access", raw=b"email=a%40example.com")  # an Origin, but no csrf value
    assert r.status == 403 and store.all() == []


# --- failures ---

class BrokenRemove(MemoryEarlyAccess):
    def has_key(self, key):
        return True  # a row is there; deleting it fails

    def remove_key(self, key):
        raise RuntimeError(f"SECRET-DB-DETAIL {STORED} {key}")


@pytest.mark.parametrize("post", [lambda b: one_click(b), lambda b: b.request("POST", PATH, raw=b"")])
def test_a_store_failure_is_a_502_try_again_page_that_never_says_unsubscribed(post):
    env, _ = make(early_access=BrokenRemove(ROWS))
    r = post(env.browser())
    assert r.status == 502
    assert "unsubscribed" not in r.body.lower()
    assert "try again" in r.body.lower()
    assert "SECRET-DB-DETAIL" not in r.body and STORED not in r.body and KEY not in r.body
    assert r.header("Cache-Control") == "no-store" and r.header("Referrer-Policy") == "no-referrer"


def test_a_failed_removal_is_never_a_429():
    env, _ = make(early_access=BrokenRemove(ROWS))
    b = env.browser()
    for _ in range(LIMIT + 5):
        assert one_click(b).status == 502


def test_get_still_works_when_the_store_is_down():
    env, _ = make(early_access=BrokenRemove(ROWS))
    assert env.browser().get(PATH).status == 200  # the page never reads the store


# --- rate limit, per address ---

def test_the_limit_is_on_get_only():
    env, store = listed()
    b = env.browser()
    for _ in range(LIMIT):
        assert b.get(PATH).status == 200
    r = b.get(PATH)
    assert r.status == 429 and int(r.header("Retry-After")) > 0
    assert "unsubscribed" not in r.body.lower() and "Yes, unsubscribe" not in r.body
    # a person who got limited on the page can still opt out: a POST is never refused
    r = one_click(b)
    assert r.status == 200 and "You're unsubscribed." in plain(r) and store.all() == []


def test_many_one_click_posts_from_one_address_all_succeed():
    # mail providers send one-click POSTs for many of their users from a few shared addresses
    env, store = listed()
    b = env.browser()
    for i in range(LIMIT * 3):
        key = KEY if i == 0 else f"{i:064x}"
        r = one_click(b, path=link(key))
        assert r.status == 200 and "You're unsubscribed." in plain(r)
    assert store.all() == []  # the real one was removed on the first


def test_posts_do_not_use_up_the_allowance_for_pages():
    env, _ = listed()
    b = env.browser()
    for _ in range(LIMIT + 10):
        assert one_click(b).status == 200
    assert b.get(PATH).status == 200  # the page still opens: only page views are counted


def test_another_address_has_its_own_allowance_and_the_window_passes():
    env, store = listed()
    b = env.browser()
    for _ in range(LIMIT):
        b.get(PATH)
    assert b.get(PATH).status == 429
    other = env.browser()
    other.addr = "198.51.100.7"
    assert other.get(PATH).status == 200  # its own allowance
    env.clock.now += WINDOW + 1
    assert b.get(PATH).status == 200


# --- logs never hold an address ---

def test_no_log_line_holds_the_email(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    env, store = listed()
    b = env.browser()
    b.get(PATH)
    one_click(b)
    one_click(b)
    b.get("/unsubscribe/bad")
    broken, _ = make(early_access=BrokenRemove(ROWS))
    one_click(broken.browser())
    seen = capsys.readouterr()
    for text in (caplog.text, seen.out, seen.err):
        assert STORED not in text and WHO.lower() not in text and "example.com" not in text


# --- a repeat sign-up whose key cannot be saved ---

def test_a_failed_key_save_on_a_repeat_sign_up_says_try_again_and_a_retry_fixes_it(caplog):
    from equanta.web.supabase import RestError, SupabaseEarlyAccess
    from test_web_supabase import FakeRest

    class FlakyRest(FakeRest):
        down = True

        def request(self, method, table, query, body=None, prefer=None):
            if method == "PATCH" and self.down:
                raise RestError(503, "XX000")
            return super().request(method, table, query, body, prefer)

    caplog.set_level(logging.DEBUG)
    rest = FlakyRest()
    # a row from before keys existed
    rest.tables["early_access"].append({"email": STORED, "requested_at": "t0", "unsub_key": None})
    env, _ = make(early_access=SupabaseEarlyAccess(rest, 10, ROWS))
    r = send(env.browser(), {"email": WHO})
    # the address was stored already, but it has no key yet, so the visitor is asked to try again: honest,
    # because the retry is what gives the row its key (no "you're on the list" is promised before that)
    assert r.status == 502 and "try again" in r.body.lower()
    assert rest.tables["early_access"][0]["unsub_key"] is None
    assert STORED not in caplog.text and "example.com" not in caplog.text
    rest.down = False
    assert send(env.browser(), {"email": WHO}).status == 303
    assert rest.tables["early_access"][0]["unsub_key"] == KEY


# --- remembering opt-outs: only the key goes on do_not_email ---

EVENTS: list[str] = []


class LoggedEarly(MemoryEarlyAccess):
    def has_key(self, key):
        EVENTS.append("early.has_key")
        return super().has_key(key)

    def remove_key(self, key):
        EVENTS.append("early.remove")
        return super().remove_key(key)


class LoggedDne(MemoryDoNotEmail):
    def add(self, key, when):
        EVENTS.append("dne.add")
        super().add(key, when)


class DneDown(MemoryDoNotEmail):
    def add(self, key, when):
        raise RuntimeError(f"SECRET-DB-DETAIL {STORED} {key}")

    def has(self, key):
        raise RuntimeError(f"SECRET-DB-DETAIL {STORED} {key}")


class AddDown(MemoryDoNotEmail):
    def add(self, key, when):
        raise RuntimeError(f"SECRET-DB-DETAIL {STORED} {key}")


class RemoveDown(MemoryEarlyAccess):
    down = True

    def remove_key(self, key):
        if self.down:
            raise RuntimeError(f"SECRET-DB-DETAIL {STORED} {key}")
        return super().remove_key(key)


@pytest.mark.parametrize("post", [lambda b: one_click(b), lambda b: b.request("POST", PATH, raw=b"")])
def test_unsubscribing_puts_the_key_on_the_list_and_deletes_the_row(post):
    env, store = listed()
    r = post(env.browser())
    assert r.status == 200 and "You're unsubscribed." in plain(r)
    assert env.dne.has(KEY) is True and store.all() == []


def test_the_list_is_written_before_the_row_is_deleted():
    EVENTS.clear()
    env, store = listed(early_access=LoggedEarly(ROWS), do_not_email=LoggedDne())
    EVENTS.clear()
    one_click(env.browser())
    assert EVENTS == ["dne.add", "early.remove"]  # the tag proves the key, so no lookup first


def test_if_the_list_cannot_be_written_nothing_is_deleted_and_nobody_is_told_they_are_unsubscribed():
    env, store = listed(do_not_email=AddDown())
    for post in (lambda b: one_click(b), lambda b: b.request("POST", PATH, raw=b"")):
        r = post(env.browser())
        assert r.status == 502 and "try again" in r.body.lower()
        assert "unsubscribed" not in r.body.lower()
        assert "SECRET-DB-DETAIL" not in r.body and STORED not in r.body
        assert [e for e, _ in store.all()] == [STORED]  # still there: a retry can finish the job


def test_if_the_delete_fails_after_the_list_was_written_it_says_try_again_and_the_retry_finishes():
    store = RemoveDown(ROWS)
    env, _ = listed(early_access=store)
    r = one_click(env.browser())
    assert r.status == 502 and "unsubscribed" not in r.body.lower()
    assert env.dne.has(KEY) is True and [e for e, _ in store.all()] == [STORED]  # never mailed, row still to delete
    store.down = False
    r = one_click(env.browser())
    assert r.status == 200 and "You're unsubscribed." in plain(r) and store.all() == []


def test_a_second_click_after_the_row_is_gone_is_still_done():
    env, store = listed()
    one_click(env.browser())
    r = one_click(env.browser())
    assert r.status == 200 and "You're unsubscribed." in plain(r)
    assert env.dne.has(KEY) is True


def test_forged_keys_cannot_fill_the_list_because_they_have_no_valid_tag():
    env, store = listed()
    for i in range(50):
        r = one_click(env.browser(), path=f"/unsubscribe/{i:064x}/{'0' * 32}")
        assert r.status == 400
    assert env.dne._keys == {}  # nothing was added


def test_the_page_view_never_touches_either_list():
    EVENTS.clear()
    env, _ = listed(early_access=LoggedEarly(ROWS), do_not_email=LoggedDne())
    EVENTS.clear()
    env.browser().get(PATH)
    assert EVENTS == []


# --- a later sign-up with the same address ---

def test_signing_up_again_after_unsubscribing_stores_nothing_and_looks_like_any_sign_up():
    env, store = listed()
    one_click(env.browser())
    assert store.all() == []
    again = send(env.browser(), {"email": WHO})
    fresh = send(env.browser(), {"email": "someone.new@example.com"})
    assert (again.status, again.location) == (fresh.status, fresh.location) == (303, "/?requested=1#access-hero")
    assert [e for e, _ in store.all()] == ["someone.new@example.com"]  # the unsubscribed address was not kept
    page = env.browser().get("/", query="requested=1")
    assert page.status == 200  # the same thank-you page


def test_the_sign_up_form_does_not_reveal_who_unsubscribed():
    env, store = listed()
    one_click(env.browser())
    a, b = env.browser(), env.browser()
    again = send(a, {"email": WHO})
    fresh = send(b, {"email": "someone.new@example.com"})
    assert again.status == fresh.status and again.location == fresh.location
    same = ("Location", "Cache-Control", "Referrer-Policy", "Content-Length", "Content-Type")
    assert [again.header(n) for n in same] == [fresh.header(n) for n in same]


def test_sign_up_with_other_letter_case_still_matches_the_unsubscribed_key():
    env, store = listed()
    one_click(env.browser())
    send(env.browser(), {"email": WHO.upper()})
    assert store.all() == []


def test_if_the_list_cannot_be_read_a_sign_up_is_not_stored_and_says_try_again(caplog):
    caplog.set_level(logging.DEBUG)
    env, store = make(do_not_email=DneDown())
    for _ in range(LIMIT + 2):  # a failed try never uses up the allowance
        r = send(env.browser(), {"email": WHO})
        assert r.status == 502 and "try again" in r.body.lower()
    assert store.all() == []
    assert "SECRET-DB-DETAIL" not in r.body and STORED not in caplog.text and "example.com" not in caplog.text


def test_no_log_line_holds_an_address_through_the_whole_opt_out_and_sign_up_again(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    env, store = listed()
    one_click(env.browser())
    send(env.browser(), {"email": WHO})
    seen = capsys.readouterr()
    for text in (caplog.text, seen.out, seen.err):
        assert "example.com" not in text and KEY not in text


# --- the secret ---

def test_changing_the_secret_changes_every_key_so_the_list_stops_matching():
    """Documents a limit: never rotate EQUANTA_SECRET without moving do_not_email first."""
    from equanta.web.site import make_site
    from test_web_site import Browser
    env, store = listed()
    one_click(env.browser())
    assert env.dne.has(KEY)
    other = make_site(env.cfg, env.store_for, env.auth, env.keys, secret=b"another-secret-of-32-bytes-long!!",
                      secure_cookies=False, views=env.views, today=lambda: "2026-11-27", clock=env.clock,
                      early_access=store, do_not_email=env.dne)
    send(Browser(other), {"email": WHO})
    assert [e for e, _ in store.all()] == [STORED]  # kept again: the old key no longer matches the new one
    assert unsubscribe_key(b"another-secret-of-32-bytes-long!!", STORED) != KEY
    assert store.recipients()[0][1] != KEY


def test_a_live_site_must_say_where_opt_outs_are_kept():
    from test_web_site import _site_args
    with pytest.raises(ValueError, match="do_not_email"):
        _site_args(secure_cookies=True, do_not_email=None, public_origin="https://site.test", allowed_users=[EMAIL],
               owners=[EMAIL])
