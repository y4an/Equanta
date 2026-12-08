"""Your own status and note per saved listing (Phase 3, item 1)."""

import json
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.cli import main
from equanta.config import ConfigError, load_config
from equanta.memo import render_memo
from equanta.page import render_page
from equanta.portfolio import (
    STATUSES,
    PortfolioError,
    add,
    empty,
    load,
    save,
    set_status,
    to_listings,
)
from equanta.report import ranked_table
from equanta.scoring import score_all

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"

FIELDS = dict(
    name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)
OTHER = dict(FIELDS, name="Other Co", sde="300k")


def one():
    data = empty()
    add(data, FIELDS, today="2026-11-01")
    return data


# --- storage ---------------------------------------------------------------

def test_new_listing_has_status_new_and_no_note():
    (l,) = to_listings(one())
    assert l.status == "new"
    assert l.note == ""


def test_set_status_and_note():
    data = one()
    entry = set_status(data, 1, "contacted", note="Called the broker", today="2026-11-26", max_note=1000)
    assert entry["status"] == "contacted"
    assert entry["note"] == "Called the broker"
    assert entry["status_changed"] == "2026-11-26"
    (l,) = to_listings(data)
    assert (l.status, l.note, l.status_changed) == ("contacted", "Called the broker", "2026-11-26")


@pytest.mark.parametrize("given", ["NDA", "under nda", "Under-NDA", " nda "])
def test_status_spellings(given):
    data = one()
    assert set_status(data, 1, given, max_note=1000)["status"] == "nda"


def test_unknown_status_lists_the_choices():
    with pytest.raises(PortfolioError, match="new, contacted, nda, cim, loi, diligence, closed, passed"):
        set_status(one(), 1, "maybe", max_note=1000)


def test_unknown_id():
    with pytest.raises(PortfolioError, match="#9"):
        set_status(one(), 9, "passed", max_note=1000)


def test_note_only_keeps_status_and_status_only_keeps_note():
    data = one()
    set_status(data, 1, "nda", note="Signed", today="2026-11-20", max_note=1000)
    set_status(data, 1, note="CIM received", today="2026-11-26", max_note=1000)
    e = data["listings"][0]
    assert (e["status"], e["note"], e["status_changed"]) == ("nda", "CIM received", "2026-11-20")
    set_status(data, 1, "passed", today="2026-11-27", max_note=1000)
    assert (e["status"], e["note"], e["status_changed"]) == ("passed", "CIM received", "2026-11-27")


def test_empty_note_clears_it():
    data = one()
    set_status(data, 1, note="x", max_note=1000)
    set_status(data, 1, note="", max_note=1000)
    assert data["listings"][0]["note"] == ""


def test_nothing_to_change_is_an_error():
    with pytest.raises(PortfolioError, match="status or a note"):
        set_status(one(), 1, max_note=1000)


def test_note_is_cleaned_and_bounded():
    data = one()
    set_status(data, 1, note="line one\r\nline two\x00\x1b[31m  ", max_note=1000)
    assert data["listings"][0]["note"] == "line one line two [31m"
    with pytest.raises(PortfolioError, match="1000"):
        set_status(data, 1, note="x" * 1001, max_note=1000)


def test_saved_status_round_trips(tmp_path):
    path = tmp_path / "portfolio.json"
    data = one()
    set_status(data, 1, "passed", note="Too much owner dependence", today="2026-11-26", max_note=1000)
    save(path, data)
    assert load(path) == data


@pytest.mark.parametrize("bad", [
    {"status": "maybe"}, {"status": 3}, {"status": []}, {"status": {}}, {"note": 5},
    {"status_changed": None},
])
def test_hand_edited_bad_status_rejected(tmp_path, bad):
    data = one()
    data["listings"][0].update(bad)
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_old_file_without_status_still_loads(tmp_path):
    # files saved before this feature have no status keys
    path = tmp_path / "portfolio.json"
    data = one()
    assert "status" not in data["listings"][0] or data["listings"][0]["status"] == "new"
    data["listings"][0].pop("status", None)
    data["listings"][0].pop("note", None)
    path.write_text(json.dumps(data))
    (l,) = to_listings(load(path))
    assert l.status == "new"


def test_status_never_changes_score_or_rank():
    data = empty()
    add(data, FIELDS)
    add(data, OTHER)
    before = [(r.listing.row, r.total) for r in score_all(to_listings(data), DEFAULT)]
    set_status(data, 1, "passed", max_note=1000)
    after = [(r.listing.row, r.total) for r in score_all(to_listings(data), DEFAULT)]
    assert before == after


# --- config ------------------------------------------------------------------

def test_note_limit_comes_from_config(tmp_path):
    assert DEFAULT.note_max_chars > 0
    bad = tmp_path / "c.toml"
    bad.write_text(CONFIG.read_text().replace("note_max_chars = ", "note_max_chars = -"))
    with pytest.raises(ConfigError, match="note_max_chars"):
        load_config(bad)


# --- output ------------------------------------------------------------------

def scored(data):
    return score_all(to_listings(data), DEFAULT)


def test_table_shows_status_in_portfolio_mode_only():
    data = one()
    set_status(data, 1, "nda", max_note=1000)
    results = scored(data)
    with_status = ranked_table(results, DEFAULT, ids=[1], show_status=True)
    assert "| Status |" in with_status and "Under NDA" in with_status
    assert "Status" not in ranked_table(results, DEFAULT)


def test_page_shows_status_and_escaped_note():
    data = one()
    set_status(data, 1, "contacted", note="<script>alert(1)</script> & co", today="2026-11-26", max_note=1000)
    html = render_page(scored(data), DEFAULT, ids=[1], today="2026-11-26")
    assert 'class="status contacted"' in html and ">Contacted<" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in html
    assert "<script>" not in html
    assert "equanta status 1" in html


def test_page_hides_new_and_marks_passed():
    data = empty()
    add(data, FIELDS)
    add(data, OTHER)
    set_status(data, 2, "passed", max_note=1000)
    html = render_page(scored(data), DEFAULT, ids=[1, 2], today="2026-11-26")
    assert 'class="status new"' not in html
    assert "is-passed" in html


def test_csv_page_has_no_status():
    data = one()
    results = scored(data)
    for r in results:
        r.listing.status = ""
    html = render_page(results, DEFAULT, today="2026-11-26")
    assert 'class="status' not in html


def test_memo_shows_status_and_note():
    data = one()
    set_status(data, 1, "nda", note="NDA signed | waiting", today="2026-11-26", max_note=1000)
    memo = render_memo(1, 1, scored(data)[0], DEFAULT)
    assert "Your status: **Under NDA** (since 2026-11-26)" in memo
    assert "NDA signed \\| waiting" in memo


def test_every_status_has_a_label():
    assert list(STATUSES) == ["new", "contacted", "nda", "cim", "loi", "diligence", "closed", "passed"]
    assert all(STATUSES.values())


# --- CLI -----------------------------------------------------------------------

def run(tmp_path, *args):
    return main([*args, "--config", str(CONFIG), "--dir", str(tmp_path)])


def test_cli_status_flow(tmp_path, capsys):
    assert run(tmp_path, "add", *sum([[f"--{k}", v] for k, v in {
        "name": "Test HVAC", "asking-price": "$1.2M", "revenue": "2.5M", "sde": "400k",
        "industry": "HVAC", "years": "12", "reason": "Retiring"}.items()], [])) == 0
    capsys.readouterr()
    assert run(tmp_path, "status", "1", "contacted", "--note", "Left a voicemail") == 0
    out = capsys.readouterr().out
    assert "#1 Test HVAC" in out and "Contacted" in out and "note saved" in out
    assert run(tmp_path, "list") == 0
    assert "Contacted" in capsys.readouterr().out
    assert run(tmp_path, "status", "#1", "--note", "") == 0
    assert "note cleared" in capsys.readouterr().out


def test_cli_status_errors(tmp_path, capsys):
    run(tmp_path, "import", str(ROOT / "fixtures" / "sample_listings.csv"))
    assert run(tmp_path, "status", "1", "maybe") == 2
    assert "contacted" in capsys.readouterr().err
    assert run(tmp_path, "status", "99", "passed") == 2
    assert run(tmp_path, "status", "abc", "passed") == 2
    assert run(tmp_path, "status", "1") == 2


def test_hand_edited_note_is_escaped_in_memo_and_table():
    data = one()
    data["listings"][0]["note"] = "a | b [x](y) <b>\nnext"
    data["listings"][0]["status"] = "contacted"
    r = scored(data)
    memo = render_memo(1, 1, r[0], DEFAULT)
    assert "a \\| b \\[x\\](y) \\<b\\> next" in memo
    assert "<b>" not in ranked_table(r, DEFAULT, ids=[1], show_status=True)


def test_bad_status_date_is_escaped_once():
    data = one()
    set_status(data, 1, "nda", today="x&y", max_note=1000)
    html = render_page(scored(data), DEFAULT, ids=[1], today="2026-11-26")
    assert "since x&amp;y" in html and "&amp;amp;" not in html
