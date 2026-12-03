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
from equanta.store import FileStore, MemoryStore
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
    assert fx["EUR"].rate(2021) is None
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
    saved(a, lid, eur(year=2023, as_of="2024-03-31"))  # a fiscal year that ended in March 2024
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
    saved(a, lid, eur(as_of="2022", year=2022))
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
        "EUR": FxCurrency("usd_per_unit", "Other", {2024: 2.0})}, 6)))
    assert Actions(a.store, new, today=lambda: TODAY).results()[0].listing.revenue == pytest.approx(67_000_000)


def test_a_saved_rate_that_config_no_longer_has_is_unreadable_and_says_why():
    a = actions()
    lid = add(a)
    saved(a, lid, eur())
    bare = replace(SPEC, outside=replace(SPEC.outside, fx=FxSettings({
        "GBP": FxCurrency("usd_per_unit", "Test source", {2024: 1.25})}, 6)))
    b = Actions(a.store, bare, today=lambda: TODAY)
    r = b.results()[0]
    assert r.listing.revenue is None and not r.listing.outside_used
    f = r.listing.outside[0]
    assert f.unreadable and "no EUR exchange rate" in f.fx_problem
    memo = b.get_memo(lid)
    assert "Can't be read" in memo and "no EUR exchange rate" in memo
    other_years = replace(bare, outside=replace(bare.outside, fx=FxSettings({
        "EUR": FxCurrency("usd_per_unit", "Test source", {2023: 1.1})}, 6)))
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
                                         ("Revenue €33.5M", "€33.5M")]):
        a = actions()
        lid = add(a)
        saved(a, lid, eur(quote=quote, value=value, url=CH + f"/{i}"))
        assert one(a).listing.revenue == pytest.approx(EUR_USD), quote


def test_a_shared_marker_is_accepted_for_any_currency_it_can_mean():
    a = actions()
    lid = add(a)
    # "Dhs" is dirhams: AED here (MAD is another dirham, but the config has no MAD rate)
    refused(a, lid, fig(value="120m", quote="Revenue Dhs 120m", currency="AED", year=2024, as_of="2024"),
            "AED or its full name")  # P70: "Dhs" alone does not name AED
    saved(a, lid, fig(value="120m", quote="Revenue Dhs 120m (UAE dirhams)", currency="AED", year=2024, as_of="2024"))
    refused(a, lid, fig(value="45", quote="Revenue 45 kr", currency="AED", year=2024, as_of="2024", url=CH + "/k"),
            'shows "kr" but the currency is AED')


def test_a_currency_with_no_rate_is_refused_and_named():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value="40M", quote="Revenue ₹40M", currency="INR", year=2024, as_of="2024"),
            "no INR exchange rate")
    refused(a, lid, fig(value="40M", quote="Revenue 40M", currency="SEK", year=2024, as_of="2024"), "Supported: AED, CAD, EUR, GBP, QAR")


def test_a_year_with_no_rate_is_refused_and_says_which_years_exist():
    a = actions()
    lid = add(a)
    refused(a, lid, eur(year=2021, as_of="2021"), "no EUR exchange rate for 2021.*Years it has: 2022, 2023, 2024")
    refused(a, lid, eur(year=2020, as_of="2021-03-31"), "no EUR exchange rate for 2020")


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
    doc["listings"][0]["outside"][0]["year"] = "2019"  # not the as_of year or the one before it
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
    status, body, _ = w.post(f"/api/listings/{lid}/outside", {"figures": [eur(year=2018, as_of="2018", url=CH + "/x")]})
    assert status == 400 and "no EUR exchange rate for 2018" in body["error"]  # no rate in any config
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


# --- review fixes: dollar markers, foreign formats, counted kind, year vs as_of, precision, rate text ---

def cur(code, value, quote, year=2024, as_of="2024", **kw) -> dict:
    return fig(value=value, quote=quote, currency=code, year=year, as_of=as_of, **kw)


@pytest.mark.parametrize("code", ["EUR", "JPY", "GBP", "AED"])  # JPY has no rate: the marker is caught first
@pytest.mark.parametrize("quote", ["Revenue $33.5M", "Revenue US$33.5M", "Revenue USD 33.5M"])
def test_a_dollar_amount_in_the_quote_is_refused_for_a_figure_in_another_currency(code, quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur(code, "33.5M", quote), f'but the currency is {code}')


def test_a_dollar_sign_on_the_value_or_in_the_note_is_refused_too():
    a = actions()
    lid = add(a)
    refused(a, lid, cur("EUR", "$33.5M", "Revenue 33.5M"), 'shows "\\$" but the currency is EUR')
    refused(a, lid, cur("EUR", "33.5M", "Revenue €33.5M", kind="derived", note="€33.5M, i.e. $36M"),
            'but the currency is EUR')


def test_a_bare_dollar_sign_needs_the_dollar_currency_named_and_us_dollar_marks_are_refused():
    a = actions()
    lid = add(a)
    refused(a, lid, cur("CAD", "$4M", "Revenue $4M"), 'only "\\$".*can also mean USD')  # could be US dollars
    saved(a, lid, cur("CAD", "$4M", "Revenue CAD $4M"))  # a bare $ with the code named is Canadian dollars
    assert one(a).listing.revenue == pytest.approx(4_000_000 / 1.25)
    assert a.store.read()["listings"][0]["outside"][0]["value"] == "4M"  # the $ is cleaned off
    refused(a, lid, cur("CAD", "4M", "Revenue US$4M", url=CH + "/u"), 'shows "US\\$" but the currency is CAD')
    refused(a, lid, cur("CAD", "4M", "Revenue USD 4M", url=CH + "/v"), 'shows "USD" but the currency is CAD')


def test_dollar_figures_with_no_currency_are_untouched_by_the_dollar_check():
    a = actions()
    lid = add(a)
    saved(a, lid, fig(value="$1.5M", quote="Revenue US$1.5M"))
    assert one(a).listing.revenue == 1_500_000


@pytest.mark.parametrize("code,value,quote", [
    ("EUR", "33,5M", "Revenue €33,5M"),
    ("EUR", "1,50", "Revenue 1,50 EUR"),
    ("EUR", "1,234,56", "Revenue €1,234,56"),
    ("EUR", "2,5", "Revenue 2,5 Mrd. €"),
    ("EUR", "33.5M", "Revenue €33.5M, up 3,5% on last year"),  # any such number in the text is refused
])
def test_a_comma_that_is_not_a_thousands_separator_is_refused_for_another_currency(code, value, quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur(code, value, quote), "not a thousands separator.*own digits with k, M or B")


@pytest.mark.parametrize("code,value,quote", [
    ("INR", "4", "Revenue Rs 4 crore"), ("INR", "4", "Revenue Rs 4 cr"), ("INR", "2", "Revenue Rs 2 lakh"),
    ("INR", "2", "Revenue Rs 2 lac"), ("EUR", "5", "Revenue 5 Mio €"), ("EUR", "5", "Revenue 5 Mio. EUR"),
    ("EUR", "2.5", "Revenue 2.5 Mrd. €"), ("EUR", "2.5", "Revenue 2.5 Mrd EUR"), ("EUR", "5", "Revenue 5 Mn EUR"),
    ("EUR", "3", "Revenue 3 bn EUR"), ("GBP", "3", "Revenue £3 bn"), ("EUR", "3", "Revenue 3 Mln EUR"),
    ("SEK", "120", "Revenue 120 MSEK"), ("SEK", "500", "Revenue TSEK 500"), ("EUR", "500", "Revenue 500 TEUR"),
    ("EUR", "33", "Revenue 33 MEUR"), ("EUR", "5", "Revenue 5 kEUR"), ("EUR", "5", "Revenue 5 Millionen EUR"),
    ("EUR", "5", "Revenue 5 millones de euros"),
])
def test_a_scale_equanta_does_not_read_is_refused_for_another_currency(code, value, quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur(code, value, quote), "cannot read the scale.*own digits with k, M or B")


def test_the_format_help_says_what_to_write_and_never_guesses():
    a = actions()
    lid = add(a)
    with pytest.raises(ActionError) as err:
        a.save_outside_figures(lid, [cur("EUR", "33,5M", "Revenue €33,5M")])
    assert "e.g. 33.5M" in str(err.value) and "never guesses a conversion" in str(err.value)
    assert not a.store.read()["listings"][0].get("outside")


@pytest.mark.parametrize("quote,value", [
    ("Revenue €33.5M", "33.5M"), ("Revenue €1,500,000", "1,500,000"), ("Revenue 33.5 million euros", "33.5 million"),
    ("Revenue EUR 2,000k", "2,000k"), ("Revenue €2B", "2B"), ("Revenue 5 million EUR in the Mall", "5 million"),
])
def test_plain_digits_with_k_m_or_b_and_thousands_commas_still_convert(quote, value):
    a = actions()
    lid = add(a)
    saved(a, lid, cur("EUR", value, quote))
    assert one(a).listing.revenue is not None


def test_the_format_checks_apply_only_to_figures_in_another_currency():
    a = actions()
    lid = add(a)
    # US dollar figures behave as before: no scale-word or comma refusal, the amount check decides
    refused(a, lid, fig(value="2.5", quote="Revenue $2,5 Mrd"), "does not appear in the quote|not a value")


def test_a_converted_estimate_benchmark_or_old_figure_says_what_it_really_counts_as():
    from equanta.page import render_page
    cases = [
        (dict(kind="reported"), "Counted as derived."),
        (dict(kind="estimate", title="ZoomInfo"), "Counted as estimate."),
        (dict(kind="benchmark", title="Trade body"), "Counted as benchmark."),
        (dict(kind="reported", as_of="2022", year=2022), "Counted as estimate because it is an old figure."),
        (dict(kind="estimate", as_of="2022", year=2022, title="ZoomInfo"),
         "Counted as benchmark because it is an old figure."),
    ]
    for over, sentence in cases:
        a = actions()
        lid = add(a)
        saved(a, lid, eur(url=CH, **over))
        page, _ = _html(a, "Harbor HVAC")
        wrong = "Counted as derived." if sentence != "Counted as derived." else "Counted as estimate."
        for where, text in (("memo", a.get_memo(lid)), ("listing page", page),
                            ("standalone page", render_page(a.results(), SPEC, today=TODAY))):
            assert sentence in text, (where, over)
            assert wrong not in text, (where, over)


@pytest.mark.parametrize("year,as_of,ok", [
    (2024, "2024", True), (2024, "2024-03-31", True), (2024, "2024-09-30", True), (2024, "2024-12-31", True),
    (2023, "2024-01-01", True), (2023, "2024-03-31", True), (2023, "2024-06-30", True),  # a fiscal year end
    (2023, "2024", False), (2023, "2024-07-01", False), (2023, "2024-09-30", False), (2023, "2024-12-31", False),
    (2022, "2024", False), (2025, "2024", False), (2022, "2024-03-31", False), (2025, "2024-03-31", False),
])
def test_the_year_is_the_as_of_year_or_the_year_before_only_for_a_date_in_the_first_half(year, as_of, ok):
    a = actions()
    lid = add(a)
    figure = cur("EUR", "33.5M", "Revenue €33.5M", year=year, as_of=as_of)
    if ok:
        saved(a, lid, figure)
    else:
        refused(a, lid, figure, f"year {year} does not fit as_of {as_of}.*must be 2024")


def test_the_refusal_says_when_the_year_before_would_have_been_fine():
    a = actions()
    lid = add(a)
    refused(a, lid, cur("EUR", "33.5M", "Revenue €33.5M", year=2023), "year before is accepted only when as_of is a "
                                                                      "full date \\(YYYY-MM-DD\\) in month 1 to 6")
    refused(a, lid, cur("EUR", "33.5M", "Revenue €33.5M", year=2022, as_of="2024-03-31", url=CH + "/b"),
            "must be 2024 or 2023 \\(a fiscal year that ended early in 2024\\)")


def test_the_month_limit_comes_from_config():
    a = Actions(MemoryStore(), replace(SPEC, outside=replace(SPEC.outside, fx=replace(
        SPEC.outside.fx, prior_year_until_month=9))), today=lambda: TODAY)
    lid = add(a)
    saved(a, lid, cur("EUR", "33.5M", "Revenue €33.5M", year=2023, as_of="2024-09-30"))
    refused(a, lid, cur("EUR", "33.5M", "Revenue €33.5M", year=2023, as_of="2024-10-01", url=CH + "/m"),
            "month 1 to 9")


@pytest.mark.parametrize("bad", [0, 13, -1, 6.5, "6", True, None])
def test_the_month_limit_must_be_a_month_number(bad):
    data = _data("tests/spec_config.toml")
    if bad is None:
        del data["fx"]["prior_year_until_month"]
    else:
        data["fx"]["prior_year_until_month"] = bad
    with pytest.raises(ConfigError, match="prior_year_until_month"):
        parse_config(data)


def test_the_shipped_config_marks_its_month_limit_as_an_assumption():
    from conftest import ROOT
    text = (ROOT / "config.toml").read_text(encoding="utf-8")
    line = next(l for l in text.splitlines() if l.startswith("prior_year_until_month"))
    assert "ASSUMPTION" in line


def test_a_peg_obeys_the_same_year_rule_and_must_be_a_real_year():
    a = actions()
    lid = add(a)
    saved(a, lid, cur("AED", "120m", "Revenue AED 120m", year=2024))  # a peg needs no listed year ...
    saved(a, lid, cur("AED", "120m", "Revenue AED 120m", year=2023, as_of="2024-02-29", url=CH + "/p"))
    refused(a, lid, cur("AED", "120m", "Revenue AED 120m", year=2023, url=CH + "/p2"), "does not fit as_of 2024")
    refused(a, lid, cur("AED", "120m", "Revenue AED 120m", year=2019, url=CH + "/q"), "does not fit as_of 2024")
    refused(a, lid, cur("AED", "120m", "Revenue AED 120m", year=2025, url=CH + "/r"), "does not fit as_of 2024")
    refused(a, lid, cur("AED", "120m", "Revenue AED 120m", year=1799, as_of="1800", url=CH + "/s"), "not before 1800")


def test_the_converted_amount_keeps_full_precision_until_it_is_shown():
    from equanta.ingest import to_number
    a = actions()
    lid = add(a)
    saved(a, lid, eur(value="33.512345M", quote="Revenue €33.512345M"))
    f = one(a).listing.outside_used["revenue"]
    expected = to_number("33.512345M") * 1.0824
    assert f.usd == expected and f.usd_value == repr(expected) and float(f.usd_value) == expected
    assert one(a).listing.revenue == expected  # no 6-decimal rounding before the math
    assert f.shown_value == f"${expected:,.0f}"  # only the display is rounded


def test_a_rate_shows_as_config_writes_it_with_its_trailing_zero():
    a = actions()
    lid = add(a)
    saved(a, lid, eur(year=2023, as_of="2024-03-31"))  # config writes 2023 = 1.10
    assert "at 1.10 USD/EUR" in one(a).listing.outside_used["revenue"].chip


def test_a_shipped_style_rate_with_four_decimals_shows_all_four(tmp_path):
    from conftest import ROOT
    from equanta.config import load_config
    text = (ROOT / "tests" / "spec_config.toml").read_text(encoding="utf-8")
    assert "2024 = 1.0824" in text
    path = tmp_path / "c.toml"
    path.write_text(text.replace("2024 = 1.0824", "2024 = 1.0820"), encoding="utf-8")
    cfg = load_config(path)
    a = actions(cfg)
    lid = add(a)
    saved(a, lid, eur())
    f = one(a).listing.outside_used["revenue"]
    assert "at 1.0820 USD/EUR" in f.chip and f.usd == pytest.approx(33_500_000 * 1.082)


def test_pegs_show_as_written_and_a_peg_with_no_source_says_assumption():
    a = actions()
    lid = add(a)
    saved(a, lid, cur("AED", "120m", "Revenue AED 120m"))
    saved(a, lid, cur("QAR", "9m", "Revenue QR 9m", url=CH + "/q", kind="estimate", title="ZoomInfo"))
    chips = [f.chip for f in one(a).listing.outside]
    assert any("at 3.6725 AED/USD (AED peg (Test peg bank))" in c for c in chips)
    assert any("at 3.64 QAR/USD (QAR peg (assumption))" in c for c in chips)


def test_a_plain_python_number_still_shows_as_python_prints_it():
    from equanta.config import rate_text
    assert rate_text(1.082) == "1.082" and rate_text(4) == "4"


# --- second review: dot thousands, allow-list after the amount, thousands headers ---

@pytest.mark.parametrize("value,quote", [
    ("125.000", "Umsatz 125.000 €"), ("33.500", "Revenue € 33.500"), ("33.500", "Revenue 33.500 EUR"),
    ("1.500.000", "Umsatz 1.500.000 €"), ("33.500M", "Revenue €33.500M"), ("2.125k", "Revenue €2.125k"),
    ("33.500", "Revenue 33.500 euros"),
])
def test_a_dot_followed_by_exactly_three_digits_is_refused_for_another_currency(value, quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur("EUR", value, quote), "dot that may be a thousands separator.*own digits with k, M or B")
    assert not a.store.read()["listings"][0].get("outside")


@pytest.mark.parametrize("value,quote", [
    ("33.5M", "Revenue €33.5M"), ("33.55M", "Revenue €33.55M"), ("1.2345M", "Revenue €1.2345M"),
    ("33.5 million", "Revenue 33.5 million EUR"), ("0.5M", "Revenue €0.5M"), ("125,000", "Revenue €125,000"),
    ("33.0 million", "Revenue 33.0 million euros, 2024"),
])
def test_other_dots_still_read_as_decimal_points(value, quote):
    a = actions()
    lid = add(a)
    saved(a, lid, cur("EUR", value, quote))
    assert one(a).listing.revenue is not None


def test_the_dot_rule_applies_to_us_dollar_figures_too():
    # P69 (2026-12-03): a dollar figure is held to the same strict grammar. "125.000" used to save as 125.
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value="125.000", quote="Revenue 125.000"), "dot that may be a thousands separator")
    saved(a, lid, fig(value="125,000", quote="Revenue 125,000"))
    assert one(a).listing.revenue == 125_000


@pytest.mark.parametrize("code,value,quote", [
    ("EUR", "33.5", "Revenue €33.5 millions d'euros"),
    ("EUR", "33.5", "Revenue 33.5 milioni di euro"),
    ("EUR", "33.5", "Revenue 33.5 miljoen euro"),
    ("EUR", "33.5", "Revenue 33.5 milhões de euros"),
    ("JPY", "50", "売上高 50億円"),
    ("JPY", "50", "売上高 50 億円"),
    ("EUR", "33.5", "Revenue €33.5 Millionen"),
    ("EUR", "33.5", "Revenue €33.5 mil"),
    ("EUR", "33.5", "Revenue €33.5Mio"),
    ("GBP", "2", "Revenue £2 dollars"),
])
def test_only_a_scale_equanta_reads_or_a_currency_may_follow_the_amount(code, value, quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur(code, value, quote), "which Equanta does not read as a scale or a currency|cannot read the scale"
                                            "|a scale or unit Equanta does not read|but the currency is GBP")


def test_the_allow_list_message_says_how_to_requote():
    a = actions()
    lid = add(a)
    with pytest.raises(ActionError) as err:  # a word glued to the amount
        a.save_outside_figures(lid, [cur("EUR", "33.5", "Revenue €33.5Mil")])
    text = str(err.value)
    assert '"33.5" is followed by "Mil"' in text and 'Quote just the amount, e.g. "Revenue €33.5M"' in text
    assert "own digits with k, M or B" in text and "never guesses a conversion" in text
    with pytest.raises(ActionError) as err:  # a word after a space is the strict check's
        a.save_outside_figures(lid, [cur("EUR", "33.5", "Revenue €33.5 millions d'euros")])
    text = str(err.value)
    assert '("millions") outside the amount' in text and 'e.g. "Revenue €33.5M"' in text
    assert "never guesses a conversion" in text


@pytest.mark.parametrize("code,value,quote", [
    ("EUR", "33.5M", "Revenue €33.5M"), ("EUR", "33.5M", "Revenue 33.5M EUR"), ("EUR", "33.5M", "Revenue 33.5M euros"),
    ("EUR", "33.5M", "FY2024 revenue €33.5M"), ("EUR", "33.5 million", "Revenue 33.5 million euros"),
    ("GBP", "33.5 million", "Revenue 33.5 million pounds sterling"), ("GBP", "33.5M", "Revenue 33.5M pounds"),
    ("GBP", "33.5M", "Revenue 33.5M GBP."), ("AED", "120m", "Revenue 120m Dhs AED"), ("QAR", "9m", "Revenue 9m QR"),
    ("EUR", "33.5M", "Revenue €33.5M (2023: €30M)"), ("EUR", "33.5M", "Revenue €33.5M; costs €20M"),
    ("EUR", "33.5M", "Umsatz: 33.5M€"), ("EUR", "33.5 thousand", "Revenue 33.5 thousand euros"),
])
def test_scales_and_currency_words_after_the_amount_still_pass(code, value, quote):
    a = actions()
    lid = add(a)
    saved(a, lid, cur(code, value, quote))
    assert one(a).listing.revenue is not None


def test_a_word_after_a_different_number_in_the_quote_does_not_matter():
    a = actions()
    lid = add(a)
    saved(a, lid, cur("EUR", "33.5M", "Revenue 2024 growth 12 percent, turnover €33.5M"))


@pytest.mark.parametrize("quote", [
    "Revenue £'000: 33,500", "Revenue '000 33,500", "Revenue £’000 33,500", "Revenue 000s 33,500",
    "Revenue (000) 33,500", "Revenue £000 33,500", "Revenue in thousands 33,500", "Revenue in Tausend 33,500",
    "Revenue in milliers 33,500", "Revenue (in thousands of pounds) 33,500", "Revenue £ 000s 33,500",
])
def test_a_thousands_header_is_refused_for_another_currency(quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur("GBP", "33,500", quote), "states its amounts in thousands.*Leave the figure out")


@pytest.mark.parametrize("quote", ["Revenue 500 TEUR", "Revenue TEUR 500", "Revenue 33 MEUR"])
def test_a_thousands_or_millions_code_is_still_refused(quote):
    a = actions()
    lid = add(a)
    refused(a, lid, cur("EUR", "500", quote), "cannot read the scale")


def test_a_real_thousand_in_the_amount_is_not_a_header():
    a = actions()
    lid = add(a)
    saved(a, lid, cur("GBP", "1,000,000", "Revenue £1,000,000"))
    saved(a, lid, cur("GBP", "2,000k", "Revenue £2,000k", url=CH + "/k"))
    saved(a, lid, cur("GBP", "5000", "Revenue £5000", url=CH + "/n"))


def test_a_us_dollar_quote_with_a_thousands_header_needs_the_scale_field():
    # P74 (Chairman, 2026-12-03): a stated scale is never ignored, in dollars either. Before, this saved
    # 33,500 as if it were the full amount; now it is refused with a hint, and saves with scale set.
    a = actions()
    lid = add(a)
    with pytest.raises(ActionError, match='Set "scale": "thousands"'):
        saved(a, lid, fig(value="$33,500", quote="Revenue $33,500 in thousands"))
    saved(a, lid, fig(value="$33,500", quote="Revenue $33,500 in thousands", scale="thousands"))
    assert one(a).listing.revenue == 33_500_000


# --- third review: a strict amount grammar for figures in another currency ---
# The amount must be one plain token (digits, optional ",ddd" groups, optional decimals, optional
# k/M/MM/B/thousand/million/billion, optional currency), with no digits next to it and no other
# scale or unit anywhere in the quote or note. Each probe is checked twice: through the save
# path, and against the strict check alone, so it holds even without the older deny-lists.

NBSP, NNBSP = " ", " "
STRICT_REFUSED = [
    ("GBP", "33.5", "Revenue (£m) 33.5"), ("EUR", "33.5", "€m 33.5"), ("GBP", "1.2", "£bn 1.2"),
    ("EUR", "33.5", "EURm 33.5"), ("EUR", "33.5", "in Mio. €: 33.5"), ("EUR", "33.5", "Mio € 33.5"),
    ("EUR", "33.5", "(€ millions) 33.5"), ("EUR", "33.5", "€ million: 33.5"),
    ("EUR", "33,500", "(EUR thousands) 33,500"), ("EUR", "33,500", "(thousands of euros) 33,500"),
    ("EUR", "33,500", "EUR thousand: 33,500"), ("EUR", "33,500", "(€k) 33,500"), ("EUR", "33,500", "k€ 33,500"),
    ("EUR", "33,500", "T€ 33,500"), ("ZAR", "12", "Revenue R12-million"), ("EUR", "12", "12-million euros"),
    ("EUR", "12", "12–million euros"),
    ("EUR", "500", "Umsatz 33 500 €"), ("EUR", "33", "Umsatz 33 500 €"),
    ("EUR", "500", f"Umsatz 33{NBSP}500 €"), ("EUR", "33", f"Umsatz 33{NBSP}500 €"),
    ("EUR", "500", f"Umsatz 33{NNBSP}500 €"), ("EUR", "33", f"Umsatz 33{NNBSP}500 €"),
    ("CHF", "500", "33'500 CHF"), ("CHF", "500", "33’500 CHF"),
    ("EUR", "125.000", "Umsatz 125.000 €"), ("EUR", "125", "Umsatz 125.000 €"),
    ("EUR", "33,5M", "€33,5M"), ("EUR", "5M", "€33,5M"), ("INR", "1,00,000", "1,00,000 INR"),
    ("JPY", "50", "売上高 50億円"), ("EUR", "33.5", "€33.5 millions d'euros"),
    # more of the same family
    ("EUR", "33.5", "Revenue (m) 33.5"), ("EUR", "33.5", "Revenue m: 33.5"), ("EUR", "33.5", "Revenue in m, 33.5"),
    ("EUR", "33.5", "Revenue 33.5 MEUR"), ("EUR", "33.5", "Revenue €33.5mn"), ("SEK", "120", "Revenue MSEK 120"),
    ("EUR", "33.5", "Revenue TEUR: 33.5"), ("EUR", "2B", "B2B"), ("EUR", "33.5M", "Revenue GBP33.5M"),
    ("EUR", "33.5M", "Revenue €33.5M, up from €33.5M"), ("EUR", "33.5", "Revenue 33.5 (milioni)"),
    ("EUR", "33.5", "Umsatz 33.5 Tsd. €"), ("EUR", "1.234", "Revenue €1.234"), ("EUR", "33.5", "Revenue €33.5 2024"),
]
STRICT_CONVERTS = [
    ("EUR", "33.5M", "Revenue €33.5M", 33_500_000 * 1.0824), ("EUR", "33.5k", "33.5 k€", 33_500 * 1.0824),
    ("EUR", "33.5M", "33.5M€", 33_500_000 * 1.0824), ("EUR", "33.5m", "EUR 33.5m", 33_500_000 * 1.0824),
    ("EUR", "33.5 million", "€33.5 million", 33_500_000 * 1.0824),
    ("GBP", "12,500,000", "£12,500,000", 12_500_000 * 1.25),
    ("EUR", "33.5M", "FY2024 revenue €33.5M", 33_500_000 * 1.0824),
    ("EUR", "33.5M", "Revenue 2024: €33.5M", 33_500_000 * 1.0824),
    ("CAD", "$4M", "Revenue CAD $4M", 4_000_000 / 1.25),  # a bare "$" alone is refused (review round 4)
    ("EUR", "33.5M", "Revenue EUR33.5M", 33_500_000 * 1.0824),
    ("EUR", "33.5M", "B2B revenue €33.5M", 33_500_000 * 1.0824),
]


@pytest.mark.parametrize("code,value,quote", STRICT_REFUSED)
def test_a_probe_that_could_hide_a_scale_is_refused_when_saved(code, value, quote):
    a = actions()
    lid = add(a)
    with pytest.raises(ActionError) as err:
        a.save_outside_figures(lid, [cur(code, value, quote)])
    text = str(err.value)
    assert "never guesses a conversion" in text, text  # a format refusal, not a rate or marker one
    assert "exchange rate" not in text
    assert not a.store.read()["listings"][0].get("outside")


@pytest.mark.parametrize("code,value,quote", STRICT_REFUSED)
def test_the_strict_check_alone_refuses_every_probe(code, value, quote):
    from equanta.outside import _strict_amount
    from equanta.research import _one_line
    with pytest.raises(PortfolioError, match="never guesses a conversion"):
        _strict_amount("revenue", value, _one_line(quote), "", code)


@pytest.mark.parametrize("code,value,quote,usd", STRICT_CONVERTS)
def test_a_plain_amount_with_its_currency_converts(code, value, quote, usd):
    a = actions()
    lid = add(a)
    saved(a, lid, cur(code, value, quote))
    assert one(a).listing.revenue == pytest.approx(usd)


@pytest.mark.parametrize("code,value,quote,usd", STRICT_CONVERTS)
def test_the_strict_check_alone_passes_every_plain_amount(code, value, quote, usd):
    from equanta.outside import _strict_amount
    _strict_amount("revenue", value, quote, "", code)


def test_the_strict_refusals_say_what_to_quote():
    a = actions()
    lid = add(a)
    for i, (quote, value, words) in enumerate([
        ("Revenue (£m) 33.5", "33.5", '"m"'), ("Umsatz 33 500 €", "500", "digits right next to it"),
        ("Revenue €33.5M, up from €33.5M", "33.5M", "more than once"), ("Revenue GBP33.5M", "33.5M", 'glued to "P"'),
    ]):
        code = "GBP" if "£" in quote else "EUR"
        with pytest.raises(ActionError) as err:
            a.save_outside_figures(lid, [cur(code, value, quote, url=CH + f"/s{i}")])
        text = str(err.value)
        assert words in text and 'e.g. "Revenue €33.5M"' in text, text


def test_a_derived_figure_may_take_its_amount_from_the_note():
    a = actions()
    lid = add(a, sde="")
    saved(a, lid, fig("sde", "3.35M", "derived", "Revenue €33.5M, reported margin 10%",
                      note="33.5M x 10% = 3.35M", currency="EUR", year=2024, as_of="2024"))
    refused(a, lid, fig("sde", "3.35M", "derived", "Revenue €33.5M, reported margin 10%", url=CH + "/n",
                        note="33.5M x 10% = 3.35M (in €m)", currency="EUR", year=2024, as_of="2024"), '"m"')


SCALE_WORDS = """m mn mm bn b k t mio mio. mrd mrd. md mld mia mln million millions thousand thousands billion billions
milioni miljoen milhões millones millionen milliarden miljoner tusen tausend milliers crore cr lakh lac 億 万 千
'000 ’000 000s (000) £000 €000 €m £m £bn EURm €k k€ T€ TEUR MEUR MSEK""".split() + [
    "millions d'euros", "in thousands", "in millions"]


@pytest.mark.parametrize("word", SCALE_WORDS)
def test_no_scale_or_unit_may_sit_anywhere_outside_the_amount(word):
    from equanta.outside import _strict_amount
    for form in (f"Revenue ({word}) 33.5", f"Revenue {word}: 33.5", f"Revenue 33.5 ({word})", f"Revenue 33.5-{word}",
                 f"Revenue 33.5 –{word}", f"{word} 33.5", f"Revenue 33.5 {word}"):
        for quote in (form, form.upper(), form.lower()):
            with pytest.raises(PortfolioError, match="never guesses a conversion"):
                _strict_amount("revenue", "33.5", quote, "", "EUR")


@pytest.mark.parametrize("quote", ["Revenue 2024 m: 33.5", "Revenue 2024 m 33.5", "FY2024m 33.5"])
def test_a_scale_letter_after_a_year_is_a_header_not_part_of_the_year(quote):
    from equanta.outside import _strict_amount
    with pytest.raises(PortfolioError, match="scale or unit"):
        _strict_amount("revenue", "33.5", quote, "", "EUR")


@pytest.mark.parametrize("quote", ["Revenue 33.5 of which marketing 2.1, team of 12", "Bakery mark-up 33.5 at market"])
def test_ordinary_words_with_scale_letters_in_them_are_fine(quote):
    from equanta.outside import _strict_amount
    _strict_amount("revenue", "33.5", quote, "", "EUR")


@pytest.mark.parametrize("value,quote,match", [
    ("500", "Turnover 33 500", "digits right next to it"), ("$33.5", "Revenue (m) $33.5", "scale or unit"),
    ("12", "Revenue $12-million", "scale or unit"), ("500", "Turnover 33·500", "digits right next to it"),
    ("$1.5M", "Revenue $1.5M (×1000)", "multiplier"),
])
def test_the_strict_grammar_applies_to_us_dollar_figures_too(value, quote, match):
    # P69 (2026-12-03): these used to save as dollars on the quote check alone
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value=value, quote=quote), match)
    saved(a, lid, fig(value="$1.5M", quote="Revenue $1.5M"))
    assert one(a).listing.revenue == 1_500_000


# --- fourth review: the quote must name the currency, shared markers, multipliers, separators,
# invisible and look-alike characters, words after the amount, MD and Mia ---

def wide() -> Actions:
    """SPEC plus more currencies, each at EUR's test rates (1.0824 USD per unit in 2024), so the
    currency checks can be tested on codes SPEC has no rate for."""
    fx = SPEC.outside.fx
    extra = {c: fx.currencies["EUR"] for c in "JPY SEK NOK DKK AUD NZD SGD HKD CHF ZAR INR".split()}
    return actions(replace(SPEC, outside=replace(SPEC.outside, fx=replace(fx, currencies={**fx.currencies, **extra}))))


ROUND4_REFUSED = [
    # 1. no marker for the stated currency
    ("JPY", "33.5M", "Revenue 33.5M", "does not show the currency"),
    ("EUR", "33.5M", "Revenue 33.5M, no marker", "does not show the currency"),
    ("GBP", "2.5m", "Turnover 2.5m for the year", "does not show the currency"),
    # 2. only a marker that several supported currencies (or the US dollar) share
    ("DKK", "12m", "Revenue 12m kr", "only \"kr\".*can also mean NOK, SEK"),
    ("SEK", "12m", "Revenue 12m kr", "can also mean DKK, NOK"),
    ("NOK", "12m", "Revenue 12m kroner", "can also mean DKK"),
    ("CAD", "$4M", "Revenue $4M", "can also mean AUD, HKD, NZD, SGD, USD"),
    ("AUD", "$4M", "Revenue $4M", "can also mean CAD"),
    ("SGD", "$4M", "Revenue $4M dollars", "can also mean"),
    ("AUD", "$4M", "Revenue $4M Canadian dollars", "shows \"Canadian dollars\" but the currency is AUD"),
    # 3. a multiplier
    ("EUR", "33,500", "Revenue (×1000) 33,500", "multiplier"), ("EUR", "33,500", "(x1,000) 33,500", "multiplier"),
    ("EUR", "33,500", "(€ ×1,000) 33,500", "multiplier"), ("EUR", "33.5", "(×10⁶ €) 33.5", "raised or lowered"),
    ("EUR", "33.5", "(10^6 EUR) 33.5", "multiplier"), ("EUR", "33.5", "(€10⁶) 33.5", "raised or lowered"),
    ("EUR", "33,500", "Revenue (x 1 000) €33,500", "multiplier|in thousands"),
    # 4. any punctuation or symbol between digits
    ("EUR", "500", "33·500 €", "digits right next to it"), ("EUR", "500", "33٬500 €", "digits right next to it"),
    ("EUR", "500", "33﹐500 €", "digits right next to it"), ("CHF", "500", "33′500 CHF", "digits right next to it"),
    # 5. invisible and look-alike characters
    ("EUR", "1.5M", "€1.5\u200dM", "invisible formatting character \\(U\\+200D\\)"),
    ("EUR", "1.5M", "€1.5\u2060M", "invisible formatting character \\(U\\+2060\\)"),
    ("EUR", "1.5M", "€1.5\ufeffM", "invisible formatting character \\(U\\+FEFF\\)"),
    ("EUR", "33.5", "Revenue (€ｍ) 33.5", "\\(\"m\"\\) outside the amount"),
    # 7. MD, Md, Mia, Mds next to a number or currency; "mil" anywhere
    ("EUR", "33.5", "Revenue 33.5 Md €", "\\(\"Md\"\\) outside"), ("EUR", "33.5", "Revenue (Mds €) 33.5", "\"Mds\""),
    ("EUR", "33.5", "Umsatz Mia. € 33.5", "\"Mia\""), ("EUR", "33.5", "Revenue MD 33.5", "\"MD\""),
    ("EUR", "33.5", "Revenue €33.5 mil", "\"mil\""),
    # 6. a scale word after a space, which the old after-word check used to catch
    *[("EUR", "33.5", q, "outside the amount") for q in (
        "€33.5 млн", "€33.5 тыс.", "€33.5 εκατ.", "€33.5 thou", "€33.5 grand", "33.5 millió €", "€33.5 miliar",
        "€33.5 juta", "33.5 bin €", "€33.5 مليون", "€33.5 लाख", "€33.5 triệu", "€33.5 ezer", "33.5 mii €")],
]
ROUND4_CONVERTS = [
    ("DKK", "12m", "Revenue 12m kr (Danish kroner)", 12e6), ("DKK", "12m", "Revenue DKK 12m", 12e6),
    ("SEK", "12m", "Revenue 12m Swedish kronor", 12e6), ("NOK", "12m", "Revenue NOK 12m", 12e6),
    ("CAD", "4M", "Revenue C$4M", 4e6), ("AUD", "4M", "Revenue A$4M", 4e6), ("NZD", "4M", "Revenue NZ$4M", 4e6),
    ("SGD", "4M", "Revenue S$4M", 4e6), ("HKD", "4M", "Revenue HK$4M", 4e6),
    ("CAD", "$4M", "Revenue $4M (Canadian dollars)", 4e6),
    ("EUR", "12.5M", "€12.5M revenue", 12.5e6), ("EUR", "12.5M", "Revenue was €12.5M in 2024", 12.5e6),
    ("EUR", "1.5M", "of €1.5M in FY2024", 1.5e6), ("EUR", "12.5M", "€12.5M vs budget", 12.5e6),
    ("CHF", "33.5M", "33.5M Swiss francs", 33.5e6), ("EUR", "33.5M", "MD says revenue was €33.5M", 33.5e6),
    ("EUR", "33.5M", "Mia Holdings revenue €33.5M", 33.5e6), ("EUR", "33.5M", "Revenue €33.5M per year", 33.5e6),
    ("EUR", "33.5M", "Grand Hotel revenue €33.5M", 33.5e6),
]


@pytest.mark.parametrize("code,value,quote,match", ROUND4_REFUSED)
def test_round_four_probes_are_refused(code, value, quote, match):
    a = wide()
    lid = add(a)
    refused(a, lid, cur(code, value, quote), match)


@pytest.mark.parametrize("code,value,quote,amount", ROUND4_CONVERTS)
def test_round_four_probes_convert(code, value, quote, amount):
    a = wide()
    lid = add(a)
    saved(a, lid, cur(code, value, quote))
    usd = amount / 1.25 if code == "CAD" else amount * 1.0824  # CAD keeps its own test rate, quoted per USD
    assert one(a).listing.revenue == pytest.approx(usd)


@pytest.mark.parametrize("code,value,quote", STRICT_REFUSED)
def test_every_earlier_probe_is_still_refused_with_more_currencies_supported(code, value, quote):
    a = wide()
    lid = add(a)
    with pytest.raises(ActionError, match="never guesses a conversion"):
        a.save_outside_figures(lid, [cur(code, value, quote)])


def test_the_currency_refusals_say_what_to_quote():
    a = wide()
    lid = add(a)
    with pytest.raises(ActionError) as err:
        a.save_outside_figures(lid, [cur("DKK", "12m", "Revenue 12m kr")])
    text = str(err.value)
    assert "names DKK clearly" in text and '"Danish kroner"' in text and "never guesses a currency" in text
    with pytest.raises(ActionError) as err:
        a.save_outside_figures(lid, [cur("JPY", "33.5M", "Revenue 33.5M")])
    assert 'e.g. "Revenue €33.5M"' in str(err.value)


@pytest.mark.parametrize("code,value,quote,match", [p for p in ROUND4_REFUSED if "currency" not in p[3]
                                                    and "can also mean" not in p[3] and "but the" not in p[3]])
def test_the_strict_check_alone_refuses_every_round_four_format_probe(code, value, quote, match):
    from equanta.outside import _strict_amount
    from equanta.research import _one_line
    with pytest.raises(PortfolioError, match="never guesses a conversion"):
        _strict_amount("revenue", value, _one_line(quote), "", code)


# --- fourth review, last guard: a non-English word right after the amount ---

@pytest.mark.parametrize("quote", ["€33.5 тыс.", "€33.5 χιλ.", "€33.5 ألف", "€33.5 milhão", "€33.5 millió",
                                   "€33.5 Mrđ", "€33.5 düzine"])
def test_a_word_with_other_letters_right_after_the_amount_is_refused(quote):
    from equanta.outside import _strict_amount
    with pytest.raises(PortfolioError, match="never guesses a conversion"):
        _strict_amount("revenue", "33.5", quote, "", "EUR")
    a = wide()
    lid = add(a)
    refused(a, lid, cur("EUR", "33.5", quote), "never guesses a conversion")


@pytest.mark.parametrize("code,value,quote,amount", [
    ("EUR", "33.5M", "€33.5M revenue", 33.5e6), ("CHF", "33.5M", "33.5M Swiss francs", 33.5e6),
    ("DKK", "12m", "12m kr (Danish kroner)", 12e6), ("EUR", "33.5M", "€33.5M vs budget", 33.5e6),
    ("EUR", "33.5M", "€33.5M per year, in 2024", 33.5e6),
])
def test_an_english_word_or_the_currency_name_after_the_amount_still_converts(code, value, quote, amount):
    a = wide()
    lid = add(a)
    saved(a, lid, cur(code, value, quote))
    assert one(a).listing.revenue == pytest.approx(amount * 1.0824)


def test_a_local_currency_name_with_accents_after_the_amount_is_fine_for_its_own_currency():
    from equanta.outside import _strict_amount
    _strict_amount("revenue", "9m", "Revenue 9m zł", "", "PLN")
    a = wide()
    lid = add(a)
    refused(a, lid, cur("EUR", "9m", "Revenue 9m zł"), 'shows "zł" but the currency is EUR')  # the marker check


# --- fifth review: the currency comes from the quote, short scale words, the upload names the figure ---

@pytest.mark.parametrize("code,figure,match", [
    ("EUR", dict(value="33,500", quote="Umsatzerlöse 33,500", note="EUR (table header)"), "does not show the currency"),
    ("EUR", dict(value="€33,500", quote="Umsatzerlöse 33,500", note="EUR (table header)"),
     'value shows "€" but the quote does not'),
    ("EUR", dict(value="€33,500", quote="Umsatzerlöse 33,500"), 'value shows "€" but the quote does not'),
    ("JPY", dict(value="33.5M", quote="Revenue 33.5M", note="yen"), "does not show the currency"),
    ("CAD", dict(value="$4M", quote="Revenue $4M", note="Canadian company"), 'only "\\$".*can also mean'),
    ("AUD", dict(value="4M", quote="Revenue A$4M", note="Canadian dollars"), "but the currency is AUD"),
])
def test_the_currency_must_come_from_the_quote_never_the_note_or_the_value(code, figure, match):
    a = wide()
    lid = add(a)
    refused(a, lid, cur(code, figure.pop("value"), figure.pop("quote"), **figure), match)


ROUND5_SCALES = [
    ("NOK", "12", "NOK 12 mill"), ("NOK", "12", "12 mill NOK"), ("SEK", "12", "SEK 12 mnkr"), ("SEK", "12", "SEK 12 mdkr"),
    ("EUR", "1.2", "EUR 1.2 bil"), ("EUR", "1.2", "€1.2 bill."), ("EUR", "12", "EUR 12 ths"), ("EUR", "12", "EUR 12 th."),
    ("GBP", "12", "£12 mill"), ("INR", "12", "INR 12 Lk"), ("INR", "12", "INR 12 Cror"), ("EUR", "12", "€12 'k'"),
    ("EUR", "12", "€12 /k"), ("EUR", "12", "€12~M"), ("EUR", "33,500", "(times 1,000) €33,500"),
    ("EUR", "33.5", "(x10 6) €33.5"), ("EUR", "33.5", "€33.5 kiloeuros"), ("EUR", "33.5", "€33.5 megaeuros"),
    ("EUR", "12", "€12 thsd"), ("EUR", "12", "€12 xyz"), ("GBP", "12", "£12 p"),
]


@pytest.mark.parametrize("code,value,quote", ROUND5_SCALES)
def test_a_short_scale_word_or_a_symbol_before_a_scale_is_refused(code, value, quote):
    from equanta.outside import _strict_amount
    with pytest.raises(PortfolioError, match="never guesses a conversion"):
        _strict_amount("revenue", value, quote, "", code)
    a = wide()
    lid = add(a)
    refused(a, lid, cur(code, value, quote), "never guesses a conversion")


@pytest.mark.parametrize("quote", [
    "Old Mill Bakery revenue €33.5M", "Revenue €33.5M, 3 times last year", "€33.5M sales in 2024",
    "Revenue for the 4th quarter €33.5M", "Mega Mart revenue €33.5M", "Bill Smith says revenue €33.5M",
    "€33.5M total", "€33.5M net of returns", "€33.5M EBIT margin aside", "€33.5M a year", "€33.5M up 4%",
])
def test_ordinary_words_around_the_amount_still_convert(quote):
    a = wide()
    lid = add(a)
    saved(a, lid, cur("EUR", "33.5M", quote))
    assert one(a).listing.revenue == pytest.approx(33.5e6 * 1.0824)


def test_an_upload_that_a_new_currency_makes_ambiguous_names_the_figure_and_says_what_to_do():
    a = wide()
    lid = add(a)
    saved(a, lid, cur("JPY", "500M", "Revenue ¥500M"))  # "¥" is JPY while CNY has no rate
    doc = a.store.read()
    fx = SPEC.outside.fx
    extra = {c: fx.currencies["EUR"] for c in "JPY CNY".split()}
    with_cny = replace(SPEC, outside=replace(SPEC.outside, fx=replace(fx, currencies={**fx.currencies, **extra})))
    without_cny = replace(SPEC, outside=replace(SPEC.outside, fx=replace(
        fx, currencies={**fx.currencies, "JPY": fx.currencies["EUR"]})))
    assert check_import(portfolio.validate(copy.deepcopy(doc)), without_cny) == doc
    with pytest.raises(PortfolioError) as err:
        check_import(portfolio.validate(copy.deepcopy(doc)), with_cny)
    text = str(err.value)
    from equanta.outside import label
    assert f"Listing #{lid}: outside figure 1 (its {label('revenue')} figure)" in text
    assert "Save it again with a fresh quote, or remove it, then upload" in text
    assert "¥500M" not in text  # never repeats the document


# --- before merge: Danish thousands, hundred, and more ordinary words after the amount ---

@pytest.mark.parametrize("code,value,quote", [
    ("DKK", "12", "Omsætning 12 tusind DKK"), ("DKK", "12,500", "DKK 12,500 tusinde"),
    ("DKK", "12,500", "Nettoomsætning t.kr. 12,500 DKK"), ("EUR", "12", "€12 hundred"), ("EUR", "12", "€12 hundreds"),
    ("DKK", "12,500", "Nettoomsætning tkr 12,500 DKK"),
])
def test_danish_thousands_and_hundred_are_refused(code, value, quote):
    from equanta.outside import _strict_amount
    with pytest.raises(PortfolioError, match="never guesses a conversion"):
        _strict_amount("revenue", value, quote, "", code)
    a = wide()
    lid = add(a)
    refused(a, lid, cur(code, value, quote), "never guesses a conversion")


@pytest.mark.parametrize("quote", [
    "€12M last year", "€12M LTM", "€12M in H1", "€12M opex", "€12M H1", "€12M Q3 2024", "€12M y/y", "€12M ttm",
    "€12M this year", "€12M since 2020", "€12M excl. VAT", "€12M plus fees", "€12M via resellers", "€12M capex",
    "€12M yoy", "€12M ex VAT", "€12M only", "€12M cash", "€12M loss",
])
def test_more_ordinary_words_and_periods_after_the_amount_still_convert(quote):
    a = wide()
    lid = add(a)
    saved(a, lid, cur("EUR", "12M", quote))
    assert one(a).listing.revenue == pytest.approx(12e6 * 1.0824)


@pytest.mark.parametrize("quote", ["€12 H5", "€12 Q9", "€12 /Q1", "€12 y/k"])
def test_a_period_lookalike_is_not_a_free_pass(quote):
    from equanta.outside import _strict_amount
    with pytest.raises(PortfolioError, match="never guesses a conversion"):
        _strict_amount("revenue", "12", quote, "", "EUR")


def test_no_word_on_the_after_amount_list_is_a_scale_word():
    import re
    from equanta.outside import _L1, _SCALE, _WORDS, NEXT_OK
    assert [w for w in sorted(NEXT_OK) if re.fullmatch(_WORDS, w) or re.fullmatch(_L1, w) or re.fullmatch(_SCALE, w)] == []
