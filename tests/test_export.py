"""CSV export of the ranked portfolio: the pure module, the command and the website route."""

import csv
import datetime
import io
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import DEFAULT
from test_config import base_data
from test_web_site import Env, real_views, seed

from equanta import portfolio
from equanta.cli import main
from equanta.config import ConfigError, ExportSettings, parse_config
from equanta.export import COLUMNS, guard, ranked_csv
from equanta.scoring import score_all

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
CONFIG = ROOT / "config.toml"

GOOD = {"name": "Alpha HVAC", "asking_price": "600000", "revenue": "1500000", "sde": "200000",
        "industry": "HVAC", "years_in_business": "10", "reason_for_sale": "Retiring"}


BOM = "\ufeff"


def parse(text):
    return list(csv.DictReader(io.StringIO(text.removeprefix(BOM))))


def build(*extra_fields, today="2026-11-27"):
    """A portfolio dict holding GOOD plus one more listing per dict of field overrides."""
    data = portfolio.empty()
    portfolio.add(data, GOOD, source_url="https://example.com/a", today=today)
    for over in extra_fields:
        portfolio.add(data, {**GOOD, **over}, today=today)
    return data


def export(data, cfg=DEFAULT):
    return ranked_csv(score_all(portfolio.to_listings(data), cfg), cfg)


# --- the pure module ---

def test_header_is_the_plain_column_names():
    assert COLUMNS == ("rank", "id", "name", "verdict", "full_picture", "on_paper", "data_issues",
                       "asking_price", "revenue", "sde", "industry", "years_in_business", "multiple",
                       "price_to_revenue", "dscr", "cash_return", "max_price_earnings", "lender_view_sde", "red_flags", "status",
                       "gone", "note", "next_action", "next_action_due",
                       "link", "date_added", "figures_from", "dossier")
    assert export(build()).splitlines()[0] == ",".join(COLUMNS)


def test_a_row_has_raw_numbers_and_the_listing_text():
    data = build()
    portfolio.set_status(data, 1, "contacted", "call Tuesday", today="2026-11-28", max_note=500)
    [row] = parse(export(data))
    assert row["rank"] == "1" and row["id"] == "1" and row["name"] == "Alpha HVAC"
    assert (row["asking_price"], row["revenue"], row["sde"]) == ("600000", "1500000", "200000")
    assert row["multiple"] == "3" and row["years_in_business"] == "10" and row["industry"] == "HVAC"
    assert row["data_issues"] == "no" and row["status"] == "Contacted" and row["note"] == "call Tuesday"
    assert row["link"] == "https://example.com/a" and row["date_added"] == "2026-11-27"
    assert row["red_flags"].isdigit()
    for col in ("full_picture", "on_paper", "price_to_revenue", "dscr", "cash_return"):
        float(row[col])  # a plain number, no $ or commas
    r = score_all(portfolio.to_listings(data), DEFAULT)[0]
    assert float(row["on_paper"]) == round(r.total, 1) and float(row["full_picture"]) == round(r.full_total, 1)
    assert row["verdict"]


def test_scores_and_ratios_are_rounded_by_config_and_money_stays_raw():
    data = build({"asking_price": "600001", "sde": "199999"})
    r = next(x for x in score_all(portfolio.to_listings(data), DEFAULT) if x.listing.row == 2)
    row = next(x for x in parse(export(data)) if x["id"] == "2")
    d = DEFAULT.export
    assert (d.score_decimals, d.ratio_decimals) == (1, 2)
    assert row["on_paper"] == f"{round(r.total, d.score_decimals):g}"
    assert row["multiple"] == f"{round(r.metrics.multiple, d.ratio_decimals):g}"
    for col, val in (("price_to_revenue", r.metrics.price_to_revenue), ("dscr", r.metrics.dscr),
                     ("cash_return", r.metrics.cash_return)):
        assert row[col] == f"{round(val, d.ratio_decimals):g}", col
    assert (row["asking_price"], row["sde"]) == ("600001", "199999")  # money is never rounded


def test_decimals_follow_the_config():
    cfg = replace(DEFAULT, export=ExportSettings(score_decimals=0, ratio_decimals=3))
    data = build({"asking_price": "650123"})  # multiple 3.250615
    row = next(x for x in parse(export(data, cfg)) if x["id"] == "2")
    assert "." not in row["on_paper"] and row["multiple"] == "3.251"


def test_gone_column_says_yes_or_no():
    data = build({"name": "Gone one"})
    portfolio.mark_gone(data, 2, True, "2026-11-28")
    rows = {r["name"]: r for r in parse(export(data))}
    assert (rows["Alpha HVAC"]["gone"], rows["Gone one"]["gone"]) == ("no", "yes")
    assert list(rows["Alpha HVAC"]).index("gone") == list(rows["Alpha HVAC"]).index("status") + 1


def test_n_a_is_an_empty_cell():
    data = build({"name": "No earnings", "sde": "0", "revenue": ""})
    text = export(data)
    bad = next(r for r in parse(text) if r["name"] == "No earnings")
    assert bad["multiple"] == "" and bad["price_to_revenue"] == "" and bad["revenue"] == ""
    assert bad["data_issues"] == "yes"
    assert "n/a" not in text


def test_rows_follow_the_ranking_the_page_uses():
    data = build({"name": "Pricey", "asking_price": "1800000"}, {"name": "Messy", "sde": "lots"},
                 {"name": "Cheap", "asking_price": "400000"})
    ranked = score_all(portfolio.to_listings(data), DEFAULT)
    rows = parse(export(data))
    assert [r["id"] for r in rows] == [str(r.listing.row) for r in ranked]
    assert [r["rank"] for r in rows] == ["1", "2", "3", "4"]
    assert rows[-1]["name"] == "Messy"  # clean rows first


@pytest.mark.parametrize("text", ['=HYPERLINK("http://x")', "+1+1", "-2+3", "@SUM(A1)"])
def test_every_text_cell_is_guarded_against_formula_injection(text):
    data = build({"name": text})
    portfolio.set_status(data, 2, "new", text, today="2026-11-27", max_note=500)
    data["listings"][1]["source_url"] = text  # a hand-edited file could hold anything
    row = next(r for r in parse(export(data)) if r["id"] == "2")
    assert row["name"] == "'" + text
    assert row["note"] == "'" + text and row["link"] == "'" + text


def test_guard_covers_tab_and_return_starts():
    # the portfolio trims these from typed text, but the guard must not rely on that
    assert guard("\tcmd") == "'\tcmd" and guard("\rcmd") == "'\rcmd" and guard("plain") == "plain"


def test_industry_and_other_listing_text_is_guarded_too():
    data = build({"industry": "=cmd()"})
    row = next(r for r in parse(export(data)) if r["id"] == "2")
    assert row["industry"] == "'=cmd()"


def test_a_negative_number_stays_a_number():
    row = next(r for r in parse(export(build({"sde": "-5000"}))) if r["id"] == "2")
    assert row["sde"] == "-5000"


def test_gone_listings_stay_and_removed_ones_go():
    data = build({"name": "Gone one"}, {"name": "Removed one"})
    portfolio.mark_gone(data, 2, True, "2026-11-28")
    portfolio.remove(data, 3, "2026-11-28")
    rows = parse(export(data))
    assert sorted(r["name"] for r in rows) == ["Alpha HVAC", "Gone one"]


# --- the command ---

def cli(tmp_path, *args):
    return main([*args, "--dir", str(tmp_path / "equanta"), "--config", str(CONFIG)])


def test_cli_export_default_file_name_and_content(tmp_path, capsys):
    assert cli(tmp_path, "import", str(FIXTURE)) == 0
    capsys.readouterr()
    assert cli(tmp_path, "export") == 0
    [path] = list((tmp_path / "equanta").glob("equanta-portfolio-*.csv"))
    assert path.name == f"equanta-portfolio-{datetime.date.today().isoformat()}.csv"
    assert path.read_bytes().startswith(BOM.encode("utf-8"))
    rows = parse(path.read_text(encoding="utf-8"))
    assert len(rows) == 10 and [r["rank"] for r in rows] == [str(i) for i in range(1, 11)]
    assert str(path) in capsys.readouterr().out


def test_cli_export_matches_list_order(tmp_path, capsys):
    cli(tmp_path, "import", str(FIXTURE))
    capsys.readouterr()
    cli(tmp_path, "list")
    listed = [l.split("|")[2].strip() for l in capsys.readouterr().out.splitlines()
              if l.startswith("| ") and l[2].isdigit()]
    cli(tmp_path, "export", "--out", "-")
    ids = [r["id"] for r in parse(capsys.readouterr().out)]
    assert ids == [i.lstrip("#") for i in listed]


def test_cli_export_to_a_chosen_file(tmp_path):
    cli(tmp_path, "import", str(FIXTURE))
    out = tmp_path / "mine.csv"
    assert cli(tmp_path, "export", "--out", str(out)) == 0
    assert len(parse(out.read_text(encoding="utf-8"))) == 10
    assert not list((tmp_path / "equanta").glob("*.csv"))


def test_cli_export_dash_prints_only_the_csv(tmp_path, capsys):
    cli(tmp_path, "import", str(FIXTURE))
    capsys.readouterr()
    assert cli(tmp_path, "export", "--out", "-") == 0
    out = capsys.readouterr().out
    assert not out.startswith(BOM)  # no BOM on stdout
    assert out.splitlines()[0] == ",".join(COLUMNS) and len(parse(out)) == 10
    assert not list((tmp_path / "equanta").glob("*.csv"))


def test_cli_export_empty_portfolio_exits_1_and_writes_nothing(tmp_path, capsys):
    assert cli(tmp_path, "export") == 1
    assert "empty" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.csv"))
    assert cli(tmp_path, "export", "--out", "-") == 1
    assert capsys.readouterr().out == ""


def test_cli_export_unreadable_portfolio_exits_2(tmp_path, capsys):
    d = tmp_path / "equanta"
    d.mkdir()
    (d / "portfolio.json").write_text("{oops")
    assert cli(tmp_path, "export") == 2
    assert "not valid" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.csv"))


def test_cli_export_cannot_write_there_exits_2(tmp_path, capsys):
    cli(tmp_path, "import", str(FIXTURE))
    capsys.readouterr()
    assert cli(tmp_path, "export", "--out", str(tmp_path / "no" / "such" / "dir" / "x.csv")) == 2
    assert "x.csv" in capsys.readouterr().err


def test_cli_export_help_says_it_does_not_use_the_site(capsys):
    with pytest.raises(SystemExit):
        main(["export", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "online portfolio" in text and "website" in text


# --- the website ---

def test_site_signed_out_goes_to_signin():
    r = Env(views=real_views()).browser().get("/portfolio.csv")
    assert (r.status, r.location) == (303, "/signin")


def test_site_download_is_a_csv_attachment_of_the_own_portfolio():
    e = Env(views=real_views())
    r = e.signed_in().get("/portfolio.csv")
    assert r.status == 200 and r.header("Content-Type") == "text/csv; charset=utf-8"
    assert r.raw.startswith(BOM.encode("utf-8"))
    assert r.header("Content-Disposition") == 'attachment; filename="equanta-portfolio-2026-11-27.csv"'
    rows = parse(r.body)
    assert sorted(x["name"] for x in rows) == ["Alpha HVAC", "Beta Plumbing", "Gamma Cleaning"]
    # same rows, same order as the page
    ranked = score_all(portfolio.to_listings(e.store_for("alice").read()), e.cfg)
    assert [x["id"] for x in rows] == [str(x.listing.row) for x in ranked]


def test_site_download_never_holds_another_users_listings():
    e = Env(views=real_views())
    seed(e.store_for("bob"), names=["Bob's Secret Shop"])
    assert "Bob" not in e.signed_in().get("/portfolio.csv").body


def test_site_download_leaves_out_removed_and_guards_cells():
    e = Env(views=real_views())
    with e.store_for("alice").change() as data:
        portfolio.add(data, {**GOOD, "name": "=BAD()"}, today="2026-11-27")
    b = e.signed_in()
    b.post("/listing/1/remove")
    names = [r["name"] for r in parse(b.get("/portfolio.csv").body)]
    assert "Alpha HVAC" not in names and "'=BAD()" in names


def test_site_empty_portfolio_downloads_just_the_header():
    e = Env(views=real_views())
    with e.store_for("alice").change() as data:
        data.update(portfolio.empty())
    r = e.signed_in().get("/portfolio.csv")
    assert r.status == 200 and r.body.strip() == BOM + ",".join(COLUMNS)


def test_portfolio_page_links_to_the_download():
    page = Env(views=real_views()).signed_in().get("/portfolio").body
    assert 'href="/portfolio.csv"' in page and "Download CSV" in page


def test_online_export_is_refused_like_report_and_points_to_the_site(tmp_path, capsys):
    from test_cli_online import SITE, connected, run
    world, keychain, services, _ = connected(tmp_path)
    capsys.readouterr()
    assert run(tmp_path, "export", services=services) == 2
    err = capsys.readouterr().err
    assert f"{SITE}/portfolio" in err and "Download CSV" in err
    assert sorted(p.name for p in (tmp_path / "mac").iterdir()) == ["connection.json"]
    assert world.opener.calls == []


def test_non_ascii_text_is_written_with_a_bom_so_excel_reads_it(tmp_path):
    cli(tmp_path, "add", "--name", "Café Münch", "--asking-price", "100000")
    out = tmp_path / "u.csv"
    assert cli(tmp_path, "export", "--out", str(out)) == 0
    raw = out.read_bytes()
    assert raw[:3] == b"\xef\xbb\xbf" and "Café Münch".encode("utf-8") in raw


# --- the [export] settings ---

def test_export_settings_load():
    assert DEFAULT.export == ExportSettings(score_decimals=1, ratio_decimals=2)


@pytest.mark.parametrize("key", ["score_decimals", "ratio_decimals"])
@pytest.mark.parametrize("bad", [-1, 7, 1.5, True, "2"])
def test_export_decimals_must_be_whole_numbers_0_to_6(key, bad):
    data = base_data()
    data["export"][key] = bad
    with pytest.raises(ConfigError, match=f"export.{key}"):
        parse_config(data)


@pytest.mark.parametrize("ok", [0, 6])
def test_export_decimals_edges_are_allowed(ok):
    data = base_data()
    data["export"]["score_decimals"] = ok
    assert parse_config(data).export.score_decimals == ok


def test_a_missing_export_section_is_a_config_error():
    data = base_data()
    del data["export"]
    with pytest.raises(ConfigError, match="export"):
        parse_config(data)


# --- review fixes ---

def test_cli_export_refuses_to_overwrite_the_portfolio_file(tmp_path, capsys):
    cli(tmp_path, "import", str(FIXTURE))
    capsys.readouterr()
    pf = tmp_path / "equanta" / "portfolio.json"
    before = pf.read_bytes()
    link = tmp_path / "alias.json"
    link.symlink_to(pf)
    for target in (pf, tmp_path / "equanta" / "." / "portfolio.json", link):
        assert cli(tmp_path, "export", "--out", str(target)) == 2
        assert "portfolio" in capsys.readouterr().err
        assert pf.read_bytes() == before


def test_signed_out_csv_request_returns_to_the_portfolio_page_after_sign_in():
    b = Env(views=real_views()).browser()
    assert b.get("/portfolio.csv").location == "/signin"
    assert b.login().location == "/portfolio"


@pytest.mark.parametrize("text", [" =cmd", "  +1", "\n=cmd", "\nplain", " \t@x", " =x"])
def test_guard_sees_a_formula_start_after_whitespace(text):
    assert guard(text) == "'" + text


def test_guard_leaves_ordinary_text_alone():
    assert guard("Alpha - HVAC") == "Alpha - HVAC" and guard("  plain") == "  plain" and guard("") == ""


def test_the_early_access_csv_shares_the_same_tuple():
    from equanta.export import FORMULA_START
    from equanta.web import site
    assert site._FORMULA_START is FORMULA_START and "\n" in FORMULA_START


def test_csv_download_headers_and_head():
    b = Env(views=real_views()).signed_in()
    r = b.get("/portfolio.csv")
    assert r.header("Cache-Control") == "no-store"
    assert r.header("X-Content-Type-Options") == "nosniff" and r.header("X-Frame-Options") == "DENY"
    for name in ("Content-Security-Policy", "Referrer-Policy", "Strict-Transport-Security",
                 "Permissions-Policy", "Cross-Origin-Opener-Policy"):
        assert r.header(name), name
    h = b.request("HEAD", "/portfolio.csv")
    assert h.status == 200 and h.raw == b"" and h.header("Content-Length") == r.header("Content-Length")
    assert h.header("Content-Disposition") == r.header("Content-Disposition")
    assert h.header("Cache-Control") == "no-store"


# --- Can you afford it? ---

def test_the_new_columns_hold_the_highest_price_and_the_lenders_earnings():
    data = build()
    [row] = parse(export(data))
    r = score_all(portfolio.to_listings(data), DEFAULT)[0]
    assert row["max_price_earnings"] == str(int(r.limits.earnings)) and row["lender_view_sde"] == ""
    portfolio.set_addbacks(data, 1, [{"label": "Savings", "amount": 50_000, "category": "pro_forma"}], "", DEFAULT,
                           "2026-11-27")
    [row] = parse(export(data))
    assert row["lender_view_sde"] == "150000" and int(row["max_price_earnings"]) < int(r.limits.earnings)


def test_the_export_never_holds_the_cash():
    data = build()
    portfolio.set_cash(data, 123_456, DEFAULT.afford.max_cash)
    text = export(data)
    assert "123456" not in text and "cash" not in text.splitlines()[0].replace("cash_return", "")
