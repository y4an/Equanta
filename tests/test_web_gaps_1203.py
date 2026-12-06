"""Seven "real website" gaps closed on 2026-12-03: the error pages, the sign-in page, the nav's current page,
the phone menu, the empty portfolio, security.txt and printing. Real page modules, in-memory services."""

import re
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.web import site as site_mod
from equanta.web.auth import AuthError
from equanta.web.early_access import MemoryEarlyAccess
from test_web_realsite import real_env, header_of, main_of, footer_of, hrefs
from test_web_early_access import make, send
from test_web_site import Env, fake_views

STATIC = Path(site_mod.__file__).parent / "static"


# ---------- #9: the 500 page and Retry-After

def _boom(*a, **k):
    raise RuntimeError("secret internal detail")


def test_500_is_html_with_the_bar_and_footer_and_no_retry_after():
    r = Env(views=fake_views(marketing=_boom)).browser().get("/")
    assert r.status == 500 and r.header("Content-Type").startswith("text/html")
    assert "<header" in r.body and "<footer" in r.body and "secret" not in r.body
    assert r.header("Retry-After") is None
    assert r.header("Cache-Control") == "no-store"  # an error page is never kept by a cache


def test_500_falls_back_to_a_bare_html_page_when_the_signed_in_shell_fails(monkeypatch):
    e = Env(views=fake_views(home=_boom))
    b = e.signed_in()
    monkeypatch.setattr(site_mod, "shell_page", _boom)  # the signed-in error page cannot draw
    r = b.get("/dashboard")
    assert r.status == 500 and r.header("Content-Type").startswith("text/html")
    assert "<header" in r.body and "<footer" in r.body and "secret" not in r.body


def test_500_is_plain_text_only_when_every_rendering_fails(monkeypatch):
    monkeypatch.setattr(site_mod, "shell_page", _boom)
    monkeypatch.setattr(site_mod, "notice_page", _boom)
    r = Env(views=fake_views(marketing=_boom)).browser().get("/")
    assert r.status == 500 and r.header("Content-Type").startswith("text/plain")
    assert r.body == site_mod.SERVER_ERROR and "secret" not in r.body


def test_502_carries_retry_after_from_config():
    e = real_env()
    b = e.signed_in()

    def down(token):
        raise AuthError(None, reason="down")
    e.auth.user = down
    r = b.get("/portfolio")
    assert r.status == 502 and r.header("Retry-After") == str(DEFAULT.site.retry_after_seconds)
    assert r.header("Cache-Control") == "no-store"


def test_503_carries_retry_after_from_config(monkeypatch):
    monkeypatch.setattr(site_mod._Site, "not_found", lambda self, req: self.message(req, 503, "Down", "Try later."))
    r = real_env().browser().get("/nowhere")
    assert r.status == 503 and r.header("Retry-After") == str(DEFAULT.site.retry_after_seconds)


def test_a_full_early_access_list_sends_no_retry_after():
    store = MemoryEarlyAccess(1)  # at the size cap a retry cannot help, so no wait is promised
    env, _ = make(early_access=store)
    b = env.browser()
    assert send(b, {"email": "p0@example.com"}).status == 303
    r = send(b, {"email": "extra@example.com"})
    assert r.status == 503 and r.header("Retry-After") is None


# ---------- #14: sign-in show-password button and busy label

def _signin():
    from equanta.web.views import signin
    return signin.render(csrf="c" * 8, nonce="n" * 8)


def test_signin_has_a_real_show_password_button():
    out = _signin()
    btn = re.search(r'<button[^>]*class="[^"]*pw__toggle[^"]*"[^>]*>(.*?)</button>', out, re.S)
    assert btn, "no toggle button"
    tag = btn.group(0)
    assert 'type="button"' in tag  # never submits the form
    assert 'aria-pressed="false"' in tag and 'aria-controls="si-password"' in tag
    assert "Show password" in btn.group(1)
    # the toggle sits right after the password input, so keyboard order is field then toggle
    assert out.index('id="si-password"') < out.index("pw__toggle")
    assert 'type="password"' in re.search(r'<input[^>]*id="si-password"[^>]*>', out).group(0)


def test_signin_submit_buttons_name_their_busy_text():
    out = _signin()
    assert re.search(r'<button class="btn" type="submit" data-busy="Signing in[^"]*">Sign in</button>', out)
    assert re.search(r'signin__google"[^>]*data-busy="[^"]+"', out)


def test_app_js_toggles_the_password_and_shows_a_busy_label():
    js = (STATIC / "app.js").read_text()
    assert ".pw__toggle" in js and "aria-pressed" in js and "'text'" in js and "'password'" in js
    assert "dataset.busy" in js
    assert "submitter" in js  # only the pressed button changes its words


def test_pw_toggle_is_hidden_without_script_and_44px_tall():
    css = (STATIC / "style.css").read_text()
    assert re.search(r"\.no-js \.pw__toggle\s*\{[^}]*display:\s*none", css)
    assert re.search(r"\.pw__toggle\s*\{[^}]*min-height:\s*44px", css)


# ---------- #18: the current page on the nav words

def _pricing(signed_in):
    from equanta.web.views import pricing
    from equanta.web.views.common import Chrome, reset_chrome, use_chrome
    token = use_chrome(Chrome(account="o@x.test", csrf="c" * 8)) if signed_in else None
    try:
        return pricing.render(csrf="c" * 8, nonce="n" * 8)
    finally:
        if token:
            reset_chrome(token)


def _marked(html):
    """(href, words) of every link in the bar that says it is the current page."""
    head = re.search(r"<header\b.*?</header>", html, re.S).group(0)
    return [(m.group(1), m.group(2)) for m in re.finditer(r'<a [^>]*href="([^"]*)"[^>]*aria-current="page"[^>]*>([^<]*)</a>', head)]


@pytest.mark.parametrize("signed_in", [False, True])
def test_public_nav_marks_pricing_on_the_pricing_page_only(signed_in):
    assert _marked(_pricing(signed_in)) == [("/pricing", "Pricing")]


def test_public_nav_marks_nothing_on_the_front_page():
    from equanta.web.views import marketing
    out = marketing.render(csrf="c" * 8, nonce="n" * 8, cfg=DEFAULT)
    assert _marked(out) == []


def test_app_nav_marks_the_current_page_and_both_stylesheets_style_it():
    from equanta.web.views import layout
    out = layout.page("T", "portfolio", "", nonce="n" * 8, csrf="c" * 8, account="x")
    assert _marked(out) == [("/portfolio", "Portfolio")]
    app_css = (STATIC / "style.css").read_text()
    public_css = (STATIC / "mk-site.css").read_text()
    assert '.nav__links a[aria-current="page"]' in app_css
    assert re.search(r'\.nav__link\[aria-current="page"\]\s*\{[^}]*color:\s*#fff', public_css)
    assert '.nav__link[aria-current="page"]::after' in public_css


# ---------- #22: the phone menu traps focus

import os
import shutil
import subprocess


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node is not installed here; the JS tests run in CI (and wherever node exists)")
@pytest.mark.parametrize("script", ["mk-site.js", "app.js"])  # public pages, signed-in pages
def test_phone_menu_focus_moves_in_is_trapped_and_returns(script):
    done = subprocess.run(["node", "--test", str(Path(__file__).parent / "mk_site_menu.test.mjs")],
                          capture_output=True, text=True, timeout=120, env={**os.environ, "NAV_SCRIPT": script})
    assert done.returncode == 0, done.stdout + done.stderr


def test_mk_site_menu_code_has_the_trap_pieces():
    js = (STATIC / "mk-site.js").read_text()
    assert "'Tab'" in js and "shiftKey" in js and "inert" in js


# ---------- #23: the empty portfolio has a next-step button

def _portfolio(results):
    from equanta.web.views import portfolio
    return portfolio.render(results, [], DEFAULT, "2026-11-27", nonce="n" * 8, csrf="c" * 8, account="x")


def test_empty_portfolio_has_a_connect_button_like_the_dashboard():
    out = _portfolio([])
    assert "Nothing saved yet." in out
    main = main_of(out)
    assert re.search(r'<a class="btn" href="/settings#connect">Connect your Mac</a>', main)
    assert main.index("Screen a listing") < main.index("Connect your Mac")  # the sentence, then the button
    # as on the empty dashboard: the button sits in a card on the page, not in the blue head (where it would be white)
    head = re.search(r'<section class="ground-blue.*?</section>', main, re.S).group(0)
    assert "btn" not in head
    assert re.search(r'<section class="section dash-empty".*?class="card".*?class="btn" href="/settings#connect"', main, re.S)
    assert "Download CSV" not in out  # nothing to download yet


def test_a_portfolio_with_listings_has_no_empty_state_button():
    from test_web_views import build, fixture_entries
    out = _portfolio(build(fixture_entries(), DEFAULT))
    assert "Nothing saved yet." not in out and "Connect your Mac" not in main_of(out)


# ---------- #27: /.well-known/security.txt (RFC 9116)

SECURITY_PATH = "/.well-known/security.txt"


def _fields(body):
    return [ln.split(": ", 1) for ln in body.splitlines() if ln and not ln.startswith("#")]


def test_security_txt_has_contact_expires_and_language():
    r = real_env().browser().get(SECURITY_PATH)
    assert r.status == 200 and r.header("Content-Type") == "text/plain; charset=utf-8"
    assert r.header("Cache-Control") == "public, max-age=3600"
    fields = dict(_fields(r.body))
    assert fields["Contact"] == f"mailto:{DEFAULT.site.contact_email}"
    assert fields["Preferred-Languages"] == "en"
    assert fields["Expires"] == "2027-05-26T00:00:00Z"  # the test site's today is 2026-11-27: 180 days ahead
    assert [k for k, _ in _fields(r.body)] == ["Contact", "Expires", "Preferred-Languages"]


def test_security_txt_expiry_is_computed_at_request_time():
    e = real_env()
    b = e.browser()
    e.app.today = lambda: "2030-06-15"
    assert dict(_fields(b.get(SECURITY_PATH).body))["Expires"] == "2030-12-12T00:00:00Z"
    e.app.today = lambda: "2028-02-29"
    assert dict(_fields(b.get(SECURITY_PATH).body))["Expires"] == "2028-08-27T00:00:00Z"


def test_security_txt_days_come_from_config_and_stay_under_a_year():
    import dataclasses
    assert 0 < DEFAULT.site.security_txt_days < 365  # RFC 9116 section 2.5.5: less than a year ahead
    cfg = dataclasses.replace(DEFAULT, site=dataclasses.replace(DEFAULT.site, security_txt_days=10))
    assert dict(_fields(real_env(cfg=cfg).browser().get(SECURITY_PATH).body))["Expires"] == "2026-12-07T00:00:00Z"


def test_security_txt_is_public_and_uses_the_configured_contact():
    import dataclasses
    cfg = dataclasses.replace(DEFAULT, site=dataclasses.replace(DEFAULT.site, contact_email="sec@example.org"))
    r = real_env(cfg=cfg).browser().get(SECURITY_PATH)  # no sign-in needed
    assert r.status == 200 and "Contact: mailto:sec@example.org" in r.body
    assert real_env().browser().post(SECURITY_PATH, {}).status in (404, 405)


# ---------- #30: print stylesheet for a listing page

def _print_css():
    css = (STATIC / "style.css").read_text()
    start = css.index("@media print")
    depth, i = 0, css.index("{", start)
    for j in range(i, len(css)):
        depth += css[j] == "{"
        depth -= css[j] == "}"
        if depth == 0:
            return css[start:j + 1]
    raise AssertionError("unbalanced @media print block")


def _rules(block):
    """(selector list, declarations) of every flat rule inside the print block."""
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)  # comments are not selectors
    return [(m.group(1), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", block)]


def _rule(block, selector_part):
    """The declarations of the first rule inside the print block whose selector list mentions `selector_part`."""
    for sel, decl in _rules(block):
        if selector_part in sel:
            return decl
    raise AssertionError(f"no print rule for {selector_part}")


def test_print_block_exists_in_the_app_stylesheet():
    assert "@media print" in (STATIC / "style.css").read_text()
    assert _print_css().count("{") == _print_css().count("}")


def test_print_hides_the_screen_only_chrome():
    rules = _rules(_print_css())
    for sel in (".nav", ".skip", ".back", ".btn", "button", ".toast", ".foot__links", ".foot__word", ".controls", ".actions"):
        assert any(sel in s and "display: none" in d for s, d in rules), sel


def test_print_keeps_the_disclaimer_in_the_footer():
    assert not any(".foot__legal" in s and "display: none" in d for s, d in _rules(_print_css()))


def test_print_is_black_on_white_and_shows_everything_the_entrance_hides():
    css = _print_css()
    assert re.search(r"color:\s*#000", css) and re.search(r"background:\s*#fff", css)
    assert "ground-blue" in css and ".foot" in css  # the blue bands lose their colour
    fade = _rule(css, ".fade")
    assert "opacity: 1" in fade and "transform: none" in fade


def test_print_does_not_cut_tables_and_does_not_scroll_them():
    css = _print_css()
    assert "break-inside: avoid" in _rule(css, "table")
    assert "overflow: visible" in _rule(css, ".tblwrap")
    assert "display: table-header-group" in _rule(css, "thead")
    assert "display: block" in _rule(css, ".cols")  # the two columns stack


# ---------- review fixes

def test_last_resort_page_is_drawn_signed_out_even_when_the_visitor_shell_is_what_fails(monkeypatch):
    def broken(self):
        raise RuntimeError("secret internal detail")
    e = Env(views=fake_views(home=_boom))
    b = e.signed_in()
    monkeypatch.setattr(site_mod, "shell_page", _boom)  # the signed-in error page cannot draw...
    monkeypatch.setattr(site_mod._Shell, "account", property(broken))  # ...and nor can a page that reads the visitor's shell
    r = b.get("/dashboard")
    assert r.status == 500 and r.header("Content-Type").startswith("text/html")
    assert "<header" in r.body and "<footer" in r.body and "secret" not in r.body
    assert 'id="usermenu"' not in r.body and "/signin" in r.body  # signed-out bar, not the account menu


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node is not installed here; the JS tests run in CI (and wherever node exists)")
def test_signin_script_double_submit_and_password_hiding():
    done = subprocess.run(["node", "--test", str(Path(__file__).parent / "app_signin.test.mjs")],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


# ---------- second batch: print polish

def test_print_keeps_the_score_track_and_bars():
    css = _print_css()
    for sel in (".line100 .bar", ".meter"):
        decl = next(d for s, d in _rules(css) if sel in s and "print-color-adjust" in d)
        assert "print-color-adjust: exact" in decl and "-webkit-print-color-adjust: exact" in decl
    assert any(".line100 .bar i" in s and "print-color-adjust" in d for s, d in _rules(css))


def test_print_boxes_stay_whole_and_headings_stay_with_their_content():
    css = _print_css()
    box = next(d for s, d in _rules(css) if ".panel" in s and ".card" in s and ".gbox" in s)
    assert "break-inside: avoid" in box
    heading = next(d for s, d in _rules(css) if "h2" in s and "h3" in s)
    assert "break-after: avoid" in heading
    glance = next(d for s, d in _rules(css) if ".glance" in s)
    assert "display: block" in glance  # the two boxes stack, so a box can move whole to the next page


def test_print_note_marks_are_outlined_not_solid_black():
    marks = [d for s, d in _rules(_print_css()) if ".notes__mark" in s]
    assert marks and any("background: transparent" in d or "background: #fff" in d for d in marks)
    assert any("border: 1px solid #000" in d for d in marks)


def test_page_head_leaves_room_under_the_heading():
    css = (STATIC / "style.css").read_text()
    assert re.search(r"\.phead h1\s*\{[^}]*margin-bottom:\s*var\(--s3\)", css)


def test_phone_sheet_marks_the_current_page_with_more_than_colour():
    public = (STATIC / "mk-site.css").read_text()
    app = (STATIC / "style.css").read_text()
    m = re.search(r'\.nav__links \.nav__link\[aria-current="page"\]\s*\{([^}]*)\}', public)
    assert m and "text-decoration: underline" in m.group(1)
    m = re.search(r'\.js \.nav__links a\[aria-current="page"\]\s*\{([^}]*)\}', app)
    assert m and "text-decoration: underline" in m.group(1)


def test_pricing_intro_paragraphs_share_one_width_and_the_month_label_is_readable():
    css = (STATIC / "mk-landing.css").read_text()
    assert re.search(r"\.plans__intro\s*\{[^}]*max-width:\s*34rem", css)
    assert not re.search(r"\.plans__(lead|value)\s*\{[^}]*max-width", css)  # no separate widths
    size = re.search(r"\.plan__each\s*\{[^}]*font:\s*\d+\s+(\d+)px", css)
    assert size and int(size.group(1)) >= 12


def test_signin_page_has_the_same_footer_links_as_the_public_pages_and_keeps_the_back_link():
    body = real_env().browser().get("/signin").body
    nav = re.search(r'<nav class="signin__links" aria-label="Footer">(.*?)</nav>', body, re.S).group(1)
    assert re.findall(r'<a class="link link--tap" href="([^"]*)">([^<]*)</a>', nav) == [
        ("/sample", "Sample memo"), ("/pricing", "Pricing"), ("/privacy", "Privacy"),
        (f"mailto:{DEFAULT.site.contact_email}", "Contact")]
    assert '<a class="back" href="/">Back to Equanta</a>' in body
    assert body.index("signin__card") < body.index("signin__links") < body.index("signin__legal")
