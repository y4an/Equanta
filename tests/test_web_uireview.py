"""Fixes from the UI review: wording, markup and CSS that the review pinned.

Wording and markup are checked on the rendered pages; the two CSS fixes (the form lands below the fixed bar,
the settings tabs wrap) are checked in the style sheets. A browser pass at 320, 375 and 1440 is done by hand
against the local preview."""

import html as htmllib
import re
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.web.views import assumptions, layout, marketing, portfolio as portfolio_view, privacy, settings, signin
from equanta.web.views.common import Chrome, reset_chrome, use_chrome

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "equanta" / "web" / "static"
NONCE, CSRF = "n0nce-abc123", "csrf-token-xyz"


def text(doc: str) -> str:
    doc = re.sub(r"<script.*?</script>", " ", doc, flags=re.S)
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", doc)))


def section(doc: str, key: str) -> str:
    start = doc.index(f'id="{key}"')
    return doc[doc.rindex("<section", 0, start):doc.index("</section>", start)]


def rules(css: str):
    """(selector, declarations) for every plain rule, @media blocks flattened."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)
            if not m.group(1).strip().startswith("@")]


@pytest.fixture(scope="module")
def home_page() -> str:
    return marketing.render(csrf=CSRF, nonce=NONCE)


# ---- 1. the thank-you is never under the fixed bar

def test_the_form_and_its_thank_you_land_below_the_fixed_bar():
    found = [d for sel, d in rules((STATIC / "mk-landing.css").read_text())
             if {".access", ".access--done"} <= {s.strip() for s in sel.split(",")} and "scroll-margin-top" in d]
    assert found, "no scroll-margin-top on .access and .access--done"
    assert "var(--nav)" in found[0]


# ---- 2. the hero says what it reads, without the badge

def test_hero_sub_copy_stays_short_and_says_what_equanta_does():
    hero = section(marketing.render(csrf=CSRF, nonce=NONCE), "hero")
    subs = re.findall(r'<p class="hero__sub">(.*?)</p>', hero)
    assert len(subs) == 1  # one block of words, so the sample window stays beside it
    sub = htmllib.unescape(subs[0])
    assert sub == marketing.SUBHEAD and "questions for the seller" in sub
    assert "pill" not in hero  # no badge above the headline
    assert len(sub.split()) <= 60  # the copy file's subhead is 53 words


# ---- 3. plain bar labels, in page order

def test_nav_labels_are_plain_and_follow_the_sections(home_page):
    bar = re.search(r'<nav class="nav__links".*?</nav>', home_page, flags=re.S).group(0)
    links = re.findall(r'<a class="nav__link" href="#([a-z-]+)">([^<]+)</a>', bar)
    assert [label for _, label in links] == ["How it works", "The memo", "Questions"]
    assert [k for k, _ in links] == ["how", "verdicts", "faq"]
    assert '<a class="nav__link" href="/pricing">Pricing</a>' in bar  # its own page, between the memo and the questions
    assert bar.index("/pricing") < bar.index("#faq")
    ids = [k for k, _ in links]
    positions = [home_page.index(f'id="{k}"') for k in ids]
    assert positions == sorted(positions)
    for old in ("Lender<", "Verdicts<", "Limits<", ">Score<"):
        assert old not in bar


# ---- 4. plain phrase first, the jargon in brackets

def test_plain_words_come_before_the_jargon(home_page):
    t = text(home_page)
    assert "What the seller says the owner earns a year" in t and "SDE (owner's yearly earnings" not in t
    assert "Listings call it \"Cash Flow\" or SDE" in t  # the acronym comes after the plain words
    assert "The owner's earnings are 57% of sales" in t  # the memo mock says it in plain words
    assert "the price multiple and the loan cover may be inflated" in t
    # the bank's base rate is named once in the lender's small print, and the proof line gives the date it was checked
    assert t.count("the prime rate (last checked") == 1 and "the bank base rate (prime)" not in t


def test_portfolio_columns_use_plain_words_with_the_acronym_in_the_hover_text():
    assert portfolio_view.MULTIPLE_HEAD.startswith('<abbr title="Multiple:') and "Price ÷ earnings" in portfolio_view.MULTIPLE_HEAD
    assert "P/R" in portfolio_view.PRICE_SALES_HEAD and "Price ÷ sales" in portfolio_view.PRICE_SALES_HEAD
    assert "DSCR" in portfolio_view.LOAN_COVER_HEAD and "Loan cover" in portfolio_view.LOAN_COVER_HEAD
    src = (ROOT / "src" / "equanta" / "web" / "views" / "portfolio.py").read_text()
    head = re.search(r'<div class="rows__head".*?</div>', src).group(0)
    assert "MULTIPLE_HEAD" in head and "PRICE_SALES_HEAD" in head and "LOAN_COVER_HEAD" in head
    assert ">P/R<" not in head and ">DSCR<" not in head and ">Multiple<" not in head


# ---- 5. the disclaimer sits under the form note

def test_the_statement_sits_under_the_headline_and_the_disclosures_under_the_button(home_page):
    hero = section(home_page, "hero")
    assert hero.index("</h1>") < hero.index("hero__statement") < hero.index("hero__sub") < hero.index("<form")
    assert "Screening only, not financial advice." in text(hero[hero.index("hero__statement"):][:120])
    form = hero[hero.index("<form"):hero.index("</form>")]
    between = form[form.index("</a>"):form.index('<p class="access__line"')]
    assert "<p" not in between.replace('<p class="field__error"', "")  # only the (empty) error line sits between
    # the one sentence under the row, then the privacy note, then the needs line with its reason
    t = text(form)
    assert t.index("No card needed.") < t.index("Early-access and launch emails only") < t.index("Saving listings needs a Mac")
    assert "7 days free" not in t  # no price or trial in the hero; they sit beside the price


# ---- 6. sign-in: Privacy link under the card

def test_signin_has_a_privacy_link_below_the_card():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert out.index("signin__card") < out.index('href="/privacy"') < out.index("signin__legal")


# ---- 7. wrong password: email back, password field focused, password never echoed

def test_the_email_is_filled_again_escaped_and_the_password_gets_focus():
    out = signin.render(error="No match.", email='a"><b>@x.test', csrf=CSRF, nonce=NONCE)
    assert 'value="a&quot;&gt;&lt;b&gt;@x.test"' in out and "<b>@x.test" not in out
    field = re.search(r'<input[^>]*id="si-password"[^>]*>', out).group(0)
    assert "autofocus" in field and "value=" not in field


def test_a_fresh_sign_in_page_has_no_prefill_and_no_forced_focus():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert "autofocus" not in out
    assert not re.search(r'<input[^>]*id="si-email"[^>]*value=', out)


# ---- 8. settings: plain labels, no raw file text

@pytest.mark.parametrize("raw,plain", [
    ('"prime_plus" (tiered by loan size) or "fixed". The default follows the caps.', "The default follows the caps."),
    ('Tiers are checked in order; the first with loan <= up_to wins.', "A loan gets the first tier it fits"),
    ("equity injection is 10% (SOP 50 10 8); 20% is yours.", "(in the SBA's lending rulebook)"),
    ('Used when mode = "fixed"', "Used only when a fixed rate is chosen"),
])
def test_raw_file_words_become_plain_ones(raw, plain):
    out = settings._sentence(raw)
    assert plain in out
    for token in ("prime_plus", "up_to", "SOP 50", "mode =", "<="):
        assert token not in out


def test_the_real_settings_page_shows_no_raw_file_text():
    config_text = (ROOT / "config.toml").read_text()
    notes = assumptions.notes_from_toml(config_text)
    out = settings.render(DEFAULT, [], None, notes=notes, nonce=NONCE, csrf=CSRF, account="a@b.test")
    t = text(out)
    for raw in (out, t):  # the markup too, not just the visible text
        assert "SOP 50" not in raw and "Appendix" not in raw
    for token in ("prime_plus", "up_to", "SOP 50", "mode =", '"fixed"', '"scaled"', "true:", "<=", "v0.1", "v0.2"):
        assert token not in t, token
    assert "Prime plus a spread" in t


# ---- 9, 10. gift shop and price wording

def test_gift_shop_text_does_not_imply_full_picture_is_never_capped(home_page):
    t = text(section(home_page, "verdicts"))
    assert "Here Equanta caps the scores at 50" in t and "holds the On paper score" not in t


def test_the_price_line_is_plain(home_page):
    t = text(home_page)
    assert "No price yet" not in t and "price isn't set yet" not in t


# ---- 12. Usage in the phone menu, for the owner only

def _shell(owner: bool) -> str:
    token = use_chrome(Chrome(account="o@x.test", csrf=CSRF, owner=owner))
    try:
        return layout.page("T", "settings", "<p>x</p>", nonce=NONCE, csrf=CSRF, account="o@x.test")
    finally:
        reset_chrome(token)


def test_the_phone_menu_lists_usage_for_the_owner_only():
    menu = lambda doc: re.search(r'<nav class="nav__links".*?</nav>', doc, flags=re.S).group(0)
    assert 'href="/settings/usage"' in menu(_shell(True))
    assert 'href="/settings/usage"' not in menu(_shell(False))


def test_the_signed_in_public_bar_does_the_same():
    for owner in (True, False):
        token = use_chrome(Chrome(account="o@x.test", csrf=CSRF, owner=owner))
        try:
            doc = marketing.render(csrf=CSRF, nonce=NONCE)
        finally:
            reset_chrome(token)
        bar = re.search(r'<nav class="nav__links".*?</nav>', doc, flags=re.S).group(0)
        assert ('href="/settings/usage"' in bar) is owner


def test_usage_is_only_shown_in_the_phone_menu_by_the_style_sheet():
    css = (STATIC / "mk-usermenu.css").read_text()
    assert re.search(r"\.nav__links \.nav__sheet-usage \{ display: none; \}", css)
    assert re.search(r"max-width: 759px\) \{[^@]*\.nav__links \.nav__sheet-usage \{ display: flex; \}", css)


def _hide_width(css: str) -> int:
    """The width at and under which the app bar hides the avatar (and so its menu)."""
    for chunk in css.split("@media")[1:]:  # one media block per chunk
        width = re.match(r" \(max-width: (\d+)px\)", chunk)
        if width and re.search(r"\.nav__right \.me[^{]*\{ display: none; \}", chunk):
            return int(width.group(1))
    raise AssertionError("no rule hides the avatar")


def test_sign_out_and_usage_are_in_the_menu_at_every_width_the_avatar_is_hidden():
    # the avatar menu holds Sign out; where the bar hides the avatar the menu must carry it (700px had neither)
    hidden_to = _hide_width((STATIC / "style.css").read_text())
    css = (STATIC / "mk-usermenu.css").read_text()
    widths = [int(w) for w, body in re.findall(r"@media \(max-width: (\d+)px\) \{([^@]*)\}", css) if "nav__sheet-out" in body]
    assert widths and max(widths) >= hidden_to
    assert not re.search(r"\.nav__sheet-out \{ display: block;", css.split("@media")[0])  # hidden above that width


def test_the_footer_links_wrap_so_five_signed_in_links_stay_on_a_phone():
    css = (STATIC / "mk-site.css").read_text()
    assert re.search(r"\.closing__nav \{[^}]*flex-wrap: wrap", css)


def test_the_hero_is_never_a_fixed_screen_height():
    # it grows with its words and the window, so nothing runs into the section below
    css = (STATIC / "mk-landing.css").read_text()
    for sel, decl in rules(css):
        if "hero" in sel and not sel.startswith("."):
            assert not re.search(r"(?<![-\w])height:\s*(?:calc\([^;]*)?\d+(?:vh|svh|lvh)", decl), sel
    assert re.search(r"main\.lp > \.hero \{ min-height: 100svh;", css)


# ---- 13. one title format

def test_titles_read_page_then_equanta():
    bodies = {
        "layout": layout.page("Anything", "", "<p>x</p>", nonce=NONCE, csrf=CSRF, account="a@b.test"),
        "signin": signin.render(csrf=CSRF, nonce=NONCE),
        "privacy": privacy.render(nonce=NONCE, contact=""),
        "notice": marketing.notice_page(nonce=NONCE, title="Page not found", text="x", links=[]),
    }
    for name, doc in bodies.items():
        title = re.search(r"<title>(.*?)</title>", doc).group(1)
        assert title.endswith(" · Equanta") and not title.startswith("Equanta:"), (name, title)
    assert re.search(r"<title>Equanta · ", marketing.render(csrf=CSRF, nonce=NONCE))


def test_no_page_still_uses_the_old_prefix():
    for path in (ROOT / "src" / "equanta" / "web").rglob("*.py"):
        assert "Equanta: {" not in path.read_text() or path.name == "page.py", path


# ---- 14. settings tabs wrap on a narrow phone

def test_the_settings_tabs_wrap_instead_of_scrolling_sideways():
    css = (STATIC / "style.css").read_text()
    side = [d for sel, d in rules(css) if sel == ".sidenav"]
    assert any("flex-wrap: wrap" in d for d in side)
    assert not any("overflow-x" in d for d in side)


# ---- 15. the cookie facts are a short list

def test_the_cookie_paragraph_is_a_short_list_with_the_same_facts():
    doc = privacy.render(nonce=NONCE, contact="", csrf_lasts="30 days")
    block = doc[doc.index("<h2>Cookies</h2>"):doc.index("<h2>Why we keep your email</h2>")]
    items = re.findall(r"<li>(.*?)</li>", block, flags=re.S)
    assert len(items) == 3
    t = text(block)
    for fact in ("__Host-eq_csrf", "random value", "30 days", "eq_at", "eq_rt", "eq_ses", "eq_pkce", "eq_pkeep", "eq_next",
                 "deleted once used", "None of these hold personal data", "sets none of them"):
        assert fact in t, fact
    assert max(len(re.sub(r"<[^>]+>", "", p).split()) for p in re.findall(r"<p>(.*?)</p>", block, flags=re.S)) < 60


def test_the_disclosure_lines_sit_right_under_the_hero_button_before_the_form_note():
    doc = marketing.render(csrf=CSRF, nonce=NONCE)
    hero = doc[doc.index('id="hero"'):]
    assert hero.index('class="access__acts"') < hero.index('class="access__line"') < hero.index('class="access__note"')
    css = (STATIC / "mk-landing.css").read_text()
    assert re.search(r"\.access__line \{ font-size: 16px;", css)  # body size, not small print


def test_the_thank_you_target_clears_the_bar_and_the_hero_entrance_does_not_move_it():
    css = (STATIC / "mk-landing.css").read_text()
    assert re.search(r"\.access, \.access--done \{ scroll-margin-top: calc\(var\(--nav\) \+ 16px\); \}", css)
    js = (STATIC / "mk-site.js").read_text()
    # coming back from the form skips the hero entrance, which would slide the words 12px after the scroll
    assert "location.hash.startsWith('#access-')) return done();" in js
