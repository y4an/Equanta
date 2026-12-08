"""The suspect-SDE flag is listed once, and every flag count agrees."""

import re
from pathlib import Path

from conftest import DEFAULT
from equanta.cli import main
from equanta.ingest import read_listings
from equanta.memo import render_memo
from equanta.page import render_page
from equanta.scoring import score_all
from equanta.web.api import listing_json
from equanta.web.views import listing as listing_view, portfolio as portfolio_view
from test_web_views import KW, TODAY, build, fixture_entries, text

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
GIFT = "Sample Co G - Gift Shop"


def gift(results):
    return next(r for r in results if r.listing.label == GIFT)


def csv_results():
    return score_all(read_listings(FIXTURE), DEFAULT)


def memo_items(memo: str) -> list[str]:
    block = memo.split("## Red flags to verify")[1].split("\n## ")[0].split("---")[0]  # ends at the next section
    return [l for l in block.splitlines() if l.startswith("- ")]


def test_gift_shop_margin_flag_appears_once():
    r = gift(csv_results())
    assert r.capped
    assert len(r.red_flags) == 2  # margin and years in business
    shown = r.flags
    assert len(shown) == 2
    assert shown[0] == r.cap_reason  # cap reason and margin flag, one item
    assert sum("of revenue" in f for f in shown) == 1
    assert not any("check add-backs" in f for f in shown)


def test_gift_shop_count_is_the_same_everywhere(tmp_path, capsys):
    results = csv_results()
    r = gift(results)
    rank = results.index(r) + 1
    # score row
    risk_part = next(p for p in r.parts if p.name == "Risk flags")
    assert risk_part.raw == "2 flags"
    # memo
    memo = render_memo(rank, len(results), r, DEFAULT)
    assert len(memo_items(memo)) == 2
    assert "| Risk flags | 2 flags |" in memo
    # CLI table
    assert main([str(FIXTURE), "--out", str(tmp_path)]) == 0
    row = next(l for l in (tmp_path / "ranked.md").read_text().splitlines() if "Gift Shop" in l)
    assert [c.strip() for c in row.split("|")][8] == "2"
    # local page
    html = render_page(results, DEFAULT, ids=list(range(1, len(results) + 1)), today=TODAY)
    card = html[html.index(GIFT):]
    assert re.search(r'flagcount[^>]*><span>Red flags</span><b>2</b>', card)
    assert len(re.findall(r"<li>[^<]*of revenue", card.split("</ul>")[0])) <= 1
    # API
    j = listing_json(r, rank, DEFAULT)
    assert len(j["flags"]) == 2


def test_gift_shop_count_in_web_views():
    results = build(fixture_entries())
    r = next(x for x in results if x.listing.label == "Test Business G - Gift Shop")
    assert r.capped or r.full_capped
    rank = results.index(r) + 1
    page = listing_view.render(rank, len(results), r, DEFAULT, TODAY, **KW)
    box = page[page.index('id="rf"'):]
    box = box[:box.index("</section>")]
    assert "2 flags" in text(box)
    assert box.count("<li>") == 2
    assert text(box).count("of revenue") == 1
    out = portfolio_view.render(results, [], DEFAULT, TODAY, **KW)
    row = re.search(rf'<a class="row[^"]*" href="/listing/{r.listing.row}".*?</a>', out, re.S).group(0)
    assert "2 flags" in text(row)


def test_uncapped_listing_flags_are_unchanged():
    for r in csv_results():
        if r.capped or r.full_capped:
            continue
        assert r.flags == r.red_flags
        assert len(r.flags) == len(r.red_flags)


def test_margin_flag_without_a_cap_stays_as_is():
    # a margin flag that does not lower the score is not replaced
    results = csv_results()
    r = gift(results)
    from dataclasses import replace
    r2 = replace(r, cap=None)
    assert r2.flags == r.red_flags
