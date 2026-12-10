import json
import stat
from pathlib import Path

import pytest

from equanta.cli import main
from equanta.portfolio import (
    PortfolioError,
    add,
    empty,
    load,
    remove,
    restore,
    save,
    to_listings,
)
from equanta.report import DISCLAIMER

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
CONFIG = ROOT / "config.toml"

FIELDS = dict(
    name="Test HVAC", asking_price="$1.2M", revenue="2,500,000", sde="400k",
    industry="HVAC", years_in_business="12", reason_for_sale="Retiring",
    seller_financing_pct="10%",
)


# --- storage ---------------------------------------------------------------

def test_missing_file_is_empty(tmp_path):
    assert load(tmp_path / "portfolio.json") == empty()


def test_save_load_round_trip_and_private(tmp_path):
    path = tmp_path / "sub" / "portfolio.json"
    data = empty()
    add(data, FIELDS, source_url="https://example.com/1", quotes={"sde": "SDE: 400k"}, today="2026-11-26")
    save(path, data)
    assert load(path) == data
    # only the owner can read it
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_corrupt_file_is_an_error_and_not_overwritten(tmp_path):
    path = tmp_path / "portfolio.json"
    path.write_text("{not json")
    with pytest.raises(PortfolioError, match="not valid"):
        load(path)
    assert path.read_text() == "{not json"


def test_wrong_shape_is_an_error(tmp_path):
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps({"version": 99, "listings": []}))
    with pytest.raises(PortfolioError):
        load(path)


def test_ids_are_never_reused():
    data = empty()
    a = add(data, FIELDS, today="2026-11-26")
    b = add(data, {**FIELDS, "name": "Other"}, today="2026-11-26")
    remove(data, b["id"])
    c = add(data, {**FIELDS, "name": "Third"}, today="2026-11-26")
    assert (a["id"], b["id"], c["id"]) == (1, 2, 3)


def test_raw_text_is_stored_not_parsed():
    data = empty()
    entry = add(data, FIELDS, today="2026-11-26")
    assert entry["fields"]["asking_price"] == "$1.2M"


def test_missing_fields_are_kept_blank():
    data = empty()
    entry = add(data, {"name": "Sparse"}, today="2026-11-26")
    assert entry["fields"]["sde"] == ""
    [l] = to_listings(data)
    assert any(i.field == "sde" and i.message == "missing" for i in l.issues)


def test_unknown_field_rejected():
    with pytest.raises(PortfolioError, match="unknown field"):
        add(empty(), {**FIELDS, "ebitda": "1"}, today="2026-11-26")


def test_quote_for_unknown_field_rejected():
    with pytest.raises(PortfolioError, match="unknown field"):
        add(empty(), FIELDS, quotes={"ebitda": "x"}, today="2026-11-26")


@pytest.mark.parametrize("second", [
    dict(fields=FIELDS, source_url="https://example.com/1"),      # same link
    dict(fields=FIELDS, source_url=""),                            # same fields
])
def test_duplicates_rejected(second):
    data = empty()
    add(data, FIELDS, source_url="https://example.com/1", today="2026-11-26")
    with pytest.raises(PortfolioError, match="already in the portfolio"):
        add(data, second["fields"], source_url=second["source_url"], today="2026-11-26")


def test_remove_unknown_id():
    with pytest.raises(PortfolioError, match="no listing #7"):
        remove(empty(), 7)


def test_to_listings_carries_origin_and_quotes():
    data = empty()
    add(data, FIELDS, source_url="https://example.com/1", quotes={"sde": "SDE: 400k"}, today="2026-11-26")
    [l] = to_listings(data)
    assert l.asking_price == 1_200_000 and l.sde == 400_000
    assert l.where == "portfolio #1"
    assert l.source_url == "https://example.com/1"
    assert l.quotes == {"sde": "SDE: 400k"}


# --- command line ----------------------------------------------------------

def cli(tmp_path, *args):
    return main([*args, "--dir", str(tmp_path / "equanta"), "--config", str(CONFIG)])


def add_args(**over):
    f = {**FIELDS, **over}
    return ["add", "--name", f["name"], "--asking-price", f["asking_price"],
            "--revenue", f["revenue"], "--sde", f["sde"], "--industry", f["industry"],
            "--years", f["years_in_business"], "--reason", f["reason_for_sale"],
            "--seller-financing", f["seller_financing_pct"]]


def test_cli_add_list_remove(tmp_path, capsys):
    assert cli(tmp_path, *add_args(), "--source", "https://example.com/1",
               "--quote", "sde=SDE: 400k") == 0
    assert "Added #1" in capsys.readouterr().out
    assert cli(tmp_path, "list") == 0
    out = capsys.readouterr().out
    assert "Test HVAC" in out and "| 1 |" in out
    assert cli(tmp_path, "remove", "1") == 0
    assert cli(tmp_path, "list") == 0
    assert "empty" in capsys.readouterr().out.lower()


def test_cli_add_duplicate_is_bad_input(tmp_path, capsys):
    cli(tmp_path, *add_args())
    assert cli(tmp_path, *add_args()) == 2
    assert "already in the portfolio" in capsys.readouterr().err


def test_cli_bad_quote_is_bad_input(tmp_path, capsys):
    assert cli(tmp_path, *add_args(), "--quote", "no-equals-sign") == 2
    assert cli(tmp_path, *add_args(), "--quote", "ebitda=x") == 2


def test_cli_remove_unknown(tmp_path, capsys):
    assert cli(tmp_path, "remove", "9") == 2
    assert cli(tmp_path, "remove", "abc") == 2


def test_cli_import_fixture_then_report(tmp_path, capsys):
    assert cli(tmp_path, "import", str(FIXTURE)) == 0
    assert "Imported 10" in capsys.readouterr().out
    # importing again adds nothing
    assert cli(tmp_path, "import", str(FIXTURE)) == 0
    assert "Imported 0" in capsys.readouterr().out
    assert cli(tmp_path, "report") == 0
    out_dir = tmp_path / "equanta" / "output"
    text = (out_dir / "ranked.md").read_text()
    assert text.count("](") == 10 and DISCLAIMER in text
    memos = [p for p in out_dir.glob("*.md") if p.name != "ranked.md"]
    assert len(memos) == 10
    assert all("portfolio #" in m.read_text() for m in memos)


def test_cli_report_empty_writes_nothing(tmp_path):
    assert cli(tmp_path, "report") == 1
    assert not (tmp_path / "equanta" / "output").exists()


def test_cli_corrupt_portfolio_is_bad_input(tmp_path, capsys):
    d = tmp_path / "equanta"
    d.mkdir()
    (d / "portfolio.json").write_text("{oops")
    assert cli(tmp_path, "list") == 2
    assert "not valid" in capsys.readouterr().err


def test_memo_shows_source_and_quotes(tmp_path):
    cli(tmp_path, *add_args(), "--source", "https://example.com/1", "--quote", "sde=SDE: 400k")
    cli(tmp_path, "report")
    [memo] = [p for p in (tmp_path / "equanta" / "output").glob("01-*.md")]
    text = memo.read_text()
    assert "https://example.com/1" in text
    assert "SDE: 400k" in text


def test_csv_mode_still_works(tmp_path):
    out = tmp_path / "out"
    assert main([str(FIXTURE), "--config", str(CONFIG), "--out", str(out)]) == 0
    assert (out / "ranked.md").exists()


# --- review fixes ----------------------------------------------------------

@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "ftp://example.com/x", "https://ex.com/a b",
    "https://ex.com/a>b", "https://ex.com/<x>", "example.com/no-scheme",
])
def test_bad_source_url_rejected(url):
    with pytest.raises(PortfolioError, match="link"):
        add(empty(), FIELDS, source_url=url, today="2026-11-26")


def test_existing_folder_permissions_untouched(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    save(shared / "portfolio.json", empty())
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755  # not ours to change
    assert stat.S_IMODE((shared / "portfolio.json").stat().st_mode) == 0o600


def test_cli_warns_on_shared_folder(tmp_path, capsys):
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    main([*add_args(), "--dir", str(shared), "--config", str(CONFIG)])
    assert "other users" in capsys.readouterr().err


@pytest.mark.parametrize("data", [
    {"version": 1, "next_id": 2, "listings": [
        {"id": 1, "fields": {}}, {"id": 1, "fields": {}}]},              # duplicate id
    {"version": 1, "next_id": 1, "listings": [{"id": 3, "fields": {}}]},   # next_id too low
    {"version": 1, "next_id": True, "listings": []},                       # bool is not an id
    {"version": 1, "next_id": 2, "listings": [{"id": 1, "fields": {"sde": 5}}]},      # not text
    {"version": 1, "next_id": 2, "listings": [{"id": 1, "fields": {"ebitda": "5"}}]}, # unknown
    {"version": 1, "next_id": 2, "listings": [{"id": 1, "fields": {}, "source_url": 7}]},
])
def test_hand_edited_bad_shape_rejected(tmp_path, data):
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_duplicate_ignores_spacing_and_case():
    data = empty()
    add(data, FIELDS, today="2026-11-26")
    with pytest.raises(PortfolioError, match="already in the portfolio"):
        add(data, {**FIELDS, "name": "  test   hvac "}, today="2026-11-26")


def test_lock_blocks_a_second_writer(tmp_path):
    import fcntl
    from equanta.portfolio import locked
    folder = tmp_path / "pf"
    with locked(folder):
        with open(folder / ".lock") as f:
            with pytest.raises(BlockingIOError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


HOSTILE = "Evil](https://evil.example) <img src=x> `code`\r\nline two"


def test_hostile_text_cannot_make_links_or_html(tmp_path):
    cli(tmp_path, *add_args(name=HOSTILE), "--source", "https://example.com/ok",
        "--quote", f"sde={HOSTILE} SDE: 400k")  # still hostile text, but it holds the number now
    cli(tmp_path, "report")
    out = tmp_path / "equanta" / "output"
    for p in out.glob("*.md"):
        text = p.read_text()
        import re
        # only escaped forms may appear: \](  and \<img
        assert not re.search(r"(?<!\\)\]\(https://evil", text)
        assert not re.search(r"(?<!\\)<img", text)
        assert "\r" not in text and " " not in text
    memo = next(out.glob("01-*.md")).read_text()
    assert "Source: <https://example.com/ok>" in memo


def test_terminal_output_has_no_control_characters(tmp_path, capsys):
    cli(tmp_path, *add_args(name="Bad\x1b[31mRed\r\nName"))
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out


def test_report_keeps_old_memos_until_new_ones_are_written(tmp_path):
    # a stale memo from an earlier, bigger run is removed; current ones stay
    cli(tmp_path, "import", str(FIXTURE))
    cli(tmp_path, "report")
    cli(tmp_path, "remove", "1")
    cli(tmp_path, "report")
    memos = [p for p in (tmp_path / "equanta" / "output").glob("*.md") if p.name != "ranked.md"]
    assert len(memos) == 9


def test_url_with_trailing_newline_rejected():
    from equanta.portfolio import safe_url
    assert not safe_url("https://example.com/x\n")


# --- archive and restore -----------------------------------------------------

def test_remove_archives_and_restore_keeps_everything():
    data = empty()
    a = add(data, FIELDS, today="2026-11-26")
    a["status"], a["note"] = "contacted", "called"
    before = json.loads(json.dumps(a))
    remove(data, a["id"], "2026-11-27")
    assert data["listings"] == [] and to_listings(data) == []
    assert data["archived"][0]["removed"] == "2026-11-27"
    assert data["archived"][0]["status"] == "contacted"
    back = restore(data, a["id"])
    assert back == before and data["archived"] == [] and data["listings"] == [before]


def test_restore_unknown_id_errors():
    with pytest.raises(PortfolioError, match="no removed listing #4"):
        restore(empty(), 4)


def test_ids_not_reused_after_archive():
    data = empty()
    a = add(data, FIELDS, today="2026-11-26")
    remove(data, a["id"], "2026-11-27")
    b = add(data, {**FIELDS, "name": "Other"}, today="2026-11-27")
    assert (a["id"], b["id"], data["next_id"]) == (1, 2, 3)


def test_archived_survives_save_load(tmp_path):
    data = empty()
    add(data, FIELDS, today="2026-11-26")
    remove(data, 1, "2026-11-27")
    save(tmp_path / "portfolio.json", data)
    assert load(tmp_path / "portfolio.json")["archived"][0]["id"] == 1


@pytest.mark.parametrize("bad", [
    "nope",
    [{"id": 5}],  # no fields
    [{"id": 5, "fields": {}}],  # no removed date
    [{"id": 5, "fields": {}, "removed": 7}],
    [{"id": 5, "fields": {"bogus": "x"}, "removed": "d"}],
    [{"id": 1, "fields": {}, "removed": "d"}],  # same ID as a live listing
    [{"id": 9, "fields": {}, "removed": "d"}],  # above next_id
])
def test_bad_archived_is_rejected(tmp_path, bad):
    data = empty()
    add(data, FIELDS, today="2026-11-26")  # live listing 1, next_id 2
    data["archived"] = bad
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data))
    with pytest.raises(PortfolioError):
        load(path)


def test_cli_remove_restore_list_removed(tmp_path, capsys):
    cli(tmp_path, *add_args())
    capsys.readouterr()
    assert cli(tmp_path, "remove", "1") == 0
    assert "undo with: equanta restore 1" in capsys.readouterr().out
    assert cli(tmp_path, "list", "--removed") == 0
    assert "#1 Test HVAC" in capsys.readouterr().out
    assert cli(tmp_path, "restore", "1") == 0
    assert "Restored #1" in capsys.readouterr().out
    assert cli(tmp_path, "list", "--removed") == 0
    assert "No removed" in capsys.readouterr().out
    assert cli(tmp_path, "restore", "1") == 2  # nothing to restore
    assert cli(tmp_path, "restore", "x") == 2


def test_readding_a_removed_link_is_a_new_listing_not_an_update():
    from equanta.portfolio import empty, remove, save_listing
    fields = dict(name="X Co", asking_price="$1M", revenue="2M", sde="300k", industry="HVAC",
                  years_in_business="10", reason_for_sale="Retiring")
    data = empty()
    first, _ = save_listing(data, fields, source_url="https://example.com/x", today="2026-11-01")
    remove(data, first["id"], today="2026-11-02")
    again, upd = save_listing(data, {**fields, "asking_price": "$900k"},
                              source_url="https://example.com/x", today="2026-11-03")
    assert upd is None and again["id"] != first["id"]
    assert "history" not in data["archived"][0]  # the archived copy is untouched


def test_archived_entry_keeps_history_and_is_shape_checked(tmp_path):
    from equanta.portfolio import PortfolioError, empty, load, remove, save, save_listing, to_listings
    fields = dict(name="Y Co", asking_price="$1M", revenue="2M", sde="300k")
    data = empty()
    e, _ = save_listing(data, fields, source_url="https://example.com/y", today="2026-11-01")
    save_listing(data, {**fields, "asking_price": "$800k"}, source_url="https://example.com/y", today="2026-11-05")
    remove(data, e["id"], today="2026-11-06")
    assert to_listings(data) == []
    p = tmp_path / "p.json"
    save(p, data)
    assert load(p)["archived"][0]["history"]
    data["archived"][0]["history"] = "bad"
    save(p, data)
    with pytest.raises(PortfolioError):
        load(p)

def test_restore_refuses_a_duplicate_of_a_live_listing():
    from equanta.portfolio import DuplicateError

    data = empty()
    f = dict(name="Dup Co", asking_price="500k", sde="100k")
    add(data, f)
    add(data, {**f, "name": "Other"})
    remove(data, 1)
    add(data, f)  # same listing, now #3
    with pytest.raises(DuplicateError, match="#3"):
        restore(data, 1)
    assert [e["id"] for e in data["archived"]] == [1]


def test_restore_refuses_same_source_url():
    from equanta.portfolio import DuplicateError

    data = empty()
    add(data, dict(name="A"), source_url="https://x.example/1")
    remove(data, 1)
    add(data, dict(name="B"), source_url="https://x.example/1")
    with pytest.raises(DuplicateError, match="#2"):
        restore(data, 1)


def test_cli_restore_duplicate_exits_2(tmp_path, capsys):
    f = ["--name", "Dup Co", "--asking-price", "500k", "--sde", "100k"]
    assert cli(tmp_path, "add", *f) == 0
    assert cli(tmp_path, "remove", "1") == 0
    assert cli(tmp_path, "add", *f) == 0
    capsys.readouterr()
    assert cli(tmp_path, "restore", "1") == 2
    assert "#2" in capsys.readouterr().err
