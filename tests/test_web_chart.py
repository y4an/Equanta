"""The Portfolio score chart: a ranked dot list on an axis zoomed to the scores.

Scores are set directly (one part carrying the whole score), so each test controls
exactly how bunched the portfolio is. Axis maths is pinned with explicit settings;
the page tests use the shipped `[chart]` values and compare against them.
"""

import math
import re
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.config import ChartSettings, ConfigError, parse_config
from equanta.models import ScorePart
from equanta.web.views import portfolio as portfolio_view
from test_config import base_data
from test_web_views import KW, TODAY, build, numbered

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "equanta" / "web" / "static"
SETTINGS = ChartSettings(visible_rows=10, zoom_pad=2, min_span=10, tick_target=5)


def scored(entries, full, paper, flaws=()):
    """Real results whose Full picture and On paper totals are exactly `full` and `paper`."""
    results = build(entries)
    assert len(results) == len(full) == len(paper)
    for r, f, p in zip(results, full, paper):
        r.cap = None
        r.parts = [ScorePart("Test", "", p, 1.0)]
        r.factors = [ScorePart("Test", "", f, 1.0)] if f is not None else []
    return results


def chart_html(results, cfg=DEFAULT):
    out = portfolio_view.render(results, [], cfg, TODAY, **KW)
    start = out.index("<div class=\"scorechart\"")
    return out[start: out.index("</section>", start)].split('<section aria-labelledby="list-h">')[0]


def rows_of(html):
    return re.findall(r'<li class="crow[^"]*"[^>]*>.*?</li>', html, flags=re.S)


def axis_of(html, mode):
    return tuple(int(x) for x in re.search(rf'data-axis-{mode}="(\d+) (\d+) (\d+)"', html).groups())


def bunched(n, lo=66.0, hi=72.4):
    """n scores spread evenly from lo to hi."""
    return [lo + (hi - lo) * i / max(n - 1, 1) for i in range(n)]


# --- the axis ----------------------------------------------------------------

def test_axis_zooms_to_the_scores_with_padding():
    lo, hi, step = portfolio_view.axis(bunched(32), SETTINGS)
    assert (lo, hi) == (64, 75)  # 66.0 - 2 floored, 72.4 + 2 ceiled
    assert step == 5


def test_axis_is_never_narrower_than_min_span():
    lo, hi, _ = portfolio_view.axis([70.0], SETTINGS)
    assert hi - lo >= SETTINGS.min_span
    assert lo < 70 < hi


def test_axis_with_all_scores_equal_is_not_empty():
    lo, hi, step = portfolio_view.axis([68.0] * 20, SETTINGS)
    assert hi > lo and lo <= 68 <= hi and step > 0


def test_axis_slides_back_inside_the_scale():
    low = portfolio_view.axis([0.5, 1.0], SETTINGS)
    assert low[0] == 0 and low[1] - low[0] >= SETTINGS.min_span
    high = portfolio_view.axis([99.0, 99.5], SETTINGS)
    assert high[1] == 100 and high[1] - high[0] >= SETTINGS.min_span


def test_axis_for_a_wide_spread_is_the_whole_scale():
    assert portfolio_view.axis([0, 50, 100], SETTINGS)[:2] == (0, 100)


def test_axis_with_no_scores_is_the_whole_scale():
    assert portfolio_view.axis([], SETTINGS)[:2] == (0, 100)


@pytest.mark.parametrize("scores", [bunched(32), [50.0], [0, 100], bunched(5, 10, 14), bunched(40, 1, 99)])
@pytest.mark.parametrize("target", [2, 3, 5, 8])
def test_axis_never_has_more_ticks_than_the_target(scores, target):
    cs = replace(SETTINGS, tick_target=target)
    lo, hi, step = portfolio_view.axis(scores, cs)
    ticks = [t for t in range(math.ceil(lo / step) * step, hi + 1, step)]
    assert 1 <= len(ticks) <= target


def test_axis_bounds_are_whole_numbers_inside_the_scale():
    for scores in (bunched(32), [12.34], [99.9, 100.0]):
        lo, hi, step = portfolio_view.axis(scores, SETTINGS)
        assert 0 <= lo < hi <= 100 and isinstance(lo, int) and isinstance(hi, int) and isinstance(step, int)


# --- 32 listings bunched at 66 to 72 ----------------------------------------

@pytest.fixture
def b32():
    paper = list(reversed(bunched(32, 93.0, 97.0)))  # On paper is high and also bunched
    return scored(numbered(32), bunched(32), paper)


def test_bunched_32_zoom_in_and_show_the_range(b32):
    html = chart_html(b32)
    lo, hi, _ = axis_of(html, "full")
    assert (lo, hi) == portfolio_view.axis([r.full_total for r in b32], DEFAULT.chart)[:2]
    assert hi - lo < 20  # a zoomed axis, not 0 to 100
    assert f"Zoomed in: {lo} to {hi}." in html
    assert "the full scale runs 0 to 100" in html
    assert "Across all 32 businesses: lowest 66.0, highest 72.4." in html


def test_bunched_32_rows_carry_the_tables_numbers(b32):
    rows = rows_of(chart_html(b32))
    assert len(rows) == 32
    # the number on a row is the portfolio rank, the same as the table's #
    assert [int(re.search(r'crow__rank"><span class="vh">Number </span>(\d+)<', r).group(1)) for r in rows] == list(range(1, 33))
    assert [int(re.search(r'data-rank="(\d+)"', r).group(1)) for r in rows] == list(range(1, 33))


def test_bunched_32_only_the_first_rows_show_until_show_all(b32):
    html = chart_html(b32)
    rows = rows_of(html)
    cap = DEFAULT.chart.visible_rows
    extra = [r for r in rows if "data-extra" in r]
    assert len(extra) == 32 - cap
    assert all("data-extra" not in r for r in rows[:cap])
    assert f"Show all 32</button>" in html
    assert 'aria-expanded="false" aria-controls="scorechart-list"' in html and 'id="scorechart-list"' in html


def test_every_row_has_name_link_scores_and_verdict(b32):
    for r in rows_of(chart_html(b32)):
        assert re.search(r'<a class="crow__name" href="/listing/\d+" title="Biz \d+">Biz \d+</a>', r)
        assert 'class="crow__score s-full"' in r and 'class="crow__score s-paper"' in r
        assert re.search(r'class="crow__verdict">[A-Za-z ]+<', r)
        assert 'aria-hidden="true"><i class="crow__dot"></i>' in r  # the dot is decoration; the number is the text


def test_both_scores_are_in_the_page_and_the_toggle_names_the_one_showing(b32):
    html = chart_html(b32)
    assert 'data-show="full"' in html
    assert 'data-mode="full" aria-pressed="true"' in html and 'data-mode="paper" aria-pressed="false"' in html
    assert 'class="seg" role="group" aria-label="Score shown in the chart"' in html
    assert 'data-info="full">' in html and 'data-info="paper" hidden>' in html
    assert "Full picture score. Same order as the list below." in html
    assert "Ranked by On paper score. # is the business's number in the list below." in html
    assert "filter" not in html.lower()  # the chart makes no claim about the list's filters or sort
    # the On paper axis is its own (it is zoomed to the On paper scores)
    lo, hi, _ = axis_of(html, "paper")
    assert lo >= 90 and hi <= 100


def test_rows_are_in_the_tables_order_not_re_ranked():
    # `build` ranks by the real pipeline; the chart must keep that order whatever totals are set after
    res = scored(numbered(4), [60.0, 70.0, 65.0, 80.0], [90.0, 91.0, 99.0, 50.0])
    rows = rows_of(chart_html(res))
    assert [re.search(r'data-id="(\d+)"', r).group(1) for r in rows] == [str(r.listing.row) for r in res]


def test_chart_numbers_and_order_match_the_table_for_real_results():
    from test_web_views import fixture_entries
    res = build(fixture_entries(D={"gone": "2026-11-26", "status": "passed"}))
    out = portfolio_view.render(res, [], DEFAULT, TODAY, **KW)
    chart = out[out.index("<ul class=\"scorechart__list\""): out.index("</ul>")]
    table = out[out.index('class="rows rows__list"'):]
    chart_ids = re.findall(r'<li class="crow[^"]*" data-id="(\d+)" data-rank="(\d+)"', chart)
    table_ids = re.findall(r'<a class="row[^"]*" href="/listing/(\d+)" data-id="\d+" data-rank="(\d+)"', table)
    assert chart_ids == table_ids and len(chart_ids) == len(res)
    shown = re.findall(r'crow__rank"><span class="vh">Number </span>(\d+)<', chart)
    assert shown == [rank for _, rank in table_ids]  # the printed number is the table's #
    assert any(r.has_data_issues for r in res)  # data-issue rows come after the clean ones, as below


def test_on_paper_view_keeps_clean_rows_first_then_on_paper_score():
    res = scored(messy_entries(6, [0, 3]), bunched(6), [95.0, 70.0, 80.0, 99.0, 60.0, 90.0])
    html = chart_html(res)
    # the server renders the first mode in the table's order; the script re-sorts for On paper, and the
    # same rule is what the script uses: dirty last, then On paper high to low, then rank
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "dirty(p) - dirty(q) || (key(q) ?? -1) - (key(p) ?? -1) || num(p, 'rank') - num(q, 'rank')" in js
    assert 'data-dash="yes"' in html and 'data-dash="no"' in html
    assert "data-paper=" in html and "data-rank=" in html


def test_equal_scores_keep_the_portfolio_order():
    rows = rows_of(chart_html(scored(numbered(5), [70.0] * 5, [80.0] * 5)))
    assert [re.search(r'data-rank="(\d+)"', r).group(1) for r in rows] == ["1", "2", "3", "4", "5"]


# --- 100 listings -------------------------------------------------------------

def test_100_listings_cap_the_rows_and_offer_show_all():
    res = scored(numbered(100), bunched(100, 40, 95), bunched(100, 20, 90))
    html = chart_html(res)
    rows = rows_of(html)
    cap = DEFAULT.chart.visible_rows
    assert len(rows) == 100 and sum("data-extra" in r for r in rows) == 100 - cap
    assert "Show all 100</button>" in html and 'data-top="Show top %d"' % cap in html


def test_100_listings_across_the_whole_scale_say_full_scale():
    res = scored(numbered(100), bunched(100, 0, 100), bunched(100, 0, 100))
    html = chart_html(res)
    assert axis_of(html, "full")[:2] == (0, 100)
    assert "Full scale: 0 to 100." in html and "Zoomed" not in html


def test_the_row_cap_comes_from_config():
    cfg = replace(DEFAULT, chart=replace(DEFAULT.chart, visible_rows=3))
    html = chart_html(scored(numbered(8), bunched(8), bunched(8, 80, 90)), cfg)
    assert sum("data-extra" in r for r in rows_of(html)) == 5
    assert "Show all 8</button>" in html and 'data-top="Show top 3"' in html


def test_the_padding_comes_from_config():
    res = scored(numbered(4), bunched(4), bunched(4, 80, 90))
    wide = replace(DEFAULT, chart=replace(DEFAULT.chart, zoom_pad=10))
    lo, hi, _ = axis_of(chart_html(res, wide), "full")
    assert lo <= 66 - 10 and hi >= 72.4 + 10 - 1


def test_few_rows_have_no_show_all_button():
    html = chart_html(scored(numbered(DEFAULT.chart.visible_rows), bunched(10), bunched(10, 80, 90)))
    assert "data-more" not in html and "data-extra" not in html


# --- 1 listing, and all the same --------------------------------------------

def test_one_listing():
    html = chart_html(scored(numbered(1), [68.0], [90.0]))
    rows = rows_of(html)
    assert len(rows) == 1 and 'crow__rank"><span class="vh">Number </span>1<' in rows[0]
    lo, hi, _ = axis_of(html, "full")
    assert hi - lo >= DEFAULT.chart.min_span and lo < 68 < hi
    assert "data-more" not in html
    assert "The score is 68.0." in html


def test_all_the_same_score():
    html = chart_html(scored(numbered(12), [68.0] * 12, [90.0] * 12))
    lo, hi, step = axis_of(html, "full")
    assert hi - lo >= DEFAULT.chart.min_span and lo < 68 < hi and step > 0
    assert "Across all 12 businesses: lowest 68.0, highest 68.0." in html
    assert len(rows_of(html)) == 12


def test_without_full_picture_there_is_no_toggle_and_on_paper_shows():
    from equanta.ingest import read_listings
    from equanta.scoring import score_all
    res = score_all(read_listings(ROOT / "fixtures" / "sample_listings.csv"), DEFAULT)  # a CSV: no Full picture
    html = chart_html(res)
    assert 'data-two="no"' in html and 'data-show="paper"' in html
    assert "data-mode=" not in html and "s-full" not in html
    assert "Ranked by On paper score." in html and "Full picture score" not in html


def test_a_business_without_a_full_picture_score_reads_na_in_place():
    res = scored(numbered(3), [70.0, None, 60.0], [80.0, 85.0, 75.0])
    rows = rows_of(chart_html(res))
    assert [re.search(r'data-rank="(\d+)"', r).group(1) for r in rows] == ["1", "2", "3"]
    assert 'data-full=""' in rows[1] and "n/a" in rows[1]


# --- dashed markers: "needs better data" -------------------------------------

def messy_entries(n, messy):
    entries = numbered(n)
    for i in messy:
        entries[i][0]["years_in_business"] = ""  # a missing field is a data issue
    return entries


def test_dashed_markers_for_rows_that_need_better_data():
    res = scored(messy_entries(6, [1, 4]), bunched(6), bunched(6, 80, 90))
    assert [r.has_data_issues for r in res].count(True) == 2
    html = chart_html(res)
    rows = rows_of(html)
    dashed = [r for r in rows if "is-dash" in r]
    assert len(dashed) == 2
    for r in dashed:  # not colour alone: the screen reader hears it too
        assert "Needs better data, so the score may still move." in r
    assert not any("is-dash" in r or "Needs better data" in r for r in rows if r not in dashed)
    assert "2 businesses with a dashed dot need better data, so the score may still move." in html


def test_dashed_note_is_singular_for_one_and_absent_for_none():
    one = chart_html(scored(messy_entries(4, [2]), bunched(4), bunched(4, 80, 90)))
    assert "1 business with a dashed dot needs better data, so the score may still move." in one
    none = chart_html(scored(numbered(4), bunched(4), bunched(4, 80, 90)))
    assert "dashed" not in none and "is-dash" not in none


def test_capped_scores_keep_their_star():
    res = scored(numbered(3), [70.0, 71.0, 72.0], [80.0, 81.0, 82.0])
    res[0].cap = 50
    res[0].parts = [ScorePart("Test", "", 80.0, 1.0)]
    res[0].factors = [ScorePart("Test", "", 70.0, 1.0)]
    html = chart_html(res)
    assert "50.0*" in html


# --- safety, accessibility, tidy markup -------------------------------------

def test_chart_has_no_inline_style_or_script(b32):
    html = chart_html(b32)
    assert not re.search(r"\sstyle=", html) and "<script" not in html and " onclick=" not in html


def test_chart_is_a_real_list_of_links_with_the_number_spoken(b32):
    html = chart_html(b32)
    assert re.search(r'<ul class="scorechart__list" id="scorechart-list" aria-label="Businesses by score">', html)
    ol = html[html.index('<ul class="scorechart__list"'): html.index("</ul>")]
    assert ol.count('<li class="crow') == 32 and ol.count('<a class="crow__name"') == 32
    # a plain list (not <ol>), so the spoken position can't differ from the printed number
    assert "<ol" not in html and ol.count('<span class="vh">Number </span>') == 32


def test_long_names_are_clipped_by_css_and_kept_whole_in_the_markup():
    entries = numbered(2)
    entries[0][0]["name"] = "HVAC Business in The Woodlands With Strong Cash Flow and a Very Long Name Indeed"
    html = chart_html(scored(entries, [70.0, 69.0], [80.0, 79.0]))
    assert 'title="HVAC Business in The Woodlands With Strong Cash Flow and a Very Long Name Indeed"' in html
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    rule = re.search(r"\.crow__name \{([^}]*)\}", css).group(1)
    assert "text-overflow: ellipsis" in rule and "overflow: hidden" in rule and "min-width: 0" in rule
    assert "-webkit-line-clamp: 2" in rule and "white-space: nowrap" not in rule  # two lines before any ellipsis


def test_the_whole_name_is_the_link_with_a_visible_focus_ring():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.crow__name:focus-visible \{[^}]*outline: 2px solid", css)
    assert re.search(r"\.crow__name::after \{[^}]*inset: 0", css)  # the link covers the whole row
    html = chart_html(scored(numbered(3), bunched(3), bunched(3, 80, 90)))
    assert html.count('<a class="crow__name" href="/listing/') == 3


def test_chart_names_are_escaped():
    entries = numbered(2)
    entries[0][0]["name"] = '<img src=x onerror="alert(1)">'
    html = chart_html(scored(entries, [70.0, 69.0], [80.0, 79.0]))
    assert "<img" not in html and "&lt;img" in html


def test_css_lays_the_chart_out_for_phones_and_wide_screens():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(min-width: 900px\) \{\s*\.scorechart \{ --cols:", css)  # one row on wide screens
    assert '"rank name name" ". track score" ". verdict ."' in css  # two lines on a phone
    assert ".scorechart__axis, .crow { display: grid" in css  # the axis shares the rows' columns
    assert ".no-js .crow__track" in css  # without script the list is plain numbers


def test_script_positions_dots_through_the_style_api_only():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    block = js[js.index("the score chart"): js.index("details: open on wide")]
    assert "style.setProperty('--x'" in block
    assert "innerHTML" not in block and "cssText" not in block and "setAttribute('style'" not in block


# --- config -----------------------------------------------------------------

def test_shipped_chart_settings_are_sane():
    c = DEFAULT.chart
    assert c.visible_rows > 0 and c.zoom_pad >= 0 and 0 < c.min_span <= 100 and c.tick_target >= 2


@pytest.mark.parametrize("key,value", [
    ("visible_rows", 0), ("visible_rows", 2.5), ("tick_target", 1), ("tick_target", 0),
    ("zoom_pad", -1), ("min_span", 0), ("min_span", 101), ("min_span", "ten"),
])
def test_bad_chart_settings_are_refused(key, value):
    data = base_data()
    data["chart"][key] = value
    with pytest.raises(ConfigError, match="chart"):
        parse_config(data)


def test_missing_chart_section_is_refused():
    data = base_data()
    del data["chart"]
    with pytest.raises(ConfigError, match="chart"):
        parse_config(data)


# --- divider, ink dot, contrast ------------------------------------------------

def test_a_divider_row_starts_the_data_issue_group():
    res = scored(messy_entries(6, [4, 5]), bunched(6), bunched(6, 80, 90))
    html = chart_html(res)
    assert html.count('class="scorechart__divider"') == 1
    ul = html[html.index('<ul class="scorechart__list"'): html.index("</ul>")]
    first_dash = ul.index("is-dash")
    assert ul.index("scorechart__divider") < first_dash
    assert ul.index("Needs better data: the score may still move.") < first_dash
    assert ul[:ul.index("scorechart__divider")].count('class="crow') == ul[:first_dash].count('class="crow') - 1


def test_no_divider_when_every_row_is_clean():
    assert "scorechart__divider" not in chart_html(scored(numbered(4), bunched(4), bunched(4, 80, 90)))


def test_divider_hides_with_the_first_data_issue_row_past_the_cap():
    cap = DEFAULT.chart.visible_rows
    res = scored(messy_entries(cap + 3, [cap + 1]), bunched(cap + 3), bunched(cap + 3, 80, 90))
    html = chart_html(res)
    assert '<li class="scorechart__divider" data-extra>' in html


def test_css_styles_the_divider_and_has_no_ink_dot_and_a_stronger_track():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ".scorechart__divider {" in css and ".crow:first-child .crow__dot" not in css
    assert re.search(r"\.crow__track::before \{[^}]*rgba\(255, 255, 255, \.5\)", css)
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "scorechart__divider" in js and "insertBefore(div, sorted[firstDirty])" in js
