"""The signed-out page and /privacy: the form contract, the strict CSP rules,
escaping, and the sample figures the page shows (checked against the real
pipeline, so the page cannot drift from what the product prints)."""

import html as htmllib
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.ingest import read_listings
from equanta.report import DISCLAIMER
from equanta.scoring import factor_parts, score_all
from equanta.web.views import marketing, privacy, seo
from equanta.web.views.layout import STATEMENT

ROOT = Path(__file__).resolve().parents[1]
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
    assert "<h1" in home and "Is this business worth a call?" in home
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


def test_mac_card_matches_settings(home):
    # the "Connect your Mac" mock says what Settings says: log in from Terminal, approve, nothing to copy
    t = text(home)
    assert "Run equanta login in Terminal." in t and "Nothing to copy." in t
    assert "Create a key below" not in t and "Add it to Claude on your Mac" not in t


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
        assert "Join the early-access list</button>" in f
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
    assert "Runs in Chrome, or through the Claude AI assistant on your Mac." in text(on)
    assert "Runs in Chrome" not in off and "in testing" not in off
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


def test_head_text_is_direction_a(home):
    desc = ("Equanta checks a business-for-sale listing's price, loan and red flags, then tells you what to ask "
            "the seller. Screening only, not financial advice.")
    og_desc = "Check a listing's price, loan and red flags before you call the broker. Early access is open."
    assert "<title>Equanta · Is this business worth a call?</title>" in home
    assert marketing.TITLE == "Equanta · Is this business worth a call?"
    assert marketing.DESCRIPTION == desc and marketing.OG_DESCRIPTION == og_desc
    assert marketing.OG_TITLE == "Is this business worth a call?"
    # the link-preview tags (og and twitter) are filled in from these same constants by seo.decorate
    served = seo.decorate(home, "https://example.test", "/")
    heads = {k: htmllib.unescape(v) for k, v in re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', served)}
    assert heads["description"] == desc
    assert heads["og:title"] == heads["twitter:title"] == marketing.OG_TITLE
    assert heads["og:description"] == heads["twitter:description"] == og_desc


def test_front_page_never_says_no_seller_pays_us(home):
    assert "no seller pays us" not in home.lower()
    assert "no seller pays us" not in page(screening=False).lower()


def test_final_hero_text(home):
    hero = text(section(page(screening=False), "hero"))  # the live state: screening on the site is off
    for line in (
        "Early access · For people buying a small business",
        "Is this business worth a call?",
        "Equanta checks a business-for-sale listing: price against earnings, whether earnings after a manager's pay "
        "cover the loan payments, and what doesn't add up. Then it tells you what to ask the seller.",
        "Built for the buyer: Equanta works for you, never the seller.",
        "Runs through the Claude AI assistant on your Mac, with your own Claude account. Every number is checked "
        "against the listing's own words.",
        "Join the early-access list",
        "We'll email only about early access and launch, with an unsubscribe link in every email.",
        "Screening only, not financial advice. See how the score works",
    ):
        assert line in hero, line
    assert 'placeholder="Your email address"' in home
    subhead = re.search(r'<p class="hero__lead">(Equanta checks.*?)</p>', section(page(screening=False), "hero")).group(1)
    assert len(subhead.split()) <= 35  # short, so the sample window still peeks above the fold
    on = text(section(page(screening=True), "hero"))
    assert "Runs in Chrome, or through the Claude AI assistant on your Mac." in on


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
                 "you can change it", "never sell or share", "Request early access", "second opinion",
                 "Spend your weekends", "Listing screener", "Is the price fair", "Can it pay the loan",
                 "real quotes are often lower", "Break-even SDE"):
        assert gone not in t, gone
    # no price promise, and no talk of the price not being set
    assert "before we charge" not in t and "we'll tell you" not in t.lower()
    assert "No price yet" not in t and "price isn't set yet" not in t


def test_the_lender_section_is_the_lenders_first_question(home):
    t = text(section(home, "lender"))
    assert "The lender's first question, in four lines." in t
    assert "A listing can look fine until you take out a manager's pay and the loan." in t
    assert "the owner's yearly earnings (SDE)" in t and "the seller's figure, before tax and before any loan payment." in t
    assert "not cash in your pocket" not in t and "add-backs" not in t
    assert "variable-rate" in t and "(10.00% here)" in t
    assert "Below 1.25 times, Equanta raises a red flag. Many lenders look for 1.25 or more." in t
    assert "Not affiliated with the SBA." in t
    assert "not a lender's rule" not in t
    assert "Owner's yearly earnings (SDE), as listed" in t


def test_verdicts_lead_with_the_gift_shop_flag(home):
    t = text(section(home, "verdicts"))
    assert "Earnings that look too high get flagged." in t
    assert ("This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, "
            "we flag anything over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 "
            "and shows the 90 it would have had. First thing to ask the seller for: the tax returns.") in t
    assert "They don't tell you to buy" not in t
    assert "(business only; lenders also look at you)" not in t
    assert "75 or more, no red flags, and the listing's stated earnings cover the loan at least 1.25 times." in t
    assert ("Rate most of a saved listing's buyer factors and it can reach \"Strong on paper\"." in t
            and "Cut-offs are our defaults" not in t)
    assert DISCLAIMER in t


def test_sections_run_in_the_final_order(home):
    ids = re.findall(r'<section[^>]*\bid="([^"]+)"', home)
    assert ids == ["hero", "lender", "break-even", "verdicts", "math", "where", "data"]


def test_no_what_equanta_cant_do_section(home):
    # the page sells what the product does: no limits section, nav word or link to it
    assert "What Equanta can't do" not in home and "What it can't do" not in home
    assert 'id="limits' not in home and "#limits" not in home and 'class="limits' not in home
    for served in (home, page(screening=False)):
        assert "can't do" not in text(served) and "can't see the real books" not in text(served)


def test_the_score_section_shows_the_formulas(home):
    t = text(section(home, "math"))
    assert "No black box. Every point is shown." in t
    assert "multiple = price ÷ SDE" in t
    assert "DSCR = (SDE − manager's pay) ÷ (bank + seller-note payments)" in t
    assert "payment = L × r ÷ (1 − (1 + r)^−n)" in t
    assert "Every assumption is listed on the Settings page. Sourced ones name the source" in t and "read-only" not in t
    assert ("Ask Claude to rate these and every rating cites a source. Until you do, each counts as a cautious 40."
            in text(home) and "only when you ask" not in text(home))
    assert "Where we have a sourced industry median, we score against that instead." in t
    assert "before taxes and other costs (made-up example)" in t


def test_scores_on_the_marketing_page_are_whole_numbers(results, home):
    r = results["Sample Co B - Residential Plumbing"]
    full = sum(p.points for p in factor_parts(r.listing, r.total, DEFAULT))
    assert (whole(full), whole(r.total)) == ("57", "71")
    t = text(home)
    assert "Full picture 57, On paper 71" in home and "Why this score 57 and 71" in t
    for decimal_score in ("57.3", "71.2", "56.6", "47.1", "45.0", "50.0", "90.0", "40.8"):
        assert not re.search(r"(?<![\d.])" + re.escape(decimal_score) + r"(?!\d)", t), decimal_score  # 57.34 in the table is not the 57.3 headline
    # each ranked row in the hero window is its pipeline score, rounded half up
    for name in ("Sample Co C - Commercial Cleaning", "Sample Co A - HVAC Service", "Sample Co E - Online Pet Supplies",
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


def test_the_closing_band_says_who_pays_the_broker(home):
    t = text(home)
    assert "The listing broker is often paid by the seller. Equanta isn't." in t
    assert "Join the early-access list." in t and "price isn't set" not in t


def test_how_it_works_steps_and_data_section(home):
    t = text(section(page(screening=False), "where"))
    assert "How it works" in t and "Add a listing." in t and "Get a ranked shortlist." in t
    assert "Dig deeper when one looks good." in t
    assert "Claude copies out each number with the exact words it came from, and Equanta checks every one." in t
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
    assert "No risk flags from the listing's own numbers." in t and "No sources yet." in t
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
    assert keys == ["lender", "verdicts", "math"]
    assert [ids.index(k) for k in keys] == sorted(ids.index(k) for k in keys)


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


def test_the_availability_line_sits_just_below_the_email_form(home):
    for screening in (True, False):
        hero = section(page(screening=screening), "hero")
        line = marketing.AVAILABLE_ON if screening else marketing.AVAILABLE_OFF
        assert hero.count(line) == 1
        assert hero.index("</form>") < hero.index("hero__statement") < hero.index(line)
