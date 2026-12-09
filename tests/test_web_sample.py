"""The public sample memo at /sample: open to everyone, made up, and computed by the real pipeline."""

import csv
import html as htmllib
import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from decimal import Decimal

import pytest

from conftest import DEFAULT, ROOT
from equanta.ingest import parse_row, read_listings
from equanta.report import DISCLAIMER, money, ratio
from equanta.scoring import factor_parts, score_listing
from equanta.stress import stress_sentence
from equanta.verdict import verdict
from equanta.web.site import _RealViews
from equanta.web.views import sample
from equanta.web.views.marketing import FORM_NOTE
from test_web_site import Env

FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
CSS = ROOT / "src" / "equanta" / "web" / "static" / "mk-site.css"
NAME = "Sample Co B - Residential Plumbing"
FULL_ROW = dict(  # a made-up row with a red flag and a seller note (fixture row A), to test the full sections
    name="Sample Co A - HVAC Service", asking_price="$600,000", revenue="$1,500,000", sde="$200,000",
    industry="HVAC", years_in_business="18", reason_for_sale="Owner retiring", seller_financing_pct="10%")


def text(doc: str) -> str:
    doc = re.sub(r"<!--.*?-->", " ", doc, flags=re.S)
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", doc)))


def sample_of(row: dict) -> "sample.Sample":
    """The sample page's object for a different row (the same steps as sample.build)."""
    l = parse_row(1, row)
    r = score_listing(l, DEFAULT)
    r.factors = factor_parts(l, r.total, DEFAULT)
    return sample.Sample(l, r, r.full_total)


@pytest.fixture(scope="module")
def site():
    return Env(views=_RealViews())


@pytest.fixture(scope="module")
def doc(site):
    r = site.browser().get("/sample")
    assert r.status == 200
    return r.body


@pytest.fixture(scope="module")
def shown(doc):
    return text(doc)


@pytest.fixture(scope="module")
def built():
    return sample.build(DEFAULT)


# ---------------------------------------------------------------- the route

def test_open_to_a_signed_out_visitor(site):
    r = site.browser().get("/sample")
    assert r.status == 200
    assert "Sign in" in r.body  # the signed-out bar, not a redirect to sign-in


def test_the_page_is_a_full_document_with_one_h1(doc):
    assert doc.startswith("<!doctype html>") and doc.rstrip().endswith("</html>")
    assert doc.count("<h1") == 1 and doc.count("<main") == 1
    assert "<title>Sample memo · Equanta</title>" in doc
    assert f'rel="canonical" href="{DEFAULT.site.base_url}/sample"' in doc
    assert 'content="noindex"' not in doc


def test_it_is_listed_in_the_sitemap_and_not_blocked(site):
    assert "/sample" in DEFAULT.site.sitemap_paths
    xml = site.browser().get("/sitemap.xml").body
    urls = [u.text for u in ET.fromstring(xml).iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert f"{DEFAULT.site.base_url}/sample" in urls
    assert "/sample" not in site.browser().get("/robots.txt").body


def test_the_marketing_page_links_to_it(site):
    home = site.browser().get("/").body
    assert '<a class="btn btn--line btn--big" href="/sample">Read the full sample memo</a>' in home
    assert '<a class="btn btn--line access__btn" href="/sample">See a sample memo</a>' in home  # the hero's second action


def test_only_get_is_allowed(site):
    assert site.browser().post("/sample", {}).status in (403, 404, 405)


# ---------------------------------------------------------------- what it must say

def test_has_the_exact_disclaimer(shown):
    assert DISCLAIMER == ("Screening only. Verify tax returns, bank statements, and quality of earnings "
                          "with a lawyer and accountant before any purchase.")
    assert shown.count(DISCLAIMER) >= 2  # top and bottom of the memo (the footer repeats it)


def test_is_clearly_labelled_as_made_up(doc, shown):
    assert "Made-up example" in shown
    assert re.search(r"<h1[^>]*>See a full Equanta memo, start to finish\.</h1>", doc)
    assert "The business, seller and numbers are made up for this page." in shown
    assert "doesn't exist" not in shown and "nothing is for sale" not in shown


def test_has_every_section_of_a_memo(doc):
    heads = re.findall(r"<h2>([^<]+)</h2>", doc)
    assert heads == ["The listing's numbers", "Every figure and its formula", "Can the business cover the loan?",
                     "If earnings are lower (add-back haircut)", "Can you afford it?", "The score, part by part",
                     "At a glance", "What to ask the seller"]  # the seller-note and red-flag sections show only with content


def test_no_internal_names(doc):
    # the page nonce is random text, so it can hold any short word by chance: drop it before searching
    page = re.sub(r"""nonce(=["']|-)[A-Za-z0-9_+/=-]*""", "nonce", doc)
    low = page.lower().replace(DEFAULT.site.base_url, "")  # the site address is public
    for word in ("chairman", "ceo", ".reports", ".claude", "claude.md", "playbook", "/equanta", "/recheck",
                 "internal"):
        assert word not in low, word


# ---------------------------------------------------------------- the numbers are the pipeline's

def test_the_made_up_row_is_the_fixture_row():
    with FIXTURE.open(newline="", encoding="utf-8-sig") as f:
        row = next(r for r in csv.DictReader(f) if r["name"] == NAME)
    assert row == sample.SAMPLE_ROW


def test_the_result_is_the_real_pipeline(built):
    fixture = next(l for l in read_listings(FIXTURE) if l.name == NAME)
    real = score_listing(fixture, DEFAULT)
    assert built.result.metrics == real.metrics
    assert built.result.total == real.total
    assert built.full_total == sum(p.points for p in factor_parts(fixture, real.total, DEFAULT))


def test_headline_scores_match_the_marketing_page_and_on_paper_is_first(built, shown, site):
    assert (sample.whole(built.full_total), sample.whole(built.result.total)) == ("57", "71")
    home = site.browser().get("/").body
    assert "Full picture 57, On paper 71" in home  # the hero this page is linked from
    assert f"{sample.whole(built.full_total)} out of 100 Full picture" in shown
    assert f"{sample.whole(built.result.total)} out of 100 On paper" in shown
    assert shown.index("out of 100 On paper") < shown.index("out of 100 Full picture")
    for meaning in sample.SCORE_MEANS.values():
        assert meaning in shown  # a plain line says what each score is
    label = verdict(built.result, DEFAULT).label  # the real verdict: 57 Full picture is Keep watching
    assert label == "Keep watching" and f"Verdict: {label}" in shown
    for hero in ('class="ui-verdict">Keep watching<', "Sample Co B - Residential Plumbing, Keep watching, Full picture"):
        assert hero in home, hero  # the front page shows the same verdict
    assert "Your first read on whether it deserves a call." in shown
    assert "A screening label, not a recommendation." not in shown


def test_every_metric_is_shown_with_its_pipeline_value(built, shown):
    m = built.result.metrics
    for figure in (ratio(m.multiple, "×"), ratio(m.price_to_revenue), money(m.manager_salary),
                   money(m.cash_flow_for_debt), money(m.loan), f"{m.annual_rate:.2%}", money(m.monthly_payment),
                   money(m.annual_debt_service), ratio(m.dscr), ratio(m.dscr_bank_only), money(m.breakeven_sde),
                   f"{m.sde_cushion:.0%}", f"{m.cash_return:.0%}"):
        assert figure in shown, figure


def test_formulas_use_the_settings_not_typed_numbers(shown):
    a, sn = DEFAULT.assumptions, DEFAULT.seller_note
    assert f"asking price × (1 − {a.down_payment:.0%} down) − seller note" in shown
    assert f"n = {a.term_years:g} years × 12" in shown
    assert f"{sn.annual_rate:.2%} over {sn.term_years:g} years, starting after {sn.standby_years:g} years on standby" in shown
    assert "L × r ÷ (1 − (1 + r)^−n)" in shown and "(cash flow for debt) ÷ (bank + seller note payments)" in shown


def test_changing_the_settings_changes_the_page():
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.30))
    page = text(sample.render(nonce="n", cfg=cfg, contact="a@b.co"))
    assert "(1 − 30% down)" in page and "(1 − 20% down)" not in page
    other = sample.build(cfg).result.metrics
    assert money(other.loan) in page and money(other.loan) != money(sample.build(DEFAULT).result.metrics.loan)


def test_the_stress_test_is_there_and_in_plain_words(built, shown):
    assert stress_sentence(built.result.metrics, DEFAULT) in shown
    assert "It sits beside the score." in shown
    for gone in ("never changes a score", "not a red flag", "Display only", "never scored"):
        assert gone not in shown, gone


def test_both_score_tables_show_each_part_and_it_adds_up(built, doc, shown):
    r = built.result
    for p in r.parts:
        assert sample.whole(p.points) in shown
        assert f"{p.weight:.0%}" in shown
    assert [p.name for p in r.factors] == ["On paper", "Hands-off", "Risk exposure", "Revenue durability",
                                           "Claims hold up", "Industry fit"]
    tfoots = re.findall(r'<tfoot><tr><th scope="row">([^<]+)</th>.*?<td class="sx-n" data-label="Points">([\d.]+)</td></tr></tfoot>', doc)
    assert tfoots == [("On paper", sample.whole(r.total)), ("Full picture", f"{built.full_total:.2f}")]
    assert f"Unrated, counted as {DEFAULT.factors.unrated_score:g}" in shown


def test_empty_sections_are_dropped(built, doc, shown):
    assert built.listing.seller_financing_pct is None and built.result.metrics.seller_financing == 0
    assert not built.result.red_flags
    assert "Seller note and bank-only cover" not in doc and "Red flags to verify" not in doc
    assert "No seller note in this listing" not in shown and "No red flags found" not in shown
    assert sample._standby(built, DEFAULT) == "" and sample._flags(built) == ""
    assert sample.section("Title", "") == ""


def test_a_listing_with_a_note_and_a_flag_keeps_both_sections(monkeypatch):
    monkeypatch.setattr(sample, "SAMPLE_ROW", FULL_ROW)
    s = sample.build(DEFAULT)
    m = s.result.metrics
    out = sample.render(nonce="n", cfg=DEFAULT, contact="a@b.co")
    page = text(out)
    assert s.result.red_flags and m.seller_financing > 0
    assert re.findall(r"<h2>([^<]+)</h2>", out)[4:] == ["Seller note and bank-only cover", "Can you afford it?",
                                                       "The score, part by part", "At a glance", "Red flags to verify", "What to ask the seller"]
    section = out[out.index("<h2>Seller note and bank-only cover</h2>"):out.index("<h2>Can you afford it?</h2>")]
    assert "<table" in section
    for figure in (ratio(m.dscr_bank_only), ratio(m.dscr), money(m.seller_financing), money(m.loan),
                   money(m.annual_debt_service), money(m.seller_annual_debt_service)):
        assert figure in page, figure
    assert f"{DEFAULT.seller_note.standby_years:g} years (a standby period)" in page
    for flag in s.result.red_flags:
        assert flag in page
    assert any(s.result.red_flags[0] in q for q, _ in sample.questions(s, DEFAULT))


def test_questions(built, doc, shown):
    qs = sample.questions(built, DEFAULT)
    assert len(qs) >= 4
    assert any("tax returns" in q for q, _ in qs)
    assert any(built.listing.reason_for_sale in q for q, _ in qs)
    assert len(re.findall(r'<li><p class="sx-q">', doc)) == len(qs)
    assert "is unrated here" not in shown


def test_the_earnings_cut_table_is_the_memos(built, doc, shown):
    from equanta.haircut import EXPLAIN, haircut_table, cells, headers
    t = haircut_table(built.result, DEFAULT)
    assert t.rows and EXPLAIN in shown
    section = doc[doc.index("<h2>If earnings are lower"):doc.index("<h2>The score, part by part</h2>")]
    assert "<table" in section
    for row in t.rows:
        for c in cells(row):
            assert c in text(section), c
    for h in headers(DEFAULT):
        assert h in text(section), h


def test_a_red_flag_becomes_a_question():
    s = sample_of(dict(sample.SAMPLE_ROW, years_in_business="1"))
    assert s.result.red_flags
    assert any(s.result.red_flags[0] in q for q, _ in sample.questions(s, DEFAULT))
    assert s.result.red_flags[0].split(";")[0][:20] in text(sample._flags(s))


def test_listing_text_is_escaped():
    s = sample_of(dict(sample.SAMPLE_ROW, reason_for_sale="<script>alert(1)</script>"))
    out = sample._inputs(s) + sample._questions(s, DEFAULT)
    assert "<script>" not in out and "&lt;script&gt;" in out


# ---------------------------------------------------------------- accessible, and works at every width

def test_tables_have_captions_and_headers_and_nothing_to_scroll(doc):
    tables = re.findall(r"<table\b.*?</table>", doc, flags=re.S)
    assert len(tables) >= 5
    for t in tables:
        assert "<caption" in t and '<th scope="col"' in t and '<th scope="row">' in t
    # only the table wrappers, which can scroll sideways on mid-size screens, are keyboard stops
    assert doc.count('tabindex="0"') == doc.count('role="region"') == doc.count('<div class="sx-wrap"')
    assert "<th>" not in doc  # every header cell says what it heads


def test_the_score_tables_name_each_figure_for_the_stacked_rows(doc):
    parts = "".join(re.findall(r'<table class="sx sx--parts".*?</table>', doc, flags=re.S))
    cells = re.findall(r'<td class="sx-n" data-label="([^"]+)">', parts)
    assert set(cells) == {"Weight", "Score", "Points"}
    assert "/100</td>" in parts  # each score reads as out of 100


def test_headings_do_not_skip_a_level(doc):
    levels = [int(n) for n in re.findall(r"<h([1-6])\b", doc)]
    assert levels[0] == 1
    assert all(b - a <= 1 for a, b in zip(levels, levels[1:]))


def test_page_has_skip_link_viewport_and_way_back(doc):
    assert 'class="skip-link" href="#top"' in doc and 'name="viewport"' in doc
    assert 'href="/"' in doc and "Back to Equanta" in doc


def test_no_inline_styles_and_every_class_is_styled(doc):
    assert " style=" not in doc
    css = CSS.read_text()
    for cls in set(re.findall(r'class="(sx-[a-z-]+)', doc)):
        assert f".{cls}" in css, cls


def test_phone_rules_exist():
    css = CSS.read_text()
    sx = css[css.index("/sample: one made-up memo"):]
    assert "overflow-x: auto" in sx and "@media (max-width: 639px)" in sx and "@media (max-width: 767px)" in sx


# ---------------------------------------------------------------- the plain-words review fixes

def test_stacked_rows_and_the_anchor_offset_are_in_the_stylesheet():
    css = CSS.read_text()
    sx = css[css.index("/sample: one made-up memo"):]
    phone = sx[sx.index("@media (max-width: 639px)"):]
    for rule in (".sx tr { display: flex;", ".sx thead { position: absolute;", ".sx td:empty { display: none; }",
                 ".sx--parts td[data-label]::before"):
        assert rule in phone, rule
    assert ".access, .access--done { scroll-margin-top: calc(var(--nav)" in (CSS.parent / "mk-landing.css").read_text()


def test_one_join_button_follows_the_header_block(doc):
    head_end = doc.index("</div>", doc.index('class="sx-head"'))
    cta = doc.index('<a class="btn btn--primary" href="/#access-hero">Get early access</a>')
    assert head_end < cta < doc.index("<h2>")
    assert doc.index('class="sx-intro"') < doc.index('class="sx-head"') < cta
    assert doc.count('<a class="btn btn--primary" href="/#access-hero">Get early access</a>') == 2  # top and bottom
    near = text(doc[cta:doc.index("<h2>")])
    assert "Screening only, not financial advice." in near and FORM_NOTE in near
    assert "price" not in FORM_NOTE.lower()


def test_no_price_claims_in_the_page_body(doc):
    body = text(doc[doc.index("<main"):doc.index("</main>")]).lower()
    for word in ("free", "no card", "credit card", "$/month"):
        assert word not in body, word


def test_plain_words_replace_the_jargon(shown):
    assert "the same calculations Equanta runs on a real listing" in shown
    assert "the same code that screens" not in shown
    assert "the bank's base rate (prime)" in shown
    assert "Equanta's default view of plumbing: 75 of 100" in shown
    assert "Your settings rate" not in shown


def test_hvac_keeps_its_capitals_in_the_fit_words():
    from equanta.models import ScorePart
    assert sample._fit_words(ScorePart("Industry fit", "HVAC", 80.0, 0.05)) == "Equanta's default view of HVAC: 80 of 100"


# ---------------------------------------------------------------- the footer link

def test_footer_links_to_the_sample_memo_on_the_public_pages(site, doc):
    from equanta.web.views.layout import footer_links
    assert ("/sample", "Sample memo") in footer_links(False, "")
    assert ("/sample", "Sample memo") not in footer_links(True, "")  # signed-in app pages carry no sample data
    home = site.browser().get("/").body
    for page in (home, doc):
        assert '<a class="foot-link" href="/sample">Sample memo</a>' in page


# ---------------------------------------------------------------- the 2026-11-30 UI review fixes

def test_the_wording_the_review_asked_for(shown):
    assert "Claude rates these on request, and every rating cites a source." in shown
    assert "Claude rates those only when you ask" not in shown
    assert "Present and readable" not in shown
    assert "Check it" not in shown  # the sample's eight facts all read fine


def test_phone_rules_for_the_totals_rule_and_the_button_order():
    css = CSS.read_text()
    phone = css[css.index("/sample: one made-up memo"):]
    phone = phone[phone.index("@media (max-width: 639px)"):]
    assert ".sx tfoot th, .sx tfoot td { border-top: 0; }" in phone  # one rule on the totals row, not two
    assert ".sx-top > .sx-intro, .sx-top > .sx-head { order: 1; }" in phone  # the button sits above them
    assert ".sx--cuts td[data-label]::before" in phone


def test_scrolling_tables_are_labelled_keyboard_regions(doc):
    wraps = re.findall(r'<div class="sx-wrap"[^>]*>', doc)
    assert wraps
    for w in wraps:
        assert 'tabindex="0"' in w and 'role="region"' in w
        label = re.search(r'aria-label="([^"]*)"', w)
        assert label and label.group(1).strip()
    assert 'aria-label="Earnings cut by each step table, scrolls sideways"' in doc


def test_full_picture_rows_add_up_to_the_shown_total(built, doc):
    # each Full picture row shows two decimals, so the rows add up to the total printed under them
    shown = [f"{p.points:.2f}" for p in built.result.factors]
    assert sum(Decimal(x) for x in shown) == Decimal(f"{built.full_total:.2f}")
    cells = re.findall(r'<td class="sx-n" data-label="Points">([\d.]+)</td>', doc.split("<caption class=\"sx-cap\">Full picture: On paper plus")[1])
    assert cells == shown + [f"{built.full_total:.2f}"]  # the six rows, then the total
    assert "the Full picture points show two decimals so the rows add up" in doc


def test_the_front_page_honours_a_custom_config():
    # "/" is built from the site's own settings, like /sample (not the shipped defaults)
    other = replace(DEFAULT, verdict=replace(DEFAULT.verdict, move_at=80, call_at=65, watch_at=50),
                    stress=replace(DEFAULT.stress, haircuts=(0.10, 0.25, 0.40), what_if_cut=0.40))
    body = Env(views=_RealViews(), cfg=other).browser().get("/").body
    t = text(body)
    assert "10, 25 or 40% lower" in t and "If earnings are 40% lower" in t  # the front page follows the site's cuts
    base = text(Env(views=_RealViews()).browser().get("/").body)
    assert "10, 20 or 30% lower" in base and "If earnings are 20% lower" in base


# --- Can you afford it? ---

def test_the_sample_shows_the_panel_on_made_up_add_backs(doc, shown):
    for line in ("Can you afford it?", "Highest price the earnings support: $",
                 "This assumes the SBA minimum: 10% down, a 10-year loan, no seller payments during the loan.",
                 "Screening only, not financial advice."):
        assert line in shown, line
    total = sum(a.amount for a in sample.SAMPLE_ADDBACKS)
    assert total <= parse_row(1, sample.SAMPLE_ROW).sde  # an add-back is part of the SDE
    for a in sample.SAMPLE_ADDBACKS:
        assert a.label in shown and money(a.amount) in shown
    assert "reject" in shown and "need proof" in shown and "accept" in shown
    assert "Earnings a lender would count: $142,000 (of $160,000). Without proof: $119,000." in shown


def test_the_sample_panel_has_no_cash_and_leaves_the_scores_alone():
    s = sample.build(DEFAULT)
    plain = score_listing(s.listing, DEFAULT)
    assert s.result.total == plain.total and not s.listing.addbacks
    html = text(Env(views=_RealViews()).browser().get("/sample").body)
    assert "Your cash covers" not in html and "Add the cash you can put in" not in html


def test_the_sample_add_back_table_names_each_figure_for_the_phone(doc):
    table = re.search(r'<table class="sx sx--addbacks">.*?</table>', doc, re.S).group(0)
    assert table.count('data-label="Lenders usually"') == len(sample.SAMPLE_ADDBACKS)
    assert table.count('data-label="Amount"') == len(sample.SAMPLE_ADDBACKS)
    assert "sx--addbacks td[data-label]::before" in CSS.read_text()
