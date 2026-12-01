"""Outside figures in another currency (B62): Equanta converts them at the published year-average
rate for the figure's year, shows the rate on the chip and labels the figure derived. Every test
here uses the rates in tests/spec_config.toml (SPEC), never the shipped config.toml values:
EUR 2023 1.10 and 2024 1.0824 (USD per EUR), GBP 2024 1.25, CAD 2024 1.25 per USD, AED peg 3.6725 per USD."""

import copy
import csv
import io
import json
from dataclasses import replace

import pytest

from conftest import SPEC
from equanta import portfolio
from equanta.actions import ActionError, Actions
from equanta.config import ConfigError, FxCurrency, FxSettings, parse_config
from equanta.export import ranked_csv
from equanta.importcheck import check_import
from equanta.outside import CURRENCY, _marker_codes, check_outside
from equanta.portfolio import PortfolioError
from equanta.scoring import completeness
from equanta.store import FileStore
from test_outside import CH, TODAY, URL, _data, _html, actions, add, fig, one, refused

EUR = dict(value="33.5M", quote="Revenue €33.5M", currency="EUR", year=2024, as_of="2024")
EUR_USD = 33_500_000 * 1.0824  # 36,260,400
CHIP = "Derived 2024 · Companies House · converted from €33.5M at 1.0824 USD/EUR (Test source 2024 average)"


def eur(**over) -> dict:
    return fig(**{**EUR, **over})


def saved(a: Actions, lid: int, *figures):
    return a.save_outside_figures(lid, list(figures))


# --- config ---

def test_the_test_config_has_its_own_rates_and_the_shipped_file_has_every_source():
    fx = SPEC.outside.fx.currencies
    assert fx["EUR"].rate(2024) == 1.0824 and fx["EUR"].usd_per_unit(1.0824) == 1.0824
    assert fx["CAD"].usd_per_unit(1.25) == pytest.approx(0.8)  # quoted per USD, inverted in code
    assert fx["AED"].peg == 3.6725 and fx["AED"].rate(1999) == 3.6725  # a peg is valid for any year
    assert fx["EUR"].rate(2022) is None
    from conftest import ROOT
    text = (ROOT / "config.toml").read_text(encoding="utf-8")
    block = text[text.index("[fx]"):text.index("# Industries.")]
    assert "Fed G.5A" in block and "federalreserve.gov/releases/g5a/20260105" in block
    assert "federalreserve.gov/releases/g5a/20230109" in block
    assert block.count("peg =") == 3 and "ASSUMPTION: secondary source (QNA" in block and "QCB page unreachable" in block
    assert "ASSUMPTION" not in block[block.index("[fx.rates.AED]"):block.index("[fx.rates.QAR]")]


@pytest.mark.parametrize("edit", [
    lambda d: d["fx"]["rates"]["EUR"].update(quote="sideways"),
    lambda d: d["fx"]["rates"]["EUR"].update(source=""),
    lambda d: d["fx"]["rates"]["EUR"].update({"2024": 0}),
    lambda d: d["fx"]["rates"]["EUR"].update({"2024": -1.2}),
    lambda d: d["fx"]["rates"]["EUR"].update({"2024": True}),
    lambda d: d["fx"]["rates"]["EUR"].update({"2024": float("inf")}),
    lambda d: d["fx"]["rates"]["EUR"].update({"24": 1.1}),
    lambda d: d["fx"]["rates"]["EUR"].update(peg=1.1),  # a peg and year rates together
    lambda d: d["fx"]["rates"].update(USD={"quote": "per_usd", "source": "x", "peg": 1.0}),
    lambda d: d["fx"]["rates"].update(eur={"quote": "per_usd", "source": "x", "peg": 1.0}),
    lambda d: d["fx"]["rates"].update(XYZ={"quote": "per_usd", "source": "x"}),  # no rate at all
    lambda d: d["fx"]["rates"]["AED"].update(peg="3.6"),
    lambda d: d["fx"]["rates"]["AED"].update(source=7),
    lambda d: d["fx"].update(rates={}),
    lambda d: d.update(fx={}),
    lambda d: d.pop("fx"),
])
def test_bad_fx_settings_are_refused(edit):
    data = _data("tests/spec_config.toml")
    edit(data)
    with pytest.raises(ConfigError):
        parse_config(data)


def test_a_peg_may_leave_its_source_blank_but_a_year_average_may_not():
    data = _data("tests/spec_config.toml")
    data["fx"]["rates"]["AED"]["source"] = ""
    assert parse_config(data).outside.fx.currencies["AED"].source == ""
    data["fx"]["rates"]["EUR"]["source"] = ""
    with pytest.raises(ConfigError, match="source"):
        parse_config(data)


# --- conversion math ---

def test_a_euro_figure_is_converted_at_the_years_rate_and_fills_the_blank():
    a = actions()
    lid = add(a)
    saved(a, lid, eur())
    r = one(a)
    assert r.listing.revenue == pytest.approx(EUR_USD)  # full precision in the math
    assert r.listing.revenue == pytest.approx(36_260_400)
    assert not any(i.field == "revenue" for i in r.listing.issues)
    f = r.listing.outside_used["revenue"]
    assert f.converted and f.currency == "EUR" and f.fx_year == "2024" and f.usd == pytest.approx(EUR_USD)


def test_the_year_picks_the_rate():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(year=2023))
    assert one(a).listing.revenue == pytest.approx(33_500_000 * 1.10)


def test_a_rate_quoted_per_dollar_is_inverted():
    a = actions()
    lid = add(a)
    saved(a, lid, fig(value="4M", quote="Revenue C$4M", currency="CAD", year=2024, as_of="2024"))
    assert one(a).listing.revenue == pytest.approx(4_000_000 / 1.25)


def test_a_peg_applies_to_any_year_and_the_chip_says_peg():
    a = actions()
    lid = add(a)
    saved(a, lid, fig(value="120m", quote="Revenue AED 120m", currency="AED", year="2019", as_of="2019"))
    r = one(a)
    assert r.listing.revenue == pytest.approx(120_000_000 / 3.6725)
    chip = r.listing.outside_used["revenue"].chip
    assert chip.endswith("converted from AED 120m at 3.6725 AED/USD (AED peg (Test peg bank))")


def test_each_amount_field_converts():
    a = actions()
    lid = add(a, sde="", asking_price="")
    saved(a, lid, fig("sde", "£0.2M", "reported", "SDE £0.2M", currency="GBP", year=2024, as_of="2024"),
          fig("asking_price", "£0.5M", "reported", "Asking £0.5M", currency="GBP", year=2024, as_of="2024",
              url=CH + "/p"))
    r = one(a)
    assert r.listing.sde == pytest.approx(200_000 * 1.25)
    assert r.listing.asking_price == pytest.approx(500_000 * 1.25)


def test_the_converted_amount_goes_through_the_same_sanity_checks():
    a = actions()
    lid = add(a)  # price 600,000: a revenue of about 108,000 dollars puts price over 3x revenue
    saved(a, lid, eur(value="0.1M", quote="Revenue €0.1M"))
    r = one(a)
    assert r.listing.revenue == pytest.approx(108_240)
    assert any("revenue" in f.lower() and "price" in f.lower() for f in r.flags), r.flags


# --- the kind ---

def test_a_converted_reported_figure_is_derived_and_weighed_like_one():
    a = actions()
    lid = add(a)
    saved(a, lid, eur())
    f = one(a).listing.outside_used["revenue"]
    assert f.kind == "derived" and f.eff_kind == "derived"
    b = actions()
    bid = add(b)
    saved(b, bid, fig(value="$36,260,400", kind="derived", quote="Turnover: $36,260,400",
                      note="reported turnover 36,260,400", as_of="2024"))
    assert completeness(one(a).listing, SPEC.outside) == completeness(one(b).listing, SPEC.outside)
    assert one(a).total == pytest.approx(one(b).total)  # no new scoring behaviour


def test_a_converted_estimate_stays_an_estimate_and_still_caps():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(kind="estimate", title="ZoomInfo", url="https://www.zoominfo.com/c/x"))
    r = one(a)
    assert r.listing.outside_used["revenue"].kind == "estimate"
    assert r.capped or r.full_capped


def test_an_old_converted_figure_counts_one_kind_lower():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(as_of="2020", year=2023))
    f = one(a).listing.outside_used["revenue"]
    assert f.stale and f.kind == "derived" and f.eff_kind == "estimate"


def test_a_converted_asking_price_may_come_from_a_reported_source_but_an_estimate_is_still_refused():
    a = actions()
    lid = add(a, asking_price="")
    saved(a, lid, fig("asking_price", "£0.5M", "reported", "Asking £0.5M", currency="GBP", year=2024, as_of="2024"))
    assert one(a).listing.outside_used["asking_price"].kind == "derived"
    refused(a, lid, fig("asking_price", "£0.5M", "estimate", "Asking £0.5M", currency="GBP", year=2024,
                        as_of="2024", url=CH + "/e"), "accepts only reported")


# --- what is saved: raw, converted on read ---

def test_the_store_keeps_the_original_amount_currency_and_year_never_the_dollars():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(value="€33.5M"))  # a marker on the value is cleaned off
    f = a.store.read()["listings"][0]["outside"][0]
    assert f["value"] == "33.5M" and f["currency"] == "EUR" and f["year"] == "2024"
    assert f["kind"] == "reported"  # as the source states it; the derived label is applied on read
    assert "36" not in json.dumps(f).replace("33.5M", "")
    assert a.store.read()["listings"][0]["fields"]["revenue"] == ""


def test_a_changed_rate_in_config_changes_the_next_read():
    a = actions()
    lid = add(a)
    saved(a, lid, eur())
    new = replace(SPEC, outside=replace(SPEC.outside, fx=FxSettings({
        "EUR": FxCurrency("usd_per_unit", "Other", {2024: 2.0})})))
    assert Actions(a.store, new, today=lambda: TODAY).results()[0].listing.revenue == pytest.approx(67_000_000)


def test_a_saved_rate_that_config_no_longer_has_is_unreadable_and_says_why():
    a = actions()
    lid = add(a)
    saved(a, lid, eur())
    bare = replace(SPEC, outside=replace(SPEC.outside, fx=FxSettings({
        "GBP": FxCurrency("usd_per_unit", "Test source", {2024: 1.25})})))
    b = Actions(a.store, bare, today=lambda: TODAY)
    r = b.results()[0]
    assert r.listing.revenue is None and not r.listing.outside_used
    f = r.listing.outside[0]
    assert f.unreadable and "no EUR exchange rate" in f.fx_problem
    memo = b.get_memo(lid)
    assert "Can't be read" in memo and "no EUR exchange rate" in memo
    other_years = replace(bare, outside=replace(bare.outside, fx=FxSettings({
        "EUR": FxCurrency("usd_per_unit", "Test source", {2023: 1.1})})))
    f = Actions(a.store, other_years, today=lambda: TODAY).results()[0].listing.outside[0]
    assert f.unreadable and "no EUR exchange rate for 2024" in f.fx_problem and "2023" in f.fx_problem


def test_figures_saved_before_currencies_existed_load_as_dollars():
    old = {"field": "revenue", "value": "$1,500,000", "kind": "reported", "quote": "Turnover: $1,500,000",
           "source_url": CH, "source_title": "Companies House", "as_of": "2025", "added": TODAY}
    check_outside([old])
    a = actions()
    lid = add(a)
    with a.store.change() as data:
        data["listings"][0]["outside"] = [old]
    f = one(a).listing.outside_used["revenue"]
    assert not f.converted and f.kind == "reported" and one(a).listing.revenue == 1_500_000
    assert f.chip == "Reported 2025 · Companies House" and f.fx_note == "" and f.shown_value == "$1,500,000"


@pytest.mark.parametrize("bad", [
    dict(currency="EUR"), dict(year="2024"), dict(currency="usd", year="2024"), dict(currency="EURO", year="2024"),
    dict(currency="EUR", year=2024), dict(currency="EUR", year="24"), dict(currency="EUR", year=None),
    dict(currency="EUR", year="2024", field="years_in_business"),
])
def test_saved_currency_shape_is_checked_on_load(bad):
    f = {"field": "revenue", "value": "33.5M", "kind": "reported", "quote": "Revenue €33.5M",
         "source_url": CH, "source_title": "x", "as_of": "2024", "added": TODAY}
    check_outside([{**f, "currency": "EUR", "year": "2024"}])  # the good shape
    with pytest.raises(PortfolioError):
        check_outside([{**f, **bad}])


# --- the refusals ---

def test_the_marker_and_the_code_must_agree():
    a = actions()
    lid = add(a)
    refused(a, lid, eur(quote="Revenue £33.5M"), 'quote shows "£" but the currency is EUR')
    refused(a, lid, eur(quote="Revenue EUR 33.5M and GBP 10M"), "but the currency is EUR")
    refused(a, lid, eur(currency="GBP", quote="Revenue €33.5M", year=2024), 'shows "€" but the currency is GBP')
    refused(a, lid, eur(quote="Revenue 33.5M kr"), 'but the currency is EUR')
    refused(a, lid, eur(value="£33.5M", quote="Revenue £33.5M"), "but the currency is EUR")


def test_the_marker_may_be_any_form_of_the_stated_currency():
    for i, (quote, value) in enumerate([("Revenue €33.5M", "33.5M"), ("Revenue EUR 33.5M", "33.5M"),
                                         ("Revenue 33.5M euros", "33.5M"), ("Revenue 33.5M€", "33.5M"),
                                         ("Revenue 33.5M, no marker", "33.5M"), ("Revenue €33.5M", "€33.5M")]):
        a = actions()
        lid = add(a)
        saved(a, lid, eur(quote=quote, value=value, url=CH + f"/{i}"))
        assert one(a).listing.revenue == pytest.approx(EUR_USD), quote


def test_a_shared_marker_is_accepted_for_any_currency_it_can_mean():
    a = actions()
    lid = add(a)
    # "Dhs" is dirhams: AED here (MAD is another dirham, but the config has no MAD rate)
    saved(a, lid, fig(value="120m", quote="Revenue Dhs 120m", currency="AED", year=2024, as_of="2024"))
    refused(a, lid, fig(value="45", quote="Revenue 45 kr", currency="AED", year=2024, as_of="2024", url=CH + "/k"),
            'shows "kr" but the currency is AED')


def test_a_currency_with_no_rate_is_refused_and_named():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value="40M", quote="Revenue ₹40M", currency="INR", year=2024), "no INR exchange rate")
    refused(a, lid, fig(value="40M", quote="Revenue 40M", currency="SEK", year=2024), "Supported: AED, CAD, EUR, GBP")


def test_a_year_with_no_rate_is_refused_and_says_which_years_exist():
    a = actions()
    lid = add(a)
    refused(a, lid, eur(year=2022), "no EUR exchange rate for 2022.*Years it has: 2023, 2024")
    refused(a, lid, eur(year=2031), "no EUR exchange rate for 2031")


def test_a_missing_or_bad_year_is_refused():
    a = actions()
    lid = add(a)
    figure = eur()
    del figure["year"]
    refused(a, lid, figure, "needs a year")
    refused(a, lid, eur(year=""), "needs a year")
    refused(a, lid, eur(year=None), "needs a year")
    refused(a, lid, eur(year="24"), "four digits")
    refused(a, lid, eur(year="twenty"), "four digits")
    refused(a, lid, eur(year=True), "four-digit year")
    refused(a, lid, eur(year=[2024]), "four-digit year")


def test_a_year_without_a_currency_and_a_bad_code_are_refused():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(year=2024), "this one is in US dollars")
    refused(a, lid, fig(currency="USD", year=2024), "this one is in US dollars")
    refused(a, lid, eur(currency="EURO"), "three-letter code")
    refused(a, lid, eur(currency="12"), "three-letter code")
    refused(a, lid, eur(currency=5), "must be text")


def test_a_currency_only_applies_to_amounts():
    a = actions()
    lid = add(a, years_in_business="")
    refused(a, lid, fig("years_in_business", "12", quote="12 years", currency="EUR", year=2024),
            "currency applies only to")


def test_a_us_dollar_figure_with_or_without_the_code_behaves_as_before():
    a = actions()
    lid = add(a)
    saved(a, lid, fig(currency="USD"))
    f = a.store.read()["listings"][0]["outside"][0]
    assert "currency" not in f and "year" not in f
    assert one(a).listing.revenue == 1_500_000
    assert one(a).listing.outside_used["revenue"].chip == "Reported 2025 · Companies House"


def test_a_derived_note_with_a_marker_for_the_stated_currency_passes_and_the_rest_do_not():
    a = actions()
    lid = add(a, sde="")
    saved(a, lid, fig("sde", "3.35M", "derived", "Revenue €33.5M, reported margin 10%",
                      note="33.5M x 10% = 3.35M", currency="EUR", year=2024, as_of="2024"))
    assert one(a).listing.sde == pytest.approx(3_350_000 * 1.0824)


def test_the_quote_must_still_hold_the_amount_as_stated():
    a = actions()
    lid = add(a)
    refused(a, lid, eur(value="36.2M"), "does not appear in the quote")  # a converted number is refused
    refused(a, lid, eur(value="33.5M", quote="Revenue €30M"), "does not appear in the quote")


@pytest.mark.parametrize("text,codes", [
    ("€33M", {"EUR"}), ("EUR 33M", {"EUR"}), ("33 euros", {"EUR"}), ("£2M", {"GBP"}), ("¥5M", {"JPY", "CNY"}),
    ("₹40M", {"INR"}), ("CHF 12m", {"CHF"}), ("C$4M", {"CAD"}), ("A$4M", {"AUD"}), ("NZ$4M", {"NZD"}),
    ("R$4M", {"BRL"}), ("Rs 2M", {"INR", "PKR", "LKR", "NPR"}), ("45 kr", {"SEK", "NOK", "DKK", "ISK"}),
    ("9m zł", {"PLN"}), ("Rp 900m", {"IDR"}), ("RM2M", {"MYR"}), ("Dhs 12m", {"AED", "MAD"}), ("SR 8m", {"SAR"}),
    ("QR 8m", {"QAR"}), ("KD 3m", {"KWD"}), ("BD 3m", {"BHD"}), ("Fr. 12m", {"CHF", "XAF", "XOF"}),
    ("R2.1m", {"ZAR"}), ("5M GBP", {"GBP"}), ("2 pounds sterling", {"GBP"}), ("5 yuan", {"CNY"}),
    ("3 dirhams", {"AED", "MAD"}), ("3 riyals", {"SAR", "QAR", "OMR", "YER"}), ("5 yen", {"JPY"}),
])
def test_every_marker_the_text_check_can_find_means_known_currencies(text, codes):
    found = [_marker_codes(m) for m in CURRENCY.finditer(text)]
    assert found == [frozenset(codes)]


# --- display ---

def _with_converted():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(url=CH))
    return a, lid


def test_the_chip_says_what_was_converted_at_what_rate_and_from_where():
    a, _ = _with_converted()
    f = one(a).listing.outside_used["revenue"]
    assert f.chip == CHIP
    assert f.fx_note == "converted from €33.5M at 1.0824 USD/EUR (Test source 2024 average)"
    assert f.shown_value == "$36,260,400"
    assert f.short_chip(40) == "Derived 2024 · Companies House · from €33.5M"  # the portfolio row chip
    # a currency without a symbol shows its code
    b = actions()
    bid = add(b)
    saved(b, bid, fig(value="4M", quote="Revenue C$4M", currency="CAD", year=2024, as_of="2024"))
    assert "converted from CAD 4M at 1.25 CAD/USD (Test source 2024 average)" in one(b).listing.outside[0].chip


def test_the_save_message_shows_the_chip():
    a = actions()
    lid = add(a)
    text = saved(a, lid, eur())
    assert f"Filled a blank: Revenue ({CHIP})" in text


def test_the_memo_shows_the_conversion_and_the_exact_disclaimer():
    from equanta.report import DISCLAIMER
    a, lid = _with_converted()
    memo = a.get_memo(lid)
    assert "## Outside figures" in memo and DISCLAIMER in memo
    assert f"**Revenue: $36,260,400** · {CHIP}" in memo
    assert "Converted by Equanta, not by the source: converted from €33.5M at 1.0824 USD/EUR (Test source 2024 average). Counted as derived." in memo
    assert f"◇ outside: {CHIP}" in memo  # the inputs table
    assert 'Quote: "Revenue €33.5M"' in memo
    assert "counted as derived" in memo and "weight 75%" in memo


def test_the_listing_page_and_portfolio_page_show_the_chip():
    a, _ = _with_converted()
    page, port = _html(a, "Harbor HVAC")
    assert e_(CHIP) in page and "$36,260,400" in page
    assert "Converted by Equanta, not by the source" in page
    assert "converted from €33.5M" in port and "Derived 2024 · Companies House · from €33.5M" in port
    assert e_("at 1.0824 USD/EUR") in port  # the hover title carries the whole chip


def e_(text: str) -> str:
    from equanta.web.views.common import e
    return e(text)


def test_the_standalone_page_shows_the_conversion():
    from equanta.page import render_page
    a, _ = _with_converted()
    html = render_page(a.results(), SPEC, today=TODAY)
    assert e_(CHIP) in html and "Converted by Equanta, not by the source" in html and "$36,260,400" in html


def test_a_hostile_marker_or_title_is_escaped_with_a_conversion():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(title='<script>alert(1)</script> "q"'))
    page, port = _html(a, "Harbor HVAC")
    assert "<script>alert(1)" not in page and "<script>alert(1)" not in port


def test_the_csv_figures_from_column_has_the_conversion():
    a, _ = _with_converted()
    row = next(csv.DictReader(io.StringIO(ranked_csv(a.results(), SPEC))))
    assert row["figures_from"] == f"revenue: {CHIP}"


# --- round trips ---

def test_a_converted_figure_round_trips_through_the_file_store(tmp_path):
    a = Actions(FileStore(tmp_path), SPEC, today=lambda: TODAY)
    lid = add(a)
    saved(a, lid, eur())
    raw = json.loads((tmp_path / "portfolio.json").read_text())["listings"][0]["outside"][0]
    assert (raw["value"], raw["currency"], raw["year"]) == ("33.5M", "EUR", "2024")
    again = Actions(FileStore(tmp_path), SPEC, today=lambda: TODAY)
    assert again.results()[0].listing.outside_used["revenue"].chip == CHIP
    portfolio.load(tmp_path / "portfolio.json")  # the saved shape passes the load check


def test_a_hand_edit_that_breaks_the_saved_currency_is_refused_on_load(tmp_path):
    a = Actions(FileStore(tmp_path), SPEC, today=lambda: TODAY)
    lid = add(a)
    saved(a, lid, eur())
    path = tmp_path / "portfolio.json"
    doc = json.loads(path.read_text())
    doc["listings"][0]["outside"][0]["currency"] = "euro!"
    path.write_text(json.dumps(doc))
    with pytest.raises(PortfolioError):
        portfolio.load(path)


def test_an_uploaded_portfolio_keeps_a_converted_figure_and_refuses_one_with_no_rate():
    a = actions()
    lid = add(a)
    saved(a, lid, eur())
    doc = a.store.read()
    assert check_import(portfolio.validate(copy.deepcopy(doc)), SPEC) == doc
    doc["listings"][0]["outside"][0]["year"] = "2019"  # the test config has no EUR rate for 2019
    with pytest.raises(PortfolioError):
        check_import(portfolio.validate(doc), SPEC)


def test_the_api_converts_and_refuses_with_the_same_messages():
    from test_web_api import LISTING_FIELDS, QUOTES as API_QUOTES, URL as API_URL, World
    w = World()
    fields = {**LISTING_FIELDS, "revenue": ""}
    quotes = {k: v for k, v in API_QUOTES.items() if k != "revenue"}
    _, body, _ = w.post("/api/listings", {"fields": fields, "quotes": quotes, "source_url": API_URL})
    lid = body["id"]
    status, body, _ = w.post(f"/api/listings/{lid}/outside", {"figures": [eur()]})
    assert status == 200 and "converted from €33.5M at " in body["message"] and "Derived 2024" in body["message"]
    _, one_listing, _ = w.get(f"/api/listings/{lid}")
    assert "converted from €33.5M" in one_listing["memo"]
    stored = w.stores["alice"].read()["listings"][0]["outside"][0]
    assert (stored["value"], stored["currency"], stored["year"]) == ("33.5M", "EUR", "2024")
    assert w.stores["bob"].read()["listings"] == []
    status, body, _ = w.post(f"/api/listings/{lid}/outside", {"figures": [eur(year=1999, url=CH + "/x")]})
    assert status == 400 and "no EUR exchange rate for 1999" in body["error"]
    status, body, _ = w.post(f"/api/listings/{lid}/outside", {"figures": [eur(quote="Revenue £33.5M", url=CH + "/y")]})
    assert status == 400 and "but the currency is EUR" in body["error"]


def test_the_connector_tool_takes_currency_and_year(tmp_path):
    import asyncio
    pytest.importorskip("mcp")
    from conftest import ROOT
    from equanta.connector import build_server

    server = build_server(ROOT / "config.toml", tmp_path / "equanta")
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    text = tools["save_outside_figures"].description
    assert "currency" in text and "year" in text and "Never convert it yourself" in text
    schema = json.dumps(tools["save_outside_figures"].input_schema)
    assert "figures" in schema
