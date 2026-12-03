"""P69: US dollar outside figures get the same strict amount grammar as figures in another currency
(a number written in another country's way can no longer be misread). P70: "Rs", "Dh/Dhs" and "SR" are
not enough to name INR, AED or SAR; "(b)" list markers and the name Mia are not scale noise."""

import copy

import pytest

from conftest import SPEC
from equanta.actions import ActionError
from equanta.outside import check_outside, clean_saved
from equanta.web.views.common import e
from test_fx import wide
from test_outside import TODAY, actions, add, fig, one

FIELDS = ("revenue", "asking_price", "sde")


def try_save(a, **over):
    return a.save_outside_figures(1, [fig(**over)])


def refused(a, match, **over):
    with pytest.raises(ActionError, match=match):
        try_save(a, **over)


# --- P69 ---

@pytest.mark.parametrize("value, quote", [
    ("$125.000", "Revenue $125.000"),  # a European thousands dot: it would save as $125
    ("$33,5M", "Revenue $33,5M"),  # a decimal comma: it would save as $335M
    ("12,500", "Revenue ($'000) 12,500"),  # a thousands header with no scale field
    ("$1,500", "Revenue $1,500 in thousands"),
    ("500", "Revenue $1 500 000"),  # digits right next to the value across a space
    ("500", "Revenue $1'500'000"),
    ("$12,5", "Revenue $12,5"),
    ("$1.5M", "Revenue $1.5M and a scale of 4 crore"),  # a scale Equanta does not read
    ("$2", "Revenue $2 Mio"),
    ("$1.5M", "Revenue (x 1000) $1.5M"),  # a multiplier
])
@pytest.mark.parametrize("field", FIELDS)
def test_misreadable_dollar_amounts_are_refused(field, value, quote):
    a = actions()
    add(a, **({"asking_price": ""} if field == "asking_price" else {}))
    with pytest.raises(ActionError):
        a.save_outside_figures(1, [fig(field=field, value=value, quote=quote)])
    assert not one(a).listing.outside


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("value, quote, expected", [
    ("$125,000", "Revenue $125,000", 125_000), ("$1.2M", "Revenue $1.2M", 1_200_000),
    ("$1,250,000", "Revenue $1,250,000", 1_250_000), ("1,250,000", "Revenue: 1,250,000 for the year", 1_250_000),
    ("$12.5 million", "Revenue $12.5 million", 12_500_000), ("$1.2m", "Revenue was $1.2m in 2024", 1_200_000),
    ("$450k", "Revenue $450k", 450_000), ("2.1M", "Revenue US$2.1M", 2_100_000),
])
def test_ordinary_dollar_amounts_still_save(field, value, quote, expected):
    a = actions()
    add(a, **({"asking_price": ""} if field == "asking_price" else {}))
    a.save_outside_figures(1, [fig(field=field, value=value, quote=quote)])
    assert [f.value for f in one(a).listing.outside] == [value]  # kept as written
    if field == "revenue":  # the listing has no revenue of its own, so the figure fills it
        assert one(a).listing.revenue == pytest.approx(expected)


def test_a_thousands_header_saves_in_dollars_only_with_the_scale_field():
    a = actions()
    add(a)
    refused(a, "thousands", value="12,500", quote="Revenue ($'000) 12,500")
    try_save(a, value="12,500", quote="Revenue ($'000) 12,500", scale="thousands")
    assert one(a).listing.revenue == pytest.approx(12_500_000)


def test_the_strict_dollar_check_is_for_new_saves_only_old_saved_data_loads_and_uploads():
    a = actions()
    add(a)
    try_save(a)  # a normal figure
    with a.store.change() as data:
        good = data["listings"][0]["outside"][0]
        # a figure saved before this check, loosely quoted: it must stay readable, loadable and uploadable
        old = {**copy.deepcopy(good), "value": "$125.000", "quote": "Revenue $125.000"}
        check_outside([old])
        clean_saved([{k: v for k, v in old.items() if k != "added"}], SPEC, TODAY)
        data["listings"][0]["outside"] = [old]
    assert one(a).listing.outside  # it still reads back (as it always did)


# --- P76: a saved figure that fails the strict wording check still loads, uploads and scores, with a warning ---

WARNING = "This figure's wording isn't a clear dollar amount; check the source."


def _saved(value, quote, **extra):
    a = actions()
    add(a)
    try_save(a)
    with a.store.change() as data:
        data["listings"][0]["outside"][0].update(value=value, quote=quote, **extra)
    return a


def _memo_and_page(a):
    from equanta.memo import render_memo
    from equanta.web.views import listing as listing_view
    (r,) = a.results()
    kw = dict(nonce="n0nce", csrf="csrf", account="me@x.test")
    return render_memo(1, 1, r, SPEC, TODAY), listing_view.render(1, 1, r, SPEC, TODAY, **kw)


def test_a_saved_figure_failing_the_strict_check_warns_in_memo_and_page_and_scores_the_same():
    a = _saved("$125.000", "Revenue $125.000")
    (r,) = a.results()
    assert r.listing.outside_used["revenue"].wording_warning == WARNING  # loads and still fills the blank
    memo, page = _memo_and_page(a)
    assert WARNING in memo and e(WARNING) in page
    clear = _saved("$125", "Revenue $125")  # the same number, clearly written: no warning, same score
    (c,) = clear.results()
    assert c.listing.outside_used["revenue"].wording_warning == ""
    assert r.total == c.total and r.raw_total == c.raw_total
    memo, page = _memo_and_page(clear)
    assert WARNING not in memo and e(WARNING) not in page


def test_the_warning_still_loads_and_uploads_the_figure():
    a = _saved("$125.000", "Revenue $125.000")
    with a.store.change() as data:
        old = data["listings"][0]["outside"][0]
        check_outside([old])
        clean_saved([{k: v for k, v in old.items() if k != "added"}], SPEC, TODAY)  # lenient on upload


def test_a_clean_figure_and_a_converted_one_get_no_warning():
    a = actions()
    add(a)
    try_save(a)
    (r,) = a.results()
    assert r.listing.outside[0].wording_warning == ""
    b = wide_actions()
    b.save_outside_figures(1, [fig(value="€33.5M", quote="Revenue €33.5M", currency="EUR", year=2024, as_of="2024")])
    assert all(f.wording_warning == "" for f in b.results()[0].listing.outside)


def test_no_fixture_portfolio_holds_a_figure_that_fails_to_load():
    import json
    from conftest import ROOT
    for path in (ROOT / "tests" / "fixtures").rglob("*.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for entry in doc.get("listings", []) if isinstance(doc, dict) else []:
            check_outside(entry.get("outside", []))  # raises if one is not readable


# --- P70 ---

def wide_actions():
    a = wide()
    add(a)
    return a


@pytest.mark.parametrize("code, value, quote", [
    ("INR", "2.1M", "Revenue Rs 2.1M"), ("INR", "2.1M", "Revenue Rs.2.1M"), ("INR", "40M", "Revenue 40M Rs"),
    ("AED", "120m", "Revenue Dhs 120m"), ("AED", "120m", "Revenue Dh 120m"), ("AED", "120m", "Revenue 120m Dhs"),
    ("SAR", "8m", "Revenue SR 8m"),
])
def test_rs_dhs_and_sr_alone_do_not_name_the_currency(code, value, quote):
    a = _sar() if code == "SAR" else wide_actions()
    with pytest.raises(ActionError, match=f"{code} or its full name"):
        a.save_outside_figures(1, [fig(value=value, quote=quote, currency=code, year=2024, as_of="2024")])
    assert not one(a).listing.outside


def _sar():
    from dataclasses import replace
    fx = SPEC.outside.fx
    cfg = replace(SPEC, outside=replace(SPEC.outside, fx=replace(
        fx, currencies={**fx.currencies, "SAR": fx.currencies["AED"]})))
    a = actions(cfg)
    add(a)
    return a


@pytest.mark.parametrize("code, value, quote", [
    ("INR", "2.1M", "Revenue INR 2.1M"), ("INR", "2.1M", "Revenue Rs 2.1M (Indian rupees)"),
    ("INR", "2.1M", "Revenue Rs 2.1M, INR"), ("AED", "120m", "Revenue AED 120m"),
    ("AED", "120m", "Revenue Dhs 120m (UAE dirhams)"), ("AED", "120m", "Revenue 120m UAE dirhams"),
])
def test_the_code_or_the_full_name_makes_it_clear(code, value, quote):
    a = wide_actions()
    a.save_outside_figures(1, [fig(value=value, quote=quote, currency=code, year=2024, as_of="2024")])
    assert one(a).listing.revenue is not None


def test_the_hint_names_the_options():
    a = wide_actions()
    with pytest.raises(ActionError, match="INR or its full name") as e:
        a.save_outside_figures(1, [fig(value="2.1M", quote="Revenue Rs 2.1M", currency="INR", year=2024,
                                       as_of="2024")])
    assert "Rs" in str(e.value) and "Indian rupees" in str(e.value)


EUR = dict(currency="EUR", year=2024, as_of="2024")


@pytest.mark.parametrize("value, quote, extra", [
    # Mia (billions) in any case, in any place: a name like "Mia" being refused is acceptable
    ("33.5", "Umsatz Mia. € 33.5", EUR), ("33.5", "Umsatz Mia € 33.5", EUR), ("33.5", "Umsatz (in Mia €) 33.5", EUR),
    ("33.5", "Umsatz (Mia) €33.5", EUR), ("33.5", "Revenue €33.5 (Mia)", EUR), ("33.5", "Revenue Mia €33.5", EUR),
    ("$2.1", "Revenue (Mia) $2.1", {}), ("$2.1", "Revenue in Mia: $2.1", {}), ("33.5", "Revenue 33.5 mia €", EUR),
    ("33.5", "Revenue €33.5 Mia", EUR), ("33.5M", "Mia: revenue €33.5M", EUR),
    # list markers and scale letters in brackets are refused as before
    ("33.5", "(m) Revenue €33.5", EUR), ("33.5", "[k] Revenue €33.5", EUR), ("33.5", "(b) Revenue €33.5", EUR),
    ("33.5", "Revenue: (m) Figures €33.5", EUR), ("$1.5", "(m) Revenue $1.5", {}),
    ("$1,500", "(k) Revenue $1,500", {}), ("33.5", "[b] Revenue €33.5", EUR),
    ("33.5", "Revenue 33.5 (b)", EUR), ("33.5", "(b) 33.5", EUR), ("33.5", "(m) Revenue €33.5 mn", EUR),
])
def test_mia_and_bracketed_scale_letters_are_refused_everywhere(value, quote, extra):
    a = actions()
    add(a)
    with pytest.raises(ActionError):
        a.save_outside_figures(1, [fig(value=value, quote=quote, **extra)])
    assert not one(a).listing.outside


@pytest.mark.parametrize("quote", ["Revenue Rs 2.1M rupees", "Revenue 2.1M rupees", "Revenue Rs 2.1M, rupees"])
def test_a_bare_shared_currency_word_does_not_name_inr(quote):
    a = wide_actions()
    with pytest.raises(ActionError, match="INR or its full name"):
        a.save_outside_figures(1, [fig(value="2.1M", quote=quote, currency="INR", year=2024, as_of="2024")])


@pytest.mark.parametrize("quote", ["Revenue 120m dirhams", "Revenue 120m dirham"])
def test_bare_dirhams_do_not_name_aed(quote):
    a = wide_actions()
    with pytest.raises(ActionError, match="AED or its full name"):
        a.save_outside_figures(1, [fig(value="120m", quote=quote, currency="AED", year=2024, as_of="2024")])


def test_bare_riyals_and_dollars_do_not_name_a_currency():
    a = _sar()
    with pytest.raises(ActionError, match="SAR or its full name"):
        a.save_outside_figures(1, [fig(value="8m", quote="Revenue 8m riyals", currency="SAR", year=2024, as_of="2024")])
    b = wide_actions()
    with pytest.raises(ActionError):  # "dollars" is shared with the US dollar and others
        b.save_outside_figures(1, [fig(value="4M", quote="Revenue 4M dollars", currency="AUD", year=2024, as_of="2024")])


@pytest.mark.parametrize("code, value, quote", [
    ("INR", "2.1M", "Revenue 2.1M Indian rupees"), ("AED", "120m", "Revenue 120m UAE dirhams"),
    ("AED", "120m", "Revenue Dhs 120m (UAE dirhams)"), ("INR", "2.1M", "Revenue Rs 2.1M (Indian rupees)"),
    ("AUD", "4M", "Revenue 4M Australian dollars"),
])
def test_the_qualified_name_still_names_the_currency(code, value, quote):
    a = wide_actions()
    a.save_outside_figures(1, [fig(value=value, quote=quote, currency=code, year=2024, as_of="2024")])
    assert one(a).listing.revenue is not None


# --- a year before a dollar value in a listing table (US dollars only) ---

@pytest.mark.parametrize("quote", [
    "Revenue 2023 $1,500,000 $1,400,000", "Revenue 2023  $1,500,000", "Revenue 1900 $1,500,000",
    "Revenue 2100 $1,500,000", "Turnover 2024 2023 2022 $1,500,000 $1,400,000", "Revenue 2023 US$1,500,000",
])
def test_a_year_then_a_dollar_value_saves(quote):
    a = actions()
    add(a)
    a.save_outside_figures(1, [fig(value="$1,500,000", quote=quote)])
    assert one(a).listing.revenue == pytest.approx(1_500_000)


@pytest.mark.parametrize("value, quote", [
    ("1,500,000", "Revenue 2022 1,500,000"),  # a year directly before an unsigned number
    ("$500", "Revenue 12 $500"),  # digits that are not a year
    ("$1,500,000", "Revenue 1899 $1,500,000"), ("$1,500,000", "Revenue 2101 $1,500,000"),
    ("$1,500,000", "Revenue 20231 $1,500,000"), ("$1,500,000", "Revenue 123 2023 $1,500,000 $1,400,000 5 000"),
    ("$1,500,000", "Revenue $1,500,000 2023"),  # the year is after the value
    ("$1,400,000", "Revenue 2023 $1,500,000 $1,400,000"),  # a second value has an amount before it, not a year
    ("500", "Revenue 2023 $1 500 000"), ("500", "Revenue 2023 $1'500'000"),
    ("$1,500,000", "Revenue 2023$1,500,000"),  # no space
])
def test_a_year_is_allowed_only_right_before_a_dollar_value(value, quote):
    a = actions()
    add(a)
    with pytest.raises(ActionError):
        a.save_outside_figures(1, [fig(value=value, quote=quote)])


def test_foreign_currencies_are_exactly_as_before():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="digits right next to it"):
        a.save_outside_figures(1, [fig(value="1,500,000", quote="Revenue 2023 €1,500,000", currency="EUR",
                                       year=2024, as_of="2024")])
    with pytest.raises(ActionError, match="digits right next to it"):
        a.save_outside_figures(1, [fig(value="£1,500,000", quote="Revenue 2023 £1,500,000", currency="GBP",
                                       year=2024, as_of="2024")])


def test_a_valid_scaled_dollar_figure_has_no_warning():
    a = actions()
    add(a)
    a.save_outside_figures(1, [fig(value="205.82", quote="Revenue ($ in millions): $205.82", scale="millions")])
    (f,) = a.results()[0].listing.outside
    assert f.scale == "millions" and f.wording_warning == ""
    memo, page = _memo_and_page(a)
    assert WARNING not in memo and e(WARNING) not in page


def test_the_local_page_shows_the_wording_warning():
    from equanta.page import render_page
    a = _saved("$125.000", "Revenue $125.000")
    assert e(WARNING) in render_page(a.results(), SPEC, today=TODAY)
    assert e(WARNING) not in render_page(_saved("$125", "Revenue $125").results(), SPEC, today=TODAY)
