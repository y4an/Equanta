"""Vercel Web Analytics: off by default, and only on the public pages when switched on."""

import html as htmllib
import re
from dataclasses import replace
from pathlib import Path

import pytest

import equanta.web.site as site_mod
from conftest import DEFAULT
from equanta.web.views import marketing, privacy
from test_web_site import Env

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "equanta" / "web" / "static"
PATH = "/a1b2c3d4/script.js"
NONCE = "n0nce-abc123"
STUB = ("window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); }; "
        "window.va('beforeSend', function (e) { try { if (localStorage.getItem('va-disable')) return null; } "
        "catch (_) {} return e; });")
ON = replace(DEFAULT, site=replace(DEFAULT.site, analytics_enabled=True, analytics_script_path=PATH))


def text(doc: str) -> str:
    doc = re.sub(r"<script.*?</script>", " ", doc, flags=re.S)
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", doc)))


def home(**kw):
    return marketing.render(csrf="csrf-x", nonce=NONCE, **kw)


def priv(**kw):
    return privacy.render(nonce=NONCE, contact="hello@equanta.example", **kw)


# --- the views ---

def test_enabled_home_has_a_nonced_stub_then_the_script():
    doc = home(analytics=PATH)
    stub = f'<script nonce="{NONCE}">{STUB}</script>\n<script defer src="{PATH}"></script>'
    assert stub in doc
    assert doc.count(f'src="{PATH}"') == 1 and doc.count("<script defer") == 1
    assert "Visitor statistics" not in doc and "optout" not in doc  # the section and button are on /privacy only


def test_enabled_privacy_has_the_stub_the_section_and_the_button():
    doc = priv(analytics=PATH)
    assert f'<script nonce="{NONCE}">{STUB}</script>\n<script defer src="{PATH}"></script>' in doc
    assert "<h2>Visitor statistics</h2>" in doc
    assert f'<script type="module" src="/static/mk-analytics-optout.js" nonce="{NONCE}"></script>' in doc
    assert "Don't count my visits" in doc and 'id="optout-button"' in doc and 'id="optout-state"' in doc
    assert "The opt-out needs JavaScript." in text(doc)  # what shows when the script does not run
    assert re.search(r'<button[^>]*id="optout-button"[^>]*\bhidden\b', doc)  # shown only once the script runs


def test_enabled_privacy_says_only_what_vercel_documents():
    t = text(priv(analytics=PATH))
    assert "without using any third-party cookies" in t
    assert "no cookies at all" not in t.lower() and "cookieless" not in t.lower()
    assert "discarded after 24 hours" in t and "not tied to an IP address" in t
    assert "does not say what goes into that hash" in t and "we make no claim about those" in t
    # the cookie sentences claim only what our own code does while Vercel's script runs
    assert "The unsubscribe page sets no cookies. This page sets no cookies of its own. We set no advertising cookies." in t
    assert "no advertising or tracking cookies" not in t


def test_disabled_pages_have_no_trace_of_analytics():
    for doc in (home(), priv(), home(analytics=""), priv(analytics="")):
        for word in ("window.va", "vaq", "va-disable", "Visitor statistics", "optout", "Vercel", "analytics"):
            assert word not in doc, word
    assert home() == home(analytics="") and priv() == priv(analytics="")
    assert "The unsubscribe page and this page set no cookies. There are no advertising or tracking cookies." in text(priv())


def test_intro_names_the_statistics_only_when_they_are_on():
    on, off = text(priv(analytics=PATH)), text(priv())
    assert ("This page covers the early-access form and the visitor statistics on the home page and this page."
            in on)
    assert "This page covers the early-access form on the Equanta home page." in off
    assert "visitor statistics on" not in off


def test_statistics_section_says_what_the_button_stores_and_what_vercel_does_with_the_ip():
    t = text(priv(analytics=PATH))
    assert ("The button saves a small flag (va-disable) in this browser's storage; "
            "clearing this site's data undoes it.") in t
    assert ("Vercel uses the connection's IP address at least to work out the country, "
            "and does not say how long it holds it.") in t


def test_settings_row_names_the_verdict():
    from equanta.web.views import settings
    from test_web_views_listing import KW
    out = settings.render(DEFAULT, [], None, **KW)
    assert "Ratings needed for Strong on paper" in out and "Ratings needed to rush" not in out


@pytest.mark.parametrize("bad", ["//cdn.test/x.js", 'x"y', "/a b.js", "https://cdn.test/x.js", "/a/../b.js", "", "/a'b.js"])
def test_site_ignores_a_hand_built_config_with_a_bad_path(bad):
    # a Config built in code skips the loader's check; the site checks the path again and sends nothing
    cfg = replace(DEFAULT, site=replace(DEFAULT.site, analytics_enabled=True, analytics_script_path=bad))
    env = Env(views=site_mod._RealViews(), cfg=cfg)
    for path in ("/", "/privacy"):
        r = env.browser().get(path)
        assert r.status == 200 and "window.va" not in r.body and "Visitor statistics" not in r.body, (bad, path)


# --- the opt-out script ---

def test_optout_script_is_same_origin_and_uses_the_va_disable_key():
    js = (STATIC / "mk-analytics-optout.js").read_text(encoding="utf-8")
    assert "'va-disable'" in js and "localStorage" in js
    assert not re.search(r"https?://|fetch\(|XMLHttpRequest|sendBeacon", js)
    for words in ("Your visits are not counted on this browser", "Your visits are counted on this browser"):
        assert words in js


def test_optout_script_is_served_as_javascript():
    r = Env(views=site_mod._RealViews(), cfg=ON).browser().get("/static/mk-analytics-optout.js")
    assert r.status == 200 and "text/javascript" in r.header("Content-Type")


# --- the site ---

def csp_without_nonce(csp: str) -> str:
    return re.sub(r"'nonce-[^']+'", "'nonce-X'", csp)


def test_only_the_public_pages_get_it_and_the_csp_does_not_change():
    on = Env(views=site_mod._RealViews(), cfg=ON)
    off = Env(views=site_mod._RealViews())
    for path in ("/", "/privacy"):
        r_on, r_off = on.browser().get(path), off.browser().get(path)
        assert r_on.status == r_off.status == 200
        assert f'<script defer src="{PATH}"></script>' in r_on.body and "window.va" in r_on.body
        assert "window.va" not in r_off.body
        assert csp_without_nonce(r_on.csp) == csp_without_nonce(r_off.csp)
        assert "script-src 'self' 'nonce-" in r_on.csp and "connect-src 'self'" in r_on.csp
        assert "https:" not in r_on.csp and "http:" not in r_on.csp
        assert f"nonce=\"{r_on.nonce}\"" in r_on.body  # the inline stub carries this request's nonce
    assert "Visitor statistics" in on.browser().get("/privacy").body
    assert "Visitor statistics" not in on.browser().get("/").body
    assert "Visitor statistics" not in off.browser().get("/privacy").body
    for path in ("/signin", "/no-such-page"):  # sign-in and error pages never get it
        assert "window.va" not in on.browser().get(path).body, path


def test_signed_in_pages_never_get_it():
    b = Env(views=site_mod._RealViews(), cfg=ON).signed_in()
    for path in ("/", "/settings"):
        r = b.get(path)
        assert r.status == 200 and "window.va" not in r.body and PATH not in r.body, path


def test_the_site_passes_nothing_when_analytics_is_off():
    # the page functions are not given an analytics argument at all, so a custom page function is unaffected
    seen = []

    def marketing_view(*, csrf, nonce, state="", error=""):
        seen.append("home")
        return "<html></html>"

    def privacy_view(*, nonce, contact):
        seen.append("privacy")
        return "<html></html>"

    from test_web_site import fake_views
    env = Env(views=fake_views(marketing=marketing_view, privacy=privacy_view))
    assert env.browser().get("/").status == 200 and env.browser().get("/privacy").status == 200
    assert seen == ["home", "privacy"]
