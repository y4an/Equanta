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


# --- / : the front page for everyone; "Sign in" leads a signed-in visitor to the dashboard ---

def test_signed_out_root_is_the_front_page(env):
    r = env.browser().get("/")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body


def test_signed_in_root_is_the_front_page_not_a_redirect(env):
    r = env.signed_in().get("/")
    assert r.status == 200 and r.location is None and "<h1>marketing</h1>" in r.body


def test_signed_in_signin_still_goes_to_the_dashboard(env):
    b = env.signed_in()
    r = b.get("/signin")
    assert (r.status, r.location) == (303, "/dashboard")
    assert "<h1>home</h1>" in b.follow(r).body


def test_the_front_page_has_the_same_markup_signed_in_and_out(real):
    def plain(body):  # drop the per-request tokens
        body = re.sub(r'name="csrf" value="[^"]*"', 'name="csrf" value="C"', body)
        return re.sub(r'nonce="[^"]*"', 'nonce="N"', body)
    out, inn = real.browser().get("/"), real.signed_in().get("/")
    assert inn.status == 200 and plain(inn.body) == plain(out.body)
    assert 'href="/signin"' in inn.body


@pytest.mark.parametrize("signed_in", [False, True])
def test_root_is_never_cached_and_varies_by_cookie(env, signed_in):
    b = env.signed_in() if signed_in else env.browser()
    r = b.get("/")
    assert r.status == 200
    assert r.header("Cache-Control") == "private, no-store"
    assert "Cookie" in r.header("Vary")


def test_a_visitor_with_no_cookies_gets_the_front_page_uncached(env):
    r = env.browser().get("/")
    assert r.status == 200 and "<h1>marketing</h1>" in r.body
    assert r.header("Cache-Control") == "private, no-store" and "Cookie" in r.header("Vary")


def test_a_stale_cookie_is_told_its_sign_in_ended_and_the_reply_is_still_uncached(env):
    # a sign-in that ended says so on the sign-in page (not on the front page), as it did before /dashboard
    b = env.browser()
    b.jar["eq_at"] = "stale"
    r = b.get("/")
    assert (r.status, r.location) == (303, "/signin?expired=1")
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
    assert r.status == 200
    assert "/dashboard" in hrefs(r.body) and "/" not in hrefs(r.body)


@pytest.mark.parametrize("path", ["/about", "/privacy", "/sample", "/no-such-page"])
def test_signed_out_pages_still_link_home_to_the_front_page(real, path):
    body = real.browser().get(path).body
    assert "/" in hrefs(body) and "/dashboard" not in hrefs(body) and "/about" not in hrefs(body)


def test_the_front_page_has_no_dashboard_link_when_signed_out(real):
    body = real.browser().get("/").body
    assert "/dashboard" not in hrefs(body)


# --- /about for a signed-in visitor ---

def test_about_signed_in_has_a_back_to_dashboard_link_and_no_sign_up_form(real):
    body = real.signed_in().get("/about").body
    assert re.search(r'<a class="btn btn--primary" href="/dashboard">Back to dashboard</a>', body)
    assert "<form" not in body.split('id="access-hero"')[1].split("</div>")[0]
    out = real.browser().get("/about").body
    assert "Back to dashboard" not in out and 'action="/early-access"' in out


def test_the_sample_memos_sign_up_button_is_for_signed_out_visitors_only(real):
    out = real.browser().get("/sample").body
    assert out.count('href="/#access-hero"') >= 2  # the bar, and the buttons in the memo
    assert out.count('<a class="btn btn--primary" href="/#access-hero">') == 2  # both memo buttons
    me = real.signed_in().get("/sample").body
    assert "access-hero" not in me and "Request early access" not in me
    assert 'href="/dashboard">Back to Equanta</a>' in me  # the way back stays


# --- the grey "Local preview" badge is the local preview's alone ---

def test_the_local_preview_badge_never_shows_on_a_normal_site(real):
    b = real.signed_in()
    for path in ("/dashboard", "/portfolio", "/settings", "/listing/1", "/about", "/privacy", "/nope"):
        body = b.get(path).body
        assert "Local preview" not in body and "tagpill" not in body, path


def test_only_the_local_preview_sets_the_site_tag():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "src" / "equanta" / "web"
    setters = [p.name for p in src.glob("*.py") if re.search(r"\btag\s*=\s*TAG\b", p.read_text(encoding="utf-8"))]
    assert setters == ["preview.py"]  # the live server (server.py, live.py) never passes a tag
    import equanta.web.preview as preview
    assert preview.TAG == "Local preview"
    assert "Local preview" in Env(views=_RealViews(), tag=preview.TAG).signed_in().get("/dashboard").body
