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
    assert "<h1" in home and marketing.H1 in text(home)
    assert "<title>Privacy · Equanta</title>" in priv


def test_disclaimer_verbatim(home, priv):
    # in the footer (the copy drops the second one that sat under the verdict card); the footer of /privacy too
    assert home.count(htmllib.escape(DISCLAIMER)) >= 1
    assert DISCLAIMER in text(home) and DISCLAIMER in text(priv)
    assert STATEMENT in text(home) and STATEMENT in text(priv)
    assert "not affiliated with Equanta" in text(home)


def test_mock_labels_tidied():
    # the mocks no longer say "Display only" or "Sample data"; every bar says the example is made up
    doc = marketing.render(csrf="x", nonce="n")
    assert "Display only" not in doc and "Sample data" not in doc
    bars = re.findall(r'<span class="ui-badge">([^<]*)</span>', doc)
    assert bars and set(bars) == {"Made-up example"}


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
        assert f"{marketing.ACTION}</button>" in f and marketing.ACTION == "Get early access"
        assert 'href="/privacy"' in f
    ids = re.findall(r'\bid="([^"]+)"', home)
    assert len(ids) == len(set(ids)), "every id on the page is unique"


def test_honeypot_hidden_by_a_class_not_inline_style(home):
    css = (STATIC / "mk-landing.css").read_text()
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
    # the one answer about reading a page follows it too
    assert "Equanta reads the tab you're on when you click." in on and "never sees the page" not in on
    assert "Equanta never sees the page itself." in off and "reads the tab you're on" not in off


def test_the_page_shows_no_extension_popup_and_makes_no_chrome_promise():
    # the Chrome button is off in production, so neither wording of the page claims it
    for doc in (page(), page(screening=False)):
        t = text(doc)
        assert "popup" not in doc and "extension" not in t and "Screen this page in Chrome" not in t.replace(
            "When you click Screen this page, that tab's text", "")
        assert "Works in Chrome" not in t and "in testing" not in t
        assert "Ask Claude on your Mac to save the listing you're reading" in t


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
    for figure in ("$72,000", "$88,000", "$57,089", "1.54", "$143,361", "10%", "10.00%", "$16,639"):
        assert figure in shown, figure
    assert "Full picture 57, On paper 71" in home  # the hero window's own label


def test_gift_shop_figures_match_the_pipeline(results, home):
    r = results["Sample Co G - Gift Shop"]
    assert r.capped and f"{r.total:.1f}" == "50.0" and f"{r.raw_total:.1f}" == "90.0"
    assert "<b>45</b>" in home and "50*" in home and "90 before the cap" in home
    # the mock shows the flag in plain words (no SDE or DSCR); the real flag's own wording sits in the sample memo
    assert r.flags[0].startswith("SDE is 57% of revenue (over 50%; default limit)")
    assert ("The owner's earnings are 57% of sales (over 50%), so the price multiple and the loan cover may be inflated; "
            "scores capped at 50") in text(home)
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


def signed_in_page(**kw) -> str:
    from equanta.web.views.common import Chrome, reset_chrome, use_chrome
    token = use_chrome(Chrome(account="o@x.test", csrf=CSRF))
    try:
        return page(**kw)
    finally:
        reset_chrome(token)


def test_front_page_never_says_no_seller_pays_us(home):
    assert "no seller pays us" not in home.lower()
    assert "no seller pays us" not in page(screening=False).lower()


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


def test_the_what_if_row_is_the_real_haircut_table(results):
    # the 1.54 and the 0.98 on the page are what the memo's own table prints
    from equanta.haircut import haircut_table
    r = results["Sample Co B - Residential Plumbing"]
    rows = {row.cut: row for row in haircut_table(r, DEFAULT).rows}
    assert f"{rows[0.0].dscr:.2f}" == "1.54" and f"{rows[0.2].dscr:.2f}" == "0.98"
    assert rows[0.2].dscr < 1  # "the business no longer covers its loan" stays true
    fig = marketing.figures(DEFAULT)
    assert (fig.dscr, fig.cut_dscr, fig.cut) == ("1.54", "0.98", "20%")
    assert f'<span class="numline__v">{fig.cut_dscr} times</span>' in page()


def test_the_prime_date_on_the_page_is_the_settings_date(home):
    assert (str(DEFAULT.loan_rate.prime_checked), f"{DEFAULT.loan_rate.prime_rate:.2%}") == ("2026-11-26", "7.00%")
    assert "the prime rate (last checked 26 Nov 2026) plus the highest margin" in text(home)  # memos word the date the same way


def test_scores_on_the_marketing_page_are_whole_numbers(results, home):
    r = results["Sample Co B - Residential Plumbing"]
    full = sum(p.points for p in factor_parts(r.listing, r.total, DEFAULT))
    assert (whole(full), whole(r.total)) == ("57", "71")
    t = text(home)
    assert "Full picture 57, On paper 71" in home
    for decimal_score in ("57.3", "71.2", "56.6", "47.1", "45.0", "50.0", "90.0", "40.8"):
        assert not re.search(r"(?<![\d.])" + re.escape(decimal_score) + r"(?!\d)", t), decimal_score  # 57.34 in the table is not the 57.3 headline
    # each ranked row in the hero window is its pipeline score, rounded half up
    for name in ("Sample Co C - Commercial Cleaning", "Sample Co A - HVAC Service", "Sample Co D - Neighborhood Cafe",
                 "Sample Co G - Gift Shop"):
        res = results[name]
        shown = whole(sum(p.points for p in factor_parts(res.listing, res.total, DEFAULT)))
        star = "*" if res.capped else ""
        assert f'<span class="ui-list__score">{shown}{star}</span>' in home, name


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


def test_early_access_error_lines_use_the_final_microcopy():
    from equanta.web import site as site_mod
    assert site_mod.BAD_EMAIL == "That email address doesn't look right. Check it and try again."
    assert site_mod.EMAIL_BUSY == "Too many tries. Please wait a few minutes and try again."
    assert site_mod.EARLY_DOWN == "We couldn't save that just now. Please try again in a minute."


def test_the_sample_link_stays_under_the_form_at_every_width():
    # on wide screens it used to sit beside the form, which made the form look off-centre
    css = (STATIC / "mk-site.css").read_text()
    assert not re.search(r"\.hero__demo\s*\{[^}]*grid-column", css)
    assert not re.search(r"\.hero__form\s*\{[^}]*grid-template-columns", css)


def test_the_hero_chips_use_the_verdict_class(home):
    from equanta.web.views.common import verdict_key
    for label in ("Keep watching", "Likely a pass"):
        assert f'ui-chip ui-chip--{verdict_key(label)}">{label}<' in home


def test_what_if_cut_is_read_from_the_settings():
    from dataclasses import replace
    assert not hasattr(marketing, "WHAT_IF_CUT")
    other = replace(DEFAULT, stress=replace(DEFAULT.stress, haircuts=(0.10, 0.25, 0.40), what_if_cut=0.40))
    assert marketing.figures(other).cut == "40%"
    assert "If earnings are 40% lower" in text(page(cfg=other))


def test_signed_in_the_early_access_form_gives_way_to_a_plain_line(home):
    doc = signed_in_page()
    assert 'action="/early-access"' not in doc and "data-access>" not in doc and 'name="email"' not in doc
    assert doc.count(marketing.SIGNED_IN_LINE) == 2  # the hero and the close each say it
    assert 'action="/early-access"' in home and marketing.SIGNED_IN_LINE not in home  # signed out is unchanged


# ---------------------------------------------------------------- the front page (copy v5.1)

# TERMS, NEEDS_SHORT and D_NEEDS are the Pricing page's lines (its tests import them); the front page words its own

TERMS = ("Joining the list: free, no card. When it opens: 7 days free, then Gold $49 a month or $390 a year (Diamond $99 / $790), "
         "renews until you cancel; card needed to start; cancel any time in Settings; we email you at least 3 days before your first charge.")
NEEDS_SHORT = "Adding listings needs a Mac and your own Claude account (sold separately)."
D_NEEDS = ("Adding listings needs a Mac and your own Claude account (Claude is an AI assistant from Anthropic, sold separately). "
           "Your list and memos open on any phone or computer.")


def whole(x: float) -> str:
    """Round half up to a whole number, as the page does."""
    return str(int(Decimal(str(round(x, 6))).quantize(Decimal(1), rounding=ROUND_HALF_UP)))


def section(doc: str, key: str) -> str:
    return re.search(rf'<section[^>]*id="{key}".*?</section>', doc, flags=re.S).group(0)


def test_head_text_carries_the_short_offer_and_the_notice(home):
    desc = ("Save the businesses for sale you're eyeing. Equanta subtracts a manager's pay and the loan payments from the seller's "
            "profit, tests lower earnings and gives you a verdict and questions for the seller. Screening only, not financial advice.")
    og_desc = ("A verdict, the real loan picture and the questions to ask the seller, for every business you save. "
               "Early access, no card.")
    title = "Spot a bad deal before you call the broker"
    assert f"<title>Equanta · {title}</title>" in home
    assert marketing.TITLE == f"Equanta · {title}" and marketing.OG_TITLE == title
    # the link-preview tags (og and twitter) are filled in from these same words by seo.decorate
    served = seo.decorate(home, "https://example.test", "/")
    heads = {k: htmllib.unescape(v) for k, v in re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', served)}
    assert heads["description"] == desc
    assert heads["og:title"] == heads["twitter:title"] == title
    assert heads["og:description"] == heads["twitter:description"] == og_desc
    # prices and renewal terms live only beside the price, never in a description
    for tag in (desc, og_desc):
        assert "$" not in tag and "renew" not in tag and "days free" not in tag


def test_the_hero_says_the_outcome_first_and_carries_every_disclosure(home):
    hero = section(home, "hero")
    t = text(hero)
    assert text(re.search(r'<h1 id="hero-h">(.*?)</h1>', home).group(1)).strip() == "Spot a bad deal before you call the broker."
    assert home.count("<h1") == 1
    assert "Early access · For people buying their first business" not in t and 'class="pill"' not in hero  # no badge
    # the statement sits right under the headline, then the subhead, then the form; the window is the other column
    assert hero.index("</h1>") < hero.index("hero__statement") < hero.index("hero__sub") < hero.index("<form")
    assert hero.index("<form") < hero.index("hero__visual")
    assert '<p class="hero__statement">Screening only, not financial advice.</p>' in hero
    assert marketing.SUBHEAD in t and "hero__promise" not in hero and "hero__lead" not in hero and "hero__more" not in hero
    assert 'placeholder="Your email address"' in hero
    # the primary and the ungated second action, equal, side by side in one row (no note under the second)
    acts = re.search(r'<div class="access__acts">(.*?)</div>', hero, flags=re.S).group(1)
    assert acts == ('<button class="btn btn--primary access__btn" type="submit">Get early access</button>'
                    '<a class="btn btn--line access__btn" href="/sample">See a sample memo</a>')
    assert "Made-up business. No email needed." not in t
    # one sentence under the row, the privacy note, then the needs line with its reason; two access lines in all
    sentence = "No card needed. We send one email when Equanta opens. The finished memo is a made-up business and needs no email."
    assert f'<p class="access__line">{sentence}</p>' in hero
    assert f'<p class="access__line">{htmllib.escape(marketing.NEEDS_LANDING)}</p>' in hero
    assert t.index(sentence) < t.index("Early-access and launch emails only") < t.index("Saving listings needs a Mac")
    assert hero.count('class="access__line"') == 2
    assert ("because Claude reads the listing and copies the numbers for you. "
            "Your list and memos open on any phone or computer.") in t
    # no price, trial or renewal term in the hero's words (the window beside them shows the sample's figures)
    words = text(re.search(r'<div class="hero__c">.*?</form>', hero, flags=re.S).group(0))
    assert not re.search(r"\$\d|days free|renew|Details|free week", words)
    # the window is real product UI above the fold, labelled where it appears
    assert "Made-up example" in t and "Sample data" not in t
    assert 'Made-up example. Even the top of this list is only "Keep watching".' in t and "green light" not in t
    assert "We test that earnings cover the loan payments 1.25 times. Lenders set their own bar." in t
    assert text(section(page(state="done"), "hero")).count("You're on the list.") == 1


def test_the_hero_window_has_one_worth_checking_line_and_the_verdict_lands_last():
    win = re.search(r'<div class="ui-listing">.*?</div>\s*</div>\s*</div>\s*</div>', page(), flags=re.S).group(0)
    t = text(win)
    assert t.count("Worth checking") == 1
    assert "Earnings can fall 10% (to $143,361) before the loan payments are no longer covered 1.25×." in t
    assert "Working in its favour" not in text(page())
    css = (STATIC / "mk-landing.css").read_text()
    assert re.search(r"\.hero\.is-entering \.ui-verdict \{[^}]*animation-delay: 1000ms", css)
    assert re.search(r"\.hero\.is-entering \.ui-worth \{[^}]*animation-delay: 1200ms", css)


def test_the_two_forms_carry_their_own_disclosures_and_no_price(home):
    # the hero has the sentence and the needs line; the close has "No card needed." only; neither carries a price
    close = re.search(r'<div class="closing__close".*?</form>', home, flags=re.S).group(0)
    assert close.count('class="access__line"') == 1 and "<p class=\"access__line\">No card needed.</p>" in close
    t = text(close)
    assert t.index("No card needed.") < t.index("Early-access and launch emails only")
    assert "Saving listings needs a Mac" not in t  # the needs line is said once, in the hero
    for part in (re.search(r'<div class="hero__c">.*?</form>', home, flags=re.S).group(0), close):
        assert not re.search(r"\$\d|days free|renew|Details", text(part))
    assert home.count("<form") == 2  # no email-less sign-up band between them
    # the nav button carries no text of its own: it jumps to the hero form
    nav = re.search(r"<header.*?</header>", home, flags=re.S).group(0)
    assert nav.count('href="#access-hero" data-access-link>Get early access</a>') == 2
    assert not re.search(r"(card|charge|free|\$\d)", text(nav), flags=re.I)


def test_no_jargon_in_the_headline_the_lead_or_the_nav(home):
    nav = re.search(r"<header.*?</header>", home, flags=re.S).group(0)
    words = text(re.search(r'<div class="hero__c">.*?</form>', home, flags=re.S).group(0) + nav)
    for word in ("SBA", "SDE", "DSCR", "7(a)", "EBITDA"):
        assert word not in words, word


def test_jargon_comes_after_a_plain_phrase(home):
    t = text(home)
    # the first SBA is in the hand-work section, after the plain words for it
    first = t.index("SBA")
    assert t[:first].endswith("the government's small-business lender, the ")
    # the first SDE is in the loan check's number line, after its plain words
    first = t.index("SDE")
    assert t[:first].endswith('Listings call it "Cash Flow" or ')
    # the page no longer uses the loan-cover acronym anywhere
    assert "DSCR" not in t and "EBITDA" not in t


def test_the_two_mocks_use_plain_words_only(home):
    # the hero window, the three "what you get" frames and the memo card show no SOP number, DSCR, SDE or SBA
    win = text(re.search(r'<div class="hero__window.*?</div>\s*</div>\s*</div>\s*</div>\s*<p class="hero__cap"', home, flags=re.S).group(0))
    frames = text(re.search(r'<div class="how__frames">.*?</section>', home, flags=re.S).group(0))
    memo = text(re.search(r'<div class="lit memo-frame">.*?</section>', home, flags=re.S).group(0))
    assert "Worth checking" in win and "Red flags" in memo and "Keep watching" in win
    for mock in (win, frames, memo):
        for word in ("SOP 50 10 8.1", "DSCR", "SDE", "SBA"):
            assert word not in mock, word
    assert "SOP 50 10 8.1" in text(section(home, "lender"))  # the detail is still on the page, in the loan check's notes


@pytest.mark.parametrize("screening", [True, False])
def test_words_the_copy_keeps_off_the_page(screening):
    t = text(page(screening=screening))
    low = t.lower()
    for gone in ("works for you", "best first", "no price yet", "every number is checked", "second opinion", "most buyers",
                 "institutional", "automatic", "alerts you", "not a lender's rule",
                 "pass on the rest", "doesn't oversell", "every number comes with its source", "no black box",
                 "trusted by", "testimonial", "join thousands",
                 # v5.1: lines both critics flagged, and claims the copy dropped
                 "in minutes", "including your own ratings", "today's prime rate", "a high rank isn't a green light",
                 "the fastest way to know", "bizbuysell", "companies house", "built for first-time buyers",
                 "same way every time", "the lender will see another", "some deals don't add up"):
        assert gone not in low, gone
    assert not re.search(r"\bbest\b|\bfinds\b|\bsearches\b", low)
    assert "Request early access" not in t and "sample data" not in low


def test_what_you_get_shows_three_real_pieces_of_the_product(home):
    sec = section(home, "how")
    t = text(sec)
    assert "What you get for every listing you save." in t
    assert ("Ask Claude on your Mac to save the listing you're reading. Claude saves the seller's numbers with the exact words they "
            "came from, and a number that isn't in those words is refused. Equanta does the maths and files the listing in your "
            "ranked list.") in t
    # no icons, no numbered step row, no per-frame label: one label above the three frames
    assert "<svg" not in sec and "how__step" not in sec and "<ol class=\"how\"" not in sec
    assert sec.count("Made-up example") == 1 and '<p class="how__label">Made-up example</p>' in sec
    frames = re.findall(r'<figure class="how__frame">.*?<figcaption>(.*?)</figcaption>', sec, flags=re.S)
    assert frames == ["One list, highest score on top, from every site you save from.",
                      "Questions for the seller, written from the memo's red flags. Edit it and send it yourself.",
                      "Ask Claude to re-check a saved link and Equanta records Price down, Price up or Changed."]
    # frame A is the ranked list with the plumbing row on top; frame C carries the real change badge text
    assert "Sample Co B - Residential Plumbing" in sec and "Keep watching" in t and "On paper 71" in t
    assert 'class="ui-chip ui-chip--down">Price down 12%</span>' in sec
    # frame B is the real seller email's own greeting and asks (the add-backs ask names SDE, so this plain mock leaves it out)
    from equanta.seller_email import ASKS, GREETING
    assert htmllib.escape(GREETING) in sec and "Hi [seller's name]," in t
    assert "Could you also send:" in t and "Tax returns" in t and "Bank statements" in t and "add-backs" not in t
    assert [a for a in ASKS if "SDE" not in a] == ["Tax returns", "Bank statements"]
    # the deep-dive line stays; the Companies House line does not
    assert ("Ask Claude for a deep dive on one listing and each finding names its source. A figure found outside the listing "
            "is labelled reported, estimate or benchmark.") in t
    assert "Companies House" not in home
    assert "<form" not in sec


def test_the_loan_check_is_a_number_line_in_plain_words(home):
    sec = section(home, "lender")
    t = text(sec)
    assert "The same $160,000 listing, after a manager and a loan." in t
    assert "A business can look great until" not in t and "The listing says one thing" not in t  # no lead sentence
    rows = re.findall(r'<li class="numline__row[^"]*"><span class="numline__k">(.*?)</span> <span class="numline__v">(.*?)</span>', sec)
    assert [(k, v) for k, v in rows] == [
        ("What the seller says the owner earns a year", "$160,000"), ("After paying someone to run it", "$88,000"),
        ("Yearly loan payments", "$57,089"), ("Profit covers the yearly loan payments", "1.54 times"),
        ("If earnings are 20% lower", "0.98 times"),
        ("How far earnings can fall before that number drops under 1.25", "10%")]
    assert "×" not in "".join(v for _, v in rows)  # words, not the multiplication sign
    for line in ("Listings call it \"Cash Flow\" or SDE; it's before tax and loan payments.",
                 "Equanta's estimate. A lender works out its own figure from the real books.",
                 "Below 1.0 on these assumptions.", "($16,639)"):
        assert line in t, line
    assert t.count("Equanta's estimate.") == 2  # the loan payments and the cover, each labelled
    # the red row is the lower-earnings one; the arrows and the in-turn landing are CSS and script only
    assert 'class="numline__row numline__row--red"' in sec and "data-numline" in sec
    assert "Equanta's assumptions" in t
    for line in ("$72,000 a year for someone to run it.",
                 "20% down, a 10-year loan at 10.00%. That is the prime rate (last checked 26 Nov 2026) plus the highest margin "
                 "allowed on this size of SBA 7(a) loan; your lender's rate may differ.",
                 "Each assumption is listed in Settings, with its source or marked as an assumption.",
                 "The 1.25 comes from the SBA's rulebook (SOP 50 10 8.1), which asks for at least that on an SBA 7(a) loan to buy a "
                 "business. Your lender sets its own bar. Below 1.25 on Equanta's estimate, the memo raises a red flag.",
                 "Every memo also shows the same numbers if earnings come in 10, 20 or 30% lower, and flags profit that looks too "
                 "high for the sales. If the seller lends part of the price, those payments go in too, and the bank loan is shown "
                 "on its own. The SBA comparison, such as the 10% minimum down payment, is information only and never changes the score.",
                 "Made-up example. Not affiliated with the SBA."):
        assert line in t, line
    assert "Screening only" not in t  # the legal line is under the headline and in the footer, not repeated here
    assert "the prime rate (last checked" in t and "today's prime rate" not in t
    assert "DSCR" not in t and "cushion" not in t and "standby" not in t  # no jargon up front
    # the prime date is the settings' date, shown as the memos show it
    assert f"last checked {marketing.figures(DEFAULT).prime_date})" in t


def test_the_what_if_row_comes_from_the_haircut_table_and_the_numline_row_from_the_cushion():
    fig = marketing.figures(DEFAULT)
    doc = page()
    assert f'<span class="numline__v">{fig.cut_dscr} times</span>' in doc and f'<span class="numline__v">{fig.cushion}</span>' in doc


def test_the_page_follows_the_settings_it_is_given():
    # change the settings and the page's words and figures move with them (nothing is typed into the page)
    from dataclasses import replace
    plans = replace(DEFAULT.plans, trial_days=14, reminder_days=5, example_listings=60,
                    gold=replace(DEFAULT.plans.gold, monthly=59, yearly=480, checks=200))
    other = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.30, dscr_threshold=1.35),
                    stress=replace(DEFAULT.stress, haircuts=(0.10, 0.25, 0.40), concern_below=0.2, what_if_cut=0.25),
                    verdict=replace(DEFAULT.verdict, move_at=80, call_at=65, watch_at=50), plans=plans)
    t = text(page(cfg=other))
    assert "30% down" in t and "The 1.35 comes from" in t and "under 1.35" in t
    assert "10, 25 or 40% lower" in t and "If earnings are 25% lower" in t  # the cut the page shows
    assert "fall a quarter" in t and "fall a fifth" not in t  # the pain section's cut in words, from the same setting
    assert "20% down" not in t
    assert "at least 5 days before your first charge" in t
    assert "7 days free" not in t and "Charging starts when Equanta opens: 14 days free." in t
    assert "After the free week, Gold is $59 a month (or $480 a year), renewing until you cancel." in t
    assert "uses about 20 checks a month. Gold allows 200." in t and "Sixty listings is a working week" in t
    assert other_og(other) == other_og(DEFAULT)  # the share text carries no price, so no setting moves it


def other_og(cfg) -> str:
    return re.search(r'property="og:description" content="([^"]*)"', page(cfg=cfg)).group(1)


def test_the_verdicts_section_is_big_type_and_one_memo(home):
    sec = section(home, "verdicts")
    t = text(sec)
    assert "Every saved listing gets one plain verdict." in t and "Some deals don't add up" not in t
    assert ("Four verdicts, from strongest to weakest. Each listing gets two scores out of 100. On paper uses only the listing's "
            "own numbers. Full picture adds Claude's cited ratings of the business, such as how hands-off it is, and your own "
            "view of the industry. The verdict follows the Full picture score.") in t
    assert ("This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, we flag anything "
            "over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 and shows the 90 it would have had. "
            "First thing to ask the seller for: the tax returns.") in t
    for line in ("Strong on paper Strong on every count we check, with enough of Claude's cited ratings in.",
                 "Worth a call Promising, with a few things to check first.",
                 "Keep watching Mixed, so wait for more facts or a lower price.",
                 "Likely a pass Weak numbers or serious red flags."):
        assert line in t, line  # the big word, then its capitalised description, no colon between
    assert ":" not in "".join(re.findall(r'<span class="vlabel__w">(.*?)</span>', sec))
    assert 'class="ui-badge"' not in sec  # the made-up tag is once per band: the words above the card say it
    assert "no missing" not in t and "75 or more" not in t  # the exact rules are the product's, not the front page's
    assert "/sample" not in sec and "Read the full sample memo" not in t  # the link has its own section now
    assert "Labels sort listings" not in t and DISCLAIMER not in t  # the legal line is in the footer
    assert 'data-moment="liquid-type"' in sec and home.count("data-moment=") == 1
    assert "Check each one with the seller before going further." in t
    assert t.count("Red flags") == 1 and "Sample Co B" not in t  # one memo card: the gift shop's


def test_there_is_no_mid_page_sign_up_band(home):
    # a band with a button and no email field is gone: the price is in the questions and on its own page
    assert 'id="cta"' not in home and "cta__" not in home and "What happens next" not in text(home)
    assert "launch month" not in text(home).lower() and "Launching" not in text(home)


def test_sections_run_in_the_final_order(home):
    ids = re.findall(r'<section[^>]*\bid="([^"]+)"', home)
    assert ids == ["hero", "pain", "how", "lender", "verdicts", "sample", "price", "faq"]
    assert home.index('id="faq"') < home.index('id="access"') < home.index("</footer>")  # the close is last, in the footer
    # no two neighbours share a ground: white, ink, white, grey, white, ink, grey, white
    grounds = re.findall(r'<section class="([^"]*)" id="(pain|how|lender|verdicts|sample|price|faq)"', home)
    assert [(i, "ink" if "band--ink" in c else "grey" if "ground-surface" in c else "white") for c, i in grounds] == [
        ("pain", "ink"), ("how", "white"), ("lender", "grey"), ("verdicts", "white"), ("sample", "ink"), ("price", "grey"), ("faq", "white")]


def test_the_questions_section(home):
    sec = section(home, "faq")
    items = re.findall(r'<details class="faq__item"( open)?><summary>(.*?)</summary>(.*?)</details>', sec, flags=re.S)
    assert [htmllib.unescape(q) for _, q, _ in items] == [
        "I've never bought a business. Is this for me?",
        "The seller's numbers might be padded. What good is a score on them?",
        "Can I trust numbers an AI pulled off a page?", "Does Equanta find listings for me?",
        "Is this financial advice? Will a bank accept it?"]  # no contact set: no "Who runs Equanta?" here
    assert [bool(o) for o, _, _ in items] == [True, True, False, False, False]  # the first two open
    t = text(sec)
    for line in (
        "That is who it's for. Each number says what it means and what to ask next.",
        "Equanta tests them. It shows what happens if earnings come in 10, 20 or 30% lower, flags profit that looks too high for "
        "the sales, and lists what to check. It can't see the real books. Your accountant can, and the memo says what to ask for.",
        "A number only goes in if it appears in the words Claude copied from the listing, and the memo shows those words beside it. "
        "Equanta reads the tab you're on when you click. The copy check can't tell you whether the seller is honest, so the "
        "lower-earnings table covers that.",
        "It checks the ones you save, from any listings site you browse.",
        "It isn't financial advice, Equanta is not a lender or broker, and your lender sets its own terms.",
    ):
        assert line in t, line
    off = text(section(page(screening=False), "faq"))
    assert "Equanta never sees the page itself. The copy check can't tell you whether the seller is honest" in off
    # the questions that moved: the price to its own section, the needs to the hero, the spreadsheet to the pain section
    for gone in ("What do I need?", "What does it cost?", "Why not just use my own spreadsheet?", "What this can't tell you"):
        assert gone not in t
    assert "<script" not in sec and "$" not in t


def test_the_close_is_in_the_footer_with_the_disclosures(home):
    close = re.search(r'<div class="closing__close".*?</form>', home, flags=re.S).group(0)
    t = text(close)
    assert "Have the memo written before you call the broker." in t
    assert "Join the early-access list. We send one email when Equanta opens." in t
    assert "Get early access. Your free week can start" not in t
    for line in ("No card needed.", "Early-access and launch emails only, with an unsubscribe link in every email. Privacy"):
        assert line in t, line
    done = text(page(state="done"))
    assert done.count("One email when Equanta opens, with a link to start your 7 free days. Joining the list is free and takes no card.") == 2
    assert "Claude account" not in done and "isn't a trial" not in done  # the needs line is the hero's alone
    assert done.count("Meanwhile, read the sample memo") == 2 and 'href="/sample">read the sample memo</a>' in page(state="done")
    assert done.count("You're on the list.") == 2


def test_the_footer_names_the_legal_lines_and_links_to_pricing(home):
    foot = re.search(r"<footer.*?</footer>", home, flags=re.S).group(0)
    links = re.findall(r'<a class="foot-link" href="([^"]+)">([^<]+)</a>', foot)
    assert links[:3] == [("/sample", "Sample memo"), ("/pricing", "Pricing"), ("/privacy", "Privacy")]
    assert ("/signin", "Sign in") in links
    t = text(foot)
    assert t.index("Screening only, not financial advice.") < t.index(DISCLAIMER) < t.index("Equanta is not a lender or broker.") \
        < t.index("not affiliated with Equanta") < t.index("© 2026 Equanta")


def test_mock_panels_show_the_apps_own_words(results, home):
    # a sample of the product should look like the product: the same labels and sentences it prints
    from equanta.stress import stress_sentence
    t = text(home)
    plumb, gift = results["Sample Co B - Residential Plumbing"], results["Sample Co G - Gift Shop"]
    assert t.count(stress_sentence(plumb.metrics, DEFAULT)) == 1  # the hero window's Worth checking line
    assert "does not mean there are none" not in t
    assert gift.flags[1] in t  # "Only 2 years in business (under 3)"
    assert "Portfolio" in t and "Saved listings" not in t
    assert "No red flags found by screening." not in t  # the plumbing memo card is gone: one card, the gift shop's


def test_nav_words_follow_the_section_order(home):
    nav = re.search(r'<nav class="nav__links".*?</nav>', home, flags=re.S).group(0)
    keys = [k for k in re.findall(r'href="#([a-z-]+)"', nav) if k != "access-hero"]
    ids = re.findall(r'<section[^>]*\bid="([^"]+)"', home)
    assert keys == ["how", "verdicts", "faq"]
    assert [ids.index(k) for k in keys] == sorted(ids.index(k) for k in keys)
    labels = re.findall(r'<a class="nav__link"[^>]*>([^<]+)</a>', nav)
    assert labels == ["How it works", "The memo", "Pricing", "Questions"]


def test_the_nav_and_footer_link_to_pricing_signed_in_too():
    doc = signed_in_page()
    nav = re.search(r'<nav class="nav__links".*?</nav>', doc, flags=re.S).group(0)
    assert re.findall(r'<a class="nav__link"[^>]*href="[^"]+"[^>]*>([^<]+)</a>', nav) == ["Dashboard", "Portfolio", "Settings", "Pricing"]
    assert ("/pricing", "Pricing") in re.findall(r'<a class="foot-link" href="([^"]+)">([^<]+)</a>', doc)


def test_the_new_parts_have_their_styles():
    css = (STATIC / "mk-landing.css").read_text()
    for sel in (".access__acts", ".access__line", ".band--ink", ".hero__sub", ".pain__text", ".pain__turn", ".how__frames", ".how__frame",
                ".mail", ".numline__row--red", ".vfoot__text", ".memo-frame", ".sample__text", ".cost__text", ".faq__item", ".faq__col",
                ".panel", ".bill", ".plans__grid", ".early__box", ".choose__opt", ".both li::before"):
        assert sel in css, sel
    # what the redesign took out stays out: no icon-step row, no pill in the hero, no equal card grid, no muted-half headline
    for gone in (".how__step", ".how__more", ".hero__promise", ".hero__lead", ".hero__more", ".cols2", ".scores", ".unknowns", ".panels"):
        assert gone not in css, gone
    site = (STATIC / "mk-site.css").read_text()
    for gone in (".hero", ".numline", ".gauge", ".dgm", ".popup", ".vlabel", ".cta ", ".proof", ".ui-split", ".ui-line"):
        assert not re.search(re.escape(gone) + r"(?![\w-])", site), gone  # the landing rules left the shared sheet


def test_the_landing_sheet_adds_no_gradient_badge_or_side_border_card():
    css = (STATIC / "mk-landing.css").read_text()
    assert "radial-gradient" not in css and "conic-gradient" not in css
    assert all("linear-gradient(rgba(255, 255, 255, .08)" in m or "linear-gradient(90deg, rgba(255, 255, 255, .08)" in m
               for m in re.findall(r"linear-gradient\([^)]*\)[^,;]*", css))  # only the brand's grid lines on the blue frame
    assert not re.search(r"border-(?:left|right)\s*:\s*[3-9]px", css)
    assert not re.search(r"\.[\w-]*(?:badge|live|pulse)[\w-]*\s*\{[^}]*animation", css)
    # the hero entrance and the number line rest under reduced motion, and the page needs no script to show everything
    assert "prefers-reduced-motion: reduce" in css and "prefers-reduced-motion: no-preference" in css


def test_the_number_line_lands_only_when_script_and_motion_allow_it():
    css = (STATIC / "mk-landing.css").read_text()
    js = (STATIC / "mk-site.js").read_text()
    # the hidden start is set by the script itself, so no script or reduced motion leaves every row showing
    assert ".nl-ready .numline__row:not(.is-in)" in css and "prefers-reduced-motion: no-preference" in css
    assert "html.classList.add('nl-ready')" in js and "!reduced()" in js
    assert "nl-ready" not in marketing.BOOT


def test_signed_in_the_nav_and_the_example_bar_say_dashboard():
    doc = signed_in_page()
    assert "<span>Home</span>" not in doc and "<span>Dashboard</span>" in doc  # the mock bars follow the app's words


def test_hero_window_shows_what_the_code_computes(results, home):
    # every score and verdict in the hero window is the real result for the sample
    from equanta.verdict import verdict
    from equanta.web.views.sample import whole as sample_whole
    results = {k: copy.copy(r) for k, r in results.items()}  # the shared results stay as they were
    for r in results.values():
        r.factors = factor_parts(r.listing, r.total, DEFAULT)  # unrated factors count as cautious, as in the app
    plumb = results["Sample Co B - Residential Plumbing"]
    v = verdict(plumb, DEFAULT)
    paper, full = sample_whole(plumb.total), sample_whole(plumb.full_total)
    assert (paper, full, v.label) == ("71", "57", "Keep watching")  # the honest verdict for this sample
    win = text(section(home, "hero"))
    assert f"Full picture {full}, On paper {paper}" in section(home, "hero") and v.label in win
    assert "No sources yet" not in win and v.reason in win  # the verdict's own reason is the Worth checking line
    # the ranked rows: Full picture order, each with its own score and verdict
    rows = re.findall(r'<span class="ui-list__n">(\d)</span><span class="ui-list__name">([^<]+)<span class="ui-chip[^>]*>([^<]+)</span></span>'
                      r'<span class="ui-list__score">([^<]+)</span>', section(home, "hero"))
    order = sorted(results.values(), key=lambda r: (r.has_data_issues, -r.full_total, -r.total))
    assert len(rows) == 5
    for (n, name, label, score), res in zip(rows, order):
        assert name == res.listing.name and label == verdict(res, DEFAULT).label, name
        assert score == sample_whole(res.full_total) + ("*" if res.capped else ""), name
    # the gift shop memo card: capped scores and the uncapped total
    gift = results["Sample Co G - Gift Shop"]
    card = text(section(home, "verdicts"))
    assert f"{sample_whole(gift.full_total)} Full picture" in card and f"{sample_whole(gift.total)}* On paper" in card
    assert f"{sample_whole(gift.raw_total)} before the cap" in card
    assert f"{len(gift.shown_flags)} flags" in card


def test_strong_on_paper_wording_matches_the_verdict_rule():
    # the page says what verdict.py requires: a high score, no data issues or cap, cover at the lender's level
    # (and enough ratings). Red flags alone do not block it, so the page must not say "no red flags".
    from dataclasses import replace
    from equanta.verdict import MOVE, verdict
    t = text(page(screening=False))
    assert "Strong on paper Strong on every count we check, with enough of Claude's cited ratings in." in t
    assert "no red flags" not in t.split("Strong on paper")[-1][:160]
    # verdict.py: the verdict reads Full picture once a listing has rated factors (else On paper), and Strong needs
    # at least min_rated_to_rush of them rated, which is why the page names the ratings and the Full picture score
    assert DEFAULT.verdict.min_rated_to_rush >= 1 and "The verdict follows the Full picture score." in t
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


def test_the_page_is_the_same_whichever_form_asks_for_it():
    assert page() == page(screening=True) == page(where="") and page(state="weird") == page()


def test_the_hero_stacks_the_words_then_the_form_then_the_window():
    # on a phone the hero is one column in page order: headline, statement, subhead, email and buttons, notes, then the window
    css = (STATIC / "mk-landing.css").read_text()
    phone = css[css.index("@media (max-width: 639px) {\n  .hero__window"):]
    phone = phone[:phone.index("\n}\n")]
    assert ".hero .access__acts { grid-template-columns: repeat(2, minmax(0, 1fr)); }" in phone  # the two buttons share a row
    assert ".hero .pill" not in css and ".hero .access__cell" not in css
    sheet = css[css.index(".ui-split { display: flex; flex-direction: column; }"):]
    assert ".ui-split .ui-listing { order: -1; }" in sheet[:200]  # the verdict card first, the ranked list under it
    assert ".ui-split .ui-top { display: none; }" in sheet[:400]
    hero = section(page(), "hero")
    assert hero.index("hero__c") < hero.index("<form") < hero.index("hero__visual")
    # wide: words and window sit in a 5 and 7 split, so the halves are never equal
    assert re.search(r"grid-template-columns: minmax\(0, 5fr\) minmax\(0, 7fr\)", css)


def test_the_pain_section_makes_the_hand_work_vivid_from_the_settings(home):
    sec = section(home, "pain")
    t = text(sec)
    assert "A listing's headline number is where the work starts." in t
    assert ("Say a listing claims $160,000 a year. Take off a manager's pay. Work out the loan payments at the rate that fits the "
            "loan's size, with 20% down, plus the seller's payments if the seller lends part of the price.") in t
    assert ("Check what the government's small-business lender, the SBA, wants a deal to show. Ask what happens if earnings fall a "
            "fifth. Then start again on the next listing.") in t
    assert ("Say it takes an hour. Forty listings is a working week at the spreadsheet, and you still haven't called a broker.") in t
    assert "Save the listing and Equanta has done all of it." in t
    assert "example, not a measurement" not in t and "Call it an hour" not in t
    # the figures are the sample's own (read from the pipeline and the settings), the ground is the ink band
    fig = marketing.figures(DEFAULT)
    assert (fig.sde, fig.down, fig.cut_words) == ("$160,000", "20%", "a fifth")
    assert 'class="band band--ink pain"' in sec and "<form" not in sec and "<svg" not in sec


def test_the_hours_claim_holds_only_while_the_settings_say_forty_listings():
    # "Forty listings is a working week" is the copy's own arithmetic (an hour each); if the settings move, so must the copy
    assert DEFAULT.plans.example_listings == 40


def test_a_cut_is_worded_as_a_fraction_only_when_it_is_one():
    assert [marketing._fraction_words(c) for c in (0.5, 0.25, 0.2, 0.1)] == ["a half", "a quarter", "a fifth", "a tenth"]
    assert [marketing._fraction_words(c) for c in (0.3, 0.4, 0.15)] == ["30%", "40%", "15%"]
    assert [marketing._words(n) for n in (1, 13, 20, 40, 99, 100)] == ["one", "thirteen", "twenty", "forty", "ninety-nine", "100"]


def test_the_sample_section_is_a_link_only(home):
    sec = section(home, "sample")
    t = text(sec)
    assert "Check our maths against your spreadsheet." in t
    assert "Every figure and its formula, for a made-up business, with no email needed. Run your own spreadsheet beside it and compare." in t
    assert '<a class="btn btn--line btn--big" href="/sample">Read the full sample memo</a>' in sec
    assert "<form" not in sec and "<input" not in sec and "Get early access" not in t  # a link, not a sign-up band


def test_the_price_teaser_keeps_every_renewal_term_beside_the_prices(home):
    sec = section(home, "price")
    t = text(sec)
    assert "What it costs when we open." in t
    # three short lines: the free list, the free week and what starts the charge, then one line per plan
    lines = re.findall(r'<p class="cost__lead">(.*?)</p>\s*<p>(.*?)</p>\s*<p class="cost__plans">(.*?)</p>', sec, flags=re.S)
    assert len(lines) == 1
    free, trial, plans = lines[0]
    assert free == "Joining the list is free and takes no card."
    assert trial == ("Charging starts when Equanta opens: 7 days free. A card is needed to start the free week. "
                     "Cancel any time in Settings; we email you at least 3 days before your first charge.")
    assert re.findall(r"<span>(.*?)</span>", plans) == [
        "After the free week, Gold is $49 a month (or $390 a year), renewing until you cancel.",
        "Diamond is $99 a month (or $790 a year), renewing until you cancel."]  # a renewal term beside each price
    assert "For example, a buyer who checks 40 listings over three months uses about 13 checks a month. Gold allows 150." in t
    assert "Launch prices may change." in t and '<a class="link" href="/pricing">See pricing</a>' in sec
    assert "<a class=\"btn" not in sec  # a link, no button
    # the prices and allowances are the settings', and no dollar figure sits anywhere else on the page
    g, d = DEFAULT.plans.gold, DEFAULT.plans.diamond
    assert (g.monthly, g.yearly, g.checks, d.monthly, d.yearly) == (49, 390, 150, 99, 790)
    assert (DEFAULT.plans.trial_days, DEFAULT.plans.reminder_days) == (7, 3)
    rest = text(home.replace(sec, ""))
    assert not re.search(r"\$(49|390|99|790)\b", rest) and "renewing" not in rest and "days free" not in rest.replace("7 free days", "")


def test_the_data_panel_is_closed_under_the_questions_with_its_text_unchanged(home):
    sec = section(home, "faq")
    assert sec.index('class="faq__list"') < sec.index('<details class="panel">')
    assert re.findall(r'<details class="panel"(.*?)><summary>(.*?)</summary>', sec) == [("", "What happens to your data.")]  # closed
    d = text(re.search(r'<details class="panel"><summary>What happens to your data\.</summary>.*?</details>', sec, flags=re.S).group(0))
    assert ("Equanta uses eight numbers and facts from each listing: name, asking price, sales, owner's earnings, industry, years "
            "in business, reason for sale and seller financing. When you click Screen this page, that tab's text goes to your "
            "Equanta site, where Claude, through Anthropic's API, copies out those eight fields.") in d
    assert "Name, asking price, sales, owner's earnings (SDE)" in d and "Industry, years in business, reason for sale, seller financing %" in d
    assert ("Equanta stores the listing text, your status and your notes. Your listings and notes stay private to you.") in d
    assert "Download everything, or delete it all, from Settings. The copy on your Mac stays until you delete it." in d
    assert "Download everything" in d and "Delete all data" in d
    off = text(section(page(screening=False), "faq"))
    assert "When you add a listing through Claude on your Mac, Claude reads that page under your own Claude account." in off


def test_the_page_shows_none_of_the_ai_tells_the_redesign_removed(home):
    # no pill badge, no muted-half headline, no icon rows, no symmetric card grid, nothing centred
    body = re.sub(r"<header.*?</header>|<footer.*?</footer>|<span class=\"ui-bar__brand\">.*?</span>", "", home, flags=re.S)
    assert 'class="pill"' not in home and 'class="muted"' not in home and "<svg" not in body  # only the logo mark draws
    css = (STATIC / "mk-landing.css").read_text()
    assert "text-align: center" not in css and "justify-items: center" not in css and "place-items: center" not in re.sub(r"\.ui-[^{]*\{[^}]*\}|\.glance__ic[^}]*\}", "", css)
    for h2 in re.findall(r"<h2[^>]*>(.*?)</h2>", home, flags=re.S):
        assert "<span" not in h2, h2  # a headline is one voice, not a bold half and a grey half
    # every section after the hero starts with its one headline, and a section never holds a row of equal cards
    for key in ("pain", "how", "lender", "verdicts", "sample", "price", "faq"):
        sec = section(home, key)
        assert sec.count("<h2") == 1 and 'class="card' not in sec and "cols3" not in sec


def test_the_landing_page_works_with_script_off_and_asks_for_no_new_outside_files(home):
    # every section shows its finished state without script: the hidden starts are set by the scripts themselves
    assert "nl-ready" not in home and "is-entering" not in home
    assert 'class="no-js"' in home
    for url in re.findall(r'(?:href|src)="([^"]+)"', home):
        assert not url.startswith(("http", "//")), url
    assert not re.search(r"@import|url\(", (STATIC / "mk-landing.css").read_text())  # no outside fonts or images


def test_small_links_get_a_44px_hit_area_on_a_phone_and_the_hero_buttons_stack_when_narrow():
    landing, site = (STATIC / "mk-landing.css").read_text(), (STATIC / "mk-site.css").read_text()
    # the hero's privacy note, the price teaser's link, the questions' links: padding taken back by the margin
    rule = re.search(r"@media \(max-width: 1023px\) \{\s*(\.hero \.access__note \.link[^{]*)\{([^}]*)\}", landing)
    assert rule and ".cost__text .link" in rule.group(1)
    assert "padding: 12px 0" in rule.group(2) and "margin: -12px 0" in rule.group(2) and "inline-block" in rule.group(2)
    foot = re.search(r"@media \(max-width: 1023px\) \{\s*(\.closing__ask \.link[^{]*)\{([^}]*)\}", site)
    assert foot and ".closing .access__note .link" in foot.group(1) and "padding: 12px 0" in foot.group(2)
    # 12 + 12 on a 20px line is 44px or more, and the margin keeps the lines where they were
    assert re.search(r"@media \(max-width: 399px\) \{ \.hero \.access__acts \{ grid-template-columns: minmax\(0, 1fr\); \}", landing)
    assert ".hero .access__acts .btn { padding: 0 12px;" in landing and "padding-inline: 12px" in landing
    assert marketing.SECONDARY == "See a sample memo"
