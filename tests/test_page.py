import re
from pathlib import Path

from conftest import DEFAULT
from equanta.cli import main
from equanta.ingest import read_listings
from equanta.memo import memo_filename
from equanta.page import render_page
from equanta.report import DISCLAIMER
from equanta.scoring import score_all

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
CONFIG = ROOT / "config.toml"


def page_for(listings, **kw):
    results = score_all(listings, DEFAULT)
    names = [memo_filename(i, r) for i, r in enumerate(results, 1)]
    return results, render_page(results, DEFAULT, memo_names=names, today="2026-11-26", **kw)


def test_page_lists_every_listing_in_rank_order():
    results, html = page_for(read_listings(FIXTURE))
    positions = [html.index(f'id="listing-{i}"') for i in range(1, len(results) + 1)]
    assert positions == sorted(positions)
    for r in results:
        assert r.listing.name in html.replace("&amp;", "&")


def test_page_keeps_disclaimer_and_assumptions():
    _, html = page_for(read_listings(FIXTURE))
    assert DISCLAIMER in html
    assert "not financial advice" in html.lower()
    assert "prime 7.00%" in html


def test_page_is_self_contained_and_locked_down():
    _, html = page_for(read_listings(FIXTURE))
    assert "<script" not in html.lower()
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    # nothing loads from the internet
    assert not re.search(r'(src|href)="https?://', html)
    assert "@import" not in html and "url(http" not in html


def test_data_issue_rows_are_separate():
    results, html = page_for(read_listings(FIXTURE))
    assert "Needs better data" in html
    heading = html.index("Needs better data")
    for rank, r in enumerate(results, 1):
        row = html.index(f'id="listing-{rank}"')
        assert (row > heading) is r.has_data_issues


def test_memo_links_present():
    results, html = page_for(read_listings(FIXTURE))
    assert f'href="./{memo_filename(1, results[0])}"' in html


def test_hostile_text_is_escaped(tmp_path):
    p = tmp_path / "in.csv"
    p.write_text(
        "name,asking_price,revenue,sde,industry,years_in_business,reason_for_sale\n"
        '"<script>alert(1)</script>",600000,1500000,200000,"<img src=x onerror=1>",10,"\\" onmouseover=\\"x"\n'
    )
    _, html = page_for(read_listings(p))
    assert "<script>alert" not in html and "<img src=x" not in html
    assert "&lt;script&gt;" in html


def test_source_link_only_when_safe():
    [l1, l2] = read_listings(FIXTURE)[:2]
    l1.source_url = "https://example.com/a"
    l2.source_url = "javascript:alert(1)"
    _, html = page_for([l1, l2])
    assert 'href="https://example.com/a"' in html
    assert "javascript:" not in html


def test_empty_and_all_messy_pages_render():
    _, html = page_for([])
    assert "Nothing has complete data yet" in html
    messy = [l for l in read_listings(FIXTURE) if l.issues]
    _, html = page_for(messy)
    assert 'class="listing has-issues lead"' not in html  # no leader styling on bad data


def test_many_equal_scores_do_not_crash():
    listings = read_listings(FIXTURE)[:1] * 12
    _, html = page_for(listings)
    assert html.count('class="pin') == 12


def test_memo_link_is_url_encoded():
    results = score_all(read_listings(FIXTURE)[:1], DEFAULT)
    html = render_page(results, DEFAULT, memo_names=["01-a#b?.md"], today="2026-11-26")
    assert 'href="./01-a%23b%3F.md"' in html


def test_report_writes_the_page(tmp_path, capsys):
    d = tmp_path / "equanta"
    args = ["--dir", str(d), "--config", str(CONFIG)]
    main(["import", str(FIXTURE), *args])
    assert main(["report", *args]) == 0
    page = d / "output" / "portfolio.html"
    assert page.exists()
    assert "portfolio.html" in capsys.readouterr().out


# --- hover label on the scale -------------------------------------------------

from equanta.page import short_name  # noqa: E402


def test_short_name_takes_the_headline_before_separators():
    assert short_name("Profitable Skincare Brand | $1.7M Annual Net Profit | 700K Units") == "Profitable Skincare Brand"
    assert short_name("Sample Co A - HVAC Service") == "Sample Co A"
    assert short_name("Harbor Pest Control") == "Harbor Pest Control"


def test_short_name_is_bounded_at_a_word():
    long = "Established Regional Commercial And Residential Cleaning Company Serving Three Counties"
    s = short_name(long)
    assert len(s) <= 30 and s.endswith("…") and " " not in s[-2:]


def test_scale_pins_show_a_hover_label_with_name_and_score():
    results, html = page_for(read_listings(FIXTURE))
    assert html.count('class="tip"') == len(results)
    top = results[0]
    assert f"{short_name(top.listing.label)}</b>" in html.replace("&amp;", "&")
    assert f"Score {top.total:.1f}" in html


def test_hover_label_is_escaped(tmp_path):
    from equanta.ingest import parse_row
    l = parse_row(1, {"name": "<img src=x onerror=alert(1)> | more", "asking_price": "500k"})
    _, html = page_for([l])
    assert "<img" not in html


# --- the score scale: stems are separate from the pins ----------------------

def _scale_html(html):
    return html[html.index('<div class="track">'):html.index('<div class="rule">')]


def test_scale_stems_are_separate_plain_elements_before_the_pins():
    results, html = page_for(read_listings(FIXTURE))
    scale = _scale_html(html)
    stems = re.findall(r'<span class="stem"[^>]*></span>', scale)
    assert len(stems) == len(results)
    assert all("<a" not in s and "href" not in s for s in stems)
    # every stem comes before the first pin, so every circle paints above every stem
    assert scale.rindex('class="stem"') < scale.index('class="pin')
    # each stem carries its pin's position and lane
    pins = re.findall(r'<a class="pin[^"]*" href="[^"]*" style="([^"]*)"', scale)
    assert [re.search(r'style="([^"]*)"', s).group(1) for s in stems] == [p.split(';--f:')[0] for p in pins]


def test_scale_pins_still_link_to_their_listing_with_a_label():
    results, html = page_for(read_listings(FIXTURE))
    scale = _scale_html(html)
    for rank, r in enumerate(results, 1):
        pin = re.search(rf'<a class="pin[^"]*" href="#listing-{rank}"[^>]*aria-label="([^"]*)"', scale)
        assert pin, rank
        assert f"Rank {rank}:" in pin.group(1)
    assert scale.count('<a class="pin') == len(results)


def test_pin_has_no_stem_inside_it_and_circle_is_the_hit_area():
    from equanta.page import CSS
    # the stem is no longer a pseudo-element of the link
    assert ".pin::after" not in CSS
    assert re.search(r"\.stem\s*{[^}]*pointer-events:\s*none", CSS)
    # the grown circle must not change what counts as hovered
    assert re.search(r"\.pin \.n\s*{[^}]*pointer-events:\s*none", CSS)


def test_score_tip_is_clamped_to_the_viewport_so_a_320px_phone_does_not_scroll_sideways():
    from equanta.page import CSS
    tip = re.search(r"(?m)^\.tip\s*{([^}]*)}", CSS).group(1)
    assert "white-space: nowrap" not in tip  # nowrap would let a long name widen it past the screen
    assert re.search(r"max-width:\s*min\([^;]*100cqw", tip)  # never wider than the scale itself
    assert re.search(r"(?m)^\.track\s*{[^}]*container-type:\s*inline-size", CSS)
    # the label slides with its pin (--f, 0 to 1), so it stays inside the scale at either end
    assert "translate(calc(var(--f) * -100%), 4px)" in tip
    assert "at-start" not in CSS and "at-end" not in CSS


def test_every_pin_carries_its_share_along_the_scale_for_the_label():
    _, html = page_for(read_listings(FIXTURE))
    shares = re.findall(r'class="pin[^"]*"[^>]*style="--x:([\d.]+)%;--lane:\d+;--f:([\d.]+)"', html)
    assert len(shares) == 10
    for x, f in shares:
        assert abs(float(x) / 100 - float(f)) < 1e-3


# --- the scale's vertical layout uses one lane step ---------------------------

def _px(expr, vars_, lane, lanes):
    # evaluate a simple calc() of px values and var(--name), using + - * only
    e = expr.strip().replace("calc(", "(")
    e = e.replace("var(--lane)", str(lane)).replace("var(--lanes)", str(lanes))
    for _ in range(5):  # custom properties may refer to each other
        e = re.sub(r"var\(--([\w-]+)\)", lambda m: f"({vars_[m.group(1)]})", e)
    e = re.sub(r"(\d+(?:\.\d+)?)px", r"\1", e)
    assert re.fullmatch(r"[\d\s.+\-*()]+", e), e
    return eval(e)  # noqa: S307  (digits and + - * only, checked above)


def _rule(css, selector):
    m = re.search(rf"(?m)^{re.escape(selector)}\s*{{([^}}]*)}}", css)
    assert m, selector
    return dict(re.findall(r"([\w-]+)\s*:\s*([^;]+);", m.group(1)))


def test_scale_offsets_share_one_lane_step_with_the_track_height():
    from equanta.page import CSS, MAX_LANES
    scale = _rule(CSS, ".scale")
    vars_ = {k[2:]: v.strip() for k, v in scale.items() if k.startswith("--")}
    assert "step" in vars_
    # the step is written once; nothing else hardcodes a lane multiple
    assert not re.search(r"var\(--lane\)\s*\*\s*\d", CSS)
    track, stem, pin, rule = (_rule(CSS, s) for s in (".track", ".stem", ".pin", ".rule"))
    for part in (track["height"], stem["height"], pin["bottom"]):
        assert "var(--step)" in part
    step = _px("var(--step)", vars_, 0, 0)
    rule_top = _px(rule["bottom"], vars_, 0, 1) + _px(rule["height"], vars_, 0, 1)
    for lanes in range(1, MAX_LANES + 1):
        height = _px(track["height"], vars_, 0, lanes)
        for lane in range(lanes):
            stem_bottom = _px(stem["bottom"], vars_, lane, lanes)
            stem_top = stem_bottom + _px(stem["height"], vars_, lane, lanes)
            circle_bottom = _px(pin["bottom"], vars_, lane, lanes)
            assert stem_bottom == rule_top  # starts at the top of the rule
            assert stem_top == circle_bottom  # ends at its own circle, never past it
            if lane:  # lanes are one step apart
                assert circle_bottom - _px(pin["bottom"], vars_, lane - 1, lanes) == step
            assert circle_bottom + 36 <= height  # even the biggest (lead) circle fits
    assert _px(stem["height"], vars_, 0, 1) > 0  # lane 0 keeps a short stem


# --- Can you afford it? ---

def test_the_saved_page_never_holds_the_cash_but_the_local_page_does():
    from html import escape
    from equanta.afford_text import NEEDS_CASH_FILE
    results = score_all(read_listings(FIXTURE), DEFAULT)
    saved = render_page(results, DEFAULT, today="2026-11-26", cash=123_456)  # `equanta report`: a file people share
    assert "Can you afford it?" in saved and escape(NEEDS_CASH_FILE) in saved and "123,456" not in saved
    local = render_page(results, DEFAULT, today="2026-11-26", cash=1_500_000,
                        app={"nonce": "n", "token": "t", "confirm_seconds": 7, "removed": []})
    assert "Your cash covers the 10% down payment on a price up to $15,000,000" in local
    assert "Highest price" in local and "Screening only, not financial advice." in local


def test_the_local_server_reads_the_cash_from_the_portfolio(tmp_path):
    from equanta.app import AppServer
    from equanta.portfolio import FILE_NAME, add, empty, save, set_cash
    folder = tmp_path / "e"
    data = empty()
    add(data, {"name": "Alpha", "asking_price": "600000", "revenue": "1500000", "sde": "200000",
               "industry": "HVAC", "years_in_business": "10", "reason_for_sale": "Retiring"}, today="2026-11-26")
    set_cash(data, 150_000, DEFAULT.afford.max_cash)
    save(folder / FILE_NAME, data)
    srv = AppServer(folder, DEFAULT)
    try:
        assert "Your cash covers the 10% down payment on a price up to $1,500,000, but the earnings keep" in srv.render()
    finally:
        srv.server_close()
