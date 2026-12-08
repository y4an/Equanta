"""Add-backs per listing and the buyer's cash: what is stored, what is refused, and the same
answers from the file store, Actions, the connector's actions and the CLI."""

import copy
import json
import math

import pytest

from conftest import DEFAULT
from equanta import portfolio
from equanta.actions import ActionError, Actions
from equanta.afford import AddBack
from equanta.cli import main as cli_main
from equanta.importcheck import check_import
from equanta.portfolio import (
    PortfolioError, clear_addbacks, get_cash, set_addbacks, set_cash, to_listings, validate,
)
from equanta.store import FileStore, MemoryStore

TODAY = "2026-12-08"
URL = "https://example.com/listing/1"
BASE = dict(name="Harbor HVAC", asking_price="$600,000", sde="400k", industry="hvac",
            years_in_business="12", reason_for_sale="Retiring")
QUOTES = {"asking_price": "Asking price: $600,000", "sde": "SDE: 400k", "years_in_business": "12 years"}
ROWS = [
    {"label": "Owner pay", "amount": 100_000, "category": "owner_salary"},
    {"label": "Projected savings", "amount": "30,000", "category": "pro_forma"},
]


MAX_CASH = DEFAULT.afford.max_cash


def doc(sde="400k") -> dict:
    data = portfolio.empty()
    portfolio.add(data, {**BASE, "sde": sde}, source_url=URL, quotes=QUOTES, today=TODAY)
    return data


def save(data, rows=ROWS, as_of="CIM 2025", listing_id=1):
    return set_addbacks(data, listing_id, rows, as_of, DEFAULT, TODAY)


def actions() -> Actions:
    a = Actions(MemoryStore(), DEFAULT, today=lambda: TODAY)
    a.add_listing(BASE, QUOTES, URL)
    return a


# --- config limits the store uses ---

def test_limits_come_from_config():
    assert DEFAULT.addbacks.max_rows == 30 and DEFAULT.addbacks.max_label_chars == 80


# --- saving rows ---

def test_round_trip_to_listings():
    data = doc()
    save(data)
    assert data["listings"][0]["addbacks"] == {
        "rows": [{"label": "Owner pay", "amount": 100_000, "category": "owner_salary"},
                 {"label": "Projected savings", "amount": 30_000, "category": "pro_forma"}],
        "as_of": "CIM 2025", "saved": TODAY}
    validate(copy.deepcopy(data), DEFAULT)
    listing = to_listings(data, DEFAULT.sanity, TODAY, DEFAULT.outside)[0]
    assert listing.addbacks == [AddBack("Owner pay", 100_000.0, "owner_salary"),
                                AddBack("Projected savings", 30_000.0, "pro_forma")]
    assert listing.addbacks_as_of == "CIM 2025"
    json.dumps(data)  # plain JSON


def test_saving_again_replaces_the_rows():
    data = doc()
    save(data)
    save(data, [{"label": "Rent to owner", "amount": 5_000, "category": "other"}], as_of="")
    rows = data["listings"][0]["addbacks"]["rows"]
    assert [r["label"] for r in rows] == ["Rent to owner"]


def test_label_is_one_clean_line_and_exactly_the_limit_is_fine():
    data = doc()
    save(data, [{"label": "  Owner \n pay\x00 ", "amount": 1, "category": "owner_salary"}])
    assert data["listings"][0]["addbacks"]["rows"][0]["label"] == "Owner pay"
    save(data, [{"label": "x" * DEFAULT.addbacks.max_label_chars, "amount": 1, "category": "other"}])


def test_total_equal_to_the_sde_is_fine():
    data = doc("400k")
    save(data, [{"label": "All of it", "amount": "400,000", "category": "owner_salary"}])


@pytest.mark.parametrize("amount", [12_500, 12_500.5, "12500", "12,500", "12,500.25", "0.5", " 12500 "])
def test_plain_positive_amounts_are_accepted(amount):
    data = doc()
    save(data, [{"label": "x", "amount": amount, "category": "other"}])
    assert data["listings"][0]["addbacks"]["rows"][0]["amount"] > 0


@pytest.mark.parametrize("amount", [
    "$12,500", "12.5k", "12k", "-500", "1e9", "1E3", "", "  ", "0", "0.00", 0, -1, -0.5, True, False, None,
    float("nan"), float("inf"), "nan", "inf", "12,5", "1,2,3", "12 500", "12.", ".5", "1.2.3", "12,500,", "٣",
    "9" * 400, [1], {"a": 1}, "12%", "USD 5", "5-",
])
def test_bad_amounts_are_refused_and_the_row_is_named(amount):
    data = doc()
    before = copy.deepcopy(data)
    rows = [ROWS[0], {"label": "Bad one", "amount": amount, "category": "other"}]
    with pytest.raises(PortfolioError, match=r"row 2\b"):
        save(data, rows)
    assert data == before  # nothing was saved


@pytest.mark.parametrize("row,word", [
    ({"label": "x", "amount": 5, "category": "made_up"}, "category"),
    ({"label": "x", "amount": 5, "category": ""}, "category"),
    ({"label": "x", "amount": 5, "category": 7}, "category"),
    ({"label": "x", "amount": 5}, "category"),
    ({"label": "", "amount": 5, "category": "other"}, "label"),
    ({"label": "   ", "amount": 5, "category": "other"}, "label"),
    ({"label": "\x00\x01", "amount": 5, "category": "other"}, "label"),
    ({"label": "x" * 81, "amount": 5, "category": "other"}, "label"),
    ({"label": 5, "amount": 5, "category": "other"}, "label"),
    ({"amount": 5, "category": "other"}, "label"),
    ({"label": "x", "amount": 5, "category": "other", "notes": "hi"}, "notes"),
    ("not a row", "row"),
    (None, "row"),
])
def test_bad_rows_are_refused_and_the_row_is_named(row, word):
    data = doc()
    before = copy.deepcopy(data)
    with pytest.raises(PortfolioError, match=r"row 3\b") as e:
        save(data, [ROWS[0], ROWS[1], row])
    assert word in str(e.value)
    assert data == before


def test_more_than_the_row_limit_is_refused():
    rows = [{"label": f"r{i}", "amount": 1, "category": "other"} for i in range(31)]
    data = doc()
    with pytest.raises(PortfolioError, match=r"31 .*30"):
        save(data, rows)
    save(data, rows[:30])  # the limit itself is fine


@pytest.mark.parametrize("rows", [[], None, "x", {"label": "x"}])
def test_rows_must_be_a_list_with_something_in_it(rows):
    with pytest.raises(PortfolioError, match="add-back"):
        save(doc(), rows)


def test_rows_adding_up_to_more_than_the_sde_are_refused():
    data = doc("400k")
    with pytest.raises(PortfolioError, match=r"\$400,001.*\$400,000"):
        save(data, [{"label": "x", "amount": "400,001", "category": "owner_salary"}])
    assert "addbacks" not in data["listings"][0]


@pytest.mark.parametrize("sde", ["", "0", "-5000"])
def test_a_listing_without_an_sde_is_refused(sde):
    with pytest.raises(PortfolioError, match="SDE"):
        save(doc(sde))


def test_unknown_listing_is_refused():
    with pytest.raises(PortfolioError, match="#9"):
        save(doc(), listing_id=9)


def test_as_of_is_text_and_short():
    data = doc()
    with pytest.raises(PortfolioError, match="as of"):
        save(data, as_of=5)
    with pytest.raises(PortfolioError, match="as of"):
        save(data, as_of="y" * (DEFAULT.addbacks.max_label_chars + 1))
    save(data, as_of="")
    assert data["listings"][0]["addbacks"]["as_of"] == ""


# --- clearing, old documents ---

def test_clear_removes_the_rows():
    data = doc()
    save(data)
    clear_addbacks(data, 1)
    assert "addbacks" not in data["listings"][0]
    clear_addbacks(data, 1)  # nothing there: fine
    with pytest.raises(PortfolioError, match="#4"):
        clear_addbacks(data, 4)


def test_old_documents_without_the_new_keys_load():
    data = doc()
    assert "profile" not in data and "addbacks" not in data["listings"][0]
    validate(data, DEFAULT)
    listing = to_listings(data, DEFAULT.sanity, TODAY, DEFAULT.outside)[0]
    assert listing.addbacks == [] and listing.addbacks_as_of == ""
    assert get_cash(data, MAX_CASH) is None


def test_archived_listings_keep_their_rows():
    data = doc()
    save(data)
    portfolio.remove(data, 1, TODAY)
    validate(data, DEFAULT)
    portfolio.restore(data, 1)
    assert data["listings"][0]["addbacks"]["rows"][0]["label"] == "Owner pay"


def test_re_adding_the_link_and_clearing_a_field_keep_the_rows():
    data = doc()
    save(data)
    entry, _ = portfolio.save_listing(data, {"revenue": "2M"}, source_url=URL, quotes={}, today=TODAY)
    portfolio.clear_fields(data, 1, ["sde"], TODAY)
    assert len(entry["addbacks"]["rows"]) == 2


@pytest.mark.parametrize("bad", [
    [], "x", {"rows": "x"}, {"rows": [], "as_of": 1, "saved": ""}, {"rows": [1], "as_of": "", "saved": ""},
    {"rows": [{"label": "x", "amount": "5", "category": "other"}], "as_of": "", "saved": ""},
    {"rows": [{"label": "x", "amount": -5, "category": "other"}], "as_of": "", "saved": ""},
    {"rows": [{"label": "x", "amount": float("nan"), "category": "other"}], "as_of": "", "saved": ""},
    {"rows": [{"label": "x", "amount": True, "category": "other"}], "as_of": "", "saved": ""},
    {"rows": [{"label": 1, "amount": 5, "category": "other"}], "as_of": "", "saved": ""},
    {"rows": [{"label": "x", "amount": 5}], "as_of": "", "saved": ""},
])
def test_a_hand_edited_bad_addbacks_key_is_refused_on_load(bad):
    data = doc()
    data["listings"][0]["addbacks"] = bad
    with pytest.raises(PortfolioError, match="unexpected layout"):
        validate(data, DEFAULT)


@pytest.mark.parametrize("bad", [[], "x", {"cash": "5"}, {"cash": 0}, {"cash": -1}, {"cash": True},
                                 {"cash": float("inf")}, {"cash": MAX_CASH + 1}, {"cash": None}, {"other": 1}])
def test_a_hand_edited_bad_profile_is_refused_on_load(bad):
    data = doc()
    data["profile"] = bad
    with pytest.raises(PortfolioError, match="unexpected layout"):
        validate(data, DEFAULT)


# --- the buyer's cash ---

def test_cash_set_get_clear():
    data = doc()
    assert get_cash(data, MAX_CASH) is None
    set_cash(data, 150_000, MAX_CASH)
    assert data["profile"] == {"cash": 150_000} and get_cash(data, MAX_CASH) == 150_000
    validate(data, DEFAULT)
    set_cash(data, 99_500.5, MAX_CASH)
    assert get_cash(data, MAX_CASH) == 99_500.5
    set_cash(data, None, MAX_CASH)
    assert "profile" not in data and get_cash(data, MAX_CASH) is None
    set_cash(data, None, MAX_CASH)  # nothing there: fine
    set_cash(data, MAX_CASH, MAX_CASH)
    assert get_cash(data, MAX_CASH) == MAX_CASH


@pytest.mark.parametrize("amount", [0, -1, -0.01, MAX_CASH + 1, 1e12, float("nan"), float("inf"), True, "150000", [5]])
def test_bad_cash_is_refused(amount):
    data = doc()
    with pytest.raises(PortfolioError, match="cash"):
        set_cash(data, amount, MAX_CASH)
    assert "profile" not in data


def test_the_cash_limit_is_the_pinned_value():
    assert MAX_CASH == 1_000_000_000 == DEFAULT.afford.max_cash


def test_cash_is_per_document_and_never_in_a_listings_text():
    data = doc()
    set_cash(data, 150_000, MAX_CASH)
    assert "150000" not in json.dumps(data["listings"])


# --- Actions: what the connector and the web API call ---

def test_actions_save_and_clear_addbacks():
    a = actions()
    text = a.save_addbacks(1, ROWS, "CIM 2025")
    assert "Saved 2 add-backs ($130,000) for ID 1" in text
    assert "$370,000" in text and "$400,000" in text  # what a lender would count, of the listing's SDE
    assert "drop $30,000" in text  # the pro forma row
    assert a.store.read()["listings"][0]["addbacks"]["as_of"] == "CIM 2025"
    assert a.save_addbacks(1, ROWS[:1]).startswith("Saved 1 add-back ($100,000) for ID 1")
    assert "Cleared the add-backs on ID 1" in a.clear_addbacks(1)
    assert "addbacks" not in a.store.read()["listings"][0]
    assert "no add-backs" in a.clear_addbacks(1).lower()


def test_actions_refusals_say_not_saved_and_name_the_row():
    a = actions()
    with pytest.raises(ActionError, match=r"^Not saved: .*row 2"):
        a.save_addbacks(1, [ROWS[0], {"label": "x", "amount": "$5", "category": "other"}])
    with pytest.raises(ActionError, match="Not saved: .*#7"):
        a.save_addbacks(7, ROWS)
    assert "addbacks" not in a.store.read()["listings"][0]


def test_actions_cash():
    a = actions()
    assert a.buyer_cash() is None
    assert "$150,000" in a.set_buyer_cash(150_000)
    assert a.buyer_cash() == 150_000
    assert a.store.read()["profile"] == {"cash": 150_000}
    assert "Removed" in a.set_buyer_cash(None) and a.buyer_cash() is None
    with pytest.raises(ActionError, match="Not saved: .*cash"):
        a.set_buyer_cash(-5)
    # the cash is never in a score reply
    a.set_buyer_cash(150_000)
    assert "150,000" not in a.get_memo(1)


def test_cash_does_not_change_any_score():
    a = actions()
    before = [(r.total, r.full_total) for r in a.results()]
    a.set_buyer_cash(150_000)
    assert [(r.total, r.full_total) for r in a.results()] == before


# --- an upload keeps them, and checks them strictly ---

def test_upload_check_accepts_clean_addbacks_and_cash():
    data = doc()
    save(data)
    set_cash(data, 150_000, MAX_CASH)
    assert check_import(validate(data, DEFAULT), DEFAULT) is data


def test_upload_check_refuses_what_the_limits_refuse():
    data = doc()
    save(data)
    data["listings"][0]["addbacks"]["rows"][0]["category"] = "made_up"
    with pytest.raises(PortfolioError, match="add-back"):
        check_import(validate(data, DEFAULT), DEFAULT)
    data = doc()
    save(data)
    data["listings"][0]["addbacks"]["rows"] = data["listings"][0]["addbacks"]["rows"] * 16  # 32 rows
    with pytest.raises(PortfolioError, match="add-back"):
        check_import(validate(data, DEFAULT), DEFAULT)
    data = doc()
    save(data)
    data["listings"][0]["addbacks"]["extra"] = 1
    with pytest.raises(PortfolioError):
        check_import(validate(data, DEFAULT), DEFAULT)
    data = doc()
    data["profile"] = {"cash": 5, "ssn": "x"}
    with pytest.raises(PortfolioError):
        check_import(validate(data, DEFAULT), DEFAULT)


# --- the CLI ---

def run(tmp_path, *args):
    return cli_main(["profile", "--dir", str(tmp_path), "--config", str(portfolio_config()), *args])


def portfolio_config():
    from conftest import ROOT
    return ROOT / "config.toml"


def test_cli_profile_set_show_clear(tmp_path, capsys):
    assert run(tmp_path) == 0
    assert capsys.readouterr().out.strip() == "No cash set."
    assert run(tmp_path, "--cash", "150000") == 0
    assert "$150,000" in capsys.readouterr().out
    assert run(tmp_path) == 0
    assert "$150,000" in capsys.readouterr().out
    assert json.loads((tmp_path / "portfolio.json").read_text())["profile"] == {"cash": 150_000}
    assert run(tmp_path, "--clear") == 0
    assert "Removed" in capsys.readouterr().out
    assert run(tmp_path) == 0
    assert capsys.readouterr().out.strip() == "No cash set."


@pytest.mark.parametrize("value", ["$150k", "-5", "0", "1e9", "abc", "nan", "9" * 30])
def test_cli_profile_refuses_bad_cash(tmp_path, capsys, value):
    assert run(tmp_path, "--cash", value) == 2
    assert "cash" in capsys.readouterr().err
    assert not (tmp_path / "portfolio.json").exists()


def test_cli_profile_cash_and_clear_together_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, "--cash", "5", "--clear")


def test_cli_profile_keeps_the_listings(tmp_path):
    folder = FileStore(tmp_path)
    with folder.change() as data:
        portfolio.add(data, BASE, source_url=URL, quotes=QUOTES, today=TODAY)
    assert run(tmp_path, "--cash", "1,250,000.50") == 0
    saved = json.loads((tmp_path / "portfolio.json").read_text())
    assert saved["profile"] == {"cash": 1_250_000.5} and len(saved["listings"]) == 1
    assert math.isfinite(saved["profile"]["cash"])


# --- review fixes: upload checks and huge numbers ---

def _saved_doc():
    data = doc()
    set_addbacks(data, 1, [{"label": "Owner pay", "amount": 50_000, "category": "owner_salary"}], "CIM", DEFAULT,
                 "2026-12-08")
    return data


@pytest.mark.parametrize("mutate", [
    lambda e: e["rows"][0].update(label="two\nlines"),
    lambda e: e["rows"][0].update(label="\x1b[31mred"),
    lambda e: e.update(as_of="a\nb"),
    lambda e: e.update(saved="x" * 500_000),
    lambda e: e.update(saved="yesterday"),
    lambda e: e.update(saved="2026-13-45"),
    lambda e: e["rows"][0].update(amount=1e300),
])
def test_check_import_refuses_unclean_addbacks(mutate):
    data = _saved_doc()
    mutate(data["listings"][0]["addbacks"])
    with pytest.raises(PortfolioError):
        check_import(validate(data, DEFAULT), DEFAULT)


def test_check_import_keeps_clean_addbacks():
    data = _saved_doc()
    assert check_import(validate(data, DEFAULT), DEFAULT) is data


def test_a_huge_number_is_refused_not_a_crash():
    from equanta.portfolio import _number_ok
    assert _number_ok(10 ** 401, 1e9) is False and _number_ok(10 ** 401, float("inf")) is False
    with pytest.raises(PortfolioError, match="cash"):
        set_cash(doc(), 10 ** 401, DEFAULT.afford.max_cash)
    data = doc()
    data["profile"] = {"cash": 10 ** 401}
    with pytest.raises(PortfolioError, match="unexpected layout"):
        validate(data, DEFAULT)
    data = doc()
    data["listings"][0]["addbacks"] = {"rows": [{"label": "x", "amount": 10 ** 401, "category": "other"}],
                                       "as_of": "", "saved": ""}
    with pytest.raises(PortfolioError, match="unexpected layout"):
        validate(data, DEFAULT)


@pytest.mark.parametrize("where", ["cash", "amount"])
def test_a_portfolio_file_with_a_huge_number_exits_with_the_bad_input_code(tmp_path, capsys, where):
    from equanta.cli import main
    from equanta.portfolio import FILE_NAME
    data = _saved_doc()
    if where == "cash":
        data["profile"] = {"cash": 10 ** 401}
    else:
        data["listings"][0]["addbacks"]["rows"][0]["amount"] = 10 ** 401
    folder = tmp_path / "e"
    folder.mkdir()
    (folder / FILE_NAME).write_text(json.dumps(data))
    assert main(["list", "--dir", str(folder)]) == 2
    assert "unexpected layout" in capsys.readouterr().err
