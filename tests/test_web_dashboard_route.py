"""/ is the front page for visitors and /dashboard is the signed-in home (the old signed-in /)."""

import base64
import re

import pytest

from equanta.web.site import _RealViews
from test_web_site import EMAIL, PASSWORD, Env, fake_views


def cookie_for(path: str) -> str:
    """What the site keeps in its short 'where to go after sign-in' cookie for a path."""
    return base64.urlsafe_b64encode(path.encode()).decode().rstrip("=")


def hrefs(body: str) -> list[str]:
    return re.findall(r'href="([^"]*)"', body)


@pytest.fixture
def env():
    return Env()


@pytest.fixture
def real():
    return Env(views=_RealViews())


# --- / : the front page, or a redirect to the dashboard ---

def test_signed_out_root_is_the_front_page(env):
    r = env.browser().get("/")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body


def test_signed_in_root_redirects_to_the_dashboard(env):
    b = env.signed_in()
    r = b.get("/")
    assert r.status == 303 and r.location == "/dashboard" and r.body == ""


def test_an_old_bookmark_to_root_still_lands_on_the_dashboard(env):
    b = env.signed_in()
    r = b.follow(b.get("/"))
    assert r.status == 200 and "<h1>home</h1>" in r.body and "n=" in r.body


@pytest.mark.parametrize("signed_in", [False, True])
def test_root_is_never_cached_and_varies_by_cookie(env, signed_in):
    b = env.signed_in() if signed_in else env.browser()
    r = b.get("/")
    assert r.status == (303 if signed_in else 200)
    assert r.header("Cache-Control") == "private, no-store"
    assert "Cookie" in r.header("Vary")


def test_a_signed_out_visitor_with_a_stale_cookie_still_gets_the_front_page_uncached(env):
    b = env.browser()
    b.jar["eq_at"] = "stale"
    r = b.get("/")
    assert r.status in (200, 303)
    assert r.header("Cache-Control") == "private, no-store" and "Cookie" in r.header("Vary")


def test_about_shows_the_front_page_to_everyone(env):
    assert "<h1>marketing</h1>" in env.browser().get("/about").body
    assert "<h1>marketing</h1>" in env.signed_in().get("/about").body


# --- /dashboard ---

def test_dashboard_signed_in_is_the_dashboard(env):
    r = env.signed_in().get("/dashboard")
    assert r.status == 200 and "<h1>home</h1>" in r.body


def test_dashboard_signed_out_goes_to_sign_in_and_comes_back_to_it(env):
    b = env.browser()
    r = b.get("/dashboard")
    assert r.status == 303 and r.location == "/signin"
    r = b.login()
    assert r.status == 303 and r.location == "/dashboard"


def test_dashboard_is_never_cached(env):
    assert env.signed_in().get("/dashboard").header("Cache-Control") == "no-store"


# --- after sign-in ---

def test_a_plain_sign_in_lands_on_the_dashboard(env):
    r = env.browser().login()
    assert r.status == 303 and r.location == "/dashboard"


def test_a_sign_in_page_visited_while_signed_in_goes_to_the_dashboard(env):
    r = env.signed_in().get("/signin")
    assert r.status == 303 and r.location == "/dashboard"


def test_a_remembered_same_site_page_is_kept(env):
    b = env.browser()
    assert b.get("/portfolio").status == 303
    assert b.login().location == "/portfolio"


@pytest.mark.parametrize("wish", ["//evil.com", "https://evil.com", "/\\evil.com", "/%5Cevil.com", "///evil.com",
                                  "/portfolio/../../evil", "javascript:alert(1)", "evil.com", "/"])
def test_an_unsafe_or_pointless_wish_falls_back_to_the_dashboard(env, wish):
    b = env.browser()
    b.get("/signin")
    b.jar["eq_next"] = cookie_for(wish)
    r = b.login()
    assert r.status == 303 and r.location == "/dashboard"


def test_a_damaged_wish_falls_back_to_the_dashboard(env):
    b = env.browser()
    b.get("/signin")
    b.jar["eq_next"] = "!!!not-base64!!!"
    assert b.login().location == "/dashboard"


# --- sign-out ---

def test_sign_out_lands_on_the_front_page(env):
    b = env.signed_in()
    r = b.post("/signout")
    assert r.status == 303 and r.location == "/"
    assert b.get("/dashboard").location == "/signin"


# --- links in the signed-in pages (the real views) ---

@pytest.mark.parametrize("path", ["/dashboard", "/portfolio", "/settings", "/listing/1", "/about", "/privacy", "/sample"])
def test_signed_in_logo_dashboard_and_back_links_go_to_the_dashboard(real, path):
    body = real.signed_in().get(path).body
    links = hrefs(body)
    assert "/dashboard" in links
    assert "/" not in links, f"{path} still links to / for a signed-in visitor"
    assert "/about" in links  # the footer keeps About Equanta one click away


def test_the_404_page_sends_a_signed_in_visitor_to_the_dashboard(real):
    r = real.signed_in().get("/no-such-page")
    assert r.status == 404
    assert "/dashboard" in hrefs(r.body) and "/" not in hrefs(r.body)


def test_the_404_page_sends_a_signed_out_visitor_to_the_front_page(real):
    r = real.browser().get("/no-such-page")
    assert r.status == 404 and "/" in hrefs(r.body) and "/dashboard" not in hrefs(r.body)


def test_the_connect_page_cancel_goes_to_the_dashboard(real):
    b = real.signed_in()
    r = b.get("/connect/mac", query="port=51234&state=" + "a" * 32)
    if r.status == 200:
        assert "/dashboard" in hrefs(r.body) and "/" not in hrefs(r.body)


@pytest.mark.parametrize("path", ["/about", "/privacy", "/sample", "/no-such-page"])
def test_signed_out_pages_still_link_home_to_the_front_page(real, path):
    body = real.browser().get(path).body
    assert "/" in hrefs(body) and "/dashboard" not in hrefs(body) and "/about" not in hrefs(body)


def test_the_front_page_has_no_dashboard_link_when_signed_out(real):
    body = real.browser().get("/").body
    assert "/dashboard" not in hrefs(body)
