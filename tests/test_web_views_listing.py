"""Server-rendered Listing and Settings pages, and the Portfolio Undo toast.

The results are real: fixture rows (renamed) saved into a portfolio and
scored through the normal pipeline, plus a path through Actions with
research, ratings, price history and a hostile quote.
"""

import html as htmllib
import re
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.actions import Actions
from equanta.changes import history_lines, nice_date
from equanta.models import gloss
from equanta.config import ConfigError, parse_config  # noqa: F401 (parse_config used via base data below)
from equanta.portfolio import STATUSES
from equanta.report import DISCLAIMER, money
from equanta.store import MemoryStore
from equanta.verdict import verdict
from equanta.web.views import listing, portfolio as portfolio_view, settings
from equanta.web.views.assumptions import notes_from_toml
from equanta.web.views.common import exact
from test_web_views import (ACCOUNT, CSRF, KW, NONCE, OLD, STATIC, TODAY, build, fixture_entries, section, text)

ROOT = Path(__file__).resolve().parents[1]
MEMO_LINE = ("Screening only. Verify tax returns, bank statements, and quality of earnings "
             "with a lawyer and accountant before any purchase.")
EVIL = '<script>alert(1)</script> "q" \'s\' & more'
NOTES = notes_from_toml((ROOT / "config.toml").read_text(encoding="utf-8"))
URL = "https://broker.test/listing/harbor"
SRC = "https://source.test/report"

DEEP = {"deep": {"date": "2026-11-26", "researchers": 3, "findings": [
    {"topic": "market", "text": "Demand is steady.", "signal": "good", "sources": [{"url": SRC, "title": "Industry report"}]},
    {"topic": "risks", "text": EVIL, "signal": "concern",
     "sources": [{"url": "https://risk.test/a?x=1&y=2", "title": EVIL}]}]}}
RATINGS = {"hands_off": {"score": 85, "reason": "A manager runs the routes.", "evidence": [SRC], "date": "2026-11-26"},
           "claims": {"score": 60, "reason": EVIL, "evidence": ["https://risk.test/a?x=1&y=2"], "date": "2026-11-26"}}


def entries(**extra):
    return fixture_entries(**extra)


def results_with(**by_letter):
    return build(entries(**by_letter))


def by_letter(results, letter):
    return next((i, r) for i, r in enumerate(results, 1) if f"Business {letter}" in r.listing.label
                or f"Co {letter}" in r.listing.label)


def page(results, letter="B", cfg=DEFAULT, **kw):
    rank, r = by_letter(results, letter)
    return listing.render(rank, len(results), r, cfg, TODAY, **{**KW, **kw}), rank, r


def acc(out, title):
    """One accordion (details element) by its title."""
    start = out.index(f'<summary>{title}<')
    start = out.rfind("<details", 0, start)
    return out[start: out.index("</details>", start)]


def kv(out, label):
    """One setting row on the Settings page, by its name."""
    return re.search(rf"<div><dt>{re.escape(label)}</dt>.*?</dd></div>", out, re.S).group(0)


def chart(out):
    m = re.search(r'<figure class="pricechart">.*?</figure>', out, re.S)
    return m.group(0) if m else ""


def forms(out):
    return re.findall(r'<form\b([^>]*)>(.*?)</form>', out, re.S)


@pytest.fixture
def results():
    return results_with(
        A={"added": TODAY, "status": "contacted", "note": "Call broker Monday",
           "research": DEEP, "ratings": RATINGS},
        B={"added": "2026-11-20", "status": "nda"},
        D={"gone": "2026-11-26", "status": "passed"},
        F={"added": "2026-11-10",
           "history": [{"date": "2026-11-17", "changes": {"asking_price": ["$600,000", "$550,000"]}},
                       {"date": "2026-11-24", "changes": {"asking_price": ["$550,000", "$520,000"]}}],
           "price": "$520,000"},
    )


@pytest.fixture
def saved():
    """A listing saved through Actions: a hostile quote, research, ratings, two price changes."""
    a = Actions(MemoryStore(), DEFAULT, today=lambda: "2026-11-20")
    fields = {"name": "Harbor Pest Control", "asking_price": "$1,100,000", "revenue": "2.4 million", "sde": "380k",
              "industry": "pest control", "years_in_business": "14", "reason_for_sale": "Retiring",
              "seller_financing_pct": "10%"}
    quotes = {"asking_price": f"Asking Price: $1,100,000 {EVIL}", "revenue": "Gross Revenue: $2.4 million",
              "sde": "Cash Flow (SDE): $380K", "years_in_business": "Serving the area for 14 years",
              "seller_financing_pct": "Seller will finance 10%"}
    a.add_listing(fields, quotes, source_url=URL)
    a.today = lambda: "2026-11-23"
    a.add_listing({**fields, "asking_price": "$1,000,000"}, {**quotes, "asking_price": "Asking Price: $1,000,000"}, source_url=URL)
    a.today = lambda: "2026-11-25"
    a.add_listing({**fields, "asking_price": "$950,000"}, {**quotes, "asking_price": "Asking Price: $950,000"}, source_url=URL)
    a.save_research(1, "deep", [
        {"topic": "market", "text": "Pest control demand is steady.", "signal": "good",
         "sources": [{"title": "Industry report", "url": SRC}]},
        {"topic": "risks", "text": EVIL, "signal": "concern",
         "sources": [{"title": EVIL, "url": "https://risk.test/a?x=1&y=2"}]}], researchers=3)
    a.save_ratings(1, {"hands_off": {"score": 85, "reason": "A manager runs the routes.", "evidence": [URL]},
                       "claims": {"score": 60, "reason": EVIL, "evidence": [SRC]}})
    a.set_status(1, "contacted", EVIL)
    return a


def saved_page(saved, **kw):
    res = saved.results()
    return listing.render(1, len(res), res[0], DEFAULT, "2026-11-26", **{**KW, **kw}), res[0]


# --- the whole page, every fixture row ---------------------------------------------------------

def test_every_fixture_listing_renders_without_leftovers(results):
    for rank, r in enumerate(results, 1):
        out = listing.render(rank, len(results), r, DEFAULT, TODAY, **KW)
        t = text(out)
        assert r.listing.label in t
        for bad in ("{", "}", "Sample", "example.com", "Traceback"):
            assert bad not in t, (r.listing.label, bad)
        assert not re.search(r"\b(None|nan|inf)\b", t), r.listing.label


def test_header_rank_and_label_line(results):
    out, rank, r = page(results, "B")
    t = text(out)
    assert f"Ranked {rank} of {len(results)} · Plumbing · First saved 20 Nov 2026" in t
    assert '<a class="back fade" href="/portfolio">' in out
    assert re.search(r'<h1 class="h1-page" id="l-h" data-split>Test Business B - Residential Plumbing</h1>', out)


def test_verdict_at_display_size_with_reason(results):
    out, _, r = page(results, "A")
    v = verdict(r, DEFAULT)
    m = re.search(r'<p class="verdict verdict--(\w+) fade">([^<]*)</p>', out)
    assert m and htmllib.unescape(m.group(2)) == v.label
    assert v.meaning[:1].upper() + v.meaning[1:] in text(out)


def test_verdict_line_starts_with_a_capital_on_every_listing(results):
    seen_lowercase_meaning = False
    for letter in "ABCDEFGHIJ":
        out, _, r = page(results, letter)
        why = text(re.search(r'<p class="verdict__why[^>]*>(.*?)</p>', out, re.S).group(1))
        assert why[0].isupper(), (letter, why)
        seen_lowercase_meaning |= verdict(r, DEFAULT).meaning[0].islower()  # verdict.py itself is unchanged
    assert seen_lowercase_meaning


def test_verdict_sources_are_links(results):
    out, _, r = page(results, "A")
    box = re.search(r'<p class="verdict__why.*?</p>', out, re.S).group(0)
    assert "Sources:" in box and 'rel="noopener noreferrer"' in box
    assert 'href="https://broker.test/l/' in box  # the listing's own link comes first
    assert SRC in box


def test_both_big_scores_and_the_line(results):
    out, _, r = page(results, "B")
    box = section(out, "bigscores")
    assert f"<b>{r.full_total:.1f}</b><span>Full picture</span>" in box
    assert f"<b>{r.total:.1f}</b><span>On paper</span>" in box
    line = re.search(r'<div class="line100.*?</div></div>|<div class="line100.*?tk--100">100</span></div>', out, re.S).group(0)
    assert 'role="img"' in line and f"{r.full_total:.1f}" in line and f"{r.total:.1f}" in line
    assert f'class="pt pt--full {exact(r.full_total)}"' in line
    assert f'class="pt pt--paper {exact(r.total)}"' in line
    assert f'class="bar__full {exact(r.full_total)}"' in line and f'class="bar__paper {exact(r.total)}"' in line


def test_capped_listing_shows_star_and_both_totals(results):
    out, _, r = page(results, "G")
    assert r.capped and not r.full_capped  # On paper is capped; Full picture is already under the cap
    box = section(out, "bigscores")
    assert f"{r.total:.1f}*" in box and f"{r.raw_total:.1f} before the cap" in box
    assert f"{r.full_total:.1f}*" not in box
    assert "capnote" in out and gloss(e_cap(r)) in out


def tight(results):
    """A config whose cap is low enough to cap Full picture too."""
    return replace(DEFAULT, scoring=replace(DEFAULT.scoring, suspect_sde_cap=30))


def test_both_scores_capped_shows_both_stars_and_both_totals():
    cfg = tight(None)
    res = build(entries(), cfg)
    out, _, r = page(res, "G", cfg=cfg)
    assert r.capped and r.full_capped
    box = section(out, "bigscores")
    assert f"{r.full_total:.1f}*" in box and f"{r.total:.1f}*" in box
    assert f"{r.full_raw_total:.1f} before the cap" in box and f"{r.raw_total:.1f} before the cap" in box


def e_cap(r):
    return htmllib.escape(r.cap_reason, quote=True)


def test_uncapped_listing_has_no_star(results):
    out, _, r = page(results, "B")
    assert "*" not in section(out, "bigscores") and "before the cap" not in out


def test_gone_listing_says_no_longer_listed(results):
    out, _, r = page(results, "D")
    bar = re.search(r'<p class="gonebar.*?</p>', out, re.S).group(0)
    assert "No longer listed" in bar and "26 Nov 2026" in bar
    assert "No longer listed" not in page(results, "B")[0]


def test_status_and_note_form(results):
    out, _, r = page(results, "A")
    form = next(b for a, b in forms(out) if f'action="/listing/{r.listing.row}/status#pipeline"' in a)
    assert f'<input type="hidden" name="csrf" value="{CSRF}">' in form
    assert 'name="status"' in form and 'name="note"' in form
    for k, label in STATUSES.items():
        assert f'<option value="{k}"' in form and f">{label}</option>" in form
    assert '<option value="contacted" selected>' in form and form.count("selected") == 1
    assert "Call broker Monday</textarea>" in form
    assert f'maxlength="{DEFAULT.note_max_chars}"' in form
    assert 'type="submit"' in form


def test_status_defaults_to_new_for_unknown_status(results):
    rank, r = by_letter(results, "C")
    r.listing.status = "weird"
    out = listing.render(rank, len(results), r, DEFAULT, TODAY, **KW)
    assert '<option value="new" selected>' in out


def test_open_original_only_with_a_safe_link(results):
    out, _, r = page(results, "B")
    m = re.search(r'<a class="btn btn--secondary" href="([^"]*)" rel="noopener noreferrer" target="_blank">Open original listing', out)
    assert m and m.group(1) == r.listing.source_url
    for url in ("", "javascript:alert(1)"):
        r2 = replace(r, listing=replace(r.listing, source_url=url))
        assert "Open original listing" not in listing.render(1, 1, r2, DEFAULT, TODAY, **KW)


def test_every_outside_link_is_safe(results):
    out, *_ = page(results, "A")
    for tag in re.findall(r"<a\b[^>]*>", out):
        href = re.search(r'href="([^"]*)"', tag).group(1)
        if href.startswith("http"):
            assert 'rel="noopener noreferrer"' in tag and 'target="_blank"' in tag, tag
        elif href.startswith("mailto:"):  # only the outreach kit's own link: no recipient, subject and body only
            assert href.startswith("mailto:?subject=") and "&amp;body=" in href, tag
        else:
            assert href.startswith(("/", "#")), tag


# --- glance, flags, cushion ------------------------------------------------------------------------

def test_glance_lists_match_the_glance_module(results):
    from equanta.glance import glance
    out, _, r = page(results, "B")
    favour, checking = glance(r, DEFAULT)
    good = section(out, 'id="g1"')
    bad = section(out, 'id="g2"')
    for p in favour:
        assert htmllib.escape(p.text, quote=True) in good
    for p in checking:
        assert htmllib.escape(p.text, quote=True) in bad
    assert "Working in its favour" in good and "Worth checking" in bad


def test_red_flags_are_listed_in_full_and_in_red(results):
    out, _, r = page(results, "G")
    box = section(out, 'id="rf"')
    assert 'class="flagbox"' in box
    for f in r.flags:
        assert htmllib.escape(gloss(f), quote=True) in box
    assert f"{len(r.red_flags)} flags" in text(box)
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.flagbox \{[^}]*var\(--red\)", css)


def test_no_flags_message(results):
    rank, r = by_letter(results, "B")
    r = replace(r, red_flags=[], cap=None)
    out = listing.render(rank, 10, r, DEFAULT, TODAY, **KW)
    assert "No red flags found by screening. That does not mean there are none." in out
    assert "flagbox--none" in out


def test_cushion_gauge_is_driven_by_the_real_numbers(results):
    out, _, r = page(results, "B")
    m = r.metrics
    box = section(out, 'id="sx"')
    top = max(r.listing.sde, m.breakeven_sde)
    assert f"Break-even {money(m.breakeven_sde)}" in box and f"Listed {money(r.listing.sde)}" in box
    assert exact(m.breakeven_sde / top * 100) in box and exact(r.listing.sde / top * 100) in box
    assert f"{abs(m.sde_cushion):.0%}" in box
    assert f"Loan payments are {money(m.total_debt_service)} a year" in box
    assert "Loan cover (DSCR) " in box and ". DSCR " not in box  # plain words first, the short name in brackets
    assert "Display only; it never changes a score." in box
    assert 'class="gauge"' in box


def test_gauge_labels_flip_when_near_the_left_edge(results):
    rank, r = by_letter(results, "B")
    sde = r.listing.sde
    near = replace(r.metrics, sde_cushion=0.9, breakeven_sde=sde * 0.1)
    far = replace(r.metrics, sde_cushion=0.1, breakeven_sde=sde * 0.9)
    assert 'class="mk mk--l ' in listing.render(rank, 10, replace(r, metrics=near), DEFAULT, TODAY, **KW)
    assert 'class="mk ' in listing.render(rank, 10, replace(r, metrics=far), DEFAULT, TODAY, **KW)


def test_cushion_when_already_short(results):
    rank, r = by_letter(results, "B")
    m = replace(r.metrics, sde_cushion=-0.2, breakeven_sde=r.listing.sde * 1.2)
    out = listing.render(rank, 10, replace(r, metrics=m), DEFAULT, TODAY, **KW)
    assert "gauge--short" in out and "would need to rise 20%" in out


def test_cushion_no_debt_and_na_states(results):
    rank, r = by_letter(results, "B")
    nodebt = replace(r.metrics, sde_cushion=None, breakeven_sde=None, notes={**r.metrics.notes, "sde_cushion": "no debt"})
    out = listing.render(rank, 10, replace(r, metrics=nodebt), DEFAULT, TODAY, **KW)
    box = section(out, 'id="sx"')
    assert "No debt, so there is no loan payment to cover." in box and "gauge" not in box
    na = replace(r.metrics, sde_cushion=None, breakeven_sde=None, notes={"sde_cushion": "sde is missing"})
    out = listing.render(rank, 10, replace(r, metrics=na), DEFAULT, TODAY, **KW)
    box = section(out, 'id="sx"')
    assert "Not worked out: Cash flow (SDE) is missing." in box and "gauge" not in box


# --- numbers and quotes ------------------------------------------------------------------------------

def test_every_field_has_a_row_and_its_quote(saved):
    out, r = saved_page(saved)
    box = acc(out, "Numbers and quotes")
    for label in ("Name", "Asking price", "Revenue", "Cash flow (SDE)", "Industry", "Years in business",
                  "Reason for sale", "Seller financing"):
        assert f"<td>{label}</td>" in box, label
    assert "<q>Cash Flow (SDE): $380K</q>" in box
    assert "$950,000" in box and "$2,400,000" in box
    assert "8 fields" in box


def test_hostile_quote_is_escaped():
    a = Actions(MemoryStore(), DEFAULT, today=lambda: "2026-11-20")
    a.add_listing({"name": "X", "asking_price": "$1,100,000", "revenue": "2.4 million", "sde": "380k",
                   "industry": "pest control", "years_in_business": "14", "reason_for_sale": "Retiring"},
                  {"asking_price": f"Asking Price: $1,100,000 {EVIL}", "revenue": "Gross Revenue: $2.4 million",
                   "sde": "Cash Flow (SDE): $380K", "years_in_business": "Serving the area for 14 years"}, source_url=URL)
    res = a.results()
    out = listing.render(1, 1, res[0], DEFAULT, TODAY, **KW)
    assert "<script>alert" not in out
    assert "<q>Asking Price: $1,100,000 &lt;script&gt;alert(1)&lt;/script&gt; &quot;q&quot; &#x27;s&#x27; &amp; more</q>" in out


def test_missing_fields_are_flagged(results):
    out, _, r = page(results, "H")
    box = acc(out, "Numbers and quotes")
    assert box.count("chip--flag") == len(r.listing.issues) >= 2
    assert "Missing" in box and "Counts against data completeness" in box
    assert f"{len(r.listing.issues)} flagged" in box
    out, _, r = page(results, "I")
    assert "Unreadable" in acc(out, "Numbers and quotes") and "call for price" in out


def test_blank_seller_financing_is_not_a_problem(results):
    out, *_ = page(results, "B")
    box = acc(out, "Numbers and quotes")
    assert "Not stated" in box and "counts as valid" in box and "chip--flag" not in box


# --- why this score --------------------------------------------------------------------------------------

def _points(table_html):
    return [float(x) for x in re.findall(r'<td class="num">([\d.]+)</td></tr>', table_html)]


def test_on_paper_table_and_bar_add_up(results):
    out, _, r = page(results, "B")
    box = acc(out, "Why this score")
    tables = re.findall(r'<table class="sc">.*?</table>', box, re.S)
    assert len(tables) == 2
    paper = tables[0]
    pts = _points(paper)
    assert pts[:-1] == [round(p.points, 1) for p in r.parts] and pts[-1] == round(r.total, 1)
    assert abs(sum(p.points for p in r.parts) - r.total) < 1e-9
    for p in r.parts:
        assert f'<td class="num">{p.weight:.0%}</td><td class="num">{p.score:.1f}</td><td class="num">{p.points:.1f}</td>' in paper


def test_stacked_bar_widths_follow_the_points(results):
    out, _, r = page(results, "B")
    bars = re.findall(r'<div class="stack"[^>]*>(.*?)</div>', acc(out, "Why this score"), re.S)
    assert len(bars) == 2
    for html_, parts, total in ((bars[0], r.parts, r.total), (bars[1], r.factors, r.full_total)):
        classes = re.findall(r'<i class="v(\d+) f(\d)"', html_)
        assert len(classes) == len(parts)
        widths = [int(a) + int(b) / 10 for a, b in classes]
        assert abs(sum(widths) - total) < 0.06
        for w, p in zip(widths, parts):
            assert abs(w - p.points) < 0.11


def test_full_picture_table_has_every_factor_and_adds_up(results):
    out, _, r = page(results, "B")
    full = re.findall(r'<table class="sc">.*?</table>', acc(out, "Why this score"), re.S)[1]
    assert [p.name for p in r.factors][0] == "On paper"
    for p in r.factors:
        assert htmllib.escape(p.name) in full
    pts = _points(full)
    assert pts[-1] == round(r.full_total, 1)
    assert abs(sum(p.points for p in r.factors) - r.full_total) < 1e-9


def test_unrated_factors_show_as_unrated_at_the_cautious_value(results):
    out, _, r = page(results, "B")
    full = re.findall(r'<table class="sc">.*?</table>', acc(out, "Why this score"), re.S)[1]
    unrated = DEFAULT.factors.unrated_score
    assert full.count(f"Unrated, counted as {unrated:g}") == 4
    assert f"An unrated factor counts as {unrated:g}" in out
    assert "Not rated yet: Hands-off, Risk exposure, Revenue durability, Claims hold up." in text(out)


def test_rated_factors_cite_their_evidence(results):
    out, _, r = page(results, "A")
    full = re.findall(r'<table class="sc">.*?</table>', acc(out, "Why this score"), re.S)[1]
    assert "A manager runs the routes." in full
    assert f'href="{SRC}"' in full and 'rel="noopener noreferrer"' in full
    card = section(out, 'id="sz"')
    assert "Hands-off: 85." in card and "source.test/report" in card
    assert "Not rated yet: Risk exposure, Revenue durability." in text(card)
    # the number in the table is the same footnote number as in the verdict sources
    nums = set(re.findall(r'aria-label="Source (\d+)"', out))
    assert nums


def test_capped_tables_show_the_sum_and_the_cap():
    cfg = tight(None)
    res = build(entries(), cfg)
    out, _, r = page(res, "G", cfg=cfg)
    box = acc(out, "Why this score")
    assert box.count("Sum of parts") == 2 and f"{r.raw_total:.1f}" in box and f"{r.full_raw_total:.1f}" in box
    assert "On paper, capped" in box and "Full picture, capped" in box
    assert htmllib.escape(gloss(r.cap_reason), quote=True) in box
    pts_paper = _points(re.findall(r'<table class="sc">.*?</table>', box, re.S)[0])
    assert pts_paper[-2] == round(r.raw_total, 1) and pts_paper[-1] == round(r.total, 1) == 30.0
    # the plain list: no cap row when not capped
    assert "Sum of parts" not in acc(page(results_with(), "B")[0], "Why this score")


def test_csv_style_result_without_factors_renders(results):
    from equanta.scoring import score_all
    from equanta.ingest import read_listings
    res = score_all(read_listings(ROOT / "fixtures" / "sample_listings.csv"), DEFAULT)
    out = listing.render(1, len(res), res[0], DEFAULT, TODAY, **KW)
    assert "Full picture" not in section(out, "bigscores") and "Evidence for the ratings" not in out


# --- research and changes ----------------------------------------------------------------------------

def test_research_shows_real_findings_with_source_links(results):
    out, *_ = page(results, "A")
    box = acc(out, "Research")
    assert "Deep dive, 3 researchers, 2 sources, 26 Nov 2026" in text(box)
    assert "Demand is steady." in box and "2 findings" in box
    assert f'<a class="link link--tap" href="{SRC}" rel="noopener noreferrer" target="_blank">Industry report</a>' in box
    assert "In its favour" in box and "Worth checking" in box
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in box and "<script>alert" not in box
    assert "x=1&amp;y=2" in box
    assert "Background. It never changes On paper" in box


def test_research_empty_state(results):
    out, *_ = page(results, "B")
    box = acc(out, "Research")
    assert "No research yet. Ask Claude to research this listing." in box and "none yet" in box
    assert "example.com" not in box


def test_changes_lines_come_from_the_history(results):
    out, _, r = page(results, "F")
    box = acc(out, "Changes")
    for h in r.listing.history:
        assert nice_date(h["date"]) in box
    assert "asking price $600,000 → $550,000 (down 8%)" in box
    assert "First saved." in box and nice_date(r.listing.added) in box
    assert "3 entries" in box
    assert len(history_lines(r.listing)) == 2


def test_gone_is_in_the_changes(results):
    out, *_ = page(results, "D")
    assert "No longer listed." in acc(out, "Changes")


def test_price_chart_only_with_two_saved_prices(results):
    # none: no history
    assert "pricechart" not in page(results, "B")[0]
    # a change to another field is not a price
    res = results_with(B={"added": OLD, "history": [{"date": "2026-11-20", "changes": {"revenue": ["800000", "900000"]}}]})
    assert "pricechart" not in page(res, "B")[0]
    # a price change that does not parse is not a price
    res = results_with(B={"added": OLD, "history": [{"date": "2026-11-20", "changes": {"asking_price": ["call", "450000"]}}]})
    assert "pricechart" not in page(res, "B")[0]
    # one saved change: the first price and the new one
    res = results_with(B={"added": OLD, "history": [{"date": "2026-11-20", "changes": {"asking_price": ["500000", "450000"]}}]})
    out = page(res, "B")[0]
    assert chart(out).count("<circle") == 2 and "pricechart" in out
    # two changes: three prices
    out = page(results, "F")[0]
    fig = chart(out)
    assert fig.count("<circle") == 3 and fig.count("<path") == 1
    for price in ("$600,000", "$550,000", "$520,000"):
        assert price in fig
    assert not re.search(r"\sstyle=", fig)


def test_price_chart_geometry_follows_the_data(results):
    fig = chart(page(results, "F")[0])
    ys = [float(y) for y in re.findall(r'<circle cx="[\d.]+" cy="([\d.]+)"', fig)]
    xs = [float(x) for x in re.findall(r'<circle cx="([\d.]+)"', fig)]
    assert ys[0] < ys[1] < ys[2]  # the price fell, so the line goes down the page
    assert xs == sorted(xs) and xs[0] < xs[1] < xs[2]
    assert "Asking price: $600,000 on 10 Nov 2026, then $550,000 on 17 Nov 2026, then $520,000 on 24 Nov 2026" in fig


def test_price_chart_spaces_points_evenly_when_dates_repeat():
    res = results_with(B={"added": "2026-11-20", "history": [
        {"date": "2026-11-20", "changes": {"asking_price": ["500000", "450000"]}}]})
    xs = [float(x) for x in re.findall(r'<circle cx="([\d.]+)"', chart(page(res, "B")[0]))]
    assert len(xs) == 2 and xs[0] < xs[1]


def test_saved_through_actions_end_to_end(saved):
    out, r = saved_page(saved)
    t = text(out)
    assert "Harbor Pest Control" in t and "Ranked 1 of 1" in t
    # price chart from the two re-adds
    assert chart(out).count("<circle") == 3
    assert "$1,100,000" in chart(out) and "$950,000" in chart(out)
    # note, research, ratings are the real saved ones, escaped
    assert "<script>alert" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert "Pest control demand is steady." in out and "A manager runs the routes." in out
    assert "Contacted" in out
    assert MEMO_LINE in out and DISCLAIMER in out
    # evidence: the listing's own link and a research source
    card = section(out, 'id="sz"')
    assert "broker.test/listing/harbor" in card and "source.test/report" in card


# --- remove, notice, shell ---------------------------------------------------------------------------

def test_remove_has_the_confirm_panel(results):
    out, _, r = page(results, "B")
    pid = r.listing.row
    assert f'data-confirm="rm"' in out
    m = re.search(r'<form class="confirm" id="rm" data-confirm-seconds="(\d+)" method="post" action="/listing/(\d+)/remove">(.*?)</form>', out, re.S)
    assert m and int(m.group(1)) == DEFAULT.app.confirm_seconds and int(m.group(2)) == pid
    assert f'name="csrf" value="{CSRF}"' in m.group(3)
    assert "data-yes" in m.group(3) and "data-no" in m.group(3)
    assert "disabled" not in m.group(3)  # works with no JavaScript: the panel shows and submits
    assert f"Remove {r.listing.label}?" in text(m.group(3))
    other = replace(DEFAULT, app=replace(DEFAULT.app, confirm_seconds=5))
    assert 'data-confirm-seconds="5"' in page(results, "B", cfg=other)[0]


def test_notice_is_shown_escaped_and_dismissable(results):
    out, *_ = page(results, "B", notice=EVIL)
    assert '<div class="notice" role="status">' in out and "data-dismiss" in out
    assert "<script>alert" not in out and "&lt;script&gt;" in out
    assert "notice" not in page(results, "B")[0].replace("notice__x", "")


def test_listing_page_chrome(results):
    out, *_ = page(results, "B", tag="Local preview")
    assert "<title>Test Business B - Residential Plumbing · Equanta</title>" in out
    assert ">Local preview<" in out
    assert re.findall(r'aria-current="page">([^<]*)<', out) == ["Portfolio"]  # a listing sits under Portfolio
    assert "not financial advice" in out.lower()


# --- listing and settings: every page --------------------------------------------------------------------

KEYS = [("k_1", "Chrome on laptop", "2026-11-20"), ("k/2 x", "Mac <b>", "2026-11-21T10:00:00Z")]
NEW_KEY = "eqk_NEWSECRET0123456789abcdef"


def all_pages(results):
    out = {}
    for i, r in enumerate(results, 1):
        out[f"listing-{i}"] = listing.render(i, len(results), r, DEFAULT, TODAY, **KW)
    out["settings"] = settings.render(DEFAULT, KEYS, NEW_KEY, notes=NOTES, notice="Saved.", **KW)
    out["settings-bare"] = settings.render(DEFAULT, [], None, **KW)
    out["portfolio-undo"] = portfolio_view.render(results, [], DEFAULT, TODAY, undo=(4, EVIL), **KW)
    return out


def test_every_page_has_the_disclaimer_and_no_inline_style_or_script(results):
    for name, out in all_pages(results).items():
        assert DISCLAIMER in out and MEMO_LINE in out and "not financial advice" in out.lower(), name
        assert not re.search(r"\sstyle=", out) and "<style" not in out, name
        assert not re.search(r"\son[a-z]+=", out) and "javascript:" not in out, name
        tags = re.findall(r"<script\b[^>]*>", out)
        assert tags and all(f'nonce="{NONCE}"' in t for t in tags), name
        # the only outside link of our own is SBA Lender Match (www.sba.gov)
        assert not re.search(r'(src|href|action)="https?://(?!(broker|source|risk)\.test|www\.sba\.gov/)', out), name
        for bad in ("Sample", "example.com", "Design preview"):
            assert bad not in out, (name, bad)


def test_every_form_has_csrf_and_a_known_action(results):
    ok = re.compile(r"^/(listing/\d+/(status#pipeline|remove|restore|addbacks#afford|addbacks/clear#afford)|settings/(keys|cash#cash|criteria#criteria|weekly-email#weekly)|settings/keys|settings/keys/[^/]+/revoke|settings/delete-all|settings/delete-account|signout)$")
    for name, out in all_pages(results).items():
        for attrs, body in forms(out):
            assert 'method="post"' in attrs, (name, attrs)
            action = re.search(r'action="([^"]*)"', attrs).group(1)
            assert ok.match(action), (name, action)
            assert f'<input type="hidden" name="csrf" value="{CSRF}">' in body, (name, action)


def test_fill_classes_exist_in_the_stylesheet(results):
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for name, out in all_pages(results).items():
        for n in set(re.findall(r'class="v(\d+)[ "]', out)) | set(re.findall(r'\bv(\d+) f\d', out)):
            assert f".v{n} {{" in css, (name, n)
        for n in set(re.findall(r'\bf(\d)[ "]', " ".join(re.findall(r'class="[^"]*"', out)))):
            assert f".f{n} {{" in css, (name, n)


def test_stylesheet_has_no_leftover_sample_content():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for bad in ("78.7%", "74.2%", "143361", "160000", "example.com", ".spark", ".popup", ".popwrap"):
        assert bad not in css, bad
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "data-dismiss" in js and "data-word" in js and "data-copy" in js


def test_all_pages_are_balanced_html(results):
    from html.parser import HTMLParser

    void = {"meta", "link", "input", "br", "hr", "img", "path", "use", "circle", "rect"}

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.bad = []

        def handle_starttag(self, tag, attrs):
            if tag not in void:
                self.stack.append(tag)

        def handle_startendtag(self, tag, attrs):
            pass

        def handle_endtag(self, tag):
            if tag in void:
                return
            if not self.stack or self.stack[-1] != tag:
                self.bad.append((tag, list(self.stack[-3:])))
            else:
                self.stack.pop()

    for name, out in all_pages(results).items():
        p = P()
        p.feed(out)
        assert not p.bad and not p.stack, (name, p.bad[:2], p.stack[:3])


# --- Portfolio: Undo toast -------------------------------------------------------------------------------

def test_undo_toast(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, undo=(4, EVIL), **KW)
    box = re.search(r'<div class="toast" id="toast" role="status">.*?</form>', out, re.S).group(0)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in box and " removed." in box
    assert '<form method="post" action="/listing/4/restore">' in box
    assert f'<input type="hidden" name="csrf" value="{CSRF}">' in box and "Undo" in box
    assert "<script>alert" not in out


def test_no_toast_by_default(results):
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    assert 'class="toast"' not in out
    assert portfolio_view.render([], [], DEFAULT, TODAY, undo=(1, "Old"), **KW).count('class="toast"') == 1


# --- Settings ----------------------------------------------------------------------------------------------

def settings_page(cfg=DEFAULT, keys=(), new_key=None, notes=NOTES, **kw):
    return settings.render(cfg, list(keys), new_key, notes=notes, **{**KW, **kw})


def test_settings_chrome():
    out = settings_page()
    assert '<a href="/settings" aria-current="page">Settings</a>' in out
    assert "The assumptions behind every score." in out
    for anchor in ("#assumptions", "#connect", "#data", "#account"):
        assert f'href="{anchor}"' in out
        assert f'id="{anchor[1:]}"' in out


def test_settings_says_when_screening_on_the_site_is_off_and_is_silent_when_it_is_on():
    line = "Screening on the site: off (screen on your Mac with Claude Code)"
    assert line in text(settings_page(screening=False))
    assert "Screening on the site" not in text(settings_page())
    assert "The extension screens the page you are reading" not in text(settings_page(screening=False))
    assert "The extension screens the page you are reading" in text(settings_page())
    assert settings_page() == settings_page(screening=True)
    note = "The extension's Screen this page button works once screening on the site is switched on."
    assert note in text(settings_page(screening=False)) and note not in text(settings_page())
    assert "Install the Equanta extension in your browser" in text(settings_page(screening=False))  # steps stay
    off, on = text(settings_page(screening=False)), text(settings_page())
    assert "Connect the extension (for later)" in off and "for later" not in on.lower()
    assert "Later: open a listing and press the Equanta button." in off
    assert "Open a listing and press the Equanta button." in on
    assert "/equanta" not in settings_page(screening=False) and "Claude (the Equanta connector)" in off


def test_settings_values_are_the_configs():
    out = settings_page()
    t = text(out)
    a, lr, s, m = DEFAULT.assumptions, DEFAULT.loan_rate, DEFAULT.seller_note, DEFAULT.manager_salary
    for want in (f"{a.down_payment:.0%}", f"{a.term_years:g} years", f"{a.dscr_threshold:g}×", f"{lr.prime_rate:.2%}",
                 f"{s.annual_rate:.2%}", f"{s.term_years:g} years", f"{s.standby_years:g} years",
                 f"{m.pct_of_revenue:.0%}", money(m.min), money(m.max), money(m.fixed)):
        assert want in t, want
    for tier in lr.tiers:
        assert f"+{tier.spread:.2%}" in t and f"{lr.prime_rate + tier.spread:.2%}" in t
    assert "Bank loan up to $50,000" in t and "Above $350,000" in t
    assert nice_date(str(lr.prime_checked)) in t
    assert '<dd class="v">Yes</dd>' in kv(out, "Counted in loan cover (DSCR)")


def test_settings_follow_a_changed_config():
    cfg = replace(DEFAULT, assumptions=replace(DEFAULT.assumptions, down_payment=0.35, term_years=7),
                  loan_rate=replace(DEFAULT.loan_rate, mode="fixed", fixed_rate=0.0925),
                  manager_salary=replace(DEFAULT.manager_salary, mode="fixed", fixed=64000),
                  seller_note=replace(DEFAULT.seller_note, include_in_dscr=False),
                  verdict=replace(DEFAULT.verdict, move_at=81))
    t = text(settings_page(cfg))
    assert "35%" in t and "7 years" in t and "9.25%" in t and "$64,000 fixed" in t
    assert "Prime + spread" not in t and "Bank loan up to" not in t
    out = settings_page(cfg)
    assert '<dd class="v">No</dd>' in kv(out, "Counted in loan cover (DSCR)") and "81 and up" in t


def test_the_seller_note_sentence_follows_the_config_value():
    for on in (True, False):
        cfg = replace(DEFAULT, seller_note=replace(DEFAULT.seller_note, include_in_dscr=on))
        row = text(kv(settings_page(cfg), "Counted in loan cover (DSCR)"))
        assert "The original spec left the note out." in row
        if on:
            assert "now counts it once its standby period ends" in row and "still leaves it out" not in row
        else:
            assert "still leaves it out" in row and "now counts" not in row


def test_settings_weights_come_from_config_and_add_up():
    out = settings_page()
    box = acc(out, "Weights")
    cells = re.findall(r'<div role="listitem"><b>([\d.]+)%</b><span>([^<]*)</span></div>', box)
    paper, full = cells[:6], cells[6:]
    assert dict((n, float(p)) for p, n in paper)["Price vs market"] == DEFAULT.weights.multiple * 100
    assert abs(sum(float(p) for p, _ in paper) - 100) < 1e-6
    assert abs(sum(float(p) for p, _ in full) - 100) < 1e-6
    assert [n for _, n in full] == ["On paper", "Hands-off", "Risk exposure", "Revenue durability", "Claims hold up", "Industry fit"]
    assert f"counts as {DEFAULT.factors.unrated_score:g}" in box


def test_settings_scoring_and_verdict_groups():
    t = text(settings_page())
    s, v, g, st, sa = DEFAULT.scoring, DEFAULT.verdict, DEFAULT.glance, DEFAULT.stress, DEFAULT.sanity
    for want in (f"{s.multiple_best:g}× to {s.multiple_worst:g}×", f"{s.risk_flag_penalty:g} pts",
                 f"Under {s.min_years:g}", f"{s.suspect_sde_cap:g}", f"{v.move_at:g} and up", f"{v.call_at:g} and up",
                 f"{v.watch_at:g} and up", f"{v.min_rated_to_rush} of 4", f"{g.good_at:g} and up",
                 f"{g.concern_at:g} and under", f"{sa.min_multiple:g}× to {sa.max_multiple:g}×"):
        assert want in t, want


def test_settings_industries_table():
    out = settings_page()
    box = acc(out, "Industries")
    assert f"{len(DEFAULT.industries)} listed" in box
    assert "<td>HVAC</td>" in box and "<td>IT services</td>" in box and "<td>Pest control</td>" in box
    assert "2.80×" in box and "27.8%" in box and "—" in box
    assert "bigideasdb" in box and "marked median or average" in box
    assert "2.80× (average)" in box and "2.24× (median)" in box
    assert f"An industry not listed scores {DEFAULT.scoring.industry_default:g}." in box


def test_settings_tags_and_notes_come_from_the_notes_dict():
    out = settings_page()
    row = re.search(r"<div><dt>Prime rate</dt>.*?</div>", out, re.S).group(0)
    assert 'chip chip--src">Sourced<' in row and "WSJ prime, 7.00% since 2026-09-17." in row
    row = re.search(r"<div><dt>Cash down</dt>.*?</div>", out, re.S).group(0)
    assert "Your choice" in row and "SBA 7(a) minimum equity injection" in row
    row = re.search(r"<div><dt>Strong on paper</dt>.*?</div>", out, re.S).group(0)
    assert "Assumption" in row
    only = {"loan_rate.prime_rate": ("Sourced", "only this")}
    out = settings_page(notes=only)
    assert out.count("Only this.") == 1 and out.count(">Sourced<") == 1
    bare = settings_page(notes=None)
    assert "chip--src" not in bare and "srcnote" not in bare
    assert "7.00%" in bare


def test_every_setting_row_says_where_it_comes_from():
    # the page promises a source, your choice, the spec or an assumption beside each number
    out = settings_page()
    rows = re.findall(r'<div><dt>(.*?)</dt><dd class="v">(.*?)</dd><dd class="n">(.*?)</dd></div>', out, re.S)
    assert len(rows) >= 25
    untagged = [name for name, _, note in rows if not re.search(r'chip chip--src">(Sourced|Your choice|From the spec|Assumption)<', note)]
    assert not untagged, untagged
    assert "Each number shows where it comes from: a source, your choice, the original spec, or an assumption." in text(out)


def _words(sentence):
    return {w for w in re.findall(r"[a-z0-9]+", sentence.lower()) if w not in ("the", "a", "an")}


def test_a_setting_note_does_not_repeat_the_description():
    out = settings_page()
    rows = re.findall(r'<div><dt>(.*?)</dt><dd class="v">(.*?)</dd><dd class="n">(.*?)</dd></div>', out, re.S)
    for name, _, note in rows:
        desc = re.split(r'\s*<span', note)[0]
        src = re.search(r'<span class="srcnote">(.*?)</span>', note)
        if not (desc and src):
            continue
        d = _words(re.sub("&[^;]+;", "", desc))
        for sentence in re.split(r"(?<=[.!?])\s+", src.group(1)):
            w = _words(re.sub("&[^;]+;", "", sentence))
            assert not (w and w <= d), (name, desc, sentence)  # a sentence that says more may stay
    row = kv(out, "Cash down")
    assert row.count("paid in cash") == 1 and "Share of the price paid in cash." in row
    assert "SBA 7(a) minimum equity injection is 10% of total project cost (in the SBA&#x27;s lending rulebook)" in row and "SOP 50" not in row
    assert "Your choice" in row
    row = kv(out, "Years in business flag")
    assert row.count("Fewer years in business is a risk flag") == 1 and "From the spec" in row
    assert "srcnote" not in kv(out, "Years in business flag")  # nothing new to add beyond the tag


def test_a_source_sentence_is_dropped_only_when_it_says_no_more_than_the_description():
    same = settings._without_repeat("Amortized like the bank loan.", "Amortized like the bank loan.")
    assert same == ""
    fewer = settings._without_repeat("Amortized like the bank loan, over its own term.", "Amortized like the bank loan.")
    assert fewer == ""
    more = settings._without_repeat("Amortized like the bank loan.", "Amortized like the bank loan per SBA SOP 50 10.")
    assert more == "Amortized like the bank loan per SBA SOP 50 10."
    mixed = settings._without_repeat("Amortized like the bank loan.",
                                     "Amortized like the bank loan. Source: SBA SOP 50 10.")
    assert mixed == "Source: SBA SOP 50 10."
    assert settings._without_repeat("", "Anything.") == "Anything."


def test_a_note_that_adds_something_is_kept_whole():
    notes = {"loan_rate.prime_rate": ("Sourced", "WSJ prime. Verify often")}
    row = kv(settings_page(notes=notes), "Prime rate")
    assert "Last checked" in row and "WSJ prime. Verify often." in row and "Sourced" in row


def test_a_note_with_a_trailing_colon_reads_cleanly():
    row = kv(settings_page(notes={"scoring.multiple_best": ("From the spec", "Default when there is no benchmark:")}),
             "Price vs market, default")
    assert "no benchmark." in row and ":." not in row


def test_settings_notes_are_escaped():
    out = settings_page(notes={"loan_rate.prime_rate": ("Sourced", EVIL)})
    assert "<script>alert" not in out and "&lt;script&gt;" in out


def test_accordions_are_details():
    out = settings_page()
    assert out.count('<details class="acc"') == 7
    assert out.count('<details class="acc" open>') == 1  # the first one; the rest start closed
    assert "data-auto" not in out


def test_new_key_is_shown_once_with_a_copy_button():
    out = settings_page(keys=KEYS, new_key=NEW_KEY)
    assert out.count(NEW_KEY) == 1
    box = re.search(r'<div class="newkey".*?</div>\s*</div>|<div class="newkey".*?</button></div>', out, re.S).group(0)
    assert f'<code id="new-key" class="keyrow__code">{NEW_KEY}</code>' in box
    assert 'data-copy="new-key"' in box and "shown once" in box.lower()
    assert "never recovered" in box
    again = settings_page(keys=KEYS, new_key=None)
    assert NEW_KEY not in again and 'class="newkey"' not in again and "data-copy" not in again


def test_create_key_form_and_key_list():
    out = settings_page(keys=KEYS)
    form = next(b for a, b in forms(out) if 'action="/settings/keys"' in a)
    assert 'name="label"' in form and f'name="csrf" value="{CSRF}"' in form
    # each key has a Revoke form with its own id (URL-safe), name escaped, created date as a date
    revokes = [a for a, _ in forms(out) if "/revoke" in a]
    assert 'action="/settings/keys/k_1/revoke"' in revokes[0]
    assert 'action="/settings/keys/k%2F2%20x/revoke"' in revokes[1]
    assert "Chrome on laptop" in out and "Mac &lt;b&gt;" in out and "<b>" not in section(out, 'id="k-h"')
    assert "Created 20 Nov 2026" in out and "Created 21 Nov 2026" in out
    assert "No keys yet." in settings_page(keys=[]) and "No keys yet." not in out


def test_download_everything_is_a_link_to_export():
    out = settings_page()
    assert '<a class="btn" href="/export">' in out and "Download everything" in out


def test_everyone_else_gets_no_early_access_link():
    for out in (settings_page(), settings_page(owner=False)):
        assert "early-access" not in out and "Early-access list" not in out


def test_the_early_access_list_has_a_plain_download_link_for_owners():
    out = settings_page(owner=True)
    assert '<a class="btn" href="/settings/early-access.csv">' in out
    assert "Early-access list" in section(out, 'id="d-h"')  # under Your data, beside the other download
    assert "<form" not in out.split("/settings/early-access.csv")[0].rsplit('<div class="data-row">', 1)[1]


def test_delete_all_has_the_wait_and_the_typed_word():
    out = settings_page()
    m = re.search(r'<form class="confirm confirm--danger" id="del" data-confirm-seconds="(\d+)" method="post" action="/settings/delete-all">(.*?)</form>', out, re.S)
    assert m and int(m.group(1)) == DEFAULT.app.confirm_seconds
    body = m.group(2)
    assert f'name="csrf" value="{CSRF}"' in body
    assert re.search(r'<input class="txt" id="del-word" name="confirm" type="text"[^>]*required[^>]*pattern="delete"[^>]*data-word="delete">', body)
    assert 'for="del-word">Type delete to confirm' in body
    assert "data-yes" in body and "data-no" in body and "disabled" not in body
    assert settings.DELETE_WORD == "delete"
    t = text(out)
    assert "This cannot be undone" in t and "The copy on your Mac" in t
    assert 'data-confirm="del"' in out and "btn btn--danger" in out
    other = replace(DEFAULT, app=replace(DEFAULT.app, confirm_seconds=7))
    assert 'id="del" data-confirm-seconds="7"' in settings_page(other)


def test_sign_out_is_a_post_form():
    out = settings_page()
    form = next(b for a, b in forms(out) if 'action="/signout"' in a)
    assert f'name="csrf" value="{CSRF}"' in form and "Sign out" in form
    assert f"Signed in as {ACCOUNT}" in text(out)


def test_no_extension_popup_mock_and_no_fake_connection_status():
    out = settings_page()
    for bad in ("popup", "Connected", "eq_ext_", "Saved as #", "Sample"):
        assert bad not in out, bad


def test_settings_notice():
    assert 'class="notice"' in settings_page(notice="Key revoked.") and "Key revoked." in settings_page(notice="Key revoked.")
    assert 'class="notice"' not in settings_page()


def test_settings_escapes_the_account():
    out = settings_page(account=EVIL)
    assert "<script>alert" not in out


# --- config: the shortlist size -----------------------------------------------------------------------------

def test_shortlist_size_is_validated():
    from test_config import base_data
    data = base_data()
    data["online"]["shortlist_size"] = 0
    with pytest.raises(ConfigError, match="online.shortlist_size"):
        parse_config(data)


def test_rate_column_is_headed_rate_used():
    out = settings_page()
    assert "Spread over prime" in out
    assert '<th class="r">Rate used</th>' in out and "Rate today" not in out


# --- SBA 7(a) notes -----------------------------------------------------------------------------------------

def test_listing_page_has_sba_notes():
    from equanta.sba import sba_footer, sba_notes
    fields = {"name": "Big Co", "asking_price": "3500000", "revenue": "4000000", "sde": "1200000",
              "industry": "HVAC", "years_in_business": "12", "reason_for_sale": "retiring"}
    r = build([(fields, {})])[0]
    html = listing.render(1, 1, r, DEFAULT, TODAY, **KW)
    sec = text(section(html, "SBA 7(a) notes"))
    assert "SBA requires a quality of earnings report when a new owner buys at" in sec
    assert "SBA requires an independent business valuation above" in sec
    assert gloss(sba_footer(DEFAULT)) in sec
    for n in sba_notes(r, DEFAULT):
        assert gloss(n.text) in sec


def test_listing_page_links_sba_lender_match_safely():
    from dataclasses import replace
    fields = {"name": "Big Co", "asking_price": "3500000", "revenue": "4000000", "sde": "1200000",
              "industry": "HVAC", "years_in_business": "12", "reason_for_sale": "retiring"}
    r = build([(fields, {})])[0]
    html = listing.render(1, 1, r, DEFAULT, TODAY, **KW)
    sec = section(html, "SBA 7(a) notes")
    link = ('<a class="link link--tap" href="https://www.sba.gov/funding-programs/loans/lender-match" '
            'rel="noopener noreferrer" target="_blank">SBA Lender Match</a>')
    line = (f'<p class="small muted">Need a lender? {link} (free, from SBA) sends your request to lenders '
            'who make these loans.</p>')
    assert line in sec
    assert sec.index(gloss(sba_footer_text())) < sec.index(line)
    # the address is escaped like any other
    cfg = replace(DEFAULT, sba=replace(DEFAULT.sba, lender_match_url="https://www.sba.gov/x?a=1&b=2"))
    sec = section(listing.render(1, 1, r, cfg, TODAY, **KW), "SBA 7(a) notes")
    assert 'href="https://www.sba.gov/x?a=1&amp;b=2"' in sec and "a=1&b=2" not in sec


def sba_footer_text():
    from equanta.sba import sba_footer
    return sba_footer(DEFAULT)


def test_remove_comes_after_the_side_cards_so_phones_see_them_first(results):
    out, _, _ = page(results, "B")
    assert out.index('id="sx"') < out.index('data-confirm="rm"')  # Earnings cushion
    assert out.index('id="sz"') < out.index('data-confirm="rm"')  # Evidence for the ratings
    assert out.count('data-confirm="rm"') == 1 and out.count('id="rm"') == 1
