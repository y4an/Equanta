"""The deal pipeline in the portfolio file: 8 stages, a next action with a due date, stage history."""

import copy
import json
from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT
from equanta import importcheck
from equanta.config import ConfigError, load_config
from equanta.portfolio import (
    STATUSES,
    PortfolioError,
    add,
    clear_fields,
    clear_next_action,
    empty,
    load,
    save,
    save_listing,
    set_status,
    to_listings,
    validate,
)

CONFIG = ROOT / "config.toml"
P = DEFAULT.pipeline
FIELDS = dict(
    name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)
STAGES = ["new", "contacted", "nda", "cim", "loi", "diligence", "closed", "passed"]


def one():
    data = empty()
    add(data, FIELDS, source_url="https://example.com/a", today="2026-11-01")
    return data


def go(data, status=None, today="2026-12-01", **kw):
    return set_status(data, 1, status, today=today, max_note=1000, pipeline=P, **kw)


# --- stages ---

def test_the_eight_stages_in_deal_order_with_plain_labels():
    assert list(STATUSES) == STAGES
    assert list(STATUSES.values()) == ["New", "Contacted", "Under NDA", "CIM received", "LOI sent",
                                       "In diligence", "Bought", "Passed"]


@pytest.mark.parametrize("given,key", [
    *[(k, k) for k in STAGES],
    *[(v, k) for k, v in STATUSES.items()],
    ("under nda", "nda"), ("Under-NDA", "nda"), ("cim received", "cim"), ("CIM Received", "cim"),
    ("cim-received", "cim"), ("loi", "loi"), ("LOI sent", "loi"), ("in diligence", "diligence"),
    ("in_diligence", "diligence"), ("bought", "closed"), (" Bought ", "closed"),
])
def test_every_stage_and_alias_is_accepted(given, key):
    data = one()
    assert go(data, given)["status"] == key


def test_every_stage_can_be_set_in_turn():
    data = one()
    for key in STAGES:
        go(data, key)
        assert data["listings"][0]["status"] == key


def test_unknown_stage_is_refused_with_the_list_and_changes_nothing():
    data = one()
    before = copy.deepcopy(data)
    with pytest.raises(PortfolioError, match="new, contacted, nda, cim, loi, diligence, closed, passed"):
        go(data, "won", next_action="x", due="2026-12-20")
    assert data == before


# --- history ---

def test_history_grows_only_on_a_real_change():
    data = one()
    go(data, "contacted", today="2026-12-01")
    go(data, "contacted", today="2026-12-02")  # the same stage again
    go(data, "Contacted", today="2026-12-03", note="hello")
    go(data, today="2026-12-04", note="only a note")
    go(data, next_action="Call", due="2026-12-20")
    assert data["listings"][0]["status_history"] == [{"status": "contacted", "date": "2026-12-01"}]
    go(data, "nda", today="2026-12-05")
    go(data, "under nda", today="2026-12-06")
    assert [h["status"] for h in data["listings"][0]["status_history"]] == ["contacted", "nda"]
    assert data["listings"][0]["status_changed"] == "2026-12-05"


def test_a_new_listing_has_no_history_and_the_first_stage_is_not_a_change():
    data = one()
    assert "status_history" not in data["listings"][0]
    go(data, "new")  # already New
    assert "status_history" not in data["listings"][0]


def test_history_is_capped_and_the_oldest_are_dropped():
    data = one()
    cap = P.status_history_max
    cycle = ["contacted", "nda"]
    for n in range(cap + 7):
        go(data, cycle[n % 2], today=f"2026-01-{n % 28 + 1:02d}")
    hist = data["listings"][0]["status_history"]
    assert len(hist) == cap
    assert hist[-1]["status"] == cycle[(cap + 6) % 2]
    assert hist[0]["status"] == cycle[7 % 2]  # the first 7 changes are gone


def test_history_is_not_capped_without_settings():
    # old callers pass no settings: they still work, and still record the change
    data = one()
    set_status(data, 1, "contacted", today="2026-12-01", max_note=1000)
    assert data["listings"][0]["status_history"] == [{"status": "contacted", "date": "2026-12-01"}]


# --- next action and due date ---

def test_next_action_and_due_are_saved_and_shown_on_the_listing():
    data = one()
    go(data, next_action="Call the broker about the lease", due="2026-12-20")
    (l,) = to_listings(data)
    assert (l.next_action, l.next_action_due) == ("Call the broker about the lease", "2026-12-20")
    assert l.status == "new" and l.status_history == []


def test_a_due_date_without_an_action_is_allowed():
    data = one()
    go(data, due="2026-12-20")
    assert data["listings"][0]["next_action_due"] == "2026-12-20"
    assert data["listings"][0].get("next_action", "") == ""
    assert validate(data)


def test_empty_text_clears_one_part_and_none_keeps_it():
    data = one()
    go(data, next_action="Call", due="2026-12-20")
    go(data, note="x")
    assert data["listings"][0]["next_action"] == "Call"
    go(data, next_action="")
    assert data["listings"][0]["next_action"] == "" and data["listings"][0]["next_action_due"] == "2026-12-20"
    go(data, due="")
    assert data["listings"][0]["next_action_due"] == ""


def test_clear_next_action_empties_both_and_nothing_else():
    data = one()
    go(data, "nda", note="n", next_action="Call", due="2026-12-20")
    entry = clear_next_action(data, 1)
    assert entry["next_action"] == "" and entry["next_action_due"] == ""
    assert entry["status"] == "nda" and entry["note"] == "n"
    with pytest.raises(PortfolioError, match="#9"):
        clear_next_action(data, 9)


@pytest.mark.parametrize("bad", ["2026-02-30", "tomorrow", "1999-01-01", "2101-01-01", "2026-13-01",
                                 "2026-1-5", "12/20/2026", "20261220", "2026-12-20T10:00", "２０２６-12-20",
                                 "2026-12-20\n2026-12-21"])
def test_bad_due_dates_are_refused_and_nothing_changes(bad):
    data = one()
    before = copy.deepcopy(data)
    with pytest.raises(PortfolioError, match="due date"):
        go(data, "nda", note="n", next_action="Call", due=bad)
    assert data == before


@pytest.mark.parametrize("day", ["2000-01-01", "2100-12-31", "2028-02-29"])
def test_the_edge_dates_are_allowed(day):
    data = one()
    assert go(data, due=day)["next_action_due"] == day


def test_a_leap_day_that_does_not_exist_is_refused():
    with pytest.raises(PortfolioError, match="real calendar day"):
        go(one(), due="2027-02-29")


def test_year_limits_come_from_config():
    data = one()
    tight = replace(P, due_min_year=2026, due_max_year=2027)
    set_status(data, 1, today="", max_note=1, pipeline=tight, due="2027-06-01")
    with pytest.raises(PortfolioError, match="between 2026 and 2027"):
        set_status(data, 1, today="", max_note=1, pipeline=tight, due="2028-06-01")


def test_a_next_action_is_one_line_with_no_control_characters():
    data = one()
    go(data, next_action="  call\r\nthe broker\x00\x1b[31m   today  ")
    assert data["listings"][0]["next_action"] == "call the broker [31m today"
    assert validate(data)


def test_a_long_next_action_is_refused_at_the_limit():
    data = one()
    go(data, next_action="x" * P.next_action_max_chars)
    before = copy.deepcopy(data)
    with pytest.raises(PortfolioError, match=str(P.next_action_max_chars)):
        go(data, "nda", next_action="x" * (P.next_action_max_chars + 1))
    assert data == before  # the stage did not move either


def test_the_limit_counts_what_is_saved_not_the_control_characters():
    data = one()
    go(data, next_action="x" * P.next_action_max_chars + "\x00\x00\n")
    assert len(data["listings"][0]["next_action"]) == P.next_action_max_chars


def test_a_next_action_needs_the_settings():
    with pytest.raises(ValueError):
        set_status(one(), 1, None, "n", max_note=10, next_action="x")


def test_nothing_to_change_is_still_an_error():
    with pytest.raises(PortfolioError, match="status or a note"):
        go(one())


@pytest.mark.parametrize("bad", [5, 1.5, True, ["x"], {"a": 1}])
def test_non_text_is_refused(bad):
    with pytest.raises(PortfolioError):
        go(one(), next_action=bad)
    with pytest.raises(PortfolioError):
        go(one(), due=bad)


# --- old files, hand-edited files, re-add ---

def test_an_old_four_status_portfolio_loads_unchanged(tmp_path):
    data = empty()
    for n, status in enumerate(["new", "contacted", "nda", "passed"], 1):
        add(data, {**FIELDS, "name": f"Co {n}"}, source_url=f"https://example.com/{n}", today="2026-11-01")
        entry = data["listings"][-1]
        entry["status"], entry["status_changed"], entry["note"] = status, "2026-11-20", "old note"
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    loaded = load(path)
    assert loaded == data
    listings = to_listings(loaded)
    assert [l.status for l in listings] == ["new", "contacted", "nda", "passed"]
    assert all(l.next_action == "" and l.next_action_due == "" and l.status_history == [] for l in listings)
    assert all(l.status_changed == "2026-11-20" for l in listings)
    save(path, loaded)
    assert json.loads(path.read_text()) == data  # saving adds no keys


def test_saved_pipeline_round_trips(tmp_path):
    path = tmp_path / "portfolio.json"
    data = one()
    go(data, "diligence", next_action="Order the QoE", due="2026-12-30")
    save(path, data)
    assert load(path) == data


@pytest.mark.parametrize("bad", [
    {"next_action": 5}, {"next_action": None}, {"next_action_due": "tomorrow"},
    {"next_action_due": "2026-02-30"}, {"next_action_due": 20261220}, {"status_history": "x"},
    {"status_history": [{"status": "won", "date": "2026-12-01"}]},
    {"status_history": [{"status": "nda"}]},
    {"status_history": [{"status": "nda", "date": "soon"}]},
    {"status_history": [{"status": "nda", "date": "2026-12-01", "extra": 1}]},
    {"status_history": ["nda"]},
])
def test_hand_edited_bad_pipeline_data_is_refused(tmp_path, bad):
    data = one()
    data["listings"][0].update(bad)
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_re_adding_a_link_keeps_the_stage_history_next_action_and_due():
    data = one()
    go(data, "cim", next_action="Read the CIM", due="2026-12-20", today="2026-12-02")
    saved = copy.deepcopy(data["listings"][0])
    entry, update = save_listing(data, {**FIELDS, "asking_price": "$1.1M"}, "https://example.com/a",
                                 today="2026-12-05")
    assert update is not None and "asking_price" in update.changes
    for key in ("status", "status_changed", "status_history", "next_action", "next_action_due"):
        assert entry[key] == saved[key]
    # a blank re-add and a clear of another field keep them too
    save_listing(data, {}, "https://example.com/a", today="2026-12-06")
    clear_fields(data, 1, ["sde"], today="2026-12-07")
    for key in ("status", "status_history", "next_action", "next_action_due"):
        assert data["listings"][0][key] == saved[key]


def test_removing_and_restoring_keeps_the_pipeline():
    from equanta.portfolio import remove, restore

    data = one()
    go(data, "loi", next_action="Send the LOI", due="2026-12-20")
    saved = copy.deepcopy(data["listings"][0])
    remove(data, 1, today="2026-12-03")
    restore(data, 1)
    assert data["listings"][0] == saved


def test_the_pipeline_never_changes_a_score():
    from equanta.scoring import score_all

    data = one()
    before = [(r.total, r.full_total) for r in score_all(to_listings(data), DEFAULT)]
    for key in STAGES:
        go(data, key, next_action="x", due="2026-12-20")
    assert before == [(r.total, r.full_total) for r in score_all(to_listings(data), DEFAULT)]


# --- upload check ---

def test_upload_check_accepts_a_clean_pipeline_and_refuses_the_rest():
    data = one()
    go(data, "nda", next_action="Call", due="2026-12-20")
    assert importcheck.check_import(validate(copy.deepcopy(data), DEFAULT), DEFAULT)

    def refused(change):
        bad = copy.deepcopy(data)
        change(bad["listings"][0])
        with pytest.raises(PortfolioError):
            importcheck.check_import(validate(bad, DEFAULT), DEFAULT)

    refused(lambda e: e.update(next_action="x" * (P.next_action_max_chars + 1)))
    refused(lambda e: e.update(next_action="two\nlines"))
    refused(lambda e: e.update(next_action_due="1999-01-01"))
    refused(lambda e: e.update(next_action_due="2101-01-01"))
    refused(lambda e: e.update(status_history=[{"status": "nda", "date": "2026-12-01"}] * (P.status_history_max + 1)))
    refused(lambda e: e.update(unknown_key=1))
    refused(lambda e: e["status_history"].append({"status": "nda", "date": "2026-12-01", "x": 1}))


# --- config ---

def test_the_pipeline_limits_are_in_config_with_sources():
    text = CONFIG.read_text()
    assert "[pipeline]" in text
    assert (P.next_action_max_chars, P.status_history_max, P.due_min_year, P.due_max_year,
            P.due_soon_days) == (140, 50, 2000, 2100, 7)
    block = text.split("[pipeline]")[1].split("\n[")[0]
    assert block.count("ASSUMPTION") >= 5


@pytest.mark.parametrize("key,value", [
    ("next_action_max_chars", "0"), ("next_action_max_chars", "-1"), ("next_action_max_chars", "1.5"),
    ("next_action_max_chars", '"x"'), ("status_history_max", "0"), ("status_history_max", "true"),
    ("due_min_year", "0"), ("due_max_year", "2000"), ("due_soon_days", "0"), ("due_soon_days", "-7"),
])
def test_bad_pipeline_settings_are_refused(tmp_path, key, value):
    lines = CONFIG.read_text().splitlines()
    out = []
    for line in lines:
        out.append(f"{key} = {value}" if line.startswith(f"{key} = ") else line)
    bad = tmp_path / "c.toml"
    bad.write_text("\n".join(out))
    with pytest.raises(ConfigError, match="pipeline"):
        load_config(bad)


def test_a_missing_pipeline_table_is_refused(tmp_path):
    text = CONFIG.read_text().replace("[pipeline]", "[pipeline_gone]")
    bad = tmp_path / "c.toml"
    bad.write_text(text)
    with pytest.raises(ConfigError, match="pipeline"):
        load_config(bad)


# --- review follow-ups ---

def test_line_and_paragraph_separators_are_stripped_from_notes_and_next_actions():
    data = one()
    go(data, note="a b c\x85d", next_action="x y z\x85w")
    entry = data["listings"][0]
    assert entry["note"] == "a b c d" and entry["next_action"] == "x y z w"
    for text in (entry["note"], entry["next_action"]):
        assert not any(c in text for c in "  \x85")


def test_the_cleaning_pattern_is_written_with_escapes_not_invisible_characters():
    import inspect

    from equanta import portfolio

    source = inspect.getsource(portfolio._one_line)
    assert "\\u2028" in source and "\\u2029" in source
    assert " " not in source and " " not in source


@pytest.mark.parametrize("due", [" 2026-12-20", "2026-12-20 ", "\t2026-12-20", "2026-12-20\n"])
def test_a_due_date_with_spaces_around_it_is_refused(due):
    data = one()
    before = copy.deepcopy(data)
    with pytest.raises(PortfolioError, match="YYYY-MM-DD"):
        go(data, due=due)
    assert data == before


def test_the_upload_check_refuses_a_bad_pipeline_on_an_archived_listing():
    from equanta.portfolio import remove

    base = one()
    add(base, {**FIELDS, "name": "Other"}, source_url="https://example.com/b", today="2026-11-01")
    go(base, "nda", next_action="Call", due="2026-12-20")
    remove(base, 1, today="2026-12-02")
    assert importcheck.check_import(validate(copy.deepcopy(base), DEFAULT), DEFAULT)
    for change in ({"next_action": "x" * (P.next_action_max_chars + 1)}, {"next_action": "two\nlines"},
                   {"next_action_due": "1999-01-01"}, {"next_action_due": "2101-01-01"},
                   {"next_action_due": " 2026-12-20"},
                   {"status_history": [{"status": "nda", "date": "2026-12-01"}] * (P.status_history_max + 1)}):
        bad = copy.deepcopy(base)
        bad["archived"][0].update(change)
        with pytest.raises(PortfolioError):
            importcheck.check_import(validate(bad, DEFAULT), DEFAULT)
