"""Clearing saved fields: core function, CLI, change words and badges."""

import json
from pathlib import Path

import pytest

from conftest import SPEC
from equanta import cli as cli_module
from equanta.changes import badges, history_lines, pieces, summary
from equanta.cli import main
from equanta.portfolio import (
    PortfolioError, add, clear_fields, empty, load, mark_gone, save, save_listing, set_status, to_listings,
)
from equanta.scoring import completeness, score_all

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.toml"
URL = "https://example.com/listing/1"

FIELDS = dict(
    name="Test HVAC", asking_price="$500,000", revenue="$1.2M", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)
QUOTES = {"revenue": "Revenue: $1.2M", "sde": "SDE: 400k", "asking_price": "Price $500,000"}
DAYS = SPEC.recent_days


def folder_of(tmp_path):
    return tmp_path / "equanta"


def path_of(tmp_path):
    return folder_of(tmp_path) / "portfolio.json"


def seed(tmp_path, today="2026-11-01"):
    # one saved listing in a temp folder (never ~/Equanta)
    data = empty()
    save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today=today)
    save(path_of(tmp_path), data)
    return data


def cli(tmp_path, *args):
    return main([*args, "--dir", str(folder_of(tmp_path)), "--config", str(CONFIG)])


def entry_of(tmp_path):
    return load(path_of(tmp_path))["listings"][0]


# --- the core function -----------------------------------------------------------

def test_clear_one_field_blanks_it_drops_quote_and_records_history():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today="2026-11-01")
    done = clear_fields(data, 1, ["revenue"], today="2026-11-10")
    e = data["listings"][0]
    assert done.changes == {"revenue": ["$1.2M", ""]} and done.already_blank == []
    assert e["fields"]["revenue"] == ""
    assert "revenue" not in e["quotes"] and e["quotes"]["sde"] == "SDE: 400k"
    assert e["history"] == [{"date": "2026-11-10", "changes": {"revenue": ["$1.2M", ""]},
                             "quotes": {"revenue": "Revenue: $1.2M"}}]  # the quote moves here


def test_clear_two_fields_at_once_makes_one_history_entry():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today="2026-11-01")
    clear_fields(data, 1, ["sde", "revenue"], today="2026-11-10")
    e = data["listings"][0]
    assert e["fields"]["sde"] == "" and e["fields"]["revenue"] == ""
    assert e["quotes"] == {"asking_price": "Price $500,000"}
    assert e["history"] == [{"date": "2026-11-10", "changes": {
        "sde": ["400k", ""], "revenue": ["$1.2M", ""]},
        "quotes": {"sde": "SDE: 400k", "revenue": "Revenue: $1.2M"}}]


def test_clear_makes_the_listing_flagged_and_less_complete():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    before = to_listings(data)[0]
    assert before.issues == []
    clear_fields(data, 1, ["revenue", "industry"], today="2026-11-10")
    after = to_listings(data)[0]  # parsed again on every read
    assert {i.field for i in after.issues} == {"revenue", "industry"}
    assert completeness(before)[0] - completeness(after)[0] == 2
    (r,) = score_all([after], SPEC)
    assert r.has_data_issues
    assert any("revenue" in f.lower() for f in r.red_flags)


def test_clear_keeps_status_note_research_ratings_gone_and_other_fields():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today="2026-11-01")
    e = data["listings"][0]
    set_status(data, 1, "contacted", note="Called", today="2026-11-02", max_note=1000)
    e["research"] = {"quick": {"date": "2026-11-02", "findings": []}}
    e["ratings"] = {"hands_off": {"score": 70}}
    mark_gone(data, 1, True, "2026-11-05")
    keep = {k: json.loads(json.dumps(v)) for k, v in e.items()
            if k not in ("fields", "quotes", "history")}
    clear_fields(data, 1, ["revenue"], today="2026-11-10")
    for k, v in keep.items():
        assert e[k] == v, k  # incl. gone, last_checked, status_changed
    assert {k: v for k, v in e["fields"].items() if k != "revenue"} == \
        {**{k: v for k, v in FIELDS.items() if k != "revenue"}, "established_year": "",
         "lease_years_remaining": "", "owner_hours_per_week": ""}  # optional, saved blank


def test_clear_unknown_id_and_unknown_field_are_portfolio_errors():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    with pytest.raises(PortfolioError, match="no listing #9"):
        clear_fields(data, 9, ["revenue"], today="2026-11-10")
    with pytest.raises(PortfolioError, match="unknown field.*colour"):
        clear_fields(data, 1, ["revenue", "colour"], today="2026-11-10")
    assert data["listings"][0]["fields"]["revenue"] == "$1.2M"  # nothing half done
    with pytest.raises(PortfolioError, match="at least one field"):
        clear_fields(data, 1, [], today="2026-11-10")


def test_clear_mixed_blank_and_filled_clears_only_the_filled():
    data = empty()
    save_listing(data, {**FIELDS, "revenue": ""}, source_url=URL, today="2026-11-01")
    done = clear_fields(data, 1, ["revenue", "sde", "sde"], today="2026-11-10")
    assert list(done.changes) == ["sde"] and done.already_blank == ["revenue"]
    assert data["listings"][0]["history"][0]["changes"] == {"sde": ["400k", ""]}


def test_clear_accepts_dashes_and_capitals_in_field_names():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    done = clear_fields(data, 1, ["Asking-Price", " SDE "], today="2026-11-10")
    assert set(done.changes) == {"asking_price", "sde"}


def test_clear_refuses_to_make_two_listings_identical():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    save_listing(data, {**FIELDS, "revenue": ""}, source_url="https://example.com/2", today="2026-11-01")
    with pytest.raises(PortfolioError, match="same as #2, which is already in the portfolio"):
        clear_fields(data, 1, ["revenue"], today="2026-11-10")
    assert data["listings"][0]["fields"]["revenue"] == "$1.2M" and "history" not in data["listings"][0]


# --- the CLI ---------------------------------------------------------------------

def test_cli_clear_prints_what_was_cleared_and_the_new_score(tmp_path, capsys):
    seed(tmp_path)
    capsys.readouterr()
    assert cli(tmp_path, "clear", "1", "revenue") == 0
    out = capsys.readouterr().out
    assert "Cleared revenue (was $1.2M) on #1 Test HVAC" in out
    assert "Full picture" in out and "On paper" in out and "Verdict:" in out
    e = entry_of(tmp_path)
    assert e["fields"]["revenue"] == "" and "revenue" not in e["quotes"]
    assert e["history"][0]["changes"] == {"revenue": ["$1.2M", ""]}


def test_cli_clear_two_fields_and_hash_id(tmp_path, capsys):
    seed(tmp_path)
    assert cli(tmp_path, "clear", "#1", "revenue", "sde") == 0
    out = capsys.readouterr().out
    assert "Cleared revenue (was $1.2M), SDE (was 400k)" in out
    e = entry_of(tmp_path)
    assert e["fields"]["revenue"] == "" and e["fields"]["sde"] == "" and len(e["history"]) == 1


def test_cli_clear_keeps_the_other_data_on_the_listing(tmp_path):
    seed(tmp_path)
    cli(tmp_path, "status", "1", "contacted", "--note", "Called the broker")
    before = entry_of(tmp_path)
    assert cli(tmp_path, "clear", "1", "revenue") == 0
    after = entry_of(tmp_path)
    assert after["status"] == "contacted" and after["note"] == "Called the broker"
    assert after["source_url"] == URL and after["added"] == before["added"]


def test_cli_clear_unknown_id_exits_2(tmp_path, capsys):
    seed(tmp_path)
    capsys.readouterr()
    assert cli(tmp_path, "clear", "9", "revenue") == 2
    assert "no listing #9" in capsys.readouterr().err
    assert cli(tmp_path, "clear", "abc", "revenue") == 2


def test_cli_clear_unknown_field_exits_2_and_writes_nothing(tmp_path, capsys):
    seed(tmp_path)
    before = path_of(tmp_path).read_bytes()
    capsys.readouterr()
    assert cli(tmp_path, "clear", "1", "revenue", "ebitda") == 2
    err = capsys.readouterr().err
    assert "unknown field" in err and "ebitda" in err and "asking_price" in err
    assert path_of(tmp_path).read_bytes() == before


def test_cli_clear_unreadable_portfolio_exits_2_and_is_not_overwritten(tmp_path, capsys):
    folder_of(tmp_path).mkdir()
    path_of(tmp_path).write_text("{ not json")
    assert cli(tmp_path, "clear", "1", "revenue") == 2
    assert path_of(tmp_path).read_text() == "{ not json"


def test_cli_clear_already_blank_field_says_nothing_to_clear(tmp_path, capsys):
    data = empty()
    save_listing(data, {**FIELDS, "revenue": ""}, source_url=URL, today="2026-11-01")
    save(path_of(tmp_path), data)
    before = path_of(tmp_path).read_bytes()
    capsys.readouterr()
    assert cli(tmp_path, "clear", "1", "revenue") == 0
    out = capsys.readouterr().out
    assert "Nothing to clear: revenue is already blank on #1 Test HVAC" in out
    assert path_of(tmp_path).read_bytes() == before  # nothing written


def test_cli_clear_mixed_reports_both(tmp_path, capsys):
    data = empty()
    save_listing(data, {**FIELDS, "revenue": ""}, source_url=URL, today="2026-11-01")
    save(path_of(tmp_path), data)
    capsys.readouterr()
    assert cli(tmp_path, "clear", "1", "revenue", "sde") == 0
    out = capsys.readouterr().out
    assert "Cleared SDE (was 400k)" in out and "(revenue is already blank)" in out


def test_cli_clear_takes_the_write_lock(tmp_path, monkeypatch):
    seed(tmp_path)
    taken = []
    real = cli_module.locked

    def spy(folder):
        taken.append(Path(folder))
        return real(folder)

    monkeypatch.setattr(cli_module, "locked", spy)
    assert cli(tmp_path, "clear", "1", "revenue") == 0
    assert taken == [folder_of(tmp_path)]


def test_cli_clear_then_list_and_report(tmp_path, capsys):
    # end to end in a temp folder: add, clear, list, report
    assert cli(tmp_path, "add", "--name", "Test HVAC", "--asking-price", "$500,000",
               "--revenue", "1.2M", "--sde", "400k", "--industry", "HVAC", "--years", "12",
               "--reason", "Retiring", "--source", URL) == 0
    assert cli(tmp_path, "clear", "1", "revenue") == 0
    capsys.readouterr()
    assert cli(tmp_path, "list") == 0
    listed = capsys.readouterr().out
    assert "Test HVAC" in listed and "Changed" in listed and "⚠" in listed
    assert cli(tmp_path, "report") == 0
    out = folder_of(tmp_path) / "output"
    memo = next(out.glob("01-*.md")).read_text()
    assert "revenue cleared (was 1.2M)" in memo and "→ ''" not in memo and '→ ""' not in memo
    html = (out / "portfolio.html").read_text()
    assert "revenue cleared (was 1.2M)" in html


# --- words and badges ----------------------------------------------------------------

def test_cleared_field_reads_well_in_summary_and_history():
    changes = {"revenue": ["$1.2M", ""], "industry": ["HVAC", ""]}
    assert summary(changes) == 'revenue cleared (was $1.2M); industry cleared (was "HVAC")'
    assert pieces(changes) == ['revenue cleared (was $1.2M)', 'industry cleared (was "HVAC")']
    text = summary({"asking_price": ["$500,000", ""]})
    assert text == "asking price cleared (was $500,000)"
    assert "→" not in text and "100%" not in text
    # a field filled again is still the normal arrow
    assert summary({"revenue": ["", "$1.2M"]}) == "revenue (blank) → $1,200,000"


def test_cleared_text_never_shows_empty_quotes_in_history_lines():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    clear_fields(data, 1, ["reason_for_sale", "sde"], today="2026-11-10")
    (line,) = history_lines(to_listings(data)[0])
    assert 'reason for sale cleared (was "Retiring")' in line
    assert "SDE cleared (was 400k)" in line
    assert '""' not in line and "→ ''" not in line


def test_cleared_price_makes_no_price_badge():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    clear_fields(data, 1, ["asking_price"], today="2026-11-10")
    texts = [b.text for b in badges(to_listings(data)[0], "2026-11-11", DAYS)]
    assert texts == ["Changed"]  # not "Price down 100%"
    assert not any("Price" in t for t in texts)


def test_cleared_price_after_a_real_drop_still_shows_no_bogus_percent():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    save_listing(data, {**FIELDS, "asking_price": "$440,000"}, source_url=URL, today="2026-11-05")
    clear_fields(data, 1, ["asking_price"], today="2026-11-10")
    texts = [b.text for b in badges(to_listings(data)[0], "2026-11-11", DAYS)]
    assert texts == ["Changed"]  # no price badge, no bogus percent


# --- re-adding the link afterwards ----------------------------------------------------

def test_readd_after_clear_restores_the_field_as_a_normal_change():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today="2026-11-01")
    clear_fields(data, 1, ["revenue"], today="2026-11-10")
    entry, upd = save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today="2026-11-12")
    assert upd.changes == {"revenue": ["", "$1.2M"]}
    assert entry["fields"]["revenue"] == "$1.2M" and entry["quotes"]["revenue"] == "Revenue: $1.2M"
    assert [h["changes"] for h in entry["history"]] == [
        {"revenue": ["$1.2M", ""]}, {"revenue": ["", "$1.2M"]}]
    assert summary(upd.changes) == "revenue (blank) → $1,200,000"


def test_readd_with_the_field_blank_keeps_it_cleared():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    clear_fields(data, 1, ["revenue"], today="2026-11-10")
    _, upd = save_listing(data, {**FIELDS, "revenue": ""}, source_url=URL, today="2026-11-12")
    assert upd.changes == {} and data["listings"][0]["fields"]["revenue"] == ""


# --- refused clear, long names, old quotes -----------------------------------------------------------

def test_cli_clear_that_would_make_two_listings_identical_exits_2_and_writes_nothing(tmp_path, capsys):
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    save_listing(data, {**FIELDS, "revenue": ""}, source_url="https://example.com/2", today="2026-11-01")
    save(path_of(tmp_path), data)
    before = path_of(tmp_path).read_bytes()
    capsys.readouterr()
    assert cli(tmp_path, "clear", "1", "revenue") == 2
    assert "same as #2" in capsys.readouterr().err
    assert path_of(tmp_path).read_bytes() == before  # byte for byte


def test_unknown_field_names_are_cut_short_in_errors():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    with pytest.raises(PortfolioError, match="unknown field") as e:
        clear_fields(data, 1, ["x" * 500], today="2026-11-10")
    assert "x" * 500 not in str(e.value) and len(str(e.value)) < 400
    with pytest.raises(PortfolioError, match="unknown field in quotes") as e:
        add(empty(), FIELDS, quotes={"y" * 500: "text"})
    assert "y" * 500 not in str(e.value) and len(str(e.value)) < 400


def test_clear_keeps_the_old_quote_in_that_history_entry_only_for_fields_that_had_one():
    data = empty()
    save_listing(data, FIELDS, source_url=URL, quotes=QUOTES, today="2026-11-01")
    clear_fields(data, 1, ["revenue", "industry"], today="2026-11-10")  # industry had no quote
    (h,) = data["listings"][0]["history"]
    assert h["quotes"] == {"revenue": "Revenue: $1.2M"}
    assert "revenue" not in data["listings"][0]["quotes"]
    # nothing to keep: the entry has no quotes key at all
    clear_fields(data, 1, ["reason_for_sale"], today="2026-11-11")
    assert "quotes" not in data["listings"][0]["history"][1]


def test_history_without_quotes_still_loads_and_shows(tmp_path):
    # an entry saved before quotes were kept (and a plain re-add entry)
    data = empty()
    save_listing(data, FIELDS, source_url=URL, today="2026-11-01")
    data["listings"][0]["history"] = [
        {"date": "2026-11-05", "changes": {"revenue": ["$1.1M", "$1.2M"]}},
        {"date": "2026-11-10", "changes": {"sde": ["400k", ""]}, "quotes": {"sde": "SDE: 400k"}},
    ]
    save(path_of(tmp_path), data)
    loaded = load(path_of(tmp_path))
    lines = history_lines(to_listings(loaded)[0])
    assert len(lines) == 2 and "SDE cleared (was 400k)" in lines[1]
    loaded["listings"][0]["history"][1]["quotes"] = {"sde": 5}  # a hand edit gone wrong
    save(path_of(tmp_path), loaded)
    with pytest.raises(PortfolioError, match="unexpected layout"):
        load(path_of(tmp_path))
