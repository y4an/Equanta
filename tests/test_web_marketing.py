"""The signed-out page and /privacy: the form contract, the strict CSP rules,
escaping, and the sample figures the page shows (checked against the real
pipeline, so the page cannot drift from what the product prints)."""

import html as htmllib
import re
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.ingest import read_listings
from equanta.report import DISCLAIMER
from equanta.scoring import factor_parts, score_all
from equanta.web.views import marketing, privacy
from equanta.web.views.layout import STATEMENT

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
STATIC = ROOT / "src" / "equanta" / "web" / "static"
NONCE = "n0nce-abc123"
CSRF = "csrf-token-xyz"
MK_NAME = re.compile(r"mk-[a-z0-9-]+\.(css|js|svg|png|jpg|webp|woff2)")  # what the server serves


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
    return privacy.render(nonce=NONCE, contact="hello@equanta.example")


# ---------------------------------------------------------------- both views render

def test_both_views_are_full_documents(home, priv):
    for doc in (home, priv):
        assert doc.startswith("<!doctype html>")
        assert '<html lang="en"' in doc and doc.rstrip().endswith("</html>")
        assert doc.count("<main") == 1 and '<main id="top"' in doc
        assert '<meta name="viewport"' in doc and "<title>" in doc and '<meta name="description"' in doc
    assert "<h1" in home and "Listing screener for" in home
    assert "<title>Privacy · Equanta</title>" in priv


def test_disclaimer_verbatim(home, priv):
    # in the footer and once near the verdicts; the footer of /privacy too
    assert home.count(htmllib.escape(DISCLAIMER)) >= 2
    assert DISCLAIMER in text(home) and DISCLAIMER in text(priv)
    assert STATEMENT in text(home) and STATEMENT in text(priv)
    assert "not affiliated with Equanta" in text(home)


def test_mock_labels_tidied():
    # the mocks no longer say "Display only" and use the score name "Loan cover (DSCR)"
    doc = marketing.render(csrf="x", nonce="n")
    assert "Display only" not in doc
    assert "Debt safety" not in doc
    assert "Loan cover (DSCR)" in doc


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
        assert "Request early access</button>" in f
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
    assert t.count("Your early-access request is in.") == 2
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
    assert "We never sell or share your email" in t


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
    assert "sends that tab's text to your Equanta site" in on and "through Anthropic's API" in on
    assert "Screening on the site isn't switched on yet" in off and "Claude on your Mac (the Equanta connector)" in off
    assert "through Anthropic" not in off and "sends that tab's text" not in off
    assert "Click Screen this page in Chrome" in on and "Click Screen this page in Chrome" not in off


def test_when_off_the_page_shows_no_extension_popup_and_no_chrome_promise():
    on, off_html = page(), page(screening=False)
    off = text(off_html)
    assert "popup__btn" in on and "after screening Sample Co B" in on
    assert "popup__btn" not in off_html and "extension popup" not in off_html  # no picture of it working
    assert "For Chrome and Mac." in on
    assert "For Chrome and Mac." not in off and "For Mac. Chrome extension soon." in off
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
    assert f"{r.total:.1f}" == "78.7"
    full = sum(p.points for p in factor_parts(r.listing, r.total, DEFAULT))
    assert f"{full:.1f}" == "61.1"
    for figure in ("$72,000", "$88,000", "$57,089", "1.54", "$143,361", "10%", "10.00%", "$16,639", "78.7", "61.1"):
        assert figure in shown, figure


def test_gift_shop_figures_match_the_pipeline(results, home):
    r = results["Sample Co G - Gift Shop"]
    assert r.capped and f"{r.total:.1f}" == "50.0" and f"{r.raw_total:.1f}" == "90.0"
    assert "50.0*" in home and "90.0 before the cap" in home
    assert "SDE is 57% of revenue" in home
    # the margin flag shows once on the page
    assert text(home).count("SDE is 57% of revenue") == 1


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
