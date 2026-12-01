"""Action verdicts: the rule, the config, and every place they are shown."""

import asyncio
import copy
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import ROOT, SPEC
from equanta.cli import main
from equanta.config import ConfigError, parse_config
from equanta.memo import render_memo
from equanta.models import Issue, Listing, Metrics, ScorePart, ScoreResult
from equanta.page import render_page
from equanta.report import ranked_table
from equanta.verdict import CALL, MEANINGS, MOVE, PASS, WATCH, verdict

URL = "https://listings.example.com/x"
HOSTILE = '<script>alert(1)</script> | [x](http://evil) `'


def result(score, *, dscr=1.8, no_debt=False, issues=False, cap=None, rated=None, **kw):
    # a hand-built result whose On paper (and Full picture, if rated is given) is `score`
    l = Listing(row=2, name=kw.get("name", "Test Co"), reason_for_sale=kw.get("reason", "retiring"),
                issues=[Issue("sde", "x", "bad")] if issues else [])
    notes = {"dscr": "no debt"} if no_debt else ({} if dscr is not None else {"dscr": "no loan"})
    m = Metrics(dscr=None if no_debt else dscr, notes=notes)
    r = ScoreResult(listing=l, metrics=m, parts=[ScorePart("P", "", score, 1.0)], red_flags=[], cap=cap)
    if rated is not None:
        l.origin = "portfolio #1"
        l.ratings = {k: {} for k in ("hands_off", "risk_exposure", "durability", "claims")[:rated]}
        r.factors = [ScorePart("On paper", "", score, 1.0)]
    return r


def label(r):
    return verdict(r, SPEC).label


def test_four_labels_and_meanings():
    assert MEANINGS == {
        MOVE: "strong on every count; competition likely",
        CALL: "promising, a few things to check first",
        WATCH: "mixed; wait for more data or a price drop",
        PASS: "weak numbers or serious red flags",
    }


def test_move_quickly():
    v = verdict(result(80), SPEC)
    assert (v.label, v.meaning) == (MOVE, MEANINGS[MOVE])


def test_worth_a_call():
    assert label(result(65)) == CALL
    assert label(result(60)) == CALL


def test_keep_watching():
    assert label(result(50)) == WATCH
    assert label(result(45)) == WATCH


def test_likely_a_pass():
    assert label(result(30)) == PASS


def test_data_issues_never_above_keep_watching():
    assert label(result(95, issues=True)) == WATCH
    assert label(result(30, issues=True)) == PASS


def test_capped_listing_cannot_move_quickly_or_call():
    r = result(95, cap=50)
    assert r.capped and r.total == 50
    assert label(r) == WATCH
    # a cap on the Full picture alone also blocks it
    r2 = result(95, rated=4, cap=90)
    assert r2.full_capped and label(r2) != MOVE


def test_dscr_below_threshold_blocks_move_quickly():
    low = SPEC.assumptions.dscr_threshold - 0.01
    assert label(result(90, dscr=low)) == CALL
    assert label(result(90, dscr=SPEC.assumptions.dscr_threshold)) == MOVE


def test_no_debt_is_fine_but_other_na_dscr_is_not():
    assert label(result(90, no_debt=True)) == MOVE
    assert label(result(90, dscr=None)) == CALL


def test_saved_listing_needs_three_of_four_rated():
    assert label(result(90, rated=2)) == CALL
    assert label(result(90, rated=3)) == MOVE
    assert label(result(90, rated=4)) == MOVE


def test_csv_row_without_factors_can_move_quickly():
    r = result(90)
    assert r.factors == [] and label(r) == MOVE


def test_full_picture_score_is_used_when_present():
    r = result(90, rated=3)
    r.factors = [ScorePart("On paper", "", 50, 1.0)]
    assert label(r) == WATCH


def test_reason_comes_from_glance_and_falls_back_to_meaning():
    good = result(90)
    good.parts = [ScorePart("Risk flags", "0 flags", 100, 1.0)]
    assert verdict(good, SPEC).reason == "No warning signs in the margin, history or sale reason."
    weak = result(30)
    weak.red_flags = ["Check: SDE is larger than revenue"]
    assert verdict(weak, SPEC).reason == "Check: SDE is larger than revenue"
    empty = result(50)
    empty.parts = [ScorePart("Risk flags", "0 flags", 50, 1.0)]
    assert verdict(empty, SPEC).reason == MEANINGS[WATCH]


# --- config ---------------------------------------------------------------------

def raw():
    with open(Path(__file__).parent / "spec_config.toml", "rb") as f:
        return tomllib.load(f)


def test_verdict_config_values():
    v = SPEC.verdict
    assert (v.move_at, v.call_at, v.watch_at, v.min_rated_to_rush) == (75, 60, 45, 3)


@pytest.mark.parametrize("key,value", [
    ("watch_at", 60), ("call_at", 75), ("move_at", 101), ("watch_at", -1),
    ("min_rated_to_rush", 5), ("min_rated_to_rush", -1), ("min_rated_to_rush", 2.5),
    ("min_rated_to_rush", True), ("move_at", "high"),
])
def test_verdict_config_is_validated(key, value):
    data = copy.deepcopy(raw())
    data["verdict"][key] = value
    with pytest.raises(ConfigError, match="verdict"):
        parse_config(data)


def test_verdict_section_is_required():
    data = copy.deepcopy(raw())
    del data["verdict"]
    with pytest.raises(ConfigError, match="verdict"):
        parse_config(data)


# --- where it is shown ----------------------------------------------------------

def test_page_shows_badge_and_line_with_classes():
    r = result(90)
    html = render_page([r], SPEC, today="2026-11-27")
    v = verdict(r, SPEC)
    assert 'class="badge move"' in html
    assert f'class="verdict-line move"><b>{v.label}</b>: {v.meaning}. ' in html
    assert html.index("verdict-line move") < html.index("Working in its favour")
    assert "<script" not in html.lower()
    for kind, score in (("call", 65), ("watch", 50), ("pass", 20)):
        assert f'class="badge {kind}"' in render_page([result(score)], SPEC, today="2026-11-27")


def test_page_phone_layout_keeps_badge_inside_media_block():
    html = render_page([result(90)], SPEC, today="2026-11-27")
    media = html[html.index("@media (max-width: 860px)"):]
    assert ".badge" in media.split("@media (prefers-reduced-motion")[0]


def test_memo_has_verdict_under_score_line():
    r = result(90)
    memo = render_memo(1, 1, r, SPEC)
    v = verdict(r, SPEC)
    line = f"**Verdict: {v.label}**, {v.meaning}."
    assert line in memo
    lines = memo.splitlines()
    i = next(i for i, l in enumerate(lines) if l.startswith("Rank 1 of 1"))
    assert lines[i + 2].startswith(line)


def test_table_has_verdict_column_after_scores():
    one = ranked_table([result(90), result(20)], SPEC)
    assert "| Score | Verdict | Multiple" in one
    assert MOVE in one and PASS in one
    saved = result(90, rated=3)
    two = ranked_table([saved], SPEC)
    assert "| Full picture | On paper | Verdict | Multiple" in two
    assert MOVE in two


def test_hostile_text_is_escaped_on_page_and_memo():
    r = result(30, name=HOSTILE, reason=HOSTILE)
    r.red_flags = [HOSTILE]
    html = render_page([r], SPEC, today="2026-11-27")
    assert "<script>alert" not in html
    memo = render_memo(1, 1, r, SPEC)
    for l in memo.splitlines():
        if l.startswith("**Verdict"):
            assert "<script>" not in l and "[x](" not in l and "\\<script\\>" in l


def test_connector_replies_show_verdict(tmp_path):
    pytest.importorskip("mcp")
    from equanta.connector import build_server
    from test_connector import LISTING, RATING, call

    server = build_server(ROOT / "config.toml", tmp_path / "e")
    added = call(server, "add_listing", **LISTING)
    assert any(f"Verdict: {lab} ({MEANINGS[lab]})." in added for lab in MEANINGS)
    rated = call(server, "save_ratings", listing_id=1, ratings={"hands_off": RATING})
    assert any(f"Verdict: {lab} ({MEANINGS[lab]})." in rated for lab in MEANINGS)


def test_cli_add_prints_verdict(tmp_path, capsys):
    from test_portfolio import add_args, cli
    assert cli(tmp_path, *add_args()) == 0
    out = capsys.readouterr().out
    assert any(f"Verdict: {lab}." in out for lab in MEANINGS)


def test_csv_run_table_and_memos_show_verdict(tmp_path):
    out = tmp_path / "o"
    assert main([str(ROOT / "fixtures" / "sample_listings.csv"), "--config", str(ROOT / "config.toml"),
                 "--out", str(out)]) == 0
    assert "| Verdict |" in (out / "ranked.md").read_text()
    assert "**Verdict: " in next(out.glob("01-*.md")).read_text()


def test_top_verdict_is_strong_on_paper_and_the_old_name_is_gone():
    from pathlib import Path
    assert MOVE == "Strong on paper"
    root = Path(__file__).resolve().parents[1]
    files = [*(root / "src").rglob("*.py"), root / "README.md", root / "config.toml"]
    for f in files:
        assert "move quickly" not in f.read_text(encoding="utf-8").lower(), f
