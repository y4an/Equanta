"""Source links next to the verdict label: page, memo, config."""

import copy
import tomllib

import pytest

from conftest import ROOT, SPEC
from equanta.config import ConfigError, parse_config
from equanta.memo import render_memo
from equanta.models import Listing, Metrics, ScorePart, ScoreResult
from equanta.page import render_page
from equanta.verdict import verdict_sources

L1, E1, E2 = "https://listing.example.com/a", "https://ev.example.com/1", "https://ev.example.com/2"


def res(source="", evidence=(), saved=True):
    l = Listing(row=2, name="Test Co", reason_for_sale="retiring", source_url=source)
    r = ScoreResult(listing=l, metrics=Metrics(dscr=1.8), parts=[ScorePart("P", "", 80, 1.0)], red_flags=[])
    if saved:
        r.factors = [ScorePart("On paper", "", 80, 0.5)]
        for i, u in enumerate(evidence):
            r.factors.append(ScorePart(f"F{i}", "ok", 70, 0.1, "n", (u,)))
    return r


def page(r):
    return render_page([r], SPEC, memo_names=["m.md"], today="2026-11-26")


def vline(html):
    return html.split('class="verdict-line', 1)[1].split("</p>", 1)[0]


def test_links_with_right_numbers_on_page_and_memo():
    r = res(L1, (E1, E2))
    v = vline(page(r))
    assert f'href="{L1}"' in v and ">1 listing<" in v and ">2<" in v and ">3<" in v
    assert f'href="{E2}"' in v and 'rel="noopener noreferrer"' in v and 'target="_blank"' in v
    memo = render_memo(1, 1, r, SPEC, today="2026-11-26")
    line = next(x for x in memo.splitlines() if x.startswith("**Verdict"))
    assert "[1 listing] [2] [3]" in line
    assert f"2. <{E1}>" in memo


def test_numbers_match_the_footnotes():
    r = res(L1, (E1,))
    html = page(r)
    assert html.count(f'href="{E1}"') >= 2  # verdict line and Full picture table
    assert f'<a href="{E1}" rel="noopener noreferrer" target="_blank">2</a>' in html


def test_no_sources_saved_shows_muted_text():
    r = res()
    assert "no sources yet" in vline(page(r))
    memo = render_memo(1, 1, r, SPEC, today="2026-11-26")
    assert "[1" not in next(x for x in memo.splitlines() if x.startswith("**Verdict"))


def test_csv_mode_unaffected():
    r = res(saved=False)
    assert "vsrc" not in vline(page(r)) and "no sources yet" not in page(r)
    assert verdict_sources(r, SPEC) == []


def test_hostile_url_is_escaped_and_non_http_not_linked():
    hostile = 'https://x.example.com/?a="><script>alert(1)</script>'
    r = res("javascript:alert(1)", (hostile, "ftp://x.example.com/f"))
    html = page(r)
    assert "<script>alert" not in html and "javascript:" not in html and "ftp://" not in html
    memo = render_memo(1, 1, r, SPEC, today="2026-11-26")
    line = next(x for x in memo.splitlines() if x.startswith("**Verdict"))
    assert "javascript:" not in line and "ftp:" not in line and "[" not in line


def test_page_stays_script_free():
    assert "<script" not in page(res(L1, (E1,))).lower()


def test_max_sources_limit_and_config_check():
    ev = tuple(f"https://ev.example.com/{i}" for i in range(10))
    assert len(verdict_sources(res(L1, ev), SPEC)) == SPEC.verdict.max_sources
    data = tomllib.loads((ROOT / "tests" / "spec_config.toml").read_text())
    bad = copy.deepcopy(data)
    bad["verdict"]["max_sources"] = 0
    with pytest.raises(ConfigError):
        parse_config(bad)


def test_two_spellings_of_a_link_share_one_footnote():
    # same link: trailing slash, #fragment, upper-case host
    variants = (E1, E1 + "/", "https://EV.example.com/1#top")
    r = res(L1, variants)
    assert len(verdict_sources(r, SPEC)) == 2  # the listing and one evidence link
    html = page(r)
    assert 'target="_blank">3</a>' not in html and ">3<" not in vline(html)
    assert html.count(f'href="{E1}"') >= 2  # verdict line and Full picture table, both number 2
    memo = render_memo(1, 1, r, SPEC, today="2026-11-26")
    assert "[3" not in memo and "3. <" not in memo
    assert f"2. <{E1}>" in memo
    assert memo.count("[2]") >= 4  # verdict line and the three factor rows


def test_tracking_parameters_do_not_make_a_second_footnote():
    r = res(L1 + "?utm_source=a", (E1, E1 + "?utm_medium=mail", L1))
    assert [u for _, u in verdict_sources(r, SPEC)] == [L1 + "?utm_source=a", E1]
