"""The "real website" parts: footer everywhere, the account menu, error pages with a way out, the phone
menu, the early-access landing, and coming back to the page you wanted after a sign-in. Real page modules,
real shell; only the sign-in service and the stores are the in-memory ones."""

import base64
import dataclasses
import re
from pathlib import Path
from html.parser import HTMLParser

import pytest

from conftest import DEFAULT
from equanta.web.auth import AuthError, MemoryAuth
from equanta.web.site import _RealViews
from test_web_site import EMAIL, PASSWORD, Env, fake_views

CONTACT = DEFAULT.site.contact_email
STATEMENT = "Screening only, not financial advice."


def real_env(**kw):
    return Env(views=_RealViews(), **kw)


def with_contact(address):
    return dataclasses.replace(DEFAULT, site=dataclasses.replace(DEFAULT.site, contact_email=address))


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links, self.tags = [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        if tag == "a" and "href" in a:
            self.links.append((a["href"], a))


def part(body, pattern):
    m = re.search(pattern, body, re.S)
    assert m, pattern
    return m.group(0)


def footer_of(body):
    return part(body, r"<footer\b.*?</footer>")


def header_of(body):
    return part(body, r"<header\b.*?</header>")


def main_of(body):
    return part(body, r"<main\b.*?</main>")


def sheet_of(body):
    return part(body, r'<nav class="nav__links".*?</nav>')


def hrefs(html):
    return [h for h, _ in Links(html).links]


def every_page(e):
    """(name, response) for the kinds of page the site draws, signed out and in."""
    out = []
    b = e.browser()
    out += [("home-out", b.get("/")), ("privacy-out", b.get("/privacy")), ("signin", b.get("/signin")),
            ("404-out", b.get("/nope")), ("405-out", b.request("PUT", "/privacy"))]
    b.login()
    out += [(p + "-in", b.get(p)) for p in ("/dashboard", "/portfolio", "/listing/1", "/settings", "/settings/usage",
                                           "/privacy", "/about", "/nope", "/listing/404")]
    return out


# ---------- 1. footer on every page

@pytest.mark.parametrize("who", ["out", "in"])
def test_footer_has_privacy_contact_and_the_statement(who):
    e = real_env()
    b = e.browser() if who == "out" else e.signed_in()
    paths = ["/privacy", "/nope"] + (["/"] if who == "out" else ["/dashboard", "/portfolio", "/settings", "/listing/1"])
    for p in paths:
        foot = footer_of(b.get(p).body)
        assert "/privacy" in hrefs(foot), p
        assert f"mailto:{CONTACT}" in foot, p
        assert STATEMENT in foot, p


@pytest.mark.parametrize("who", ["out", "in"])
def test_footer_has_the_copyright_and_the_not_affiliated_line_signed_in_and_out(who):
    e = real_env()
    b = e.browser() if who == "out" else e.signed_in()
    for p in ("/privacy", "/nope") + (("/portfolio", "/settings") if who == "in" else ()):
        foot = footer_of(b.get(p).body)
        assert "© 2026 Equanta" in foot, p
        assert "Claude and Anthropic are not affiliated with Equanta and do not endorse it." in foot, p


def test_signed_in_footer_word_leaves_room_for_the_q_tail_when_the_links_wrap_under_it():
    # the q hangs about .18em below the word's box: the row gap under the word must scale with the word
    css = (Path(__file__).resolve().parent.parent / "src" / "equanta" / "web" / "static" / "style.css").read_text()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    top = re.search(r"\.foot__top\s*\{([^}]*)\}", css).group(1)
    assert re.search(r"(?<![-\w])gap:\s*calc\(var\(--word\)\s*\*\s*\.(?:2\d*|[3-9]\d*)\s*\+", top)
    word = re.search(r"\.foot__word\s*\{([^}]*)\}", css).group(1)
    assert "font-size: var(--word)" in word


def test_footer_signed_out_offers_sign_in_not_settings():
    b = real_env().browser()
    for p in ("/", "/privacy", "/nope"):
        foot = footer_of(b.get(p).body)
        assert "/signin" in hrefs(foot) and "/settings" not in hrefs(foot), p


def test_footer_signed_in_offers_settings_not_sign_in():
    b = real_env().signed_in()
    for p in ("/dashboard", "/portfolio", "/privacy", "/nope"):
        foot = footer_of(b.get(p).body)
        assert "/settings" in hrefs(foot) and "/signin" not in hrefs(foot), p
        assert "/dashboard" in hrefs(foot) and "/about" in hrefs(foot), p  # home is the dashboard; About stays one click away


def test_footer_has_no_terms_link_yet():
    b = real_env().browser()
    for p in ("/", "/privacy", "/nope"):
        # the early-access forms' "Details" link goes to the pricing page's terms block; that is not a terms-of-service page
        assert not [h for h in hrefs(footer_of(b.get(p).body)) if "terms" in h.lower() and h != "/pricing#terms"]


def test_footer_leaves_out_contact_when_the_address_is_blank():
    # the loader refuses a blank address, but a Config built in code may have one
    b = Env(views=_RealViews(), cfg=with_contact("")).browser()
    for p in ("/privacy", "/nope", "/"):
        assert "mailto:" not in footer_of(b.get(p).body), p


def test_contact_address_comes_from_config_and_is_escaped():
    body = Env(views=_RealViews(), cfg=with_contact("a&b@x.example")).browser().get("/nope").body
    foot = footer_of(body)
    assert 'href="mailto:a%26b@x.example"' in foot and "a&b@" not in foot  # one mailto target, nothing raw


# ---------- 2. the account menu

def test_signed_in_nav_has_a_menu_with_settings_usage_and_sign_out():
    b = real_env().signed_in()
    nav = header_of(b.get("/portfolio").body)
    assert 'id="usermenu"' in nav
    assert "hidden" in nav.split('id="usermenu"')[1].split(">")[0]
    pop = nav.split('id="usermenu"')[1].split("</div>")[0]
    assert 'href="/settings"' in pop and 'href="/settings/usage"' in pop
    assert re.search(r'<form[^>]*method="post"[^>]*action="/signout"', pop)
    assert re.search(r'name="csrf" value="[0-9a-f]{64}"', pop)
    assert EMAIL in pop  # who is signed in


def test_the_menu_button_is_a_link_to_settings_without_script():
    nav = header_of(real_env().signed_in().get("/dashboard").body)
    me = [a for t, a in Links(nav).tags if t == "a" and "me" in (a.get("class") or "").split()]
    assert me and me[0]["href"] == "/settings" and "data-usermenu" in me[0]
    assert me[0]["aria-label"].startswith("Account")


def test_usage_in_the_menu_is_for_owners_only():
    b = real_env(owners=["bob@mail.test"]).signed_in()  # the signed-in test account is not an owner
    assert "/settings/usage" not in b.get("/portfolio").body
    assert "/settings/usage" in real_env().signed_in().get("/portfolio").body


def test_menu_sign_out_post_works_with_the_page_csrf():
    b = real_env().signed_in()
    r = b.post("/signout", csrf=b.get("/portfolio").csrf())
    assert (r.status, r.location) == (303, "/")  # sign-out lands on the front page
    assert "eq_at" not in b.jar
    assert b.get("/portfolio").location.startswith("/signin")


def test_menu_sign_out_without_csrf_is_refused():
    assert real_env().signed_in().post("/signout", csrf="bad").status == 403


def test_phone_sheet_has_sign_out_for_signed_in():
    nav = sheet_of(real_env().signed_in().get("/portfolio").body)
    assert re.search(r'<form[^>]*action="/signout"', nav) and "Sign out" in nav


def test_menu_script_and_style_are_served_and_loaded():
    b = real_env().signed_in()
    body = b.get("/portfolio").body
    for f in ("/static/mk-usermenu.js", "/static/mk-usermenu.css"):
        assert f in body
        r = b.get(f)
        assert r.status == 200 and len(r.raw) > 200


def test_menu_script_handles_escape_click_outside_and_keys():
    js = real_env().browser().get("/static/mk-usermenu.js").body
    for needle in ("Escape", "aria-expanded", "ArrowDown", "focusout", "preventDefault", "pointerdown"):
        assert needle in js


# ---------- 3. /privacy knows who you are

def test_privacy_shows_the_signed_in_nav_when_signed_in():
    head = header_of(real_env().signed_in().get("/privacy").body)
    assert 'id="usermenu"' in head
    for h in ("/portfolio", "/settings"):
        assert h in hrefs(head)
    assert "Get early access" not in head and 'href="/signin"' not in head


def test_privacy_signed_out_keeps_the_public_nav():
    head = header_of(real_env().browser().get("/privacy").body)
    assert "Get early access" in head and "/signin" in head and "usermenu" not in head


def test_privacy_with_a_dead_session_is_still_public():
    e = real_env()
    b = e.signed_in()
    e.auth.sign_out(b.jar["eq_at"])
    r = b.get("/privacy")
    assert r.status == 200 and "Get early access" in r.body


# ---------- 4. 404 and 500

def test_404_has_nav_footer_and_two_ways_out_signed_out():
    r = real_env().browser().get("/nowhere")
    assert r.status == 404
    assert "/signin" in hrefs(header_of(r.body))
    assert STATEMENT in footer_of(r.body)
    main = main_of(r.body)
    assert "/" in hrefs(main) and f"mailto:{CONTACT}" in main
    assert "There&#x27;s nothing here." in main and "The link may be old or mistyped." in main
    assert "<title>Page not found · Equanta</title>" in r.body


def test_404_signed_in_has_the_app_nav():
    r = real_env().signed_in().get("/nowhere")
    assert r.status == 404
    head = header_of(r.body)
    assert "/portfolio" in hrefs(head) and 'id="usermenu"' in head
    assert "/dashboard" in hrefs(main_of(r.body)) and "/" not in hrefs(main_of(r.body))


def test_500_has_nav_footer_home_and_contact_and_no_internals():
    def boom(*a, **k):
        raise RuntimeError("secret internal detail")
    r = Env(views=fake_views(home=boom)).signed_in().get("/dashboard")
    assert r.status == 500 and "secret" not in r.body
    assert "<header" in r.body and "<footer" in r.body
    main = main_of(r.body)
    assert "/dashboard" in hrefs(main) and "mailto:" in main
    r2 = Env(views=fake_views(marketing=boom)).browser().get("/")  # signed out
    assert r2.status == 500 and "<header" in r2.body and "<footer" in r2.body and "secret" not in r2.body


def test_500_on_the_front_page_uses_the_visitors_own_shell_signed_in():
    # / is drawn with a signed-out shell override; a failure inside it must reset that, so the error page
    # is the signed-in visitor's own (account menu, app nav), not the signed-out one
    def boom(*a, **k):
        raise RuntimeError("secret internal detail")
    r = Env(views=fake_views(marketing=boom)).signed_in().get("/")
    assert r.status == 500 and "secret" not in r.body and "<footer" in r.body
    assert 'id="usermenu"' in header_of(r.body) and "/portfolio" in hrefs(header_of(r.body))


def test_a_removed_user_sees_the_public_front_page_and_the_cookies_are_cleared():
    e = real_env()
    b = e.signed_in()
    e.app.allowed = {"someone-else@mail.test"}  # the account is no longer allowed in
    r = b.get("/")
    assert r.status == 200 and 'href="/signin"' in r.body and "Not available" not in r.body
    assert "eq_at" not in b.jar and "eq_rt" not in b.jar  # the stale cookies are cleared


def test_error_pages_with_a_sign_in_outage_still_draw():
    e = real_env()
    b = e.signed_in()

    def down(token):
        raise AuthError(None, reason="down")
    e.auth.user = down
    r = b.get("/portfolio")
    assert r.status == 502 and "<header" in r.body and "<footer" in r.body


def test_405_page_also_has_the_shell():
    r = real_env().browser().request("PUT", "/privacy")
    assert r.status == 405 and "<header" in r.body and "<footer" in r.body


# ---------- 5. phone: the main call to action is in the menu

def test_open_menu_has_request_early_access_and_sign_in_on_a_phone():
    nav = sheet_of(real_env().browser().get("/").body)
    cta = [a for h, a in Links(nav).links if "nav__sheet-cta" in (a.get("class") or "")]
    assert cta and cta[0]["href"] == "#access-hero" and "data-access-link" in cta[0]
    assert "Get early access" in nav
    assert "/signin" in hrefs(nav)


def test_menu_cta_off_the_home_page_points_back_to_the_form():
    assert "/#access-hero" in hrefs(sheet_of(real_env().browser().get("/privacy").body))


def test_menu_cta_is_only_in_the_phone_rules():
    css = real_env().browser().get("/static/mk-site.css").body
    assert re.search(r"\.nav__sheet-cta\s*\{[^}]*display:\s*none", css)
    assert re.search(r"@media \(max-width: 639px\)[^{]*\{[^}]*\.nav__sheet-cta\s*\{[^}]*display:\s*(inline-)?flex", css)


# ---------- 6. early-access: land on the confirmation

def sign_up(b, where, email="visitor@mail.test"):
    page = b.get("/")
    return b.post("/early-access", {"email": email, "where": where}, csrf=page.csrf())


@pytest.mark.parametrize("where", ["hero", "close"])
def test_after_signing_up_you_land_on_that_forms_confirmation(where):
    b = real_env().browser()
    r = sign_up(b, where)
    assert r.status == 303 and r.location == f"/?requested=1#access-{where}"
    page = b.get("/", query="requested=1")
    assert f'id="access-{where}"' in page.body and 'role="status"' in page.body


def test_an_unknown_where_falls_back_to_the_first_form():
    for bad in ("", "evil", "close%23x", "..%2Fx", "hero%0d%0aSet-Cookie:%20a=b"):
        r = sign_up(real_env().browser(), bad)
        assert r.location == "/?requested=1#access-hero", bad


def test_the_honeypot_also_lands_on_the_anchor():
    b = real_env().browser()
    page = b.get("/")
    r = b.post("/early-access", {"email": "x@y.example", "company": "bot", "where": "close"}, csrf=page.csrf())
    assert r.location == "/?requested=1#access-close"


def test_both_forms_say_which_one_was_used():
    body = real_env().browser().get("/").body
    assert 'name="where" value="hero"' in body and 'name="where" value="close"' in body


def test_the_error_from_the_footer_form_shows_under_that_form_only():
    b = real_env().browser()
    page = b.get("/")
    r = b.post("/early-access", {"email": "nope", "where": "close"}, csrf=page.csrf())
    assert r.status == 400
    close = re.search(r'id="email-close-error"[^>]*>([^<]*)<', r.body).group(1)
    hero = re.search(r'id="email-hero-error"[^>]*>([^<]*)<', r.body).group(1)
    assert close.strip() and not hero.strip()
    assert re.search(r'id="email-close"[^>]*aria-invalid="true"', r.body)


def test_the_page_script_moves_to_the_confirmation_and_the_error():
    js = real_env().browser().get("/static/mk-site.js").body
    assert "aria-invalid" in js and "location.hash" in js and "access--done" in js


# ---------- 7. session expiry and coming back

def login(b):
    """Sign in from the sign-in page itself (the form token is read there, so no other page is visited
    and the remembered page is left alone)."""
    page = b.get("/signin")
    return b.post("/signin", {"email": EMAIL, "password": PASSWORD}, csrf=page.csrf())



def test_a_dead_session_goes_to_signin_with_the_ended_message_and_the_page_is_remembered():
    e = real_env()
    b = e.signed_in()
    e.auth.sign_out(b.jar["eq_at"])
    r = b.get("/listing/2")
    assert (r.status, r.location) == (303, "/signin?expired=1")
    assert "Your session ended, sign in again" in b.follow(r).body
    r = login(b)
    assert (r.status, r.location) == (303, "/listing/2")
    assert b.get("/listing/2").status == 200
    assert b.get("/signin").location == "/dashboard"  # the wish is used up


def test_the_message_is_not_shown_to_someone_who_was_never_signed_in():
    b = real_env().browser()
    r = b.get("/portfolio")
    assert r.location == "/signin"
    assert "session ended" not in b.follow(r).body
    assert login(b).location == "/portfolio"  # but the page they wanted is still remembered


def test_the_signin_page_alone_never_shows_the_message():
    assert "session ended" not in real_env().browser().get("/signin").body


def test_the_expired_word_is_fixed_text_only():
    b = real_env().browser()
    assert "session ended" in b.get("/signin", query="expired=1").body
    for q in ("expired=2", "expired=", "expired=%3Cscript%3E"):
        body = b.get("/signin", query=q).body
        assert "session ended" not in body and "<script>" not in body


def test_query_strings_come_back_too():
    b = real_env().browser()
    b.get("/connect/mac", query="port=5000&state=" + "a" * 43)
    assert login(b).location == "/connect/mac?port=5000&state=" + "a" * 43


def test_only_a_get_is_remembered():
    b = real_env().browser()
    page = b.get("/signin")
    r = b.post("/listing/1/remove", csrf=page.csrf())
    assert r.location == "/signin"
    assert login(b).location == "/dashboard"


def test_the_wish_is_used_when_signing_in_with_google_too():
    auth = MemoryAuth(EMAIL, PASSWORD, user_id="alice", google_enabled=True, ttl_seconds=100)
    b = Env(views=_RealViews(), auth=auth).browser()
    b.get("/portfolio")
    page = b.get("/signin")
    r = b.post("/signin/google", csrf=page.csrf())
    assert r.status == 303
    code = re.search(r"code=([^&]+)", r.location).group(1)
    done = b.get("/auth/callback", query=f"code={code}")
    assert (done.status, done.location) == (303, "/portfolio")


def test_already_signed_in_on_the_signin_page_goes_to_the_wish():
    b = real_env().signed_in()
    b.jar["eq_next"] = base64.urlsafe_b64encode(b"/settings").decode().rstrip("=")
    assert b.get("/signin").location == "/settings"


EVIL = ["//evil.example", "///evil.example", "/\\evil.example", "https://evil.example/", "javascript:alert(1)",
        "/%2Fevil.example", "/\t/evil.example", "evil.example", "/x@evil.example:80", "/../..//evil.example",
        "/nowhere", "/signin", "/signout", "/early-access", "/static/app.js"]


@pytest.mark.parametrize("target", EVIL)
def test_a_planted_wish_never_leaves_the_site_or_lands_on_a_wrong_page(target):
    b = real_env().browser()
    b.jar["eq_next"] = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    r = login(b)
    assert (r.status, r.location) == (303, "/dashboard")


@pytest.mark.parametrize("junk", ["!!!", "a" * 4000, "%2F%2Fevil", "Ly8=",
                                  base64.urlsafe_b64encode(b"//e.example").decode()])
def test_a_junk_wish_cookie_is_ignored(junk):
    b = real_env().browser()
    b.jar["eq_next"] = junk
    assert login(b).location == "/dashboard"


def test_the_wish_cookie_is_http_only_short_and_cleared_after_use():
    b = real_env().browser()
    r = b.get("/portfolio")
    c = [c for c in r.set_cookies if c.startswith("eq_next=")]
    assert c and "HttpOnly" in c[0] and "SameSite=Lax" in c[0]
    assert f"Max-Age={DEFAULT.site.signin_next_seconds}" in c[0]
    done = login(b)
    assert any(c.startswith("eq_next=;") and "Max-Age=0" in c for c in done.set_cookies)


def test_a_long_path_is_not_remembered():
    b = real_env().browser()
    r = b.get("/portfolio", query="x=" + "a" * (DEFAULT.site.next_path_max_chars + 5))
    assert not [c for c in r.set_cookies if c.startswith("eq_next=")]
    assert login(b).location == "/dashboard"


def test_the_secure_cookie_name_has_the_host_prefix():
    b = real_env(secure_cookies=True).browser()
    r = b.get("/portfolio")
    assert any(c.startswith("__Host-eq_next=") and "Secure" in c for c in r.set_cookies)


# ---------- 8. every page has a way home and no page is a dead end

def test_every_page_has_a_link_home_and_a_footer():
    pages = every_page(real_env())
    assert len(pages) >= 13
    for name, r in pages:
        assert ("/dashboard" if name.endswith("-in") else "/") in hrefs(r.body), name  # signed in, home is the dashboard
        if name != "signin":  # the sign-in page is a bare page by design: logo, back link and early-access link
            assert "<footer" in r.body, name


def test_error_pages_have_the_icons_and_are_not_indexed():
    for who in (real_env().browser(), real_env().signed_in()):
        head = who.get("/nope").body.split("</head>")[0]
        assert '<link rel="icon" href="/favicon.ico"' in head and 'name="robots" content="noindex"' in head
        assert "canonical" not in head


# ---------- review follow-ups

def test_privacy_is_never_refused_to_a_user_removed_from_the_allow_list():
    e = real_env()
    b = e.signed_in()
    e.app.allowed = {"someone-else@mail.test"}  # the account is no longer allowed in
    r = b.get("/privacy")
    assert r.status == 200 and "Get early access" in header_of(r.body)
    assert "eq_at" not in b.jar and "eq_rt" not in b.jar  # the stale cookies are cleared


def test_signed_in_pages_that_show_the_account_are_never_cached_and_vary_on_cookie():
    b = real_env().signed_in()
    for path in ("/nope", "/privacy"):
        assert b.get(path).header("Cache-Control") == "no-store", path
    assert "Cookie" in b.get("/privacy").header("Vary")


def test_a_non_owner_never_sees_usage_on_an_error_page():
    b = real_env(owners=["bob@mail.test"]).signed_in()
    body = b.get("/nope").body
    assert 'id="usermenu"' in body and "/settings/usage" not in body


def test_privacy_names_every_cookie_it_sets():
    body = real_env().browser().get("/privacy").body
    for name in ("eq_at", "eq_rt", "eq_ses", "eq_pkce", "eq_pkeep", "eq_next", "eq_csrf"):
        assert name in body, name
    assert "two more cookies" not in body


# ---------- 8. the public contact address is a support address, shown where buyers look

OWNER = "aya" + "an"  # the owner's first name; built in two parts so this file does not contain it


def test_contact_address_is_the_support_address_and_names_no_person():
    assert CONTACT == "support@equanta.co"
    assert OWNER not in CONTACT.lower()


@pytest.mark.parametrize("who", ["out", "in"])
def test_footer_shows_the_config_address_as_text_and_a_mailto_link(who):
    e = real_env()
    b = e.browser() if who == "out" else e.signed_in()
    paths = ["/privacy", "/pricing", "/about", "/nope"] + (["/"] if who == "out" else ["/dashboard", "/portfolio", "/settings"])
    for p in paths:
        foot = footer_of(b.get(p).body)
        assert f">{CONTACT}</a>" in foot, p  # the address itself is visible, not only a "Contact" link
        assert f'href="mailto:{CONTACT}"' in foot, p


def test_footer_address_follows_the_setting():
    e = real_env(cfg=with_contact("help+x@example.test"))
    foot = footer_of(e.browser().get("/privacy").body)
    assert ">help+x@example.test</a>" in foot and CONTACT not in foot


def test_footer_has_no_contact_line_without_an_address():
    e = real_env(cfg=with_contact(""))
    foot = footer_of(e.browser().get("/privacy").body)
    assert "Questions? Email" not in foot and "mailto:" not in foot


def test_pricing_has_one_plain_contact_line():
    body = main_of(real_env().browser().get("/pricing").body)
    assert f'Questions? Email <a class="link" href="mailto:{CONTACT}">{CONTACT}</a>.' in body


@pytest.mark.parametrize("who", ["out", "in"])
def test_about_says_who_to_ask_without_a_name(who):
    e = real_env()
    b = e.browser() if who == "out" else e.signed_in()
    body = main_of(b.get("/about").body)
    assert "Who runs Equanta?" in body
    assert f'<a class="link" href="mailto:{CONTACT}">{CONTACT}</a>' in body


def test_no_page_or_public_file_names_the_owner():
    e = real_env()
    b = e.browser()
    pages = [b.get(p).body for p in ("/", "/about", "/pricing", "/privacy", "/sample", "/signin", "/nope")]
    b = e.signed_in()
    pages += [b.get(p).body for p in ("/dashboard", "/portfolio", "/settings", "/listing/1")]
    assert not [p for p in pages if OWNER in p.lower()]
    root = Path(__file__).resolve().parent.parent
    files = [root / "config.toml", root / "README.md", root / "tests" / "spec_config.toml", root / "pyproject.toml"]
    files += [f for d in ("src", "fixtures") for f in (root / d).rglob("*") if f.is_file() and f.suffix not in (".png", ".pyc", ".ico")]
    assert not [f.name for f in files if OWNER in f.read_text(errors="ignore").lower()]
