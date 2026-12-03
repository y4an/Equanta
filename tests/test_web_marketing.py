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
    # in the footer and once near the verdicts; the footer of /privacy too
    assert home.count(htmllib.escape(DISCLAIMER)) >= 2
    assert DISCLAIMER in text(home) and DISCLAIMER in text(priv)
    assert STATEMENT in text(home) and STATEMENT in text(priv)
    assert "not affiliated with Equanta" in text(home)


def test_mock_labels_tidied():
    # the mocks no longer say "Display only" or "Sample data"; every bar says the example is made up
    doc = marketing.render(csrf="x", nonce="n")
    assert "Display only" not in doc and "Sample data" not in doc
    assert "Debt safety (loan cover)" in doc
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
    assert "Equanta reads the tab you're on when you click, so check" in on
    assert "Equanta can't see the page itself, so check anything important against the listing." in off


def test_the_page_shows_no_extension_popup_and_makes_no_chrome_promise():
    # the Chrome button is off in production, so neither wording of the page claims it
    for doc in (page(), page(screening=False)):
        t = text(doc)
        assert "popup" not in doc and "extension" not in t and "Screen this page in Chrome" not in t.replace(
            "When you click Screen this page, that tab's text", "")
        assert "Works in Chrome" not in t and "in testing" not in t
        assert "Ask Claude on your Mac to save it" in t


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
    assert f'<span class="numline__v">{fig.cut_dscr}×</span>' in page()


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


def test_signed_in_the_early_access_form_gives_way_to_a_plain_line(home):
    doc = signed_in_page()
    assert 'action="/early-access"' not in doc and "data-access>" not in doc and 'name="email"' not in doc
    assert doc.count(marketing.SIGNED_IN_LINE) == 2  # the hero and the close each say it
    assert 'action="/early-access"' in home and marketing.SIGNED_IN_LINE not in home  # signed out is unchanged


# ---------------------------------------------------------------- the front page (copy v4.1)

TERMS = ("Joining the list: free, no card. When it opens: 7 days free, then Gold $49 a month or $390 a year (Diamond $99 / $790), "
         "renews until you cancel; card needed to start; cancel any time in Settings; we email you at least 3 days before your first charge.")
NEEDS_SHORT = "Adding listings needs a Mac and your own Claude account (sold separately)."
D_PLAN_LANDING = ("7 days free, then $49 a month on Gold (or $390 a year), renewing until you cancel. Card needed to start the week. "
                  "Cancel any time in Settings; we email you at least 3 days before your first charge.")
D_NEEDS = ("Adding listings needs a Mac and your own Claude account (Claude is an AI assistant from Anthropic, sold separately). "
           "Your list and memos open on any phone or computer.")
LEAD = ("Save a business for sale you're eyeing, from any site you browse. Equanta checks the price, takes off the pay of someone to "
        "run it, adds the loan payments and tests lower earnings. You get a score, a plain verdict and questions for the seller.")


def whole(x: float) -> str:
    """Round half up to a whole number, as the page does."""
    return str(int(Decimal(str(round(x, 6))).quantize(Decimal(1), rounding=ROUND_HALF_UP)))


def section(doc: str, key: str) -> str:
    return re.search(rf'<section[^>]*id="{key}".*?</section>', doc, flags=re.S).group(0)


def test_head_text_carries_the_short_offer_and_the_notice(home):
    desc = ("Save the businesses for sale you're eyeing. Equanta checks the price and the loan payments, tests lower earnings, "
            "sorts your list and flags what to ask the seller. Screening only, not financial advice. "
            "7 days free, then $49 a month. Cancel any time.")
    og_desc = ("A score, a plain verdict and seller questions for each listing you save. At launch: 7 days free, then from $49 a month, "
               "renewing until you cancel. Card needed; cancel any time in Settings. We email you at least 3 days before any charge.")
    assert "<title>Equanta · Spot the businesses worth a call</title>" in home
    assert marketing.TITLE == "Equanta · Spot the businesses worth a call" and marketing.OG_TITLE == "Spot the businesses worth a call"
    # the link-preview tags (og and twitter) are filled in from these same words by seo.decorate
    served = seo.decorate(home, "https://example.test", "/")
    heads = {k: htmllib.unescape(v) for k, v in re.findall(r'<meta (?:name|property)="([^"]+)" content="([^"]*)"', served)}
    assert heads["description"] == desc
    assert heads["og:title"] == heads["twitter:title"] == "Spot the businesses worth a call"
    assert heads["og:description"] == heads["twitter:description"] == og_desc


def test_the_hero_says_the_outcome_first_and_carries_every_disclosure(home):
    hero = section(home, "hero")
    t = text(hero)
    assert text(re.search(r'<h1 id="hero-h">(.*?)</h1>', home).group(1)).strip() == "Spot the businesses worth a call."
    assert home.count("<h1") == 1
    assert "Early access · For people buying their first business" in t
    # the statement and the one-line promise sit right under the headline; the long lead comes after the card
    assert hero.index("</h1>") < hero.index("hero__statement") < hero.index("hero__promise") < hero.index("<form")
    assert hero.index("<form") < hero.index("hero__visual") < hero.index("hero__more") < hero.index("hero__lead")
    assert '<p class="hero__statement">Screening only, not financial advice.</p>' in hero
    assert '<p class="hero__promise">A score, a plain verdict and questions for the seller.</p>' in hero
    assert LEAD in t
    assert 'placeholder="Your email address"' in hero
    # the primary and the ungated second action, side by side in one row
    acts = re.search(r'<div class="access__acts">(.*?)</div></div>', hero, flags=re.S).group(1)
    assert "Get early access</button>" in acts and '<a class="btn btn--line access__btn" href="/sample">See a finished memo</a>' in acts
    assert "Made-up business. No email needed." in t
    # one terms line (with its Details link to the full terms) and the short needs line, then the form note
    assert f'<p class="access__line">{htmllib.escape(TERMS)} <a class="link" href="/pricing#terms">Details</a></p>' in hero
    assert f'<p class="access__line">{NEEDS_SHORT}</p>' in hero
    assert t.index("Joining the list: free, no card.") < t.index(NEEDS_SHORT) < t.index("Early-access and launch emails only")
    assert hero.count('class="access__line"') == 2  # not three repeated paragraphs
    # the window is real product UI above the fold, labelled where it appears
    assert "Made-up example" in t and "Sample data" not in t
    assert "Made-up example. Even the top of this list gets \"Keep watching\". A high rank isn't a green light." in t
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


def test_every_early_access_button_carries_the_terms_line_and_the_needs_line(home):
    # the hero and the close (the only two forms): the one terms line and the short needs line each time
    for part in (section(home, "hero"), re.search(r'<div class="closing__close".*?</form>', home, flags=re.S).group(0)):
        t = text(part)
        assert TERMS in t and NEEDS_SHORT in t
        assert part.count('class="access__line"') == 2
    assert home.count("<form") == 2  # no email-less sign-up band between them
    # the nav button carries no text of its own: it jumps to the hero form, which carries them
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
    # the first SDE is in the number line, after its plain words; the first DSCR is in a closed panel, after its gloss
    first = t.index("SDE")
    assert t[:first].endswith('Listings call it "Cash Flow" or ')
    first = t.index("DSCR")
    assert t[:first].endswith("Earnings cover the payments (")
    # the first SBA is in the loan check's small print, after the plain words for the rate
    first = t.index("SBA")
    assert t[:first].endswith("the highest margin allowed on this size of ")


def test_the_two_mocks_use_plain_words_only(home):
    # the hero window and the memo cards show no SOP number, DSCR or SDE; the closed panels hold the detail
    win = text(re.search(r'<div class="hero__window.*?</div>\s*</div>\s*</div>\s*</div>\s*<p class="hero__cap"', home, flags=re.S).group(0))
    memo = text(re.search(r'<div class="lit memo-frame">.*?</div>\s*</div>\s*</div>\s*</div>\s*<p class="vnote"', home, flags=re.S).group(0))
    assert "Worth checking" in win and "Red flags" in memo and "Keep watching" in win
    for mock in (win, memo):
        for word in ("SOP 50 10 8.1", "DSCR", "SDE", "SBA"):
            assert word not in mock, word
    assert "SOP 50 10 8.1" in text(section(home, "lender"))  # the detail is still on the page, in the loan check's notes


@pytest.mark.parametrize("screening", [True, False])
def test_words_the_copy_keeps_off_the_page(screening):
    t = text(page(screening=screening))
    low = t.lower()
    for gone in ("works for you", "best first", "no price yet", "every number is checked", "second opinion", "most buyers",
                 "institutional", "automatic", "alerts you", "not a lender's rule", "join the early-access list",
                 "pass on the rest", "doesn't oversell", "every number comes with its source", "no black box",
                 "trusted by", "testimonial", "join thousands"):
        assert gone not in low, gone
    assert not re.search(r"\bbest\b|\bfinds\b|\bsearches\b", low)
    assert "Request early access" not in t and "sample data" not in low


def test_the_how_it_works_band_is_a_numbered_vertical_list(home):
    sec = section(home, "how")
    t = text(sec)
    assert "Three steps. Your first answer is waiting at the end." in t
    steps = re.findall(r'<li class="how__step[^"]*">(.*?)</li>', sec, flags=re.S)
    assert len(steps) == 3 and "<svg" not in sec  # a list down the page, not three icon cards in a row
    css = (STATIC / "mk-landing.css").read_text()
    assert re.search(r"\.how \{[^}]*counter-reset: st; display: grid;", css) and "counter(st, decimal-leading-zero)" in css
    assert not re.search(r"\.how \{[^}]*grid-template-columns", css)
    assert [text(re.search(r"<h3>(.*?)</h3>", s).group(1)).strip() for s in steps] == ["Save a listing.", "Get a verdict.", "Know what to ask."]
    for line in ("Found one on BizBuySell or any other listings site? Ask Claude on your Mac to save it.",
                 "Each number Claude saves must appear in the listing words it copied, or Equanta refuses it.",
                 "Not affiliated with BizBuySell.",
                 "A score out of 100 and one of four plain verdicts, from \"Strong on paper\" to \"Likely a pass\".",
                 "Your listings line up with the highest score on top.",
                 "A one-page memo flags what to check and lists questions for the seller, before you sign an NDA.",
                 "Track each listing with your own status and notes.",
                 "Ask Claude to re-check a saved link, and Equanta records Price down, Price up or Changed.",
                 "Ask for a deep dive, and each finding names its source. Figures found outside the listing are labelled reported, derived, estimate or benchmark."):
        assert line in t, line
    assert "<form" not in sec and "app-frame" not in sec  # no mock windows here


def test_the_loan_check_is_a_number_line_in_plain_words(home):
    sec = section(home, "lender")
    t = text(sec)
    assert "The listing says one thing. The lender will see another." in t
    assert "A business can look great until someone has to run it and a loan has to be paid. Here is one made-up plumbing business, checked." in t
    rows = re.findall(r'<li class="numline__row[^"]*"><span class="numline__k">(.*?)</span> <span class="numline__v">(.*?)</span>', sec)
    assert [(k, v) for k, v in rows] == [
        ("What the seller says the owner earns a year", "$160,000"), ("After paying someone to run it", "$88,000"),
        ("Yearly loan payments", "$57,089"), ("Times that profit pays the yearly loan payments", "1.54×"),
        ("If earnings are 20% lower", "0.98×"),
        ("How far earnings can fall before that number drops under 1.25", "10%")]
    for line in ("Listings call it \"Cash Flow\" or SDE; it's before tax and loan payments.",
                 "Equanta's estimate. A lender works out its own figure from the real books.",
                 "Below 1.0 on these assumptions.", "($16,639)"):
        assert line in t, line
    assert t.count("Equanta's estimate.") == 2  # the loan payments and the cover, each labelled
    # the red row is the lower-earnings one; the arrows and the in-turn landing are CSS and script only
    assert 'class="numline__row numline__row--red"' in sec and "data-numline" in sec
    assert "Equanta's assumptions" in t
    for line in ("$72,000 a year for someone to run it.",
                 "20% down, a 10-year loan at 10.00%. That is today's prime rate plus the highest margin allowed on this size of SBA 7(a) loan; your lender's rate may differ.",
                 "Each assumption is listed in Settings, with its source or marked as an assumption.",
                 "Why 1.25? For an SBA 7(a) loan to buy a business, the SBA's rulebook (SOP 50 10 8.1) asks for at least 1.25. Your lender sets its own bar. Below 1.25 on Equanta's estimate, the memo raises a red flag.",
                 "More checks on every memo. A table shows the same numbers if earnings come in 10, 20 or 30% lower. A flag goes up when the profit looks too high for the sales, because it may be overstated.",
                 "Notes, not scores. If the seller lends you part of the price, Equanta adds those payments too, and notes the bank loan on its own. Each memo also notes how the deal compares with SBA 7(a) rules, such as the 10% minimum down payment. These notes never change the score.",
                 "Made-up example. Screening only, not financial advice. Not affiliated with the SBA."):
        assert line in t, line
    assert t.count("today's prime rate") == 1
    assert "DSCR" not in t and "cushion" not in t and "standby" not in t  # no jargon up front


def test_the_what_if_row_comes_from_the_haircut_table_and_the_numline_row_from_the_cushion():
    fig = marketing.figures(DEFAULT)
    doc = page()
    assert f'<span class="numline__v">{fig.cut_dscr}×</span>' in doc and f'<span class="numline__v">{fig.cushion}</span>' in doc


def test_the_page_follows_the_settings_it_is_given():
    # change the settings and the page's words and figures move with them (nothing is typed into the page)
    from dataclasses import replace
    plans = replace(DEFAULT.plans, trial_days=14, reminder_days=5, example_listings=60,
                    gold=replace(DEFAULT.plans.gold, monthly=59, yearly=480, checks=200))
    other = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.30, dscr_threshold=1.35),
                    stress=replace(DEFAULT.stress, haircuts=(0.10, 0.25, 0.40), concern_below=0.2),
                    verdict=replace(DEFAULT.verdict, move_at=80, call_at=65, watch_at=50), plans=plans)
    t = text(page(cfg=other))
    assert "30% down" in t and "Why 1.35?" in t and "under 1.35" in t
    assert "80 or more, no missing, doubtful or capped numbers, the stated earnings pay the loan payments at least 1.35 times" in t
    assert "65 or more, no missing, doubtful or capped numbers." in t and "50 or more." in t and "below 50." in t
    assert "10, 25 or 40% lower" in t and "If earnings are 25% lower" in t  # nearest the page's 20%
    assert "20% down" not in t
    assert "at least 5 days before your first charge" in t
    assert "7 days free" not in t and "14 days free, then Gold $59 a month or $480 a year (Diamond $99 / $790)" in t
    assert "At launch: 14 days free, then from $59 a month" in other_og(other)


def other_og(cfg) -> str:
    return re.search(r'property="og:description" content="([^"]*)"', page(cfg=cfg)).group(1)


def test_the_verdicts_section_is_big_type_and_one_memo(home):
    sec = section(home, "verdicts")
    t = text(sec)
    assert "Some deals don't add up. Equanta says so." in t
    assert ("Every listing gets the same first pass on its own numbers: the price against the earnings, the loan payments, and "
            "earnings that look too good. Then one plain verdict sorts it. You decide what earns a call.") in t
    assert ("This made-up gift shop says its earnings (SDE) are 57% of sales. With no benchmark for the industry, we flag anything "
            "over 50%, because the earnings may be overstated. Here Equanta caps the scores at 50 and shows the 90 it would have had. "
            "First thing to ask the seller for: the tax returns.") in t
    for line in ("Strong on paper. Strong on every count we check, including your own ratings.",
                 "Worth a call. Promising, with a few things to check first.",
                 "Keep watching. Mixed. Wait for more facts or a lower price.",
                 "Likely a pass. Weak numbers or serious red flags."):
        assert line in t, line
    assert "no missing" not in t and "75 or more" not in t  # the exact rules sit in the closed panel
    assert '<a class="btn btn--line btn--big" href="/sample">Read the full sample memo</a>' in sec
    assert "Every figure and its formula. Made-up business, no email needed." in t
    assert "Labels sort listings. They don't tell you to buy." in t and DISCLAIMER in t
    assert 'data-moment="liquid-type"' in sec and home.count("data-moment=") == 1
    assert "Check each one with the seller before going further." in t


def test_the_comparison_is_a_plain_table(home):
    sec = section(home, "compare")
    assert "You can do all this in a spreadsheet. For every listing." in text(sec)
    heads = re.findall(r'<th scope="col">([^<]*)</th>', sec)
    assert heads == ["The job", "By hand", "With Equanta"]
    rows = re.findall(r'<tr><th scope="row">([^<]*)</th><td[^>]*>([^<]*)</td><td[^>]*>([^<]*)</td></tr>', sec)
    assert len(rows) == 6
    assert rows[2] == ("Is the price high for this trade?", "Look up a benchmark",
                       "Compared with a sourced industry figure where we have one")
    assert "The maths is the same as your spreadsheet. The sample memo shows every formula, so check ours against yours." in text(sec)


def test_there_is_no_mid_page_sign_up_band(home):
    # a band with a button and no email field is gone: the price is in the questions and on its own page
    assert 'id="cta"' not in home and "cta__" not in home and "What happens next" not in text(home)
    assert "launch month" not in text(home).lower() and "Launching" not in text(home)


def test_the_proof_panels_are_closed_and_hold_the_method(home):
    sec = section(home, "math")
    t = text(sec)
    assert "Check our work. Every point is shown." in t
    assert ("Listing numbers trace back to the listing's own words; outside figures are labelled reported or estimate. "
            "Every score shows its parts. Open a panel to see the method.") in t
    panels = re.findall(r'<details class="panel"(.*?)><summary>(.*?)</summary>', sec)
    assert [(a, b) for a, b in panels] == [("", "Every number has its quote."), ("", "How the score adds up, and what each verdict needs."),
                                           ("", "The formulas and the dated rate."), ("", "What happens to your data.")]  # none open
    assert "verdict.py" not in home and "_label(" not in home
    for line in ("A number Claude saves must appear in a quote copied from the listing, or Equanta refuses it.",
                 "That proves the number was copied right, not that the seller's number is true. The \"earnings 20% lower\" test and your accountant are for that.",
                 "Figures found outside the listing are labelled reported, derived, estimate or benchmark, with their source."):
        assert line in t, line
    assert "Earnings cover the payments (DSCR) = what's left after paying someone to run it ÷ yearly loan payments." in t
    assert t.index("Earnings cover the payments (DSCR) =") < t.index("(DSCR: earnings cover the payments")  # the plain gloss, then the term
    assert "multiple = price ÷ SDE" in t and "The main formulas" in t
    assert "DSCR = (SDE − manager's pay) ÷ (bank + seller-note payments)" in t
    assert "payment = L × r ÷ (1 − (1 + r)^−n)" in t and "L is the loan, r the monthly rate and n the number of monthly payments." in t
    assert ("The bank rate is dated. It shows when prime was last checked (7.00%, 26 Nov 2026), and every memo repeats that "
            "date. The other assumptions are listed on the Settings page; sourced ones name the source, the rest are marked "
            "as assumptions.") in t
    assert ("scores a listing on its own numbers: price, cash return, whether earnings cover the loan, red flags and "
            "missing data. You see each part, its weight and the points it adds.") in t
    assert ("adds what matters if you won't run it yourself: how hands-off it is, how risky, whether sales will last, "
            "whether the claims hold up. These ratings come from Claude when you ask, each citing a source. They are "
            "judgement, not maths. Until you ask, each counts as a cautious 40.") in t
    assert "Scored against the sourced Plumbing median; without a benchmark the 2–6x default range applies." in t
    assert "before taxes and other costs (made-up example)" in t
    assert "Every assumption is listed" not in t and "Every number is checked" not in t
    # the data panel: the Mac wording, the field list and the Download and Delete card
    d = text(re.search(r'<details class="panel"><summary>What happens to your data\.</summary>.*?</details>', sec, flags=re.S).group(0))
    assert "Equanta uses eight numbers and facts from each listing" in d and "Name, asking price, sales, owner's earnings (SDE)" in d
    assert "Download everything" in d and "Delete all data" in d


def test_the_verdict_rules_match_the_code(home):
    # panel 2 says what verdict.py requires; the numbers are the settings', and the labels are the code's
    from equanta.verdict import CALL, MOVE, PASS, WATCH
    t = text(section(home, "math"))
    assert "The score is Full picture once a listing is saved; otherwise it is On paper." in t
    assert (f"{MOVE}: 75 or more, no missing, doubtful or capped numbers, the stated earnings pay the loan payments at least 1.25 "
            "times, and at least 3 of the 4 buyer factors rated.") in t
    assert f"{CALL}: 60 or more, no missing, doubtful or capped numbers." in t
    assert f"{WATCH}: 45 or more." in t and f"{PASS}: below 45." in t and "These cut-offs are our defaults." in t
    assert DEFAULT.verdict.min_rated_to_rush == 3


def test_what_this_cant_tell_you_is_visible_under_the_panels(home):
    sec = section(home, "math")
    block = sec[sec.index('<div class="unknowns">'):]
    assert "<details" not in block
    t = text(block)
    for line in ("What this can't tell you", "It reads the listing, not the seller's books. Your accountant reads the books.",
                 "It doesn't search for listings. It checks the ones you save.",
                 "It isn't a loan decision. Equanta is not a lender or broker. Your lender decides."):
        assert line in t, line
    assert "What Equanta can't do" not in home and 'id="limits' not in home and "#limits" not in home


def test_sections_run_in_the_final_order(home):
    ids = re.findall(r'<section[^>]*\bid="([^"]+)"', home)
    assert ids == ["hero", "how", "lender", "verdicts", "compare", "math", "faq"]
    assert home.index('id="faq"') < home.index('id="access"') < home.index("</footer>")  # the close is last, in the footer
    # no two neighbours share a ground: white, ink, white, grey, white, grey, white
    grounds = re.findall(r'<section class="([^"]*)" id="(?:how|verdicts|math)"', home)
    assert grounds == ["band band--ink", "section ground-surface", "section ground-surface"]


def test_the_questions_section(home):
    sec = section(home, "faq")
    items = re.findall(r'<details class="faq__item"( open)?><summary>(.*?)</summary>(.*?)</details>', sec, flags=re.S)
    assert [htmllib.unescape(q) for _, q, _ in items] == [
        "I've never bought a business. Is this for me?", "What do I need?",
        "The seller's numbers might be padded. What good is a score on them?", "What does it cost?",
        "Why not just use my own spreadsheet?", "Does Equanta find listings for me?",
        "Can I trust numbers an AI pulled off a page?", "Is this financial advice? Will a bank accept it?"]
    assert [bool(o) for o, _, _ in items] == [True, True, True, False, False, False, False, False]  # the top three open
    t = text(sec)
    for line in (
        "Yes. It's built for first-time buyers. Numbers come with plain words for what they mean and what to ask next.",
        D_NEEDS + " You save listings by asking Claude, from any listings site you browse.",
        "That's why Equanta tests them. It shows what happens if earnings come in 10, 20 or 30% lower, flags earnings that look too high, and lists what to check.",
        "It can't see the real books. Your accountant can, and the memo tells you what to ask for.",
        "Gold is $49 a month or $390 a year. Diamond is $99 a month or $790 a year. " + D_PLAN_LANDING + " Launch prices may change.",
        "You can, and you should compare. The sample memo shows every figure with its formula, so check ours against yours.",
        "a memo you didn't have to write, and a record of price changes when you re-check.",
        "No. Equanta doesn't search for listings. Save listings from the sites you already browse, and it scores and ranks the ones you save.",
        "That proves the number was copied right, not that the seller's number is true. A figure found outside the "
        "listing is shown as a labelled outside source. The maths is fixed code, not AI: "
        "the same saved numbers always give the same On paper score. Equanta reads the tab you're on when you click, so check anything "
        "important against the listing.",
        "No. It is not financial advice, and a bank won't treat it as underwriting. It helps you pick which listings deserve your time. "
        "Your lender, accountant and lawyer decide the rest. Equanta is not a lender or broker.",
    ):
        assert line in t, line
    assert "It reads the listing, not the seller's financial statements." not in t  # v3's last sentence is cut
    assert "Every number comes with" not in t
    assert "Equanta can't see the page itself, so check anything important against the listing." in text(section(page(screening=False), "faq"))
    assert '<a class="link" href="/pricing">See pricing</a>' in sec and "<script" not in sec


def test_the_close_is_in_the_footer_with_the_disclosures(home):
    close = re.search(r'<div class="closing__close".*?</form>', home, flags=re.S).group(0)
    t = text(close)
    assert "Have the memo written before you call the broker." in t
    assert "Get early access. Your free week can start when Equanta opens." in t
    for line in (TERMS, NEEDS_SHORT, "Details", "Early-access and launch emails only, with an unsubscribe link in every email. Privacy"):
        assert line in t, line
    done = text(page(state="done"))
    assert done.count("One email when Equanta opens, with a link to start your 7 free days. Joining the list isn't a trial: no card, no charge. "
                      + D_NEEDS) == 2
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
    from equanta.web.views.listing import NO_FLAGS
    t = text(home)
    plumb, gift = results["Sample Co B - Residential Plumbing"], results["Sample Co G - Gift Shop"]
    assert t.count(stress_sentence(plumb.metrics, DEFAULT)) == 3  # the hero window, the memo card, the proof panel
    assert NO_FLAGS.split(". ")[0] + "." in t and "does not mean there are none" not in t
    for p in plumb.parts:  # the part names the score table prints
        assert p.name in t, p.name
    assert "Why this score" in t
    assert gift.flags[1] in t  # "Only 2 years in business (under 3)"
    assert "Portfolio" in t and "Saved listings" not in t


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
    for sel in (".access__acts", ".access__line", ".band--ink", ".how__step", ".numline__row--red", ".cmp", ".panel",
                ".hero__promise", ".hero__more", ".faq__item", ".unknowns", ".bill", ".plans__grid", ".early__box", ".choose__opt", ".both li::before"):
        assert sel in css, sel
    site = (STATIC / "mk-site.css").read_text()
    for gone in (".hero", ".numline", ".gauge", ".dgm", ".popup", ".vlabel", ".cta ", ".proof", ".ui-split", ".ui-line"):
        assert not re.search(re.escape(gone) + r"(?![\w-])", site), gone  # the landing rules left the shared sheet


def test_the_phone_hero_puts_the_card_right_after_the_form():
    # on a phone: headline, promise, email and buttons, the one terms line, then the open listing (score and verdict)
    css = (STATIC / "mk-landing.css").read_text()
    phone = css[css.index("@media (max-width: 639px) {\n  .hero__window"):]
    phone = phone[:phone.index("\n}\n")]
    assert ".hero .pill { display: none; }" in phone
    assert ".hero .access__cell { display: contents; }" in phone  # the two buttons share a row
    sheet = css[css.index(".ui-split { display: flex; flex-direction: column; }"):]
    assert ".ui-split .ui-listing { order: -1; }" in sheet[:200]  # the verdict card first, the ranked list under it
    assert ".ui-split .ui-top { display: none; }" in sheet[:400]
    # the long lead is a block after the card, in the page order that a phone follows
    doc = page()
    hero = section(doc, "hero")
    assert hero.index("hero__visual") < hero.index("hero__more") < hero.index('class="hero__lead"')


def test_the_landing_sheet_adds_no_gradient_badge_or_side_border_card():
    css = (STATIC / "mk-landing.css").read_text()
    assert "radial-gradient" not in css and "conic-gradient" not in css
    assert all("linear-gradient(rgba(255, 255, 255, .08)" in m or "linear-gradient(90deg, rgba(255, 255, 255, .08)" in m
               for m in re.findall(r"linear-gradient\([^)]*\)[^,;]*", css))  # only the brand's grid lines on the blue frame
    assert not re.search(r"border-(?:left|right)\s*:\s*[3-9]px", css)
    assert not re.search(r"\.[\w-]*(?:badge|live|pulse)[\w-]*\s*\{[^}]*animation", css)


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
                      r'<span class="ui-list__score">([^<]+)</span>', home)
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
    assert "no missing, doubtful or capped numbers" in text(page(screening=False))
    assert "Strong on paper: 75 or more, no red flags" not in text(page(screening=False))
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
