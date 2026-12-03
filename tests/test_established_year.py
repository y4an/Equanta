"""established_year: years in business worked out by Equanta from a stated founding year."""

import asyncio
import tomllib
from pathlib import Path

import pytest

from conftest import DEFAULT, SPEC
from equanta.actions import Actions, ActionError
from equanta.config import ConfigError, parse_config
from equanta.evidence import check_quotes
from equanta.ingest import MissingColumnsError, parse_row, read_listings
from equanta.memo import render_memo
from equanta.models import FIELDS, REQUIRED_FIELDS, SCORED_FIELDS
from equanta.portfolio import add, empty, to_listings, update
from equanta.scoring import completeness, score_listing
from equanta.store import MemoryStore

ROOT = Path(__file__).resolve().parents[1]
TODAY = "2026-11-30"  # frozen clock for every test here
SAN = SPEC.sanity
BASE = {"name": "Co", "asking_price": "500000", "revenue": "1000000", "sde": "200000",
        "industry": "HVAC", "reason_for_sale": "Retiring"}


def parse(**kw):
    return parse_row(2, {**BASE, **kw}, sanity=SAN, today=TODAY)


def issues(l):
    return {(i.field, i.message) for i in l.issues}


def spec_data():
    return tomllib.loads((ROOT / "tests" / "spec_config.toml").read_text())


# --- the rule ----------------------------------------------------------------------

def test_year_gives_years_when_years_blank():
    l = parse(established_year="2012")
    assert l.years_in_business == 14 and l.established_year == 2012 and l.years_derived
    assert l.issues == []


def test_stated_years_always_win():
    l = parse(years_in_business="9", established_year="2012")
    assert l.years_in_business == 9 and not l.years_derived and l.issues == []


@pytest.mark.parametrize("stated,why", [("lots", "not a number"), ("-3", "cannot be negative")])
def test_invalid_years_fall_back_to_the_year_but_stay_flagged(stated, why):
    l = parse(years_in_business=stated, established_year="2012")
    assert l.years_in_business == 14 and l.years_derived
    assert issues(l) == {("years_in_business", f"{why}; used established year 2012")}
    assert l.issues[0].raw == stated  # what the listing said is not lost
    assert completeness(l) == (7, 8)  # conservative: years still count as not complete


def test_only_the_missing_flag_is_dropped_when_the_year_fills_in():
    assert parse(established_year="2012").issues == []


def test_founded_this_year_is_zero_years():
    l = parse(established_year="2026")
    assert l.years_in_business == 0 and l.years_derived


def test_clock_is_injectable():
    a = parse_row(2, {**BASE, "established_year": "2012"}, sanity=SAN, today="2030-01-01")
    assert a.years_in_business == 18


def test_blank_year_keeps_the_old_missing_flag():
    l = parse()
    assert l.years_in_business is None and ("years_in_business", "missing") in issues(l)
    assert l.established_year is None and not any(i.field == "established_year" for i in l.issues)


@pytest.mark.parametrize("text,message", [
    ("1799", "must be 1800 or later"),
    ("2027", "is in the future"),
    ("abc", "not a 4-digit year"),
    ("2012.5", "not a 4-digit year"),
    ("-2012", "not a 4-digit year"),
    ("02012", "not a 4-digit year"),
    ("212", "not a 4-digit year"),
    ("٢٠١٢", "not a 4-digit year"),
])
def test_bad_year_is_flagged_and_not_used(text, message):
    l = parse(established_year=text)
    assert ("established_year", message) in issues(l)
    assert ("years_in_business", "missing") in issues(l)  # nothing derived
    assert l.years_in_business is None and not l.years_derived


def test_bad_year_is_flagged_even_when_years_are_stated():
    l = parse(years_in_business="9", established_year="2999")
    assert l.years_in_business == 9
    assert [i.field for i in l.issues] == ["established_year"]


def test_bound_comes_from_config():
    assert parse(established_year="1850").years_in_business == 176
    data = spec_data()
    data["sanity"]["min_established_year"] = 1900
    cfg = parse_config(data)
    l = parse_row(2, {**BASE, "established_year": "1850"}, sanity=cfg.sanity, today=TODAY)
    assert ("established_year", "must be 1900 or later") in issues(l)


def test_without_settings_the_year_is_kept_but_not_used():
    l = parse_row(2, {**BASE, "established_year": "2012"})
    assert l.established_year is None and l.years_in_business is None
    assert l.raw["established_year"] == "2012"


def test_old_company_still_trips_the_typo_check():
    l = parse(established_year="1800")
    assert any("years in business looks like a typo" in f for f in score_listing(l, SPEC).red_flags)


def test_young_company_gets_the_risk_flag_from_derived_years():
    flags = score_listing(parse(established_year="2025"), SPEC).red_flags
    assert any("Only 1 year in business" in f for f in flags)


# --- config ------------------------------------------------------------------------

def test_config_has_the_bound_in_both_files():
    assert DEFAULT.sanity.min_established_year == 1800
    assert SPEC.sanity.min_established_year == 1800


def test_config_needs_the_bound():
    data = tomllib.loads((ROOT / "config.toml").read_text())
    del data["sanity"]["min_established_year"]
    with pytest.raises(ConfigError, match="min_established_year"):
        parse_config(data)


@pytest.mark.parametrize("bad", [0, -5, 1800.5, 2_000_000])
def test_config_bound_must_be_a_whole_year(bad):
    data = tomllib.loads((ROOT / "config.toml").read_text())
    data["sanity"]["min_established_year"] = bad
    with pytest.raises(ConfigError, match="min_established_year"):
        parse_config(data)


# --- fields and completeness -------------------------------------------------------

def test_field_lists():
    assert "established_year" in FIELDS
    assert "established_year" not in REQUIRED_FIELDS and "established_year" not in SCORED_FIELDS
    assert len(SCORED_FIELDS) == 8


def test_completeness_counts_derived_years_over_the_same_eight():
    assert completeness(parse(established_year="2012")) == (8, 8)  # blank seller financing is valid
    assert completeness(parse()) == (7, 8)


def test_bad_year_is_not_a_ninth_scored_field():
    assert completeness(parse(years_in_business="9", established_year="2999")) == (8, 8)


def test_derived_years_remove_the_missing_penalty():
    with_year = score_listing(parse(established_year="2012"), SPEC)
    without = score_listing(parse(), SPEC)
    assert with_year.total > without.total
    assert not with_year.listing.issues


# --- CSV ---------------------------------------------------------------------------

HEADER = "name,asking_price,revenue,sde,industry,years_in_business,reason_for_sale,seller_financing_pct"


def test_csv_without_the_column_still_loads(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text(HEADER + "\nCo,500000,1000000,200000,HVAC,5,Retiring,\n")
    [l] = read_listings(p, sanity=SAN, today=TODAY)
    assert l.issues == [] and l.established_year is None


def test_csv_with_the_optional_column(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text(HEADER + ",established_year\nCo,500000,1000000,200000,HVAC,,Retiring,,2012\n")
    [l] = read_listings(p, sanity=SAN, today=TODAY)
    assert l.years_in_business == 14 and l.issues == []


def test_csv_column_is_not_required(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("name,asking_price\nCo,5\n")
    with pytest.raises(MissingColumnsError) as e:
        read_listings(p)
    assert "established_year" not in str(e.value)


# --- portfolio: raw text only, parsed again on read --------------------------------

def test_portfolio_stores_raw_text_and_reparses():
    data = empty()
    entry = add(data, {**BASE, "established_year": "2012"}, today="2026-01-01")
    assert entry["fields"]["established_year"] == "2012"
    assert entry["fields"]["years_in_business"] == ""
    [a] = to_listings(data, SAN, today="2026-11-30")
    [b] = to_listings(data, SAN, today="2027-03-01")
    assert (a.years_in_business, b.years_in_business) == (14, 15)  # worked out on read
    assert '"14"' not in str(data) and "'14'" not in str(data)


def test_readd_blank_year_keeps_saved_year_and_changes_are_logged():
    data = empty()
    entry = add(data, {**BASE, "established_year": "2012"}, source_url="https://example.com/a",
                today="2026-01-01")
    upd = update(data, entry, {**BASE}, today="2026-02-01")
    assert entry["fields"]["established_year"] == "2012" and upd.changes == {}
    upd = update(data, entry, {**BASE, "established_year": "2010"}, today="2026-03-01")
    assert upd.changes == {"established_year": ["2012", "2010"]}


def test_old_portfolio_without_the_field_still_loads():
    data = empty()
    entry = add(data, BASE, today="2026-01-01")
    del entry["fields"]["established_year"]  # saved before the field existed
    [l] = to_listings(data, SAN, today=TODAY)
    assert l.established_year is None


# --- evidence ----------------------------------------------------------------------

@pytest.mark.parametrize("quote", [
    "Established: 2012", "Years established: 2012", "Est. 2012", "Founded in 2012 by two brothers",
    # a year in a longer quote, with a comma, full stop or bracket right after it (P72)
    "Since 2012, JC Sales has been the wholesaler of choice for retailers",
    "Founded in 2012. Family owned.", "Family owned (since 2012), growing", "Est. 2012; 14 staff",
])
def test_year_found_in_quote(quote):
    assert check_quotes({"established_year": "2012"}, {"established_year": quote}) == []


@pytest.mark.parametrize("value,quote", [
    ("2012", "Model X2012 van included"),
    ("2012", "Established 02012"),
    ("2012", "Established 2013"),
    ("2012", "Serving the area for 14 years"),
    ("2012", "Cash flow $2,012 a month"),
    ("2012", "Seller finances 2012%"),
    ("2012", "Since 2013, JC Sales has been the wholesaler of choice"),  # other year, comma after it
    ("2012", "Cash flow $2,012, paid monthly"),                          # an amount, not a year
    ("2012", "Sales rose to 2,012, a record"),                           # a bigger number
    ("2012", "Since 2012,500 customers have signed up"),                 # digits glued after the comma
    ("2012", ""),
])
def test_year_not_in_quote_is_refused(value, quote):
    problems = check_quotes({"established_year": value}, {"established_year": quote})
    assert len(problems) == 1 and "established_year" in problems[0]


def test_p72_exact_quote_from_the_wholesaler_listing():
    quote = "Since 1993, JC Sales has been the wholesaler of choice for retailers"
    assert check_quotes({"established_year": "1993"}, {"established_year": quote}) == []


def test_known_limit_year_in_a_clause_about_money_is_accepted():
    # documented in evidence.py: the quote is shown in the memo so a person can check it
    quote = "Revenue in 2012: $400k"
    assert check_quotes({"established_year": "2012"}, {"established_year": quote}) == []


def test_text_that_is_not_a_year_is_left_to_ingest():
    assert check_quotes({"established_year": "about 2012"}, {"established_year": "Established 2012"}) == []
    assert check_quotes({"established_year": "02012"}, {"established_year": "Established 02012"}) == []


# --- actions / connector / reader --------------------------------------------------

FIELDS_IN = {"name": "Harbor Pest Control", "asking_price": "$1.1M", "revenue": "2.4 million",
             "sde": "380k", "industry": "pest control", "reason_for_sale": "Retiring",
             "established_year": "2012"}
QUOTES_IN = {"asking_price": "Asking Price: $1,100,000", "revenue": "Gross Revenue: $2.4 million",
             "sde": "Cash Flow (SDE): $380K", "established_year": "Established: 2012"}


def test_add_listing_derives_years_with_the_actions_clock():
    a = Actions(MemoryStore(), DEFAULT, today=lambda: TODAY)
    a.add_listing(FIELDS_IN, QUOTES_IN)
    [r] = a.results()
    assert r.listing.years_in_business == 14
    assert r.listing.quotes["established_year"] == "Established: 2012"
    assert not any(i.field == "years_in_business" for i in r.listing.issues)
    assert not any("years_in_business" in f for f in r.flags)


def test_add_listing_refuses_year_without_quote():
    a = Actions(MemoryStore(), DEFAULT, today=lambda: TODAY)
    quotes = {k: v for k, v in QUOTES_IN.items() if k != "established_year"}
    with pytest.raises(ActionError, match="established_year"):
        a.add_listing(FIELDS_IN, quotes)


def test_connector_tool_takes_the_year(tmp_path):
    pytest.importorskip("mcp")
    from equanta.connector import INSTRUCTIONS, build_server
    server = build_server(ROOT / "config.toml", tmp_path / "eq")
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    add_tool = tools["add_listing"]
    assert "established_year" in add_tool.input_schema["properties"]
    assert "established_year" in add_tool.description and "exactly" in add_tool.description
    assert "established_year" in tools["clear_listing_fields"].description
    assert "Equanta does the maths" in INSTRUCTIONS
    args = {**FIELDS_IN, "quotes": QUOTES_IN, "source_url": "https://example.com/l/1"}
    result = asyncio.run(server.call_tool("add_listing", args))
    assert not result.is_error
    assert "Saved as portfolio ID 1" in result.content[0].text


def test_reader_asks_for_the_year():
    from equanta.web.reader import SCHEMA, SYSTEM
    assert "established_year" in SCHEMA["properties"]["fields"]["properties"]
    assert "established_year" in SYSTEM and "exactly" in SYSTEM


# --- memo and pages ----------------------------------------------------------------

def scored(quote=True, **kw):
    data = empty()
    quotes = {"established_year": "Established: 2012"} if quote else {}
    add(data, {**BASE, **kw}, quotes=quotes, today="2026-01-01")
    [l] = to_listings(data, SAN, today=TODAY)
    return score_listing(l, SPEC)


def test_memo_says_where_years_came_from():
    text = render_memo(1, 1, scored(established_year="2012"), SPEC)
    assert "| years_in_business | 14 (from 'Established: 2012') | ok |" in text
    assert "| established_year | 2012 | ok |" in text


def test_memo_without_a_quote_names_the_year():
    text = render_memo(1, 1, scored(quote=False, established_year="2012"), SPEC)
    assert "14 (from established year 2012)" in text


def test_memo_stated_years_have_no_source_note():
    text = render_memo(1, 1, scored(years_in_business="9", established_year="2012"), SPEC)
    assert "| years_in_business | 9 | ok |" in text and "(from" not in text


def test_memo_has_no_established_row_when_blank():
    text = render_memo(1, 1, score_listing(parse(years_in_business="5"), SPEC), SPEC)
    assert "established_year" not in text


def test_memo_shows_a_bad_year():
    text = render_memo(1, 1, score_listing(parse(established_year="2999"), SPEC), SPEC)
    assert '| established_year | "2999" | ⚠ is in the future |' in text


def test_listing_page_shows_source():
    from equanta.web.views import listing as view
    html = view._numbers(scored(established_year="2012"))
    assert "14 (from" in html and "Established: 2012" in html
    assert "8 fields" in html


def test_page_meta_uses_derived_years():
    from equanta.page import _meta
    assert "14 years" in _meta(scored(established_year="2012"))


def test_flag_text_reads_plainly():
    from equanta.web.views.home import friendly
    assert friendly("established_year is in the future") == "established year is in the future"


def test_listing_page_count_leaves_out_the_optional_year():
    from equanta.web.views import listing as view
    html = view._numbers(scored(years_in_business="9", established_year="2999"))
    assert "8 fields</span>" in html  # the optional year is not a counted flag
    assert "flagged" not in html.split("</summary>")[0]
    assert "Not used." in html


def test_listing_page_count_still_counts_real_flags():
    from equanta.web.views import listing as view
    html = view._numbers(scored(years_in_business="lots", established_year="2012"))
    assert "8 fields, 1 flagged" in html
