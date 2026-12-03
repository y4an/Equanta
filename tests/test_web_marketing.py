"""The signed-out page and /privacy: the form contract, the strict CSP rules,
escaping, and the sample figures the page shows (checked against the real
pipeline, so the page cannot drift from what the product prints)."""

import copy
import html as htmllib
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from urllib.parse import urlparse

import pytest

from conftest import DEFAULT
from equanta.ingest import read_listings
from equanta.report import DISCLAIMER
from equanta.scoring import factor_parts, score_all
from equanta.web.views import marketing, privacy, seo
from equanta.web.views.layout import STATEMENT

ROOT = Path(__file__).resolve().parents[1]
HERO_A = ("Screen businesses for sale like a private-equity buyer.",
          "Built for first-time buyers. Equanta scores and ranks the listings you save, shows what's left after a manager "
          "and the loan are paid, and writes a memo of questions for the seller.")
HERO_B = ("Check whether a listing's earnings cover the loan, before you call the broker.",
          "Equanta takes off a manager's pay, adds the bank loan, and shows what happens if earnings come in 20% lower. Every listing "
          "you save is scored, ranked and given a memo of questions for the seller.")
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
STATIC = ROOT / "src" / "equanta" / "web" / "static"
NONCE = "n0nce-abc123"
CSRF = "csrf-token-xyz"
MK_NAME = re.compile(r"mk-[a-z0-9-]+\.(css|js|svg|png|webp|woff2)")  # what the server serves


def page(**kw) -> str:
    return marketing.render(csrf=CSRF, nonce=NONCE, **kw)


def text(doc: str) -> str:
    """Visible-ish text: tags out, entities decoded, whitespace folded."""
    doc = re.sub(r"<!--.*?-->", " ", doc, flags=re.S)
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", doc)))


def forms(doc: str) -> list[str]:
    return re.findall(r"<form\b.*?</form>", doc, flags=re.S)


@pytest.fixture(scope="module")
def home() -> str:
    return page()


@pytest.fixture(scope="module")
def priv() -> str:
    return privacy.render(nonce=NONCE, contact="hello@equanta.example", csrf_lasts="30 days")


# ---------------------------------------------------------------- both views render

def test_both_views_are_full_documents(home, priv):
    for doc in (home, priv):
        assert doc.startswith("<!doctype html>")
        assert '<html lang="en"' in doc and doc.rstrip().endswith("</html>")
        assert doc.count("<main") == 1 and '<main id="top"' in doc
        assert '<meta name="viewport"' in doc and "<title>" in doc and '<meta name="description"' in doc
    assert "<h1" in home and HERO_B[0] in text(home)
    assert "<title>Privacy · Equanta</title>" in priv


def test_disclaimer_verbatim(home, priv):
    # in the footer and once near the verdicts; the footer of /privacy too
    assert home.count(htmllib.escape(DISCLAIMER)) >= 2
    assert DISCLAIMER in text(home) and DISCLAIMER in text(priv)
    assert STATEMENT in text(home) and STATEMENT in text(priv)
    assert "not affiliated with Equanta" in text(home)


def test_mock_labels_tidied():
    # the mocks no longer say "Display only"; they use the app's own labels, with a plain gloss after
    doc = marketing.render(csrf="x", nonce="n")
    assert "Display only" not in doc
    assert "Debt safety (loan cover)" in doc and "Earnings cushion (room to fall)" in doc


def test_the_third_step_picture_matches_its_text(home):
    # "Ask Claude to research a listing. Every finding it saves comes with a source link." -> findings, each with a source
    sec = section(page(screening=False), "where")
    step = re.search(r'<li class="mo-pc__step"><h3>Dig deeper.*?</figure>', sec, flags=re.S).group(0)
    t = text(step)
    assert "Research on Sample Co B" in t and t.count("Source:") == 2
    assert "equanta login" not in t and "Terminal" not in t and "Connect your Mac" not in t


# ---------------------------------------------------------------- the form contract (brief section 7)

def test_form_contract(home):
    fs = forms(home)
    assert len(fs) == 2  # the hero and the close
    for f in fs:
        assert re.search(r'<form\b[^>]*\bmethod="post"', f)
        assert re.search(r'<form\b[^>]*\baction="/early-access"', f)
        assert f'<input type="hidden" name="csrf" value="{CSRF}">' in f
        email = re.search(r'<input\b[^>]*\bname="email"[^>]*>', f).group(0)
        assert 'type="email"' in email and 'autocomplete="email"' in email
        eid = re.search(r'id="([^"]+)"', email).group(1)
        assert re.search(rf'<label\b[^>]*for="{eid}"[^>]*>Email</label>', f)  # a label you can see
        # the honeypot: named company, out of the tab order, no autofill, in an aria-hidden wrapper
        hp = re.search(r'<div class="access__hp" aria-hidden="true">(.*?)</div>', f, flags=re.S).group(1)
        company = re.search(r'<input\b[^>]*\bname="company"[^>]*>', hp).group(0)
        assert 'tabindex="-1"' in company and 'autocomplete="off"' in company
        assert f"{marketing.ACTION}</button>" in f and marketing.ACTION == "Request early access"
        assert 'href="/privacy"' in f
    ids = re.findall(r'\bid="([^"]+)"', home)
    assert len(ids) == len(set(ids)), "every id on the page is unique"


def test_honeypot_hidden_by_a_class_not_inline_style(home):
    css = (STATIC / "mk-site.css").read_text()
    assert re.search(r"\.access__hp\s*\{[^}]*left:\s*-10000px", css)


def test_done_state_replaces_both_forms(home):
    done = page(state="done", error="ignored")
    assert forms(done) == []
    assert 'name="email"' not in done and 'name="company"' not in done
    t = text(done)
    assert t.count("You're on the list.") == 2
    assert "ignored" not in t  # no error, and no email echoed back
    assert 'role="status"' in done


def test_unknown_state_is_the_default(home):
    assert page(state="weird") == home


def test_error_shown_under_each_email_field_and_escaped():
    bad = page(error='Bad <b>"email"</b> & more')
    assert '<b>"email"' not in bad
    assert bad.count("Bad &lt;b&gt;&quot;email&quot;&lt;/b&gt; &amp; more") == 2
    for f in forms(bad):
        email = re.search(r'<input\b[^>]*\bname="email"[^>]*>', f).group(0)
        assert 'aria-invalid="true"' in email
        eid = re.search(r'id="([^"]+)"', email).group(1)
        assert f'{eid}-error' in email  # aria-describedby names the error line
        assert re.search(rf'id="{eid}-error"[^>]*>Bad &lt;b&gt;', f)
    assert 'aria-invalid' not in page()


def test_csrf_and_nonce_are_escaped():
    doc = marketing.render(csrf='"><script>x</script>', nonce='"><x')
    assert "<script>x</script>" not in doc and '"><x' not in doc
    assert "&quot;&gt;&lt;script&gt;" in doc


# ---------------------------------------------------------------- the strict CSP

@pytest.mark.parametrize("which", ["home", "priv"])
def test_nothing_inline_but_nonced_scripts(which, home, priv):
    doc = home if which == "home" else priv
    assert not re.search(r"\sstyle\s*=", doc), "no inline style attributes"
    assert "<style" not in doc
    assert not re.search(r"\son[a-z]+\s*=", doc), "no inline event handlers"
    scripts = re.findall(r"<script\b[^>]*>", doc)
    assert scripts
    for tag in scripts:
        assert f'nonce="{NONCE}"' in tag
        src = re.search(r'src="([^"]+)"', tag)
        if src:
            assert src.group(1).startswith("/static/mk-")


@pytest.mark.parametrize("which", ["home", "priv"])
def test_no_external_urls(which, home, priv):
    doc = home if which == "home" else priv
    for attr, url in re.findall(r'\b(href|src|action|content)="([^"]*)"', doc):
        if attr == "content" and not url.startswith(("http", "//")):
            continue
        assert not url.startswith(("http:", "https:", "//", "data:")), (attr, url)
        if attr in ("href", "src", "action"):
            assert url.startswith(("/", "#", "mailto:")), (attr, url)


@pytest.mark.parametrize("which", ["home", "priv"])
def test_no_internal_names(which, home, priv):
    doc = home if which == "home" else priv
    for word in ("/equanta", ".reports", "CLAUDE.md", "Chairman", "BOARD", "worktree", "localhost"):
        assert word not in doc, word


def test_static_files_exist_and_match_the_served_pattern(home, priv):
    for doc in (home, priv):
        for name in re.findall(r'/static/([^"#?]+)', doc):
            assert (STATIC / name).is_file(), name
            assert name == "favicon.svg" or MK_NAME.fullmatch(name), name
    for path in STATIC.glob("mk-*"):
        assert MK_NAME.fullmatch(path.name), path.name


def test_module_imports_stay_in_the_static_folder():
    for path in STATIC.glob("mk-*.js"):
        js = path.read_text()
        for spec in re.findall(r"""(?:import\s[^'"]*|import\()\s*['"]([^'"]+)['"]""", js):
            assert spec.startswith("./mk-"), (path.name, spec)
        # no network: the only URL is the SVG namespace name, which is never fetched
        urls = set(re.findall(r"https?://[^\s'\"`)]+", js)) - {"http://www.w3.org/2000/svg"}
        assert not urls, (path.name, urls)


# ---------------------------------------------------------------- /privacy

def test_privacy_contact_is_an_escaped_mailto():
    doc = privacy.render(nonce=NONCE, contact='a"b<c>@x.example')
    assert 'a"b<c>' not in doc
    assert "a&quot;b&lt;c&gt;@x.example" in doc
    href = re.search(r'href="(mailto:[^"]*)"', doc).group(1)
    assert "<" not in href and '"' not in href
    assert "and we'll remove your address" in text(doc)


def test_privacy_says_a_hand_removal_keeps_only_a_scrambled_code():
    doc = text(privacy.render(nonce=NONCE, contact="me@x.example"))
    assert ("and we'll remove your address. We keep only a scrambled code, as when you unsubscribe, "
            "so you won't be added back.") in doc
    assert "and we'll remove your address" not in text(privacy.render(nonce=NONCE, contact=""))  # no contact, no line


def test_privacy_contact_cannot_add_mail_headers():
    doc = privacy.render(nonce=NONCE, contact="me@x.example?bcc=you@y.example")
    href = re.search(r'href="(mailto:[^"]*)"', doc).group(1)
    assert "?" not in href and "&" not in htmllib.unescape(href)


def test_privacy_without_contact_leaves_the_line_out():
    doc = privacy.render(nonce=NONCE, contact="  ")
    assert "mailto:" not in doc and "Removing your email" not in doc
    assert "What this form collects" in doc


def test_privacy_says_what_the_ip_limiter_does(priv):
    t = text(priv)
    assert "don't store" not in t and "do not store" not in t
    assert "IP address" in t and "hashed" in t and "in memory" in t
    assert "never writes it to our database" in t
    assert "hosting provider may keep its own request logs" in t


def test_privacy_has_a_cookies_section(priv):
    assert "<h2>Cookies</h2>" in priv
    t = text(priv)
    assert "__Host-eq_csrf" in t  # the cookie site.py sets (cookie_name("csrf") on a live site)
    # most pages with a form set it; the unsubscribe page has a form but sets none (pinned in test_web_unsubscribe)
    assert "Most pages on this site that have a form, and its short error pages, set one cookie" in t
    assert "The unsubscribe page and this page set no cookies." in t  # /privacy itself (pinned in test_web_early_access)
    assert "random value" in t and "no personal data" in t
    assert "no advertising or tracking cookies" in t


def test_privacy_cookie_and_ip_times_match_the_settings(priv):
    # the page words these as days and an hour; if the settings change, update the page
    t = text(priv)
    assert DEFAULT.site.cookie_max_age_seconds == 30 * 24 * 3600 and "30 days" in t
    assert DEFAULT.site.early_access_window_seconds == 3600 and "about an hour" in t


def test_privacy_makes_no_promise_that_is_not_built(priv):
    t = text(priv)
    assert "Every email from us says how to stop them" not in t
    assert "We haven't sent any emails yet" in t and "simple way to stop them" not in t
    assert "email provider" not in t
    assert "hosting and database providers" in t
    assert "We never sell your email." in t
    assert "or share" not in t  # the page shares the address with its hosting and database providers


def test_privacy_says_exactly_how_unsubscribing_works(priv):
    t = text(priv)
    assert ("Every email we send will have an unsubscribe link and a one-click unsubscribe header. "
            "The link asks you to confirm once; the one-click header removes your address at once. "
            "Either way works with no sign-in needed.") in t
    assert ("When you unsubscribe, we delete your email address. We keep only a scrambled code made from it, "
            "which can't be turned back into your address without our secret key, so nobody can add you back "
            "and we never email you again.") in t
    assert "Copies the owner already downloaded as a CSV export aren't touched by the link." in t


def test_the_data_section_claims_site_screening_only_when_the_site_has_a_reader():
    on, off = text(page()), text(page(screening=False))
    assert "that tab's text goes to your Equanta site" in on and "through Anthropic's API" in on
    assert "isn't switched on" not in off and "no page text goes" not in off
    assert "Claude reads that page under your own Claude account" in off
    assert "through Anthropic" not in off and "tab's text goes" not in off
    assert "Click Screen this page in Chrome once the Equanta extension is added." in on
    assert "Click Screen this page in Chrome" not in off


def test_when_off_the_page_shows_no_extension_popup_and_no_chrome_promise():
    on, off_html = page(), page(screening=False)
    off = text(off_html)
    assert "popup__btn" in on and "after screening Sample Co B" in on
    assert "popup__btn" not in off_html and "extension popup" not in off_html  # no picture of it working
    assert marketing.REQUIRES_ON in text(on)
    assert "Works in Chrome" not in off and "in testing" not in off
    assert 'aria-label="Equanta connector: adding a listing from Claude on your Mac"' in off_html


@pytest.mark.parametrize("screening", [True, False])
def test_the_public_page_never_names_the_internal_skill(screening):
    assert "/equanta" not in page(screening=screening)


def test_the_default_page_is_the_screening_on_page():
    assert page() == page(screening=True)


def test_privacy_keeps_the_removal_and_screening_sections(priv):
    assert "Removing your email" in priv and "Screening only" in priv


# ---------------------------------------------------------------- the sample figures match the product

@pytest.fixture(scope="module")
def results():
    return {r.listing.name: r for r in score_all(read_listings(FIXTURE), DEFAULT)}


def test_plumbing_figures_match_the_pipeline(results, home):
    r = results["Sample Co B - Residential Plumbing"]
    m = r.metrics
    shown = text(home)
    assert f"${m.manager_salary:,.0f}" == "$72,000"
    assert f"${m.cash_flow_for_debt:,.0f}" == "$88,000"
    assert f"${m.total_debt_service:,.0f}" == "$57,089"
    assert f"{m.dscr:.2f}" == "1.54"
    assert f"${m.breakeven_sde:,.0f}" == "$143,361"
    assert f"{m.sde_cushion:.0%}" == "10%"
    assert f"{m.annual_rate:.2%}" == "10.00%"
    assert f"${r.listing.sde - m.breakeven_sde:,.0f}" == "$16,639"
    assert whole(r.total) == "71"
    full = sum(p.points for p in factor_parts(r.listing, r.total, DEFAULT))
    assert whole(full) == "57"
    for figure in ("$72,000", "$88,000", "$57,089", "1.54", "$143,361", "10%", "10.00%", "$16,639", "On paper 71", "Full picture 57"):
        assert figure in shown, figure


def test_gift_shop_figures_match_the_pipeline(results, home):
    r = results["Sample Co G - Gift Shop"]
    assert r.capped and f"{r.total:.1f}" == "50.0" and f"{r.raw_total:.1f}" == "90.0"
    assert "<b>45</b>" in home and "50*" in home and "90 before the cap" in home
    # the sample says it plain-words first and names only the score that is capped here; the rest is the real flag
    shown = (r.flags[0].replace("multiple and DSCR", "the price multiple and loan cover (DSCR)")
             .replace("SDE is", "The owner's earnings (SDE) are"))  # the flag keeps the app's own "scores capped at 50"
    assert shown in text(home)
    # the margin flag shows once on the page (the prose above it says it in plain words)
    assert text(home).count("are 57% of revenue (over 50%; default limit)") == 1
    assert "scores capped at 50" in text(home) and "On paper capped at 50" not in text(home)
    assert "Here Equanta caps the scores at 50" in text(home) and "holds the On paper score" not in text(home)


# ---- footer: the big name must never overrun the links under it
def _css_rules(css: str):
    """(selector, declarations) for every plain rule, with @media blocks flattened."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)
            if not m.group(1).strip().startswith("@")]


def test_footer_grows_to_fit_and_is_never_a_fixed_screen_height():
    rules = _css_rules((STATIC / "mk-site.css").read_text())
    fixed = re.compile(r"(?<![-\w])height:\s*calc\([^;]*\d(?:vh|svh|lvh)")
    for sel, decl in rules:
        if "footer.closing" in sel and "closing--plain" not in sel:
            assert not fixed.search(decl), f"a fixed screen height cuts the footer: {sel}"
    # one screen is only a minimum, at every width: the desktop rule must exist too
    css = (STATIC / "mk-site.css").read_text()
    assert re.search(r"@media \(min-width: 1280px\)\s*\{[^@]*footer\.closing\s*\{[^}]*min-height:", css)


def test_footer_word_is_capped_by_height_as_well_as_width():
    rules = dict(_css_rules((STATIC / "mk-site.css").read_text()))
    decl = rules[".closing__word"]
    assert re.search(r"font-size:\s*min\([^;]*31cqi[^;]*svh", decl)


def test_plain_footer_override_is_not_beaten_by_the_base_rule():
    # `footer.closing` (0,1,1) beats `.closing--plain` (0,1,0), so the override needs the tag name
    rules = _css_rules((STATIC / "mk-site.css").read_text())
    plain = [s for s, d in rules if "closing--plain" in s and "height" in d]
    assert plain and all(s.startswith("footer.") for s in plain)


def test_privacy_text_section_is_not_a_fixed_screen_height():
    # `main > section` is one screen tall; long text in it would spill over the footer
    rules = _css_rules((STATIC / "mk-site.css").read_text())
    assert any("doc__page" in s and re.search(r"(?<![-\w])height:\s*auto", d) for s, d in rules)


# ---------------------------------------------------------------- the final landing copy (Direction A, merged)

def whole(x: float) -> str:
    """Round half up to a whole number, as the page does."""
    return str(int(Decimal(str(round(x, 6))).quantize(Decimal(1), rounding=ROUND_HALF_UP)))


def section(doc: str, key: str) -> str:
    return re.search(rf'<section[^>]*id="{key}".*?</section>', doc, flags=re.S).group(0)


def test_head_text_is_hero_b(home):
    desc = ("Equanta scores and ranks the businesses for sale you save, checks the price and the loan, and writes a memo "
            "of questions for the seller. Screening only, not financial advice.")
    og_desc = "A ranked shortlist and a memo of questions for every listing you save. Early-access requests are open."
    title = "Check whether a listing's earnings cover the loan, before you call the broker"
    assert f"<title>Equanta · {htmllib.escape(title)}</title>" in home
    assert marketing.TITLE == f"Equanta · {title}" and marketing.OG_TITLE == title
    assert marketing.DESCRIPTION == desc and marketing.OG_DESCRIPTION == og_desc
    # the link-preview tags (og and twitter) are filled in from these same words by seo.decorate
    served = seo.decorate(home, "https://example.test", "/")
    heads = {k: htmllib.unescape(v) for k, v in re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', served)}
    assert heads["description"] == desc
    assert heads["og:title"] == heads["twitter:title"] == title
    assert heads["og:description"] == heads["twitter:description"] == og_desc


def test_hero_a_head_uses_its_own_headline():
    doc = page(hero="a")
    title = "Screen businesses for sale like a private-equity buyer"
    assert f"<title>Equanta · {htmllib.escape(title)}</title>" in doc
    served = seo.decorate(doc, "https://example.test", "/")
    heads = {k: htmllib.unescape(v) for k, v in re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', served)}
    assert heads["og:title"] == heads["twitter:title"] == title


def test_front_page_never_says_no_seller_pays_us(home):
    assert "no seller pays us" not in home.lower()
    assert "no seller pays us" not in page(screening=False).lower()


def test_hero_setting_is_one_constant_and_b_is_the_default(home):
    assert marketing.HERO == "b" and set(marketing.HEROES) == {"a", "b"}
    assert page() == page(hero="b") == page(hero="") == page(hero="nonsense")
    assert page(hero="a") != page()


@pytest.mark.parametrize("which,words", [("a", HERO_A), ("b", HERO_B)])
@pytest.mark.parametrize("screening", [True, False])
def test_both_heroes_render_in_full(which, words, screening):
    doc = page(hero=which, screening=screening)
    hero = text(section(doc, "hero"))
    h1, lead = words
    assert doc.count("<h1") == 1
    assert text(re.search(r'<h1 id="hero-h">(.*?)</h1>', doc).group(1)).strip() == h1  # exactly v3's words
    assert lead in hero
    for line in ("Early access · For people buying a small business", marketing.ACTION,
                 "Early-access and launch emails only, with an unsubscribe link in every email. Privacy",
                 "See a sample memo (a made-up business, no email needed)"):
        assert line in hero, line
    assert 'placeholder="Your email address"' in doc
    assert '<a class="link" href="/sample">See a sample memo</a>' in section(doc, "hero")
    assert len(forms(doc)) == 2
    # the heroes differ only in their headline, lead and title; every section after the hero is the same
    after = lambda d: d[d.index('id="where"'):]
    assert after(doc) == after(page(hero="b", screening=screening))


def test_the_line_under_the_button_is_exact_in_both_forms():
    line = "Screening only, not financial advice. Today it needs a Mac and your own Claude account."
    assert marketing.REQUIRES_OFF == line
    off = page(screening=False)
    for f in forms(off):
        assert f'<p class="access__line">{line}</p>' in f
        # right under the button: after the field row, before the privacy note
        assert f.index('class="access__row"') < f.index("access__line") < f.index("access__note")
    assert text(off).count(line) == 2  # hero and close
    on = page(screening=True)
    assert text(on).count(marketing.REQUIRES_ON) == 2
    assert marketing.REQUIRES_ON == "Screening only, not financial advice. Works in Chrome or through Claude on your Mac."
    assert "Today it needs a Mac" not in text(on)


def test_the_hero_leads_are_short_for_phones():
    assert len(HERO_A[1].split()) <= 36 and len(HERO_B[1].split()) <= 36  # still short; the words are exact
    assert marketing.HEROES["a"][1] == HERO_A[1] and marketing.HEROES["b"][1].format(cut="20%") == HERO_B[1]
    assert marketing.HEROES["a"][0] == HERO_A[0] and marketing.HEROES["b"][0] == HERO_B[0]


def test_hero_b_twenty_percent_comes_from_the_settings():
    # the "20% lower" in hero B's lead and in the lender picture is the configured cut nearest the page's choice
    fig = marketing.figures(DEFAULT)
    assert fig.cut == "20%" and DEFAULT.stress.what_if_cut in DEFAULT.stress.haircuts


def test_the_hero_drops_the_lines_v3_cut():
    hero = text(section(page(screening=False), "hero"))
    for gone in ("works for you", "never the seller", "See how the score works", "Every number is checked",
                 "Runs through the Claude AI assistant"):
        assert gone not in hero, gone


def test_no_acronyms_in_the_hero_or_the_nav(home):
    # plain words up top: no SBA, SDE, DSCR or loan-product names in the hero or the nav
    nav = re.search(r"<header.*?</header>", home, flags=re.S).group(0)
    block = text(section(home, "hero") + nav)
    for word in ("SBA", "SDE", "DSCR", "7(a)", "EBITDA"):
        assert word not in block, word


def test_jargon_comes_after_a_plain_phrase(home):
    t = text(home)
    for term, gloss in (("SDE", "owner's yearly earnings ("), ("DSCR", "the payments ("),
                        ("SBA", "government-backed small-business loans (")):
        first = t.index(term)
        assert t[:first].endswith(gloss), (term, t[max(0, first - 50):first])


def test_claims_the_critics_ruled_out_are_gone(home):
    t = text(home)
    for gone in ("takes home", "Most listings fall apart", "similar businesses", "worst-case", "worst case",
                 "you can change it", "never sell or share", "second opinion",
                 "Spend your weekends", "Listing screener", "Is the price fair", "Can it pay the loan",
                 "real quotes are often lower", "Break-even SDE"):
        assert gone not in t, gone
    # no price promise, and no talk of the price not being set
    assert "before we charge" not in t and "we'll tell you" not in t.lower()
    assert "No price yet" not in t and "price isn't set yet" not in t


@pytest.mark.parametrize("which", ["a", "b"])
@pytest.mark.parametrize("screening", [True, False])
def test_words_v3_keeps_off_the_page(which, screening):
    t = text(page(hero=which, screening=screening))
    low = t.lower()
    for gone in ("works for you", "best first", "no price yet", "every number is checked", "second opinion",
                 "most buyers", "institutional", "automatic", "alerts you", "not a lender's rule",
                 "join the early-access list", "is this business worth a call", "the listing broker is often paid"):
        assert gone not in low, gone
    assert not re.search(r"\bbest\b", low) and not re.search(r"\bfree\b", low)
    assert "see how the score works" not in low and "no black box" not in low


def test_the_lender_section_is_the_lenders_first_question(home):
    t = text(section(home, "lender"))
    assert "The listing says one thing. The lender will see another." in t
    assert "A listing can look great until someone has to run it and a loan has to be paid." in t
    assert ("This made-up plumbing business lists $160,000 a year in the owner's yearly earnings (SDE). Listings often "
            "call it \"Cash Flow\". It's the seller's figure, before tax and before any loan payment.") in t
    assert "Equanta takes off a manager's pay to run it ($72,000, assumed), then takes out the yearly loan payments: 20% down, 10 years, 10.00% interest." in t
    assert "What's left covers the payments 1.54 times, or $1.54 for every $1 due." in t
    assert ("Now say the real earnings turn out 20% lower than listed. The business no longer covers its loan: 0.98 times. "
            "Equanta shows you this what-if before you sign an NDA. Your accountant checks the real books.") in t
    assert ("If the seller finances part of the price, Equanta counts that note too, and shows the bank's cover on its own "
            "while the note is on standby.") in t
    assert ("The 10.00% is today's prime rate plus the highest spread allowed on this size of variable-rate, "
            "government-backed small-business loans (SBA 7(a)). Your lender's quote may differ. Below 1.25 times, Equanta "
            "raises a red flag. Many lenders look for 1.25 or more. Not affiliated with the SBA.") in t
    assert "Made-up example. Screening only, not financial advice." in t
    # the picture: the four-line number line, then one end row from haircut_table
    assert "Owner's yearly earnings (SDE), as listed" in t and "If earnings are 20% lower 0.98×" in t
    assert "not cash in your pocket" not in t and "add-backs" not in t and "not a lender's rule" not in t


def test_the_what_if_row_is_the_real_haircut_table(results):
    # the 1.54 and the 0.98 on the page are what the memo's own table prints
    from equanta.haircut import haircut_table
    r = results["Sample Co B - Residential Plumbing"]
    rows = {row.cut: row for row in haircut_table(r, DEFAULT).rows}
    assert f"{rows[0.0].dscr:.2f}" == "1.54" and f"{rows[0.2].dscr:.2f}" == "0.98"
    assert rows[0.2].dscr < 1  # "the business no longer covers its loan" stays true
    fig = marketing.figures(DEFAULT)
    assert (fig.dscr, fig.cut_dscr, fig.cut) == ("1.54", "0.98", "20%")
    assert f'<span class="numline__v">{fig.cut_dscr}×</span>' in page()


def test_the_page_follows_the_settings_it_is_given():
    # change the settings and the page's words and figures move with them (nothing is typed into the page)
    from dataclasses import replace
    other = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.30, dscr_threshold=1.35),
                    stress=replace(DEFAULT.stress, haircuts=(0.10, 0.25, 0.40), concern_below=0.2),
                    verdict=replace(DEFAULT.verdict, move_at=80, call_at=65, watch_at=50))
    t = text(page(cfg=other))
    assert "30% down" in t and "Below 1.35 times" in t and "a cushion under 20%" in t
    assert "80 or more, no missing or doubtful numbers" in t and "65 or more, no missing or doubtful numbers. Promising" in t and "50 or more. Mixed" in t
    assert "10, 25 or 40% lower" in t and "If earnings are 25% lower" in t  # nearest the page's 20%
    assert "20% down" not in t


def test_the_memo_section_is_v3(home):
    t = text(section(home, "verdicts"))
    assert "A verdict and a one-page memo for every listing." in t
    assert ("Every listing you save gets the same fast first pass, on its own numbers: price against earnings, whether "
            "the loan is covered, earnings that look too high, and what to ask for before you sign an NDA. You decide "
            "what earns a call.") in t
    assert ("This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, "
            "we flag anything over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 "
            "and shows the 90 it would have had. First thing to ask the seller for: the tax returns.") in t
    assert "Every listing also gets one plain label" not in t and "Earnings that look too high get flagged." not in t
    assert "(business only; lenders also look at you)" not in t
    for line in ("Strong on paper. 75 or more, no missing or doubtful numbers, and the listing's stated earnings cover the loan at least 1.25 times.",
                 "Worth a call. 60 or more, no missing or doubtful numbers. Promising, with a few things to check first.",
                 "Keep watching. 45 or more. Mixed. Wait for more facts or a lower price.",
                 "Likely a pass. Weak numbers or serious red flags."):
        assert line in t, line
    assert "Labels sort listings. They don't tell you to buy. The cut-offs are our defaults." in t
    assert "Rate most of a saved listing's buyer factors and it can reach \"Strong on paper\"." in t
    assert "See the full sample memo (a made-up listing, no sign-up needed)" in t
    assert t.index("Labels sort listings") < t.index("Rate most of a saved") < t.index(DISCLAIMER)
    assert DISCLAIMER in t


def test_sections_run_in_the_final_order(home):
    ids = re.findall(r'<section[^>]*\bid="([^"]+)"', home)
    assert ids == ["hero", "where", "lender", "break-even", "verdicts", "math", "data", "faq"]
    # the small band sits between the memo and the score, and the closing band is last, in the footer
    assert home.index('id="verdicts"') < home.index('id="cta"') < home.index('id="math"')
    assert home.index('id="faq"') < home.index('id="access"') < home.index("</footer>")


def test_no_what_equanta_cant_do_section(home):
    # the page sells what the product does: no limits section, nav word or link to it
    assert "What Equanta can't do" not in home and "What it can't do" not in home
    assert 'id="limits' not in home and "#limits" not in home and 'class="limits' not in home
    for served in (home, page(screening=False)):
        assert "can't do" not in text(served)
    # the limits v3 keeps for honesty are in the questions only
    assert "It can't see the real books." in text(section(home, "faq"))


def test_the_score_section_shows_the_proof_and_the_formulas(home):
    t = text(section(home, "math"))
    assert "Check our work. Every point is shown." in t and "No black box" not in t
    assert ("Read a finished memo first. The sample memo shows every figure with the formula behind it, so you can rebuild it "
            "in your own spreadsheet. No email needed.") in t
    assert '<a class="link" href="/sample">The sample memo</a>' in section(home, "math")
    assert ("Every number has its quote. A number Claude saves must appear in a quote it copied from the listing, or Equanta "
            "refuses it. That proves the number was copied right, not that the seller's number is true. A figure found outside the "
            "listing is shown as a labelled outside source. The \"earnings 20% lower\" test and your accountant are for that.") in t
    assert ("The bank rate is dated. It shows when prime was last checked (7.00%, 26 Nov 2026), and every memo repeats that "
            "date. The other assumptions are listed on the Settings page; sourced ones name the source, the rest are marked "
            "as assumptions.") in t
    assert "Every assumption is listed" not in t and "Every number is checked" not in t
    assert "multiple = price ÷ SDE" in t and "The main formulas" in t
    assert "DSCR = (SDE − manager's pay) ÷ (bank + seller-note payments)" in t
    assert "payment = L × r ÷ (1 − (1 + r)^−n)" in t
    assert ("scores a listing on its own numbers: price, cash return, whether earnings cover the loan, red flags and "
            "missing data. You see each part, its weight and the points it adds.") in t
    assert ("adds what matters if you won't run it yourself: how hands-off it is, how risky, whether sales will last, "
            "whether the claims hold up. These ratings come from Claude when you ask, each citing a source. They are "
            "judgement, not maths. Until you ask, each counts as a cautious 40.") in t
    assert "Scored against the sourced Plumbing median; without a benchmark the 2–6x default range applies." in t
    assert "before taxes and other costs (made-up example)" in t


def test_the_prime_date_on_the_page_is_the_settings_date(home):
    assert (str(DEFAULT.loan_rate.prime_checked), f"{DEFAULT.loan_rate.prime_rate:.2%}") == ("2026-11-26", "7.00%")
    assert "7.00%, 26 Nov 2026" in text(home)


def test_scores_on_the_marketing_page_are_whole_numbers(results, home):
    r = results["Sample Co B - Residential Plumbing"]
    full = sum(p.points for p in factor_parts(r.listing, r.total, DEFAULT))
    assert (whole(full), whole(r.total)) == ("57", "71")
    t = text(home)
    assert "Full picture 57, On paper 71" in home and "Why this score 57 and 71" in t
    for decimal_score in ("57.3", "71.2", "56.6", "47.1", "45.0", "50.0", "90.0", "40.8"):
        assert not re.search(r"(?<![\d.])" + re.escape(decimal_score) + r"(?!\d)", t), decimal_score  # 57.34 in the table is not the 57.3 headline
    # each ranked row in the hero window is its pipeline score, rounded half up
    for name in ("Sample Co C - Commercial Cleaning", "Sample Co A - HVAC Service", "Sample Co D - Neighborhood Cafe",
                 "Sample Co G - Gift Shop"):
        res = results[name]
        shown = whole(sum(p.points for p in factor_parts(res.listing, res.total, DEFAULT)))
        star = "*" if res.capped else ""
        assert f'<span class="ui-list__score">{shown}{star}</span>' in home, name


def test_table_points_are_the_pipeline_rounded_and_still_add_up(results, home):
    r = results["Sample Co B - Residential Plumbing"]
    paper = [(whole(p.score), whole(p.points)) for p in r.parts]
    cells = re.findall(r"<td>([^<]*)</td><td>([^<]*)</td><td>([^<]*)</td></tr>", section(home, "math"))
    assert [(c[1], c[2]) for c in cells[:5]] == paper
    assert sum(int(p) for _, p in paper) == int(whole(r.total))  # rounded points still add to the rounded total
    fparts = factor_parts(r.listing, r.total, DEFAULT)
    # the Full picture table shows points to two decimals so the rows add up to the total exactly
    full = [(whole(p.score), f"{p.points:.2f}") for p in fparts]
    assert [(c[1], c[2]) for c in cells[6:12]] == full
    assert sum(Decimal(p) for _, p in full) == Decimal(f"{sum(p.points for p in fparts):.2f}")
    assert f"<td>{sum(p.points for p in fparts):.2f}</td></tr></tfoot>" in section(home, "math")


def test_copy_numbers_come_from_the_settings():
    # the page words these as plain numbers; if config.toml changes, this fails and the page is updated
    d = DEFAULT
    assert d.assumptions.down_payment == 0.20 and d.assumptions.term_years == 10
    assert d.assumptions.dscr_threshold == 1.25
    assert (d.verdict.move_at, d.verdict.call_at, d.verdict.watch_at) == (75, 60, 45)
    assert d.scoring.sde_revenue_max == 0.50 and d.scoring.min_years == 3 and d.scoring.suspect_sde_cap == 50
    assert d.stress.concern_below == 0.15
    assert d.factors.unrated_score == 40
    assert (d.seller_note.annual_rate, d.seller_note.term_years, d.seller_note.standby_years) == (0.07, 7, 2)
    m = d.manager_salary
    assert (m.pct_of_revenue, m.min, m.max) == (0.08, 50000, 105770)
    assert d.loan_rate.prime_rate == 0.07 and str(d.loan_rate.prime_checked) == "2026-11-26"
    assert [(t.up_to, t.spread) for t in d.loan_rate.tiers] == [
        (50000, 0.065), (250000, 0.06), (350000, 0.045), (float("inf"), 0.03)]
    retail = d.industries.get("retail")
    assert retail is None or retail.sde_margin_typical is None  # the page says the gift shop has no benchmark


def test_the_closing_band_is_v3(home):
    t = text(home)
    close = text(re.search(r'<div class="closing__close".*?</form>', home, flags=re.S).group(0))
    assert "Have the memo written before you call the broker." in close
    assert "Early access is by request. Leave your email below." in close
    assert "Request early access." not in close.replace("Request early access Screening", "")  # the lead no longer repeats the button
    assert "The listing broker is often paid by the seller" not in t and "price isn't set" not in t
    assert marketing.REQUIRES_ON in close


def test_the_mid_page_band(home):
    band = re.search(r'<div class="cta on-blue" id="cta">.*?</div>\s*</div>', home, flags=re.S).group(0)
    assert text(band).strip() == ("Want a memo like this for the listings you're eyeing? Request early access "
                                  "Screening only, not financial advice.")
    # it goes to the hero's form, and works without JavaScript (a plain link, no button handler)
    assert '<a class="btn btn--primary" href="#access-hero" data-access-link>Request early access</a>' in band
    assert 'id="access-hero"' in home


def test_the_questions_section(home):
    sec = section(home, "faq")
    items = re.findall(r'<details class="faq__item"><summary>(.*?)</summary><p>(.*?)</p></details>', sec, flags=re.S)
    assert [htmllib.unescape(q) for q, _ in items] == [
        "I've never bought a business. Is this for me?",
        "Why not just use my own spreadsheet?",
        "Does Equanta find listings for me?",
        "Can I trust numbers an AI pulled off a page?",
        "The seller's numbers might be padded. What good is a score on them?",
        "Is this financial advice? Will a bank accept it?",
        "What do I need?",
    ]
    t = text(sec)
    for line in (
        "Yes. Equanta is built for first-time buyers. Every number comes with plain words for what it means and what to ask next.",
        "You can, and you should compare. The sample memo shows every figure with its formula, so check ours against yours.",
        "It reads the listing, not the seller's financial statements.",
        "No. Equanta doesn't search for listings. Save listings from the sites you already browse, and it scores and ranks the ones you save.",
        "That proves the number was copied right, not that the seller's number is true. A figure found outside the "
        "listing is shown as a labelled outside source. The maths is fixed code, not AI: "
        "the same saved numbers always give the same On paper score. Equanta reads the tab you're on when you click, so check anything "
        "important against the listing.",
        "It shows what happens if earnings come in 10, 20 or 30% lower, flags earnings that look too high, and lists what to verify. "
        "It can't see the real books. Your accountant can, and the memo tells you what to ask for.",
        "No. It is not financial advice, and a bank won't treat it as underwriting.",
    ):
        assert line in t, line
    # the site's own address comes from the settings, never from the code
    off = text(section(page(screening=False), "faq"))
    assert f"your ranked shortlist also lives on {urlparse(DEFAULT.site.base_url).hostname}." in off
    assert "A Mac and your own Claude account. You add listings by asking Claude" in off
    # the "can't see the page" line is true only without the extension (step 1's own words otherwise)
    assert "Equanta can't see the page itself, so check anything important against the listing." in off
    assert "can't see the page" not in t
    assert "<script" not in sec and "<details open" not in sec


def test_how_it_works_steps_and_data_section(home):
    t = text(section(page(screening=False), "where"))
    assert "Every listing you save, scored and ranked." in t
    assert ("Bring listings from the sites you already browse. Equanta scores each one on the same yardstick, so the highest "
            "scores sit on top and the weak ones sink, with the reason written next to them.") in t
    assert ("Save a listing by asking Claude. On your Mac, ask Claude to add the listing page you're reading. Claude copies "
            "out each number with the exact words it came from, and Equanta refuses any listing number that isn't in those words. Figures from outside the listing are labelled "
            "as outside sources.") in t
    assert ("See the highest scores on top. Every saved listing gets a score from 0 to 100 and a plain verdict, from "
            "\"Strong on paper\" to \"Likely a pass\". Track each one with your own status (new, contacted, under NDA, "
            "passed) and notes. Ask Claude to re-check a saved link, and Equanta records what changed: Price down, Price up "
            "or Changed. If the listing has come down, mark it No longer listed.") in t
    assert "Dig deeper when one looks good. Ask Claude to research a listing. Every finding it saves comes with a source link." in t
    assert "How it works" not in t and "Get a ranked shortlist." not in t and "Add a link again" not in t
    assert 'aria-label="Equanta connector: adding a listing from Claude on your Mac"' in section(page(screening=False), "where")
    d = text(section(home, "data"))
    assert "What happens to your data" in d and "Equanta uses eight numbers and facts from each listing" in d
    assert "Name, asking price, sales, owner's earnings (SDE)" in d


def test_mock_panels_show_the_apps_own_words(results, home):
    # a sample of the product should look like the product: the same labels and sentences it prints
    from equanta.stress import stress_sentence
    from equanta.web.views.listing import NO_FLAGS
    t = text(home)
    plumb, gift = results["Sample Co B - Residential Plumbing"], results["Sample Co G - Gift Shop"]
    assert t.count(stress_sentence(plumb.metrics, DEFAULT)) == 3  # hero peek, gauge card, glance row
    assert NO_FLAGS.split(". ")[0] + "." in t and "does not mean there are none" not in t
    assert "Check each one with the seller before going further." in t
    for p in plumb.parts:  # the part names the score table prints
        assert p.name in t, p.name
    assert "Why this score" in t and "Earnings cushion (room to fall)" in t
    assert "No warning signs in the margin, history or sale reason." in t and "No sources yet." in t
    assert gift.flags[1] in t  # "Only 2 years in business (under 3)"
    assert "Portfolio" in t and "Saved listings" not in t


def test_early_access_error_lines_use_the_final_microcopy():
    from equanta.web import site as site_mod
    assert site_mod.BAD_EMAIL == "That email address doesn't look right. Check it and try again."
    assert site_mod.EMAIL_BUSY == "Too many tries. Please wait a few minutes and try again."
    assert site_mod.EARLY_DOWN == "We couldn't save that just now. Please try again in a minute."


def test_nav_words_follow_the_section_order(home):
    nav = re.search(r'<nav class="nav__links".*?</nav>', home, flags=re.S).group(0)
    keys = [k for k in re.findall(r'href="#([a-z-]+)"', nav) if k != "access-hero"]
    ids = re.findall(r'<section[^>]*\bid="([^"]+)"', home)
    assert keys == ["where", "lender", "verdicts", "faq"]
    assert [ids.index(k) for k in keys] == sorted(ids.index(k) for k in keys)


def test_the_live_shortlist_stage_stays_one_screen_on_a_wide_desktop():
    # without flex: none the wide-desktop rule stretches the stage to the whole section, so it never pins
    css = (STATIC / "mk-site.css").read_text()
    assert re.search(r"@media \(min-width: 1024px\)\s*\{\s*main > section#where\.is-live > \.mo-pc__grid\s*\{\s*flex:\s*none;", css)


def test_the_new_parts_have_their_styles():
    css = (STATIC / "mk-site.css").read_text()
    for sel in (".access__line", ".hero__demo", ".hero--long h1", ".lender__steps", ".numline__row--key", ".cta", ".proof", ".faq__item"):
        assert sel in css, sel
    for gone in (".hero__statement", ".hero__for", ".hero__math"):
        assert not re.search(re.escape(gone) + r"(?![\w-])", css), gone
    doc = page(hero="b")
    assert 'class="hero hero--centred hero--long"' in doc and 'class="hero hero--centred"' in page(hero="a")


def test_strong_on_paper_wording_matches_the_verdict_rule():
    # the page says what verdict.py requires: a high score, no data issues or cap, cover at the lender's level
    # (and enough ratings). Red flags alone do not block it, so the page must not say "no red flags".
    from dataclasses import replace
    from equanta.verdict import MOVE, verdict
    assert "no missing or doubtful numbers" in text(page(screening=False))
    assert "Strong on paper. 75 or more, no red flags" not in text(page(screening=False))
    r = {x.listing.name: x for x in score_all(read_listings(FIXTURE), DEFAULT)}["Sample Co B - Residential Plumbing"]
    cfg = replace(DEFAULT, verdict=replace(DEFAULT.verdict, min_rated_to_rush=0))
    from equanta.models import ScorePart
    r.factors, r.parts = [], [ScorePart("score", "", DEFAULT.verdict.move_at + 1, 1.0)]  # one part worth 76 points
    assert not r.listing.issues and not r.capped and r.metrics.dscr >= DEFAULT.assumptions.dscr_threshold
    assert verdict(r, cfg).label == MOVE
    r.red_flags = ["a risk flag"]  # a red flag alone does not stop it
    assert verdict(r, cfg).label == MOVE
    r.listing.issues.append("asking_price: missing")  # a missing or doubtful number does
    assert verdict(r, cfg).label != MOVE
    r.listing.issues.clear()
    r.cap = DEFAULT.verdict.move_at - 1
    assert verdict(r, cfg).label != MOVE  # so does a capped (doubtful) score
    r.cap = None
    r.parts = [ScorePart("score", "", DEFAULT.verdict.move_at - 1, 1.0)]
    assert verdict(r, cfg).label != MOVE


def signed_in_page(**kw) -> str:
    from equanta.web.views.common import Chrome, reset_chrome, use_chrome
    token = use_chrome(Chrome(account="o@x.test", csrf=CSRF))
    try:
        return page(**kw)
    finally:
        reset_chrome(token)


def test_signed_in_the_early_access_form_gives_way_to_a_plain_line(home):
    doc = signed_in_page()
    assert 'action="/early-access"' not in doc and "data-access>" not in doc and 'name="email"' not in doc
    assert doc.count(marketing.SIGNED_IN_LINE) == 2  # the hero and the close each say it
    assert 'action="/early-access"' in home and marketing.SIGNED_IN_LINE not in home  # signed out is unchanged


def test_signed_in_the_nav_and_the_example_bar_say_dashboard():
    doc = signed_in_page()
    nav = re.search(r'<nav class="nav__links".*?</nav>', doc, flags=re.S).group(0)
    assert re.findall(r'<a class="nav__link" href="[^"]+">([^<]+)</a>', nav) == ["Dashboard", "Portfolio", "Settings"]
    assert "<span>Home</span>" not in doc and "<span>Dashboard</span>" in doc  # the mock bars follow the app's words


def test_hero_window_shows_what_the_code_computes(results, home):
    # every score, verdict and line in the hero window, the popup and the diagram is the real result for the sample
    from equanta.glance import glance
    from equanta.verdict import verdict
    from equanta.web.views.sample import whole
    results = {k: copy.copy(r) for k, r in results.items()}  # the shared results stay as they were
    for r in results.values():
        r.factors = factor_parts(r.listing, r.total, DEFAULT)  # unrated factors count as cautious, as in the app
    plumb = results["Sample Co B - Residential Plumbing"]
    v = verdict(plumb, DEFAULT)
    favour, _ = glance(plumb, DEFAULT)
    paper, full = whole(plumb.total), whole(plumb.full_total)
    assert (paper, full, v.label) == ("71", "57", "Keep watching")  # the honest verdict for this sample
    win = text(section(home, "hero"))
    assert f"Full picture {full}, On paper {paper}" in section(home, "hero") and v.label in win  # the label reads it aloud
    assert v.reason in win and favour[0].text in win
    assert f"On paper {paper} · Full picture {full}" in text(home) and f"Score {full}" in text(home)
    # the ranked rows: Full picture order, each with its own score and verdict
    rows = re.findall(r'<span class="ui-list__n">(\d)</span><span class="ui-list__name">([^<]+)<span class="ui-chip[^>]*>([^<]+)</span></span>'
                      r'<span class="ui-list__score">([^<]+)</span>', home)
    order = sorted(results.values(), key=lambda r: (r.has_data_issues, -r.full_total, -r.total))
    assert len(rows) == 5
    for (n, name, label, score), res in zip(rows, order):
        assert name == res.listing.name and label == verdict(res, DEFAULT).label, name
        assert score == whole(res.full_total) + ("*" if res.capped else ""), name
    # the old wording is gone: the real no-flags wording is used
    assert "No risk flags from the listing" not in home
    # the gift shop memo card: capped scores and the uncapped total
    gift = results["Sample Co G - Gift Shop"]
    card = text(section(home, "verdicts"))
    assert f"{whole(gift.full_total)} Full picture" in card and f"{whole(gift.total)}* On paper" in card
    assert f"{whole(gift.raw_total)} before the cap" in card
    assert f"{len(gift.shown_flags)} flags" in card


def test_the_sample_link_stays_under_the_form_at_every_width():
    # on wide screens it used to sit beside the form, which made the form look off-centre
    css = (STATIC / "mk-site.css").read_text()
    assert not re.search(r"\.hero__demo\s*\{[^}]*grid-column", css)
    assert not re.search(r"\.hero__form\s*\{[^}]*grid-template-columns", css)


def test_score_tables_are_built_from_the_computed_sample(results, home):
    # the "check our work" tables, their footers and aria-labels are the pipeline's numbers
    from equanta.web.views.sample import whole
    r = copy.copy(results["Sample Co B - Residential Plumbing"])
    r.factors = factor_parts(r.listing, r.total, DEFAULT)
    math = section(home, "math")
    t = text(math)
    price = r.parts[0]
    assert f"{price.raw} ({price.note})" in t and "industry median 2.24x" in t  # plumbing's is a BizBuySell median
    assert "Scored against the sourced Plumbing median; without a benchmark the 2–6x default range applies." in t
    assert f'aria-label="Why this score, On paper: {whole(r.total)} from five parts"' in math
    assert f'aria-label="Why this score, Full picture: {whole(r.full_total)} from On paper and five buyer factors"' in math
    assert f"<th scope=\"row\">On paper</th><td></td><td></td><td>{whole(r.total)}</td></tr></tfoot>" in math
    assert f"<td>{r.full_total:.2f}</td></tr></tfoot>" in math
    assert [(p.raw) for p in r.parts[3:]] == ["0 flags", "8/8 fields"]
    assert "0 flags" in t and "8/8 fields" in t


def test_the_hero_chips_use_the_verdict_class(home):
    from equanta.web.views.common import verdict_key
    for label in ("Keep watching", "Likely a pass"):
        assert f'ui-chip ui-chip--{verdict_key(label)}">{label}<' in home


def test_the_price_sentence_follows_the_samples_industry_benchmark():
    from dataclasses import replace
    # plumbing has a benchmark: the sentence names it and its basis (median or average)
    t = text(section(page(), "math"))
    assert "Scored against the sourced Plumbing median; without a benchmark" in t
    assert "Where we have a sourced industry benchmark" not in t
    plumbing = DEFAULT.industries["plumbing"]
    avg = replace(DEFAULT, industries={**DEFAULT.industries, "plumbing": replace(plumbing, multiple_basis="average")})
    assert "Scored against the sourced Plumbing average;" in text(section(page(cfg=avg), "math"))
    # no benchmark for the sample's industry: only the default range is claimed
    bare = {k: v for k, v in DEFAULT.industries.items() if k != "plumbing"}
    t = text(section(page(cfg=replace(DEFAULT, industries=bare)), "math"))
    assert "No sourced benchmark for Plumbing, so the 2–6x default range applies." in t
    assert "Scored against the sourced" not in t


def test_what_if_cut_is_read_from_the_settings():
    from dataclasses import replace
    assert not hasattr(marketing, "WHAT_IF_CUT")
    other = replace(DEFAULT, stress=replace(DEFAULT.stress, haircuts=(0.10, 0.25, 0.40), what_if_cut=0.40))
    assert marketing.figures(other).cut == "40%"
    assert "If earnings are 40% lower" in text(page(cfg=other))


# --- layout fixes from the screenshot review (the rules, since a test cannot look at pixels) ---

def _mk_css() -> str:
    return (STATIC / "mk-site.css").read_text(encoding="utf-8")


def test_the_hero_window_ends_on_a_clean_edge_at_every_width_from_a_tablet_up():
    css = _mk_css()
    block = re.search(r"@media \(min-width: 640px\) \{\s*main > \.hero \{([^}]*)\}(.*?)\n\}", css, flags=re.S)
    assert block, "the hero's natural-height rule must apply from 640px up, not only on short screens"
    assert "height: auto" in block.group(1) and "padding-bottom: 0" in block.group(1)
    assert "mask-image: none" in block.group(2) and "overflow: visible" in block.group(2)
    # no rule is left that fades the window out at a fixed hero height
    assert "mask-image: linear-gradient" not in css


def test_the_sample_data_badge_keeps_its_room_until_the_picture_is_wide_enough():
    css = _mk_css()
    assert "@media (max-width: 1279px) { #where .ui-bar__nav { display: none; }" in css


def test_the_data_picture_sits_at_the_top_of_a_ground_that_wraps_it_on_a_phone():
    css = _mk_css()
    assert ".hm2 .split:has(> .mlit) { flex: 0 0 auto;" in css
    assert "align-self: start; align-items: flex-start; justify-content: center; padding: 20px 16px;" in css
    assert "#data.hm2 { --hm: 1; }" in css


def test_the_hero_tag_keeps_its_square_beside_the_first_line_and_clear_of_the_headline():
    css = _mk_css()
    phone = css[css.index("the tag can wrap to two lines here"):]
    rule = phone.split("\n")[1]
    assert "align-items: flex-start" in rule and "text-align: left" in rule and "margin-bottom: 20px" in rule
    assert ".pill::before { flex: none; margin-top: 4px; }" in phone


def test_the_diagram_chips_stay_inside_the_picture_on_a_phone():
    css = _mk_css()
    assert ".dgm__out { left: auto; right: 0; transform: translateY(-50%); }" in css
    assert ".dgm__in { left: 0; transform: translateY(-50%); }" in css
    assert "--gut: 28px" in css  # a little more room at the sides on a phone
