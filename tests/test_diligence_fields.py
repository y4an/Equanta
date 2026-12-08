"""The two optional diligence fields (lease_years_remaining, owner_hours_per_week), end to end.
They only feed the Diligence to plan for section: no score, flag, data issue, CSV column or email line moves."""

import asyncio

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta import portfolio
from equanta.changes import LABELS, pieces, summary
from equanta.diligence import HOURS_FIELD, LEASE_FIELD, diligence
from equanta.evidence import check_quotes
from equanta.export import ranked_csv
from equanta.importcheck import check_import
from equanta.ingest import parse_row, read_listings
from equanta.memo import render_memo
from equanta.models import DILIGENCE_FIELDS, FIELD_NAMES, FIELDS, REQUIRED_FIELDS, SCORED_FIELDS
from equanta.page import render_page
from equanta.portfolio import to_listings
from equanta.scoring import score_all, score_listing
from equanta.seller_email import email_body
from equanta.verdict import verdict
from equanta.web.views import listing as listing_view
from test_web_views import KW, TODAY

FIXTURE = ROOT / "fixtures" / "sample_listings.csv"
EIGHT = ("name", "asking_price", "revenue", "sde", "industry", "years_in_business", "reason_for_sale",
         "seller_financing_pct")
STATED = {LEASE_FIELD: "3", HOURS_FIELD: "60"}  # both would fire
QUOTES = {LEASE_FIELD: "3 years left on the lease", HOURS_FIELD: "Owner works 60 hours a week"}


def test_field_lists_are_pinned():
    assert SCORED_FIELDS == EIGHT  # completeness is 10% of On paper: it must stay at these 8
    assert REQUIRED_FIELDS == EIGHT[:7]
    assert FIELDS[-2:] == DILIGENCE_FIELDS == (LEASE_FIELD, HOURS_FIELD)
    assert set(DILIGENCE_FIELDS) <= set(FIELD_NAMES) and set(DILIGENCE_FIELDS) <= set(LABELS)


def completeness(l, cfg=DEFAULT):
    r = score_listing(l, cfg)
    return next(p for p in r.parts if p.name.startswith("Data completeness"))


@pytest.mark.parametrize("values", [{}, STATED, {LEASE_FIELD: "abc", HOURS_FIELD: "-4"}])
def test_completeness_stays_eight_of_eight(values):
    base = dict(read_listings(FIXTURE, DEFAULT.sanity)[0].raw)
    l = parse_row(2, {**base, **values}, DEFAULT.sanity)
    assert l.issues == []
    part = completeness(l)
    assert part.score == 100 and part.raw == completeness(parse_row(2, base, DEFAULT.sanity)).raw


def test_a_csv_without_the_columns_still_reads_and_one_with_them_keeps_the_text(tmp_path):
    assert all(l.raw[LEASE_FIELD] == "" for l in read_listings(FIXTURE, DEFAULT.sanity))
    lines = FIXTURE.read_text().splitlines()
    path = tmp_path / "x.csv"
    path.write_text("\n".join([lines[0] + ",lease_years_remaining,owner_hours_per_week", lines[1] + ",4,55"]))
    l = read_listings(path, DEFAULT.sanity)[0]
    assert (l.raw[LEASE_FIELD], l.raw[HOURS_FIELD]) == ("4", "55")


# --- the quote check ---

@pytest.mark.parametrize("field,value,quote", [
    (LEASE_FIELD, "7", "7 years remaining on the lease"),
    (LEASE_FIELD, "12", "Lease: 12 years"),
    (HOURS_FIELD, "40", "Owner works 40 hours a week"),
    (HOURS_FIELD, "25", "about 25 hrs/week"),
])
def test_new_fields_are_accepted_when_the_number_is_in_the_quote(field, value, quote):
    assert check_quotes({field: value}, {field: quote}) == []


@pytest.mark.parametrize("field,value,quote", [
    (LEASE_FIELD, "7", "Lease runs through 2031"),         # computed from a date
    (LEASE_FIELD, "7", "Long-term lease in place"),        # not there
    (HOURS_FIELD, "40", "Owner works full time"),          # words turned into a number
    (HOURS_FIELD, "40", "Owner works 50 hours a week"),    # misread
])
def test_new_fields_are_refused_when_the_number_is_not_in_the_quote(field, value, quote):
    assert len(check_quotes({field: value}, {field: quote})) == 1


def test_new_fields_need_a_quote():
    assert "no quote" in check_quotes({LEASE_FIELD: "7"}, {})[0]


# --- score invariance (the key check) ---

def saved(extra_fields=None, quotes=None):
    """Every fixture row saved to a portfolio, with the extra fields on each when given."""
    data = portfolio.empty()
    for i, l in enumerate(read_listings(FIXTURE), 1):
        fields = {f: l.raw.get(f, "") for f in FIELDS}
        fields.update(extra_fields or {})
        portfolio.add(data, fields, source_url=f"https://broker.test/l/{i}", quotes=quotes or {}, today="2026-12-01")
    return data


def snapshot(results, cfg):
    return [(r.listing.label, r.total, r.full_total, tuple(r.red_flags), tuple(r.shown_flags), len(r.flags),
             r.has_data_issues, verdict(r, cfg).label, verdict(r, cfg).reason, email_body(r),
             [(p.name, p.raw, p.score, p.weight, p.note) for p in r.parts],
             [(p.name, p.raw, p.score, p.weight) for p in r.factors]) for r in results]


@pytest.mark.parametrize("cfg", [DEFAULT, SPEC], ids=["default", "spec"])
@pytest.mark.parametrize("values", [STATED, {LEASE_FIELD: "40", HOURS_FIELD: "2"}, {LEASE_FIELD: "abc", HOURS_FIELD: "-1"}],
                         ids=["fire", "quiet", "junk"])
def test_scores_flags_verdicts_csv_and_email_do_not_move(cfg, values):
    plain = score_all(to_listings(saved(), cfg.sanity, "2026-12-08"), cfg)
    withf = score_all(to_listings(saved(values, QUOTES), cfg.sanity, "2026-12-08"), cfg)
    assert snapshot(plain, cfg) == snapshot(withf, cfg)
    assert ranked_csv(plain, cfg) == ranked_csv(withf, cfg)
    header = ranked_csv(withf, cfg).splitlines()[0]
    assert "lease" not in header and "owner_hours" not in header


def test_csv_rows_score_the_same_with_and_without_the_new_columns():
    base = read_listings(FIXTURE, DEFAULT.sanity)
    withf = [parse_row(l.row, {**l.raw, **STATED}, DEFAULT.sanity) for l in base]
    a, b = score_all(base, DEFAULT), score_all(withf, DEFAULT)
    assert snapshot(a, DEFAULT) == snapshot(b, DEFAULT)
    # the lease warning needs a modelled bank loan, so rows without a price or loan have only the owner one
    assert all({"lease", "owner"} <= {t.key for t in diligence(r, DEFAULT).items} for r in b if r.metrics.loan)
    assert any(r.metrics.loan for r in b)


def test_the_listing_with_the_fields_filled_is_scored_equal_to_the_blank_one():
    l = read_listings(FIXTURE, DEFAULT.sanity)[0]
    filled = parse_row(l.row, {**l.raw, **STATED}, DEFAULT.sanity)
    a, b = score_listing(l, DEFAULT), score_listing(filled, DEFAULT)
    assert (a.total, a.full_total, a.red_flags, a.has_data_issues) == (b.total, b.full_total, b.red_flags, b.has_data_issues)
    assert a.metrics == b.metrics


# --- where they show ---

def first_saved(values=None, quotes=None):
    return score_all(to_listings(saved(values or {}, quotes or {}), DEFAULT.sanity, "2026-12-08"), DEFAULT)[0]


def test_a_saved_listing_shows_the_warnings_and_the_not_stated_line_goes_away():
    r = first_saved(STATED, QUOTES)
    d = diligence(r, DEFAULT)
    assert {"lease", "owner"} <= {t.key for t in d.items} and d.not_stated == ""
    memo = render_memo(1, 1, r, DEFAULT, "2026-12-08")
    assert "Lease shorter than the loan" in memo and "Replacing the owner will cost money" in memo
    assert "Not stated in the listing" not in memo


def test_the_new_rows_are_not_in_the_inputs_or_numbers_tables():
    r = first_saved(STATED, QUOTES)
    memo = render_memo(1, 1, r, DEFAULT, "2026-12-08")
    inputs = memo.split("## Inputs")[1].split("## Metrics")[0]
    assert "lease_years_remaining" not in inputs and "owner_hours_per_week" not in inputs
    html = listing_view.render(1, 1, r, DEFAULT, TODAY, **KW, cash=None)
    assert "Lease years remaining" not in html and "Owner hours per week" not in html
    assert ">8 fields" in html  # the numbers table still counts its 8
    page = render_page([r], DEFAULT, today="2026-12-08")
    assert "3 years left on the lease" in page  # "What the listing says" still shows the quote


# --- history, clear, import ---

def test_history_and_clear_know_the_new_fields():
    data = saved({LEASE_FIELD: "9"}, {LEASE_FIELD: "9 years left"})
    entry = data["listings"][0]
    upd = portfolio.update(data, entry, {LEASE_FIELD: "5"}, {LEASE_FIELD: "5 years left"}, today="2026-12-05")
    assert upd.changes == {LEASE_FIELD: ["9", "5"]}
    assert pieces(upd.changes) == ['lease years remaining "9" → "5"']
    assert "lease years remaining" in summary(upd.changes)
    portfolio.clear_fields(data, 1, ["lease-years-remaining"], today="2026-12-06")
    assert LEASE_FIELD not in entry["fields"]  # a cleared optional field drops its key
    assert pieces(entry["history"][-1]["changes"]) == ['lease years remaining cleared (was "5")']


def test_a_portfolio_with_the_new_fields_passes_the_import_check():
    data = saved(STATED, QUOTES)
    assert check_import(data, DEFAULT) is not None


# --- reader, CLI, connector ---

def test_the_reader_asks_for_the_new_fields_and_the_prompt_explains_them():
    from equanta.web import reader
    props = reader.SCHEMA["properties"]["fields"]["properties"]
    assert LEASE_FIELD in props and HOURS_FIELD in props
    assert "lease_years_remaining" in reader.SYSTEM and "full time" in reader.SYSTEM


def test_the_cli_add_flags_name_the_new_fields():
    from equanta import cli
    assert cli.ADD_FLAGS["lease-years"] == LEASE_FIELD and cli.ADD_FLAGS["owner-hours"] == HOURS_FIELD


def test_the_connector_takes_the_new_fields_and_checks_their_quotes(tmp_path):
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError
    from equanta.connector import INSTRUCTIONS, build_server
    server = build_server(ROOT / "config.toml", tmp_path / "equanta")
    args = dict(name="Harbor Pest Control", asking_price="$500,000", revenue="2.4 million", sde="380k",
                industry="pest control", years_in_business="14", reason_for_sale="Retiring",
                lease_years_remaining="4", owner_hours_per_week="55", source_url="https://example.com/l/1",
                quotes={"asking_price": "Asking Price: $500,000", "revenue": "Gross Revenue: $2.4 million",
                        "sde": "Cash Flow (SDE): $380K", "years_in_business": "Serving the area for 14 years",
                        "lease_years_remaining": "Lease: 4 years remaining",
                        "owner_hours_per_week": "Owner works 55 hours a week"})
    assert not asyncio.run(server.call_tool("add_listing", args)).is_error
    entry = portfolio.load(tmp_path / "equanta" / "portfolio.json")["listings"][0]
    assert entry["fields"][LEASE_FIELD] == "4" and entry["fields"][HOURS_FIELD] == "55"
    bad = dict(args, source_url="https://example.com/l/2",
               quotes={**args["quotes"], "owner_hours_per_week": "Owner works full time"})
    with pytest.raises(ToolError):
        asyncio.run(server.call_tool("add_listing", bad))
    assert "lease_years_remaining" in INSTRUCTIONS and "Never work it out" in INSTRUCTIONS


# --- saved files stay readable by older code ---

OLD_FIELDS = tuple(f for f in FIELDS if f not in DILIGENCE_FIELDS)


def test_a_portfolio_without_the_fields_has_no_such_keys_and_passes_the_old_key_set(monkeypatch):
    from equanta import importcheck
    data = saved()
    for e in data["listings"]:
        assert set(e["fields"]) == set(OLD_FIELDS)
    monkeypatch.setattr(importcheck, "FIELDS", OLD_FIELDS)
    monkeypatch.setattr(portfolio, "FIELDS", OLD_FIELDS)
    assert check_import(data, DEFAULT) is not None


def test_the_keys_are_stored_only_when_filled_and_a_blank_re_add_keeps_them():
    data = portfolio.empty()
    base = {f: "" for f in FIELDS}
    base.update(name="Co", asking_price="500000", revenue="1000000", sde="200000", industry="HVAC",
                years_in_business="10", reason_for_sale="retiring")
    e = portfolio.add(data, base, source_url="https://broker.test/l/1", today="2026-12-01")
    assert LEASE_FIELD not in e["fields"] and HOURS_FIELD not in e["fields"]
    portfolio.update(data, e, {LEASE_FIELD: "9"}, {LEASE_FIELD: "9 years left"}, today="2026-12-02")
    assert e["fields"][LEASE_FIELD] == "9" and HOURS_FIELD not in e["fields"]
    portfolio.update(data, e, {"name": "Co"}, {}, today="2026-12-03")  # blank in a re-add keeps the saved value
    assert e["fields"][LEASE_FIELD] == "9"
    portfolio.clear_fields(data, 1, [LEASE_FIELD, HOURS_FIELD], today="2026-12-04")
    assert LEASE_FIELD not in e["fields"] and HOURS_FIELD not in e["fields"]
    assert e["history"][-1]["changes"] == {LEASE_FIELD: ["9", ""]}
    assert to_listings(data)[0].raw[LEASE_FIELD] == ""  # a missing key reads as blank
