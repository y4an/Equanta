from pathlib import Path

from equanta.cli import main
from equanta.report import DISCLAIMER

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
CONFIG = ROOT / "config.toml"


def run(tmp_path, csv, *extra):
    out = tmp_path / "out"
    code = main([str(csv), "--config", str(CONFIG), "--out", str(out), *extra])
    return code, out


def test_fixture_run_writes_ranked_table(tmp_path, capsys):
    code, out = run(tmp_path, FIXTURE)
    assert code == 0
    text = (out / "ranked.md").read_text()
    rows = [l for l in text.splitlines() if l.startswith("| ") and l[2].isdigit()]
    assert len(rows) == 10
    # the 3 messy rows are flagged and sit at the bottom
    assert [("⚠" in r) for r in rows] == [False] * 7 + [True] * 3
    assert "## Data issues" in text
    assert 'Asking price not a number: "call for price"' in text
    assert DISCLAIMER in text
    assert "10 listings, 3 with data issues" in capsys.readouterr().out


def test_ranked_scores_descend_within_groups(tmp_path):
    _, out = run(tmp_path, FIXTURE)
    rows = [l for l in (out / "ranked.md").read_text().splitlines() if l.startswith("| ") and l[2].isdigit()]
    scores = [float(r.split("|")[3].strip().rstrip("*")) for r in rows]
    assert scores[:7] == sorted(scores[:7], reverse=True)
    assert scores[7:] == sorted(scores[7:], reverse=True)


def test_empty_csv_exits_1_and_writes_nothing(tmp_path, capsys):
    csv = tmp_path / "empty.csv"
    csv.write_text("")
    code, out = run(tmp_path, csv)
    assert code == 1
    assert not out.exists()
    assert "empty" in capsys.readouterr().err


def test_missing_file_exits_2(tmp_path):
    code, _ = run(tmp_path, tmp_path / "nope.csv")
    assert code == 2


def test_missing_column_exits_2(tmp_path, capsys):
    csv = tmp_path / "bad.csv"
    csv.write_text("name,asking_price\nCo,1\n")
    code, _ = run(tmp_path, csv)
    assert code == 2
    assert "missing columns" in capsys.readouterr().err


def test_bad_config_exits_2(tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    cfg.write_text("[assumptions]\n")
    code = main([str(FIXTURE), "--config", str(cfg), "--out", str(tmp_path / "o")])
    assert code == 2
    assert "missing" in capsys.readouterr().err


def test_pipe_in_name_is_escaped(tmp_path):
    csv = tmp_path / "pipe.csv"
    csv.write_text(
        "name,asking_price,revenue,sde,industry,years_in_business,reason_for_sale\n"
        "A|B Co,500000,900000,100000,HVAC,5,Retiring\n"
    )
    _, out = run(tmp_path, csv)
    assert "A\\|B Co" in (out / "ranked.md").read_text()


def test_capped_score_is_marked(tmp_path):
    _, out = run(tmp_path, FIXTURE)
    text = (out / "ranked.md").read_text()
    gift = next(l for l in text.splitlines() if "Gift Shop" in l and l.startswith("| "))
    assert "| 50.0* |" in gift
    assert "Score capped" in text


# --- add --quote is as strict as the connector ---------------------------------

def _add(tmp_path, *extra):
    d = tmp_path / "folio"
    args = ["add", "--name", "Test HVAC", "--asking-price", "$1.2M", "--revenue", "2,500,000",
            "--sde", "400k", "--industry", "HVAC", "--years", "12", "--reason", "Retiring"]
    return main([*args, *extra, "--dir", str(d), "--config", str(CONFIG)]), d / "portfolio.json"


def test_add_matching_quote_saves(tmp_path, capsys):
    code, path = _add(tmp_path, "--quote", "sde=Cash flow (SDE): $400K")
    assert code == 0 and path.exists()
    assert "Added #1" in capsys.readouterr().out


def test_add_mismatched_quote_exits_2_and_saves_nothing(tmp_path, capsys):
    code, path = _add(tmp_path, "--quote", "sde=Cash flow (SDE): $380K")
    assert code == 2
    assert not path.exists()
    assert "sde" in capsys.readouterr().err
    # an existing portfolio file stays byte for byte the same
    assert _add(tmp_path)[0] == 0
    before = path.read_bytes()
    code, _ = _add(tmp_path, "--name", "Other", "--quote", "sde=SDE: $1")
    assert code == 2 and path.read_bytes() == before


def test_add_quote_for_blank_field_exits_2(tmp_path, capsys):
    code, path = _add(tmp_path, "--quote", "lease_years_remaining=Lease: 5 years left")
    assert code == 2 and not path.exists()
    assert "lease_years_remaining" in capsys.readouterr().err


def test_add_quote_for_unknown_field_exits_2(tmp_path, capsys):
    code, path = _add(tmp_path, "--quote", "ebitda=EBITDA: $400K")
    assert code == 2 and not path.exists()
    err = capsys.readouterr().err
    assert "ebitda" in err and "asking_price" in err


def test_add_unquoted_numbers_still_save(tmp_path):
    code, path = _add(tmp_path)
    assert code == 0 and path.exists()


def test_add_text_field_quote_saves(tmp_path):
    code, _ = _add(tmp_path, "--quote", "reason_for_sale=Owner is retiring")
    assert code == 0


# --- where the settings file is found ---------------------------------------

def test_no_config_here_uses_shipped_one(tmp_path, monkeypatch, capsys):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    code = main([str(FIXTURE), "--out", str(tmp_path / "o")])
    assert code == 0
    assert "10 listings, 3 with data issues" in capsys.readouterr().out


def test_config_in_cwd_wins(tmp_path, monkeypatch, capsys):
    cwd = tmp_path / "here"
    cwd.mkdir()
    (cwd / "config.toml").write_text("this is not valid toml [[[")
    monkeypatch.chdir(cwd)
    # the local file is picked, so its error shows (not the shipped file's success)
    code = main([str(FIXTURE), "--out", str(tmp_path / "o")])
    assert code == 2
    assert "config" in capsys.readouterr().err


def test_explicit_config_wins_over_cwd(tmp_path, monkeypatch):
    cwd = tmp_path / "here"
    cwd.mkdir()
    (cwd / "config.toml").write_text("this is not valid toml [[[")
    monkeypatch.chdir(cwd)
    code = main([str(FIXTURE), "--config", str(CONFIG), "--out", str(tmp_path / "o")])
    assert code == 0


def test_explicit_missing_config_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code = main([str(FIXTURE), "--config", str(tmp_path / "nope.toml"), "--out", str(tmp_path / "o")])
    assert code == 2
    assert "config file not found" in capsys.readouterr().err


def test_no_config_anywhere_names_both_places(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("equanta.config.SHIPPED_CONFIG", tmp_path / "gone" / "config.toml")
    code = main([str(FIXTURE), "--out", str(tmp_path / "o")])
    err = capsys.readouterr().err
    assert code == 2
    assert str(tmp_path / "config.toml") in err and "gone" in err and "--config" in err


def test_portfolio_command_uses_shipped_config_outside_repo(tmp_path, monkeypatch, capsys):
    cwd = tmp_path / "elsewhere"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    main(["list", "--dir", str(tmp_path / "pf")])
    assert "config file not found" not in capsys.readouterr().err
