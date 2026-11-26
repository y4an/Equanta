import json
import stat
from pathlib import Path

import pytest

from screenr.cli import main
from screenr.portfolio import (
    PortfolioError,
    add,
    empty,
    load,
    remove,
    save,
    to_listings,
)
from screenr.report import DISCLAIMER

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
    return main([*args, "--dir", str(tmp_path / "screenr"), "--config", str(CONFIG)])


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
    out_dir = tmp_path / "screenr" / "output"
    text = (out_dir / "ranked.md").read_text()
    assert text.count("](") == 10 and DISCLAIMER in text
    memos = [p for p in out_dir.glob("*.md") if p.name != "ranked.md"]
    assert len(memos) == 10
    assert all("portfolio #" in m.read_text() for m in memos)


def test_cli_report_empty_writes_nothing(tmp_path):
    assert cli(tmp_path, "report") == 1
    assert not (tmp_path / "screenr" / "output").exists()


def test_cli_corrupt_portfolio_is_bad_input(tmp_path, capsys):
    d = tmp_path / "screenr"
    d.mkdir()
    (d / "portfolio.json").write_text("{oops")
    assert cli(tmp_path, "list") == 2
    assert "not valid" in capsys.readouterr().err


def test_memo_shows_source_and_quotes(tmp_path):
    cli(tmp_path, *add_args(), "--source", "https://example.com/1", "--quote", "sde=SDE: 400k")
    cli(tmp_path, "report")
    [memo] = [p for p in (tmp_path / "screenr" / "output").glob("01-*.md")]
    text = memo.read_text()
    assert "https://example.com/1" in text
    assert "SDE: 400k" in text


def test_csv_mode_still_works(tmp_path):
    out = tmp_path / "out"
    assert main([str(FIXTURE), "--config", str(CONFIG), "--out", str(out)]) == 0
    assert (out / "ranked.md").exists()
