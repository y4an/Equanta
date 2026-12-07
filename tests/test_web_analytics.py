"""Vercel Web Analytics: on every HTML page of the live site, off in tests and the preview."""

import html as htmllib
import re
from dataclasses import replace
from pathlib import Path

import pytest

import equanta.web.site as site_mod
from conftest import DEFAULT
from equanta.web.assets import asset_url
from equanta.web.views import marketing, privacy
from test_web_site import Env

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "equanta" / "web" / "static"
PATH = "/_vercel/insights/script.js"  # Vercel's own path for a site that is not built with a framework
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
    stub = f'<script nonce="{NONCE}">{STUB}</script>\n<script defer src="{PATH}" nonce="{NONCE}"></script>'
    assert stub in doc
    assert doc.count(f'src="{PATH}"') == 1 and doc.count("<script defer") == 1
    assert "Visitor statistics" not in doc and "optout" not in doc  # the section and button are on /privacy only


def test_enabled_privacy_has_the_stub_the_section_and_the_button():
    doc = priv(analytics=PATH)
    assert f'<script nonce="{NONCE}">{STUB}</script>\n<script defer src="{PATH}" nonce="{NONCE}"></script>' in doc
    assert "<h2>Visitor statistics</h2>" in doc
    assert f'<script type="module" src="{asset_url("mk-analytics-optout.js")}" nonce="{NONCE}"></script>' in doc
    assert "Don't count my visits" in doc and 'id="optout-button"' in doc and 'id="optout-state"' in doc
    assert "The opt-out needs JavaScript." in text(doc)  # what shows when the script does not run
    assert re.search(r'<button[^>]*id="optout-button"[^>]*\bhidden\b', doc)  # shown only once the script runs


def test_enabled_privacy_says_only_what_vercel_documents():
    t = text(priv(analytics=PATH))
    assert ("Vercel counts page views without cookies. For each view it records the page address, the referrer, "
            "the country, the browser and the device.") in t
    assert "discarded after 24 hours" in t and "not tied to an IP address" in t
    assert "does not say what goes into that hash" in t and "we make no claim about those" in t
    # the cookie sentences claim only what our own code does while Vercel's script runs
    assert "The unsubscribe page sets no cookies. This page sets no cookies of its own. We set no advertising cookies." in t
    assert "no advertising or tracking cookies" not in t


def test_enabled_privacy_says_the_count_covers_every_page_but_two():
    t = text(priv(analytics=PATH))
    assert ("The count covers every page of this site, signed-in pages too. It leaves out the unsubscribe and "
            "Mac-connect pages, whose addresses hold a private code.") in t


def test_disabled_pages_have_no_trace_of_analytics():
    for doc in (home(), priv(), home(analytics=""), priv(analytics="")):
        for word in ("window.va", "vaq", "va-disable", "Visitor statistics", "optout", "Vercel", "analytics"):
            assert word not in doc, word
    assert home() == home(analytics="") and priv() == priv(analytics="")
    assert "The unsubscribe page and this page set no cookies. There are no advertising or tracking cookies." in text(priv())


def test_intro_names_the_statistics_only_when_they_are_on():
    on, off = text(priv(analytics=PATH)), text(priv())
    assert "This page covers the early-access form and the visitor statistics on every page of this site." in on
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


def test_every_html_page_gets_it_and_the_csp_does_not_change():
    on = Env(views=site_mod._RealViews(), cfg=ON)
    off = Env(views=site_mod._RealViews())
    b_on, b_off = on.signed_in(), off.signed_in()
    for path in ("/dashboard", "/about", "/privacy", "/no-such-page", "/portfolio", "/listing/1", "/settings", "/settings/usage",
                 "/listing/99"):
        r_on, r_off = b_on.get(path), b_off.get(path)
        assert r_on.status == r_off.status, path
        assert r_on.header("Content-Type").startswith("text/html"), path
        assert r_on.body.count("window.va = ") == 1 and r_on.body.count(f'src="{PATH}"') == 1, path
        assert f'<script defer src="{PATH}" nonce="{r_on.nonce}"></script>' in r_on.body, path
        assert "window.va" not in r_off.body, path
        assert csp_without_nonce(r_on.csp) == csp_without_nonce(r_off.csp), path
        assert "script-src 'self' 'nonce-" in r_on.csp and "connect-src 'self'" in r_on.csp
        assert "https:" not in r_on.csp and "http:" not in r_on.csp
        assert f'nonce="{r_on.nonce}"' in r_on.body  # the inline stub carries this request's nonce
    assert "Visitor statistics" in on.browser().get("/privacy").body
    assert "Visitor statistics" not in on.browser().get("/").body
    assert "Visitor statistics" not in off.browser().get("/privacy").body


def test_the_signed_out_pages_get_it_too():
    on = Env(views=site_mod._RealViews(), cfg=ON)
    for path in ("/signin", "/", "/no-such-page"):
        r = on.browser().get(path)
        assert f'<script defer src="{PATH}" nonce="{r.nonce}"></script>' in r.body, path
    wrong = on.browser().login(password="wrong")  # the failed sign-in page too
    assert wrong.status == 401 and f'src="{PATH}"' in wrong.body


def test_the_script_goes_last_inside_the_body():
    r = Env(views=site_mod._RealViews(), cfg=ON).signed_in().get("/portfolio")
    assert re.search(r'<script defer src="[^"]+" nonce="[^"]+"></script>\s*</body>\s*</html>\s*$', r.body)


def test_only_html_pages_are_touched():
    b = Env(views=site_mod._RealViews(), cfg=ON).signed_in()
    csv = b.get("/settings/early-access.csv")
    assert csv.status == 200 and "window.va" not in csv.body
    exp = b.get("/export")
    assert exp.status == 200 and "window.va" not in exp.body
    assert "window.va" not in b.get("/static/style.css").body


def test_pages_with_a_private_code_in_their_address_never_get_it():
    # an unsubscribe address holds the person's key, and the Mac handoff holds a one-time value in its query:
    # neither may reach a page-view counter
    b = Env(views=site_mod._RealViews(), cfg=ON).signed_in()
    key = "0" * 64
    for r in (b.get(f"/unsubscribe/{key}/{key}"), b.get("/unsubscribe/no-such-key"),
              b.get("/connect/mac", query="port=1&state=x")):
        assert r.header("Content-Type").startswith("text/html"), r.status
        assert "window.va" not in r.body and PATH not in r.body, r.status


def test_a_refusal_page_gets_it_too():
    r = Env(views=site_mod._RealViews(), cfg=ON).signed_in().get("/export/nope")
    assert r.status == 404 and f'src="{PATH}"' in r.body


def test_the_live_config_turns_it_on_and_tests_and_the_preview_do_not(tmp_path, monkeypatch):
    from equanta.config import load_config
    from equanta.web import preview
    live = load_config(ROOT / "config.toml")
    assert live.site.analytics_enabled is True and live.site.analytics_script_path == PATH
    assert DEFAULT.site.analytics_enabled is False  # the tests run with it off
    seen = {}
    real = preview.make_server_app

    def spy(cfg, *a, **k):
        seen["on"] = cfg.site.analytics_enabled
        return real(cfg, *a, **k)

    monkeypatch.setattr(preview, "make_server_app", spy)
    preview.build_preview(tmp_path, live, "")
    assert seen == {"on": False}


def test_the_site_passes_nothing_when_analytics_is_off():
    # the page functions are not given an analytics argument at all, so a custom page function is unaffected
    seen = []

    def marketing_view(*, csrf, nonce, state="", error="", cfg=None):
        seen.append("home")
        return "<html></html>"

    def privacy_view(*, nonce, contact, limits="", csrf_lasts=""):
        seen.append("privacy")
        return "<html></html>"

    from test_web_site import fake_views
    env = Env(views=fake_views(marketing=marketing_view, privacy=privacy_view))
    assert env.browser().get("/").status == 200 and env.browser().get("/privacy").status == 200
    assert seen == ["home", "privacy"]
