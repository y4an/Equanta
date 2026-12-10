"""Five "real website" gaps closed on 2026-12-06: the nav marks the right page on sub-pages, early-access
errors are read out and short screens never clip, Settings says who is signed in, the empty home states point
to the next step, and the front page carries Organization and WebSite data for search engines."""

import dataclasses
import json
import re
from pathlib import Path

from conftest import DEFAULT
from equanta.web import site as site_mod
from equanta.web.views import home, marketing, portfolio as portfolio_view, seo, settings, usage
from equanta.web.views.common import NEXT_STEP_LABEL, NEXT_STEP_PATH
from test_web_realsite import real_env
from test_web_views import ACCOUNT, KW, TODAY, build, fixture_entries
from test_web_views_listing import page as listing_page

STATIC = Path(site_mod.__file__).parent / "static"


def _bar(html):
    return re.search(r"<header\b.*?</header>", html, re.S).group(0)


def _marked(html):
    return re.findall(r'<a [^>]*href="([^"]*)"[^>]*aria-current="page"[^>]*>([^<]*)</a>', _bar(html))


# ---------- B1: aria-current on sub-pages

def test_usage_page_marks_settings_and_links_back():
    out = usage.render(None, DEFAULT, **KW)
    assert _marked(out) == [("/settings", "Settings")]
    assert '<a class="link" href="/settings">Back to Settings</a>' in out


def test_a_listing_page_marks_portfolio():
    res = build(fixture_entries(), DEFAULT)
    out, *_ = listing_page(res, "B")
    assert _marked(out) == [("/portfolio", "Portfolio")]


def test_public_bar_marks_sign_in_on_the_sign_in_page_only():
    out = marketing.document(nonce="n" * 8, title="t", description="d", og_title="t", og_description="d",
                             page="signin", main="<main id='top'></main>", foot="")
    assert _bar(out).count('href="/signin" aria-current="page"') == 2  # the bar's link and the phone menu's
    home_out = marketing.render(csrf="c" * 8, nonce="n" * 8, cfg=DEFAULT)
    assert 'href="/signin" aria-current' not in _bar(home_out)


# ---------- B2: early-access errors are read out, short screens never clip

def test_early_access_error_line_is_a_polite_live_region_even_when_empty():
    for error in ("", "That email address is missing an @ or the part after it."):
        out = marketing.render(csrf="c" * 8, nonce="n" * 8, cfg=DEFAULT, error=error)
        tags = re.findall(r'<p class="field__error"[^>]*>', out)
        assert tags and all('aria-live="polite"' in t and "data-field-error" in t for t in tags)


def test_the_empty_error_line_is_not_display_none_so_the_live_region_stays_in_the_page():
    css = (STATIC / "mk-landing.css").read_text()
    empty = re.findall(r"\.field__error:empty[^{]*\{([^}]*)\}", css)
    assert empty and all("display: none" not in d and "display:none" not in d for d in empty)


def test_no_menu_or_footer_is_a_fixed_screen_height():
    fixed = re.compile(r"(?<![-\w])height:\s*(?:calc\([^;]*)?\d+(?:vh|svh|lvh)")
    for name in ("mk-site.css", "mk-landing.css", "style.css"):
        css = re.sub(r"/\*.*?\*/", "", (STATIC / name).read_text(), flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            assert not fixed.search(m.group(2)), f"{name}: {m.group(1).strip()}"


def test_the_phone_menu_grows_with_its_links_and_scrolls_when_too_tall():
    css = (STATIC / "mk-site.css").read_text()
    rule = re.search(r"\n  \.nav__links \{([^}]*)\}", css).group(1)
    assert re.search(r"(?<![-\w])min-height:\s*calc\(100svh", rule) and "overflow-y: auto" in rule


# ---------- B3: Settings

def _settings(**kw):
    return settings.render(DEFAULT, [], None, **{**KW, **kw})


def test_settings_has_a_section_nav_to_real_ids_and_shows_the_account_email():
    out = _settings()
    nav = re.search(r'<nav class="sidenav" aria-label="On this page">(.*?)</nav>', out, re.S).group(1)
    targets = re.findall(r'href="#([^"]+)"', nav)
    assert targets == ["assumptions", "criteria", "cash", "weekly", "connect", "data", "account"]
    for t in targets:
        assert f'id="{t}"' in out
    assert out.index("sidenav") < out.index('id="assumptions"')
    assert f"Account: <strong>{ACCOUNT}</strong>" in out
    assert out.index("Account: <strong>") < out.index("sidenav")  # said at the top, before the sections


def test_settings_account_email_is_escaped():
    out = _settings(account="<b>x</b>@y.test")
    assert "Account: <strong>&lt;b&gt;x&lt;/b&gt;@y.test</strong>" in out and "<b>x</b>@y.test" not in out


# ---------- B4: empty states on the dashboard

def test_empty_shortlist_does_not_repeat_the_button_the_head_already_shows():
    res = build([(f, {"gone": "2026-11-26"}) for f, _ in fixture_entries()[:3]], DEFAULT)
    out = home.render(res, DEFAULT, TODAY, **KW)
    box = re.search(r'<div class="short__empty">.*?</div>', out, re.S).group(0)
    assert "Nothing to shortlist" in box and NEXT_STEP_LABEL not in box and "btn" not in box
    assert out.count(NEXT_STEP_LABEL) == 1  # the head's button only


def test_empty_shortlist_shows_the_button_when_the_head_has_none():
    box = home._no_shortlist(False)
    assert f'<a class="btn" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a>' in box
    assert "btn" not in home._no_shortlist(True)
    # the empty portfolio keeps its one button
    assert f'<a class="btn" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a>' in portfolio_view.render([], [], DEFAULT, TODAY, **KW)
    assert (NEXT_STEP_PATH, NEXT_STEP_LABEL) == ("/settings#connect", "Connect your Mac")


def test_empty_shortlist_box_has_a_gap_under_its_heading():
    css = (STATIC / "style.css").read_text()
    assert re.search(r"\.short__empty \{[^}]*margin-top:\s*var\(--s\d\)", css)


def test_short_message_pages_fill_the_screen_so_the_footer_sits_at_the_bottom():
    css = (STATIC / "style.css").read_text()
    body = re.search(r"body:has\(\.errpage\) \{([^}]*)\}", css).group(1)
    assert "display: flex" in body and "flex-direction: column" in body and "min-height: 100svh" in body
    assert re.search(r"body:has\(\.errpage\) > main \{[^}]*flex:\s*1 0 auto", css)
    assert not re.search(r"(?m)^body \{[^}]*min-height", css)  # other pages keep their own height


def test_empty_todo_has_a_button_only_when_the_head_has_none():
    button = f'<a class="btn btn--secondary" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a>'
    out = home._todo([], '<div class="counts"></div>', DEFAULT)
    assert "Nothing to check yet." in out and button in out
    quiet = home._todo([], '<div class="counts"></div>', DEFAULT, hero_has_button=True)
    assert "Nothing to check yet." in quiet and "btn" not in quiet
    full = home._todo([(build(fixture_entries(), DEFAULT)[0], "x")], "", DEFAULT)
    assert "Nothing to check yet." not in full and NEXT_STEP_PATH not in full  # the button is for the empty state only


def test_a_dashboard_with_saved_listings_shows_the_connect_button_once():
    res = build(fixture_entries(), DEFAULT)
    out = home.render(res, DEFAULT, TODAY, **KW)
    assert out.count(NEXT_STEP_LABEL) == 1  # the head's; the To do box never adds a second


def test_the_empty_dashboard_still_has_its_one_button():
    out = home.render([], DEFAULT, TODAY, **KW)
    assert f'<a class="btn" href="{NEXT_STEP_PATH}">{NEXT_STEP_LABEL}</a>' in out


# ---------- B5: structured data on the public front page

def _ld(html):
    blocks = re.findall(r'<script type="application/ld\+json" nonce="[^"]+">(.*?)</script>', html, re.S)
    assert len(blocks) == 1
    return json.loads(blocks[0])


def test_front_page_carries_organization_and_website_from_the_settings():
    out = marketing.render(csrf="c" * 8, nonce="n" * 8, cfg=DEFAULT)
    data = _ld(out)
    org, site = data["@graph"]
    base = DEFAULT.site.base_url
    assert data["@context"] == "https://schema.org"
    assert org == {"@type": "Organization", "name": "Equanta", "url": base, "logo": f"{base}{marketing.LOGO_PATH}",
                   "email": DEFAULT.site.contact_email}
    assert site == {"@type": "WebSite", "name": "Equanta", "url": base}
    assert marketing.LOGO_PATH in seo.ICON_FILES  # the logo is a file the site really serves
    assert out.index("</main>") < out.index("ld+json") < out.index("</body>")  # in the body, not the shared head


def test_structured_data_makes_no_claims_and_follows_the_settings():
    cfg = dataclasses.replace(DEFAULT, site=dataclasses.replace(DEFAULT.site, base_url="https://example.test",
                                                                contact_email=""))
    text = marketing.structured_data(cfg, "n0nce")
    assert 'nonce="n0nce"' in text
    org, site = json.loads(re.search(r">(\{.*\})</script>", text).group(1))["@graph"]
    assert "email" not in org and org["logo"] == "https://example.test/android-chrome-512x512.png"
    assert org["url"] == site["url"] == "https://example.test"
    for word in ("rating", "review", "price", "offers", "aggregate"):
        assert word not in text.lower()


def test_structured_data_cannot_close_its_own_tag():
    cfg = dataclasses.replace(DEFAULT, site=dataclasses.replace(DEFAULT.site, contact_email="</script><b>@x.test"))
    text = marketing.structured_data(cfg, "n0nce")
    assert text.count("</script>") == 1 and "<b>" not in text
    assert json.loads(re.search(r">(\{.*\})</script>", text).group(1))["@graph"][0]["email"] == "</script><b>@x.test"


def test_only_the_front_page_has_it_and_the_csp_is_unchanged():
    env = real_env()
    front = env.browser().get("/")
    assert front.status == 200 and front.body.count("application/ld+json") == 1
    # scripts still only from the site and by nonce: no hash, no unsafe-inline
    nonce = re.search(r"'nonce-([^']+)'", front.csp).group(1)
    assert front.csp.replace(nonce, "N") == (
        "default-src 'none'; script-src 'self' 'nonce-N'; style-src 'self'; img-src 'self'; connect-src 'self'; "
        "manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    for path in ("/pricing", "/privacy", "/sample"):
        assert "ld+json" not in env.browser().get(path).body
