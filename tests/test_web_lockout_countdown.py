"""Sign-in lockout countdown: the server hands the page the seconds left; the page disables Sign in meanwhile."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import DEFAULT, ROOT
from equanta.web.site import _RealViews
from equanta.web.views import signin
from test_web_site import SIGNIN_SEEN, Env

LIMIT = DEFAULT.site.signin_max_failures
LOCK = DEFAULT.site.signin_lockout_seconds
JS = ROOT / "src" / "equanta" / "web" / "static" / "app.js"


def locked_out(env, clock_step=0):
    b = env.browser()
    for _ in range(LIMIT):
        assert b.login(password="wrong").status == 401
    env.clock.now += clock_step
    return b, b.login(password="wrong")


# --- the page ---

def region(doc):
    return re.search(r'<div class="signin__error"[^>]*>', doc).group(0)


def test_a_lockout_page_carries_the_seconds_left_and_a_disabled_button():
    doc = signin.render(error="Too many tries. Wait 2 minutes and try again.", retry_in=83, csrf="c", nonce="n")
    tag = region(doc)
    assert 'data-retry-in="83"' in tag and 'aria-live="polite"' in tag
    assert "Wait 2 minutes and try again." in doc  # the plain words stay, for a reader without script
    button = re.search(r'<button class="btn" type="submit"[^>]*>Sign in</button>', doc).group(0)
    assert " disabled" in button and 'data-locked="1"' in button


def test_the_google_button_stays_on_during_a_lockout():
    doc = signin.render(error="Too many tries.", retry_in=5, csrf="c", nonce="n")
    google = re.search(r'<button[^>]*signin__google[^>]*>', doc).group(0)
    assert "disabled" not in google


@pytest.mark.parametrize("kw", [{}, {"error": "That email and password do not match."},
                                {"error": "x", "retry_in": 0}, {"retry_in": 30}])
def test_no_countdown_or_disabled_button_otherwise(kw):
    doc = signin.render(csrf="c", nonce="n", **kw)
    assert "data-retry-in" not in doc and "data-locked" not in doc
    assert not re.search(r'<button class="btn" type="submit"[^>]*\bdisabled', doc)


def test_a_wrong_password_page_has_no_countdown():
    out = signin.render(error="That email and password do not match.", csrf="c", nonce="n")
    assert 'role="alert"' in out and "data-retry-in" not in out


# --- the site ---

def test_the_lockout_reply_has_the_seconds_left_and_keeps_the_minutes_text():
    env = Env(views=_RealViews())
    b, r = locked_out(env)
    assert r.status == 429
    assert f'data-retry-in="{LOCK}"' in r.body
    assert "Wait 15 minutes and try again." in r.body
    assert re.search(r'<button class="btn" type="submit"[^>]*\bdisabled', r.body)


def test_the_seconds_shrink_as_the_clock_moves_and_are_whole_numbers():
    env = Env(views=_RealViews())
    _, r = locked_out(env, clock_step=100.4)
    left = int(re.search(r'data-retry-in="(\d+)"', r.body).group(1))
    assert left == LOCK - 100  # rounded up to whole seconds
    assert f"Wait {-(-left // 60)} minutes" in r.body


def test_a_wrong_password_reply_and_the_plain_page_have_no_countdown():
    env = Env(views=_RealViews())
    b = env.browser()
    r = b.login(password="wrong")
    assert r.status == 401 and "data-retry-in" not in r.body and "data-locked" not in r.body
    page = b.get("/signin")
    assert "data-retry-in" not in page.body and "data-locked" not in page.body


def test_the_view_is_handed_retry_in_only_when_locked():
    env = Env()  # the fake pages
    SIGNIN_SEEN.clear()
    b = env.browser()
    b.get("/signin")
    b.login(password="wrong")
    assert set(SIGNIN_SEEN) == {None} and len(SIGNIN_SEEN) >= 2  # the plain page and the wrong try
    for _ in range(LIMIT):
        b.login(password="wrong")
    SIGNIN_SEEN.clear()
    assert b.login(password="wrong").status == 429
    assert SIGNIN_SEEN[-1] == LOCK and set(SIGNIN_SEEN[:-1]) == {None}  # only the locked reply knows the time


def test_the_lockout_still_refuses_a_try_that_comes_early():
    env = Env(views=_RealViews())
    b, _ = locked_out(env)
    assert b.login().status == 429  # the right password too: the page's disabled button is not the lock


def test_the_countdown_script_and_a_free_try_after_the_lockout():
    env = Env(views=_RealViews())
    b, _ = locked_out(env, clock_step=LOCK)
    assert b.login().status == 303


# --- the script ---

def test_the_script_has_the_countdown_and_the_locked_button_guard():
    js = JS.read_text(encoding="utf-8")
    assert "data-retry-in" in js and "You can try again now." in js and "data-locked" in js
    assert "ANNOUNCE_S" in js


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node is not installed here; the JS tests run in CI (and wherever node exists)")
def test_lockout_countdown_script():
    done = subprocess.run(["node", "--test", str(Path(__file__).parent / "app_lockout.test.mjs")],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
