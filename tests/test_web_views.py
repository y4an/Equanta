"""Server-rendered pages: layout, Home, Portfolio and Sign-in.

The results are real: fixture rows saved into a portfolio dict, parsed and
scored through the normal pipeline, so Full picture, verdicts and badges are
the product's own. Names are renamed so no fixture wording is mistaken for
page content.
"""

import datetime
import html as htmllib
import re
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta import portfolio
from equanta.changes import badges
from equanta.ingest import read_listings
from equanta.models import FIELDS
from equanta.portfolio import to_listings
from equanta.report import DISCLAIMER, money
from equanta.scoring import score_all
from equanta.verdict import CALL, MOVE, verdict
from equanta.web.views import home, layout, portfolio as portfolio_view, signin
from equanta.web.views.layout import e

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
STATIC = ROOT / "src" / "equanta" / "web" / "static"
TODAY = "2026-11-27"
OLD = "2026-01-05"  # long before any recent window
NONCE = "n0nce-abc123"
CSRF = "csrf-token-xyz"
ACCOUNT = "owner@mail.test"
KW = dict(nonce=NONCE, csrf=CSRF, account=ACCOUNT)


def text(html: str) -> str:
    """Visible text: tags dropped, line breaks as spaces, entities decoded."""
    s = re.sub(r"<br[^>]*>", " ", html)
    s = re.sub(r"<script.*?</script>", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    return " ".join(htmllib.unescape(s).split())


def section(html: str, marker: str) -> str:
    """From the tag holding `marker` to the end of that top-level section."""
    start = html.index(marker)
    start = html.rfind("<section", 0, start)
    return html[start: html.index("</section>", start)]


def build(entries, cfg=DEFAULT, today=TODAY):
    """Results from a list of (fields, extras) saved into a portfolio dict."""
    data = portfolio.empty()
    for i, (fields, extra) in enumerate(entries, 1):
        entry = portfolio.add(data, fields, source_url=f"https://broker.test/l/{i}", today=extra.get("added", OLD))
        for key in ("status", "note", "gone", "history", "research", "ratings", "quotes"):
            if key in extra:
                entry[key] = extra[key]
        if "price" in extra:
            entry["fields"]["asking_price"] = extra["price"]
    return score_all(to_listings(data), cfg)


def fixture_entries(**by_name):
    """The ten fixture rows as saved listings, renamed, with extras per letter."""
    entries = []
    for l in read_listings(FIXTURE):
        fields = {f: l.raw.get(f, "") for f in FIELDS}
        letter = fields["name"].split(" - ")[0].split()[-1]
        fields["name"] = fields["name"].replace("Sample Co", "Test Business")
        entries.append((fields, dict(by_name.get(letter, {}))))
    return entries


def numbered(n, new=0):
    """n synthetic saved listings; the first `new` were added today."""
    out = []
    for i in range(n):
        fields = {"name": f"Biz {i}", "asking_price": str(300_000 + i * 10_000), "revenue": "900000",
                  "sde": "150000", "industry": "HVAC", "years_in_business": "12",
                  "reason_for_sale": "Retiring", "seller_financing_pct": ""}
        out.append((fields, {"added": TODAY if i < new else OLD}))
    return out


@pytest.fixture
def results():
    return build(fixture_entries(
        A={"added": TODAY, "status": "contacted"},
        B={"added": "2026-11-25", "status": "nda"},
        D={"gone": "2026-11-26", "status": "passed"},
        F={"history": [{"date": "2026-11-24", "changes": {"asking_price": ["400000", "360000"]}}], "price": "360000"},
    ))


def pages(results, removed=()):
    return {
        "home": home.render(results, DEFAULT, TODAY, **KW),
        "portfolio": portfolio_view.render(results, list(removed), DEFAULT, TODAY, **KW),
        "signin": signin.render(csrf=CSRF, nonce=NONCE),
        "empty-home": home.render([], DEFAULT, TODAY, **KW),
        "empty-portfolio": portfolio_view.render([], [], DEFAULT, TODAY, **KW),
    }


# --- layout ----------------------------------------------------------------

def test_escape_helper():
    assert e('<b>"x" & \'y\'') == "&lt;b&gt;&quot;x&quot; &amp; &#x27;y&#x27;"


def test_layout_shell():
    out = layout.page("A <title>", "home", "<p>body</p>", nonce=NONCE, csrf=CSRF, account="you@mail.test", tag="Local preview")
    assert out.startswith("<!doctype html>")
    assert "<title>A &lt;title&gt; · Equanta</title>" in out
    assert f'<meta name="csrf" content="{CSRF}">' in out
    assert '<link rel="stylesheet" href="/static/style.css">' in out
    assert f'<script src="/static/app.js" defer nonce="{NONCE}"></script>' in out
    assert '<a class="skip" href="#top">' in out and '<main id="top">' in out
    assert "<p>body</p>" in out
    assert DISCLAIMER in out and "Screening only, not financial advice." in out
    assert ">Local preview<" in out
    assert 'class="me" href="/settings"' in out and ">Y<" in out


def test_layout_no_tag_no_pill():
    out = layout.page("T", "", "", nonce=NONCE, csrf=CSRF, account="x")
    assert "tagpill" not in out


@pytest.mark.parametrize("current,label", [("home", "Home"), ("portfolio", "Portfolio"), ("settings", "Settings")])
def test_nav_current_marker(current, label):
    out = layout.page("T", current, "", nonce=NONCE, csrf=CSRF, account="x")
    marked = re.findall(r'<a href="([^"]*)" aria-current="page">([^<]*)</a>', out)
    assert marked == [({"Home": "/", "Portfolio": "/portfolio", "Settings": "/settings"}[label], label)]


def test_nav_no_marker_on_other_pages():
    out = layout.page("T", "", "", nonce=NONCE, csrf=CSRF, account="x")
    assert 'aria-current' not in out
    assert 'href="/"' in out and 'href="/portfolio"' in out and 'href="/settings"' in out


def test_account_initial_is_escaped_and_uppercase():
    out = layout.page("T", "", "", nonce=NONCE, csrf=CSRF, account="<zed@mail.test>")
    assert "&lt;" in out and "<zed" not in out
    out = layout.page("T", "", "", nonce=NONCE, csrf=CSRF, account="amy@mail.test")
    assert ">A<" in out


# --- every page ---------------------------------------------------------------

def test_every_page_has_disclaimer(results):
    for name, out in pages(results).items():
        assert DISCLAIMER in out, name
        assert "not financial advice" in out.lower(), name


def test_scripts_carry_the_nonce(results):
    for name, out in pages(results).items():
        tags = re.findall(r"<script\b[^>]*>", out)
        assert tags, name
        assert all(f'nonce="{NONCE}"' in t for t in tags), name
        # only the boot script, app.js and the account menu's script
        assert sum(1 for t in tags if "src=" in t) == 2, name


def test_no_inline_styles_or_handlers(results):
    for name, out in pages(results).items():
        assert not re.search(r"\sstyle=", out), name
        assert "<style" not in out, name
        assert not re.search(r"\son[a-z]+=", out), name
        assert "javascript:" not in out, name


def test_nothing_loads_from_elsewhere(results):
    for name, out in pages(results).items():
        assert not re.search(r'(src|href|action)="https?://', out), name
        assert "@import" not in out and "<link rel=\"preconnect" not in out, name
        assert "<img" not in out and "<iframe" not in out, name


def test_no_design_sample_content(results):
    for name, out in pages(results).items():
        for bad in ("Sample data", "example.com", "Sample Co"):
            assert bad not in out, (name, bad)
    for f in ("style.css", "app.js"):
        src = (STATIC / f).read_text(encoding="utf-8")
        assert "Sample" not in src and "example.com" not in src, f


def test_fill_classes_exist_in_the_stylesheet(results):
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for name, out in pages(results).items():
        for n in set(re.findall(r'class="v(\d+)"', out)):
            assert f".v{n} {{" in css, (name, n)


def test_listing_text_is_escaped_everywhere():
    evil = '<script>alert(1)</script> "q" \'s\''
    entries = fixture_entries(A={"added": TODAY, "status": "nda", "note": evil})
    entries[0][0]["name"] = evil
    entries[0][0]["industry"] = evil
    res = build(entries)
    removed = [(9, evil, "2026-11-20")]
    for out in (home.render(res, DEFAULT, TODAY, **KW), portfolio_view.render(res, removed, DEFAULT, TODAY, **KW)):
        assert "<script>alert" not in out
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
        for m in re.finditer(r'data-name="([^"]*)"', out):
            assert "<" not in m.group(1)
    page_out = layout.page(evil, "home", "", nonce=NONCE, csrf=CSRF, account=evil, tag=evil)
    assert "<script>alert" not in page_out
    err = signin.render(error=evil, csrf=CSRF, nonce=NONCE)
    assert "<script>alert" not in err


# --- Home ------------------------------------------------------------------

def headline(out):
    return text(re.search(r'<h1 class="hero__h".*?</h1>', out, re.S).group(0))


@pytest.mark.parametrize("n,first", [(0, "Nothing new this week."), (1, "One new this week."),
                                      (2, "Two new this week."), (11, "11 new this week.")])
def test_home_sentence_new(n, first):
    res = build(numbered(12, new=n))
    assert headline(home.render(res, DEFAULT, TODAY, **KW)).startswith(first + " ")


def test_new_count_follows_the_badges(results):
    n = sum(1 for r in results if any(b.kind == "new" for b in badges(r.listing, TODAY, DEFAULT.recent_days)))
    assert n == 2
    assert headline(home.render(results, DEFAULT, TODAY, **KW)).startswith("Two new this week.")


def _worth_a_call(results, cfg):
    return sum(1 for r in results if not r.listing.gone and not r.has_data_issues
               and verdict(r, cfg).label in (MOVE, CALL))


def test_home_sentence_worth_a_call(results):
    # nothing clears the bar
    cfg = replace(DEFAULT, verdict=replace(DEFAULT.verdict, move_at=101, call_at=101))
    res = build(fixture_entries(), cfg)
    assert headline(home.render(res, cfg, TODAY, **KW)).endswith("None worth a call yet.")
    # exactly one: the bar sits just under the top Full picture
    top = max(r.full_total for r in res if not r.has_data_issues)
    cfg = replace(DEFAULT, verdict=replace(DEFAULT.verdict, move_at=101, call_at=top - 0.001))
    res = build(fixture_entries(), cfg)
    assert _worth_a_call(res, cfg) == 1
    assert headline(home.render(res, cfg, TODAY, **KW)).endswith("One worth a call.")
    # every clean, uncapped, listed row: seven clean, less the capped one and the one marked gone
    cfg = replace(DEFAULT, verdict=replace(DEFAULT.verdict, move_at=101, call_at=0))
    res = build(fixture_entries(D={"gone": "2026-11-20"}), cfg)
    k = _worth_a_call(res, cfg)
    assert k == 5
    assert headline(home.render(res, cfg, TODAY, **KW)).endswith("Five worth a call.")


def test_home_sentence_eleven_worth_a_call():
    cfg = replace(DEFAULT, verdict=replace(DEFAULT.verdict, move_at=101, call_at=0))
    res = build(numbered(11), cfg)
    assert headline(home.render(res, cfg, TODAY, **KW)).endswith("11 worth a call.")


def test_home_quote_line_matches_the_no_quote_card(results):
    # a hand-typed listing has no quote, so the step text must not claim every figure has one
    out = home.render(results, DEFAULT, TODAY, **KW)
    assert "A listing typed in by hand has no quote." in out
    assert "A number with no matching quote is refused" not in out


def test_home_counts(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    clean = sum(1 for r in results if not r.has_data_issues)
    counts = re.findall(r"<div><b>(\d+)</b><span>([^<]+)</span></div>", section(out, 'id="todo-h"'))
    assert counts == [(str(len(results)), "saved"), (str(clean), "clean"), (str(len(results) - clean), "need data")]
    facts = re.findall(r"<dt>([^<]+)</dt><dd>(\d+)</dd>", out)
    assert (f"businesses saved", str(len(results))) in facts
    assert ("screened clean", str(clean)) in facts
    assert ("need better data", str(len(results) - clean)) in facts


def names_in(html):
    return [htmllib.unescape(n) for n in re.findall(r"<h3>([^<]*)</h3>", html)]


def test_shortlist_is_top_three_active(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    box = section(out, 'id="short-h"')
    active = [r for r in results if not r.listing.gone]
    expected = [r.listing.label for r in active[:3]]
    assert names_in(box.split('class="todo"')[0]) == expected
    gone = next(r for r in results if r.listing.gone)
    assert gone.listing.label not in box.split('class="todo"')[0]
    # each links to its page, shows verdict and both scores
    for r in active[:3]:
        assert f'href="/listing/{r.listing.row}"' in box
        assert verdict(r, DEFAULT).label in box
        assert f"{r.full_total:.1f}" in box and f"On paper {r.total:.1f}" in box
    assert "Top 3 in ranked order." in box and "by Full picture" not in box


def test_shortlist_size_comes_from_config(results):
    cfg = replace(DEFAULT, online=replace(DEFAULT.online, shortlist_size=2))
    box = section(home.render(results, cfg, TODAY, **KW), 'id="short-h"')
    active = [r for r in results if not r.listing.gone]
    assert names_in(box.split('class="todo"')[0]) == [r.listing.label for r in active[:2]]
    assert "Top 2 in ranked order." in box


def test_shortlist_excludes_gone_even_when_best():
    res = build(fixture_entries(), DEFAULT)
    best = res[0].listing.name
    letter = best.split(" - ")[0].split()[-1]
    res = build(fixture_entries(**{letter: {"gone": "2026-11-26"}}), DEFAULT)
    box = section(home.render(res, DEFAULT, TODAY, **KW), 'id="short-h"').split('class="todo"')[0]
    assert best not in box


def test_new_and_changed_window(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    win = section(out, "New and changed")
    labels = {r.listing.label: [b.text for b in badges(r.listing, TODAY, DEFAULT.recent_days)] for r in results}
    for label, bs in labels.items():
        if any(b != "No longer listed" for b in bs):
            assert e(label) in win
            for b in bs:
                if b != "No longer listed":
                    assert b in win
    # gone yesterday: shown; the unchanged ones are not
    assert "No longer listed" in win
    unchanged = [l for l, bs in labels.items() if not bs]
    assert unchanged and all(e(l) not in win for l in unchanged)
    assert f"last {DEFAULT.recent_days} days" in win


def test_old_gone_listing_is_not_this_weeks_news():
    res = build(fixture_entries(D={"gone": OLD}))
    win = section(home.render(res, DEFAULT, TODAY, **KW), "New and changed")
    assert "No longer listed" not in win


def lead_of(out):
    return text(re.search(r'<p class="lead fade">(.*?)</p>', out, re.S).group(1))


def test_hero_lead_shows_three_names_then_how_many_more():
    from equanta.page import short_name
    entries = numbered(7, new=7)
    for i, (fields, _) in enumerate(entries):
        fields["name"] = f"Harbor {i} Heating and Cooling Service of the Greater Valley | Est. 1987 | Call now"
    res = build(entries)
    lead = lead_of(home.render(res, DEFAULT, TODAY, **KW))
    shown = [short_name(r.listing.label) for r in res]
    assert lead == f"New: {shown[0]}, {shown[1]}, {shown[2]} and 4 more."
    assert "|" not in lead and "Call now" not in lead and len(shown[0]) < len(res[0].listing.label)


def test_hero_lead_lists_every_name_up_to_three():
    res = build(numbered(3, new=3))
    lead = lead_of(home.render(res, DEFAULT, TODAY, **KW))
    assert lead == f"New: {res[0].listing.label}, {res[1].listing.label}, {res[2].listing.label}."
    lead = lead_of(home.render(build(numbered(4, new=4)), DEFAULT, TODAY, **KW))
    assert lead.count("Biz") == 3 and lead.endswith(" and 1 more.")


def test_hero_lead_keeps_price_changes_beside_the_short_names():
    res = build(fixture_entries(F={"history": [{"date": "2026-11-24", "changes": {"asking_price": ["400000", "360000"]}}],
                                  "price": "360000"}))
    lead = lead_of(home.render(res, DEFAULT, TODAY, **KW))
    badge = next(b for r in res for b in badges(r.listing, TODAY, DEFAULT.recent_days) if b.kind == "down")
    assert f"Price down: Test Business F ({badge.text.removeprefix('Price ')})" in lead


def test_hero_lead_name_limit_comes_from_config():
    cfg = replace(DEFAULT, online=replace(DEFAULT.online, lead_names_max=1))
    res = build(numbered(3, new=3), cfg)
    assert lead_of(home.render(res, cfg, TODAY, **KW)) == f"New: {res[0].listing.label} and 2 more."


def test_to_do_names_a_missing_field_in_plain_words():
    fields = dict(numbered(1)[0][0], years_in_business="abc")
    res = build([(fields, {})])
    todo = section(home.render(res, DEFAULT, TODAY, **KW), 'id="todo-h"')
    t = text(todo)
    assert "years_in_business" not in t and "years in business not a number" in t
    assert 'not a number ("abc")' in t  # what was typed is still shown


def test_friendly_only_renames_whole_field_names():
    assert home.friendly("loan: seller_financing_pct is invalid") == "Bank loan: seller financing is invalid"
    assert home.friendly("multiple: missing asking_price, sde") == "Multiple: missing asking price, SDE"
    assert home.friendly("Data: reason_for_sale missing") == "Data: reason for sale missing"
    assert home.friendly("an unrelated sentence about sdes and revenues") == "an unrelated sentence about sdes and revenues"


def test_friendly_names_metrics_in_plain_words():
    assert home.friendly("price_to_revenue: revenue is 0 or negative") == "Price to revenue: revenue is 0 or negative"
    assert home.friendly("dscr: needs cash flow and debt service, see above") == \
        "DSCR: needs cash flow and debt service, see above"
    assert home.friendly("cash_flow_for_debt: missing SDE") == "Cash flow for debt: missing SDE"
    assert home.friendly("cash_return: no money put in") == "Cash return: no money put in"
    # only a leading metric name is renamed; other text is left alone
    assert home.friendly("Check: price_to_revenue is high") == "Check: price_to_revenue is high"


@pytest.mark.parametrize("change,plain", [
    (dict(revenue=""), "Biz 0: Price to revenue: missing revenue."),
    (dict(revenue="0"), "Biz 0: Price to revenue: revenue is 0 or negative."),
    (dict(asking_price=""), "Biz 0: Multiple: missing asking price."),
    (dict(sde=""), "Biz 0: Multiple: missing SDE."),
])
def test_home_to_do_shows_no_raw_metric_names(change, plain):
    res = build([(dict(numbered(1)[0][0], **change), {})])
    t = text(section(home.render(res, DEFAULT, TODAY, **KW), 'id="todo-h"'))
    assert plain in t
    for raw in ("price_to_revenue", "cash_flow_for_debt", "cash_return", "dscr:", "loan:", "multiple:"):
        assert raw not in t, raw


def test_to_do_lists_checks_and_nda_without_deep_dive(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    todo = section(out, 'id="todo-h"')
    from equanta.glance import glance
    shortlist = [r for r in results if not r.listing.gone][:3]
    for r in shortlist:
        _, checking = glance(r, DEFAULT)
        if checking:
            assert e(home.friendly(checking[0].text).rstrip(".")) in todo
    nda = next(r for r in results if r.listing.status == "nda")
    assert e(nda.listing.label) in todo and "no deep dive" in todo.lower()
    # a deep dive removes the item
    done = {"deep": {"date": "2026-11-26", "researchers": 1, "findings": [
        {"topic": "reviews", "text": "t", "sources": [{"url": "https://s.test/a", "title": "A"}], "signal": "info"}]}}
    res = build(fixture_entries(B={"status": "nda", "research": done}))
    todo2 = section(home.render(res, DEFAULT, TODAY, **KW), 'id="todo-h"')
    assert "no deep dive" not in todo2.lower()
    n = re.search(r'<span class="tag">([^<]*)</span>', todo)
    assert n and n.group(1).split()[0].isdigit()


def test_moment_uses_the_top_listings_real_numbers(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    top = next(r for r in results if not r.listing.gone)
    m = top.metrics
    moment = section(out, "data-pin")
    assert e(top.listing.label) in moment
    assert f"{m.multiple:.2f}×" in moment
    assert money(m.loan) in moment
    assert money(m.total_debt_service) in moment
    assert money(m.cash_flow_for_debt) in moment
    assert f"{m.dscr:.2f}" in moment
    assert f"{top.total:.1f}" in moment
    for p in top.parts:
        assert f"{p.points:.1f}" in moment and e(p.name) in moment
    assert "quote found" in moment or "no quote" in moment


def test_moment_shows_quotes_only_when_saved():
    # no quotes saved: the figures are shown as typed, never as "quote found"
    top = build(fixture_entries(B={"added": TODAY}))[0].listing.name
    plain = section(home.render(build(fixture_entries()), DEFAULT, TODAY, **KW), "data-pin")
    assert "quote found" not in plain and "no quote saved" in plain and "saved without quotes" in plain
    # with quotes: the quote is shown, the figure marked inside it, and the quote is escaped
    entries = fixture_entries()
    for fields, extra in entries:
        if fields["name"] == top:
            extra["quotes"] = {"asking_price": f"Asking <b>Price</b>: {fields['asking_price']}"}
    res = build(entries)
    moment = section(home.render(res, DEFAULT, TODAY, **KW), "data-pin")
    assert "quote found" in moment
    assert f"<mark>{res[0].listing.raw['asking_price']}</mark>" in moment
    assert "&lt;b&gt;Price&lt;/b&gt;" in moment and "<b>Price</b>" not in moment


def test_assumptions_are_real_config_values(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    box = section(out, 'id="as-h"')
    a, lr = DEFAULT.assumptions, DEFAULT.loan_rate
    t = text(box)
    assert f"{a.down_payment:.0%}" in t
    assert f"{a.term_years:g}" in t
    assert f"{a.dscr_threshold:g}" in t
    assert f"{lr.prime_rate:.2%}" in t
    d = datetime.date.fromisoformat(str(lr.prime_checked))
    assert f"{d.day} {d.strftime('%b %Y')}" in t
    # manager salary and the seller note come from the same line the memo uses
    from equanta.report import assumptions_line
    assert e(assumptions_line(DEFAULT)) in box
    assert f"{lr.prime_rate:.2%}" in out  # also in the hero facts


def test_fixed_rate_mode_shows_the_fixed_rate(results):
    cfg = replace(DEFAULT, loan_rate=replace(DEFAULT.loan_rate, mode="fixed", fixed_rate=0.0925))
    out = home.render(build(fixture_entries(), cfg), cfg, TODAY, **KW)
    assert "9.25%" in section(out, 'id="as-h"')


def test_statement_band_has_real_counts(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    band = section(out, 'id="st-h"')
    assert re.search(r'data-letters data-hl="shortlisted">Ten saved\. Three shortlisted\.</h2>', band)
    res = build(numbered(2))
    band = section(home.render(res, DEFAULT, TODAY, **KW), 'id="st-h"')
    assert "Two saved. Two shortlisted." in band


def test_home_empty_state():
    out = home.render([], DEFAULT, TODAY, **KW)
    assert "Screen a listing from the extension or with Claude on your Mac (the Equanta connector)" in out
    assert "data-pin" not in out
    assert headline(out).startswith("Nothing new this week. None worth a call yet.")
    assert "Nothing saved yet" in out
    assert DISCLAIMER in out


def test_gone_listings_are_not_active_on_home():
    res = build([(f, {"gone": "2026-11-26"}) for f, _ in numbered(3)])
    out = home.render(res, DEFAULT, TODAY, **KW)
    assert headline(out).endswith("None worth a call yet.")
    assert "Nothing to shortlist" in out
    assert "data-pin" in out  # the portfolio isn't empty; the moment uses the best listing


def test_home_links_are_routes(results):
    out = home.render(results, DEFAULT, TODAY, **KW)
    assert 'href="/portfolio"' in out and 'href="/settings' in out
    assert not re.search(r'href="[^"]*\.html', out)


# --- Portfolio ---------------------------------------------------------------

def row_ids(out):
    return [int(x) for x in re.findall(r'<a class="row[^"]*" href="/listing/(\d+)"', out)]


def test_rows_keep_the_results_order_and_link(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert row_ids(out) == [r.listing.row for r in results]
    for rank, r in enumerate(results, 1):
        assert f'data-rank="{rank}"' in out


def test_row_numbers_match_the_memo_formats(results):
    from equanta.report import dscr_text, ratio
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    for r in results:
        row = re.search(rf'<a class="row[^"]*" href="/listing/{r.listing.row}".*?</a>', out, re.S).group(0)
        t = text(row)
        assert ratio(r.metrics.multiple, "×") in t
        assert dscr_text(r) in t
        assert e(r.listing.label) in row
        assert verdict(r, DEFAULT).label in t
        if r.full_total is not None:
            assert f"{r.full_total:.1f}" in t
        assert f"{r.total:.1f}" in t


def test_row_flag_counts_and_cap_marks(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    capped = [r for r in results if r.capped or r.full_capped]
    assert capped, "the fixture has a suspect-SDE listing"
    for r in capped:
        row = re.search(rf'<a class="row[^"]*" href="/listing/{r.listing.row}".*?</a>', out, re.S).group(0)
        assert "*" in text(row)
        assert f'data-capfull="{"yes" if r.full_capped else "no"}"' in row
        assert f'data-cappaper="{"yes" if r.capped else "no"}"' in row
        n = len(r.red_flags)  # the cap reason stands in for the margin flag
        assert f"{n} flags" in text(row)
    assert "Capped at" in text(out)


def test_messy_rows_after_clean_with_divider(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert "Needs better data" in out
    div = out.index('class="rows__divider"')
    for r in results:
        pos = re.search(rf'<a class="row[^"]*" href="/listing/{r.listing.row}"', out).start()
        # the row itself comes after the divider exactly when it has data issues
        assert (pos > div) is r.has_data_issues
    messy = [r for r in results if r.has_data_issues]
    assert out.count("is-warn") >= len(messy)


def test_badges_and_status_on_rows(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    body = out[out.index('class="rows rows__list"'):]
    assert "chip--new" in body and "Price down" in body and "No longer listed" in body
    assert 'class="row is-gone' in body or "is-gone" in body
    assert "Contacted" in body and "Under NDA" in body


def test_scale_markers(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    scale = section(out, "data-scale")
    ids = re.findall(r'<a class="marker" href="/listing/(\d+)" data-id="(\d+)"', scale)
    assert [a for a, _ in ids] == [str(r.listing.row) for r in results]
    assert all(a == b for a, b in ids)
    assert 'data-two="yes"' in scale
    assert 'data-mode="full" aria-pressed="true"' in scale and 'data-mode="paper" aria-pressed="false"' in scale
    for r in results[:2]:
        assert f"Full picture {r.full_total:.1f}, On paper {r.total:.1f}" in scale.replace("*", "")
    assert not re.search(r"\sstyle=", scale)


def test_scale_without_full_picture_has_no_switch():
    from equanta.scoring import score_all as score
    res = score(read_listings(FIXTURE), DEFAULT)  # a CSV: no saved listings, no Full picture
    out = portfolio_view.render(res, [], DEFAULT, TODAY, **KW)
    assert 'data-two="no"' in out and 'data-mode="full"' not in out


def test_filters_and_sort(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    for key in ("all", "move", "call", "watch", "pass", "data"):
        assert f'data-v="{key}"' in out
    assert 'id="f-status"' in out and 'id="f-industry"' in out and 'id="f-sort"' in out
    assert "Needs better data</button>" in out
    for r in results:
        if r.listing.industry:
            assert e(r.listing.industry) in out
    for key in ("rank", "full", "paper", "multiple", "dscr", "flags"):
        assert f'<option value="{key}"' in out
    assert "Showing" in out and f"{len(results)} of {len(results)}" in out
    assert 'class="empty" hidden' in out


def test_heading_counts_businesses(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert f"{len(results)} businesses, ranked by how well they screen." in text(out)
    one = portfolio_view.render(build(numbered(1)), [], DEFAULT, TODAY, **KW)
    assert "1 business, ranked by how well they screen." in text(one)


def test_removed_section_has_undo_forms(results):
    removed = [(7, 'Gone <b>Co</b> "x"', "2026-11-20"), (9, "Other Co", "2026-11-18")]
    out = portfolio_view.render(results, removed, DEFAULT, TODAY, **KW)
    box = section(out, 'id="rm-h"')
    assert "<b>Co</b>" not in box and "Gone &lt;b&gt;Co&lt;/b&gt; &quot;x&quot;" in box
    for pid, name, d in removed:
        form = re.search(rf'<form method="post" action="/listing/{pid}/restore">(.*?)</form>', box, re.S)
        assert form, pid
        assert f'<input type="hidden" name="csrf" value="{CSRF}">' in form.group(1)
        assert "Undo" in form.group(1)
    assert "20 Nov 2026" in box and "18 Nov 2026" in box
    assert box.index("Gone &lt;b") < box.index("Other Co")  # as given


def test_no_removed_section_when_none(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert 'id="rm-h"' not in out and "/restore" not in out


def test_portfolio_empty_state():
    out = portfolio_view.render([], [], DEFAULT, TODAY, **KW)
    assert "Screen a listing from the extension or with Claude on your Mac (the Equanta connector)" in out
    assert "data-scale" not in out and 'class="row' not in out


def test_portfolio_empty_still_lists_removed():
    out = portfolio_view.render([], [(3, "Old Co", "2026-11-01")], DEFAULT, TODAY, **KW)
    assert "/listing/3/restore" in out and "Old Co" in out


def test_portfolio_nav_marker(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert '<a href="/portfolio" aria-current="page">Portfolio</a>' in out
    assert '<a href="/" aria-current="page">Home</a>' in home.render(results, DEFAULT, TODAY, **KW)


# --- Sign-in -----------------------------------------------------------------

def test_signin_with_google():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert '<form method="post" action="/signin">' in out
    assert 'formaction="/signin/google"' in out  # one form, so the sign-in choice reaches both buttons
    assert out.count(f'<input type="hidden" name="csrf" value="{CSRF}">') == 1
    assert 'autocomplete="username"' in out and 'autocomplete="current-password"' in out
    assert 'type="email"' in out and 'type="password"' in out
    assert re.search(r'<label for="si-email">', out) and 'id="si-email"' in out
    assert re.search(r'<label for="si-password">', out) and 'id="si-password"' in out
    assert DISCLAIMER in out
    assert "Sign in" in out and "<h1" in out


def test_signin_without_google():
    out = signin.render(google=False, csrf=CSRF, nonce=NONCE)
    assert "/signin/google" not in out and "Google" not in out
    assert '<form method="post" action="/signin">' in out


def test_signin_has_no_nav_and_no_signup():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert 'class="nav"' not in out and "nav__links" not in out
    assert "sign up" not in out.lower() and "create an account" not in out.lower()
    assert 'href="/portfolio"' not in out


def test_signin_error_is_an_alert():
    out = signin.render(error="That email or password didn't work.", csrf=CSRF, nonce=NONCE)
    assert '<div class="signin__error" role="alert">That email or password didn&#x27;t work.</div>' in out
    assert 'role="alert"' not in signin.render(csrf=CSRF, nonce=NONCE)


def test_the_typed_delete_word_is_compared_exactly_like_the_server():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "word.value.trim()" not in js  # " delete " must not enable a button the server would refuse
    assert "word.value === word.dataset.word" in js


# classes the pages build from a value (a score, a verdict, a kind of change), so no view spells them out
DYNAMIC_CLASSES = re.compile(r"v\d+|f\d|(chip|verdict)--(move|call|watch|pass|up|down)")


def test_every_stylesheet_class_is_used_by_a_page_or_the_script():
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "style.css").read_text(encoding="utf-8"), flags=re.S)
    classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", re.sub(r"\{[^{}]*\}", "", css)))
    code = "".join(p.read_text(encoding="utf-8") for p in
                   [*(ROOT / "src" / "equanta" / "web" / "views").glob("*.py"), STATIC / "app.js",
                    ROOT / "src" / "equanta" / "web" / "site.py"])
    unused = sorted(c for c in classes
                    if not DYNAMIC_CLASSES.fullmatch(c) and not re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", code))
    assert not unused, unused


def test_static_files_ship():
    for f in ("style.css", "app.js", "favicon.svg"):
        assert (STATIC / f).is_file()
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "eval(" not in js and "innerHTML" not in js and "new Function" not in js
    assert "confirmSeconds" in js
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert "url(http" not in css and "@import" not in css and "@font-face" not in css


# --- the empty states steer to the extension only when the site can screen ---

MAC_STEP = "Screen a listing with Claude on your Mac (the Equanta connector)."


def test_empty_home_and_portfolio_point_to_the_extension_when_the_site_can_screen():
    for out in (home.render([], DEFAULT, TODAY, **KW), portfolio_view.render([], [], DEFAULT, TODAY, **KW)):
        assert "from the extension or with Claude on your Mac" in text(out)
    assert "Connect the extension" in home.render([], DEFAULT, TODAY, **KW)


def test_empty_home_and_portfolio_point_only_to_the_mac_when_screening_is_off():
    off = home.render([], DEFAULT, TODAY, screening=False, **KW)
    assert text(off).count(MAC_STEP) == 2  # the lead and the shortlist box
    assert "Connect the extension" not in off and 'href="/settings">Connect your Mac<' in off
    pf = portfolio_view.render([], [], DEFAULT, TODAY, screening=False, **KW)
    assert MAC_STEP in text(pf) and "extension" not in text(pf).lower()


def test_pages_with_listings_are_the_same_in_both_screening_states(results):
    assert home.render(results, DEFAULT, TODAY, screening=False, **KW) == home.render(results, DEFAULT, TODAY, **KW)
    assert (portfolio_view.render(results, [], DEFAULT, TODAY, screening=False, **KW)
            == portfolio_view.render(results, [], DEFAULT, TODAY, **KW))


def test_signin_keep_me_signed_in_checkbox():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    box = re.search(r'<input[^>]*id="si-keep"[^>]*>', out).group(0)
    assert 'type="checkbox"' in box and 'name="keep"' in box and 'value="1"' in box and " checked" in box
    assert re.search(r'<label[^>]*for="si-keep"', out) and "Keep me signed in" in out
    # the hidden zero comes after the box, so an unticked box still says so
    assert out.index('id="si-keep"') < out.index('name="keep" value="0"')


def test_signin_has_a_back_link_and_the_logo_goes_home():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert re.search(r'<a class="back" href="/">.*Back to Equanta</a>', out)
    assert out.index("Back to Equanta") < out.index("<h1")
    assert '<a class="brand" href="/"' in out and 'href="/signin" aria-label' not in out


def test_connect_pages_have_a_back_link():
    from equanta.web.views import connect
    a = connect.ask(port=1234, state="s" * 8, label="Mac", account="a@b.c", csrf=CSRF, nonce=NONCE, confirm_seconds=3)
    h = connect.handoff(port=1234, state="s" * 8, key="k", label="Mac", csrf=CSRF, nonce=NONCE)
    for out in (a, h):
        assert re.search(r'<a class="back" href="/">.*Back to Equanta</a>', out)


def test_signin_points_people_without_an_account_to_early_access():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert re.search(r'<a class="link" href="/#access-hero">Request early access</a>', out)
    assert "For early-access members." in out


def test_back_link_has_no_arrow():
    out = signin.render(csrf=CSRF, nonce=NONCE)
    assert "←" not in out and "&larr;" not in out


def test_signin_script_stops_double_sends():
    js = (Path(__file__).parent.parent / "src/equanta/web/static/app.js").read_text()
    assert "signin__card form" in js and "aria-busy" in js and "'submit'" in js
    assert "RETRY_MS" in js and "pageshow" in js  # the buttons come back after a few seconds and on a cached page


# --- visual-review fixes ---------------------------------------------------------

def test_recently_added_chip_says_what_it_means_and_follows_the_config(results):
    from equanta.web.views import listing as listing_view
    cfg = replace(DEFAULT, recent_days=14)
    for out in (home.render(results, cfg, TODAY, **KW), portfolio_view.render(results, [], cfg, TODAY, **KW)):
        chips = re.findall(r'<span class="chip chip--new">(.*?)</span>', out)
        assert chips and set(chips) == {"Added in the last 14 days"}
    one = replace(DEFAULT, recent_days=1)
    assert 'chip--new">Added in the last 1 day<' in home.render(results, one, TODAY, **KW)
    # the grey status word stays "New"; only the black recently-added chip was renamed
    assert 'chip--src">New<' in portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    page = listing_view.render(1, len(results), results[0], cfg, TODAY, **KW)
    assert 'chip--new">New<' not in page


def test_download_csv_link_has_its_own_spacing(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert '<p class="csvbar"><a class="btn btn--secondary" href="/portfolio.csv">' in out
    assert ".csvbar {" in (STATIC / "style.css").read_text()


def test_sba_notes_are_a_styled_list_with_one_mark_column(results):
    from equanta.web.views import listing as listing_view
    page = listing_view.render(1, len(results), results[0], DEFAULT, TODAY, **KW)
    box = section(page, 'id="sba"')
    items = re.findall(r'<li class="notes__item (notes__item--\w+)"><span class="notes__mark">', box)
    assert items and len(items) == box.count("<li")
    assert '<ul class="notes small">' in box
    # an info note has no icon, but it still has its mark cell so the text lines up
    assert 'notes__item--info"><span class="notes__mark"></span>' in box


def test_grid_children_can_shrink_so_a_wide_table_scrolls_inside_its_card():
    css = (STATIC / "style.css").read_text()
    assert re.search(r"\.cols > \*[^{]*\{ min-width: 0; \}", css)
    assert '<div class="tblwrap' in (ROOT / "src/equanta/web/views/listing.py").read_text()
