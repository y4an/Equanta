"""P74: a source that states its figures in thousands, millions or billions. An outside figure may carry
`scale`; Equanta accepts it only when the quote itself holds exactly one matching scale phrase and the
value is in the quote as written, then does the multiplying. The raw value and the scale are stored.
Every currency check from B62 still runs. Pinned to SPEC (GBP 2024 = 1.25 USD per pound)."""

import pytest

from conftest import SPEC
from equanta.actions import ActionError
from equanta.memo import render_memo
from equanta.outside import check_outside, clean_saved, scale_phrases
from equanta.portfolio import PortfolioError
from test_outside import TODAY, URL, actions, add, fig, one

MILLIONS = dict(value="205.82", quote="Revenue ($ in millions): $205.82", scale="millions", as_of="2025")


def saved(a, *figures):
    return a.save_outside_figures(1, list(figures))


def refused(a, match, **over):
    with pytest.raises(ActionError, match=match):
        saved(a, fig(**{**MILLIONS, **over}))


def listing(a):
    return a.results()[0].listing


def test_millions_are_multiplied_by_code_and_stored_raw():
    a = actions()
    add(a)
    saved(a, fig(**MILLIONS))
    assert listing(a).revenue == pytest.approx(205_820_000)
    with a.store.change() as data:
        (f,) = data["listings"][0]["outside"]
    assert f["value"] == "205.82" and f["scale"] == "millions"
    used = listing(a).outside_used["revenue"]
    assert used.shown_value == "205.82 million (source states figures in millions)"
    assert used.kind == "reported"


def test_thousands_and_billions():
    a = actions()
    add(a)
    saved(a, fig(value="205.8", quote="Revenue (in thousands) 205.8", scale="thousands"))
    assert listing(a).revenue == pytest.approx(205_800)
    assert listing(a).outside_used["revenue"].shown_value == "205.8 thousand (source states figures in thousands)"
    b = actions()
    add(b)
    saved(b, fig(value="1.2", quote="Revenue (in billions) 1.2", scale="billions"))
    assert listing(b).revenue == pytest.approx(1_200_000_000)
    assert listing(b).outside_used["revenue"].shown_value == "1.2 billion (source states figures in billions)"


@pytest.mark.parametrize("scale, phrase", [
    ("thousands", "in thousands"), ("thousands", "(in thousands)"), ("thousands", "(thousands)"),
    ("thousands", "(thousands of dollars)"), ("thousands", "$000"), ("thousands", "($000)"),
    ("thousands", "$'000"), ("thousands", "'000s"), ("thousands", "(000s)"), ("thousands", "($ thousands)"),
    ("millions", "in millions"), ("millions", "($ millions)"), ("millions", "$ in millions"),
    ("millions", "(in millions)"), ("millions", "(millions)"), ("millions", "(millions of dollars)"),
    ("billions", "in billions"), ("billions", "(billions)"),
])
def test_the_phrases_that_state_a_scale(scale, phrase):
    a = actions()
    add(a)
    saved(a, fig(value="1.5", quote=f"Revenue {phrase}: 1.5", scale=scale))
    power = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}[scale]
    assert listing(a).revenue == pytest.approx(1.5 * power)


@pytest.mark.parametrize("phrase", [
    "000", "(000)", "'000", "000s", "1 000s", "1'000s", "1,000s", "1.000s", "thousand", "k", "(m)", "mm", "000 s",
])
def test_shapes_that_are_not_a_scale_phrase_are_refused(phrase):
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="does not state a scale|states its figures|not in the quote|another number"):
        saved(a, fig(value="12.5", quote=f"Revenue {phrase}: 12.5", scale="thousands"))


def test_a_scale_phrase_without_scale_is_refused_with_a_hint():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match='scale.*"millions"') as e:
        saved(a, fig(value="205.82", quote="Revenue ($ in millions): $205.82"))
    assert "in millions" in str(e.value)
    with pytest.raises(ActionError, match="in thousands"):
        saved(a, fig(value="205.8", quote="Revenue (in thousands) 205.8"))


def test_scale_without_a_phrase_in_the_quote_is_refused_with_a_hint():
    a = actions()
    add(a)
    refused(a, "no scale phrase|does not state", quote="Revenue: $205.82")
    refused(a, "does not state", quote="Revenue: $205.82 million")  # a word glued to the number is not a header


def test_the_phrase_must_match_the_scale_and_be_the_only_one():
    a = actions()
    add(a)
    refused(a, "millions", scale="thousands")  # the quote says millions
    refused(a, "more than one|exactly one", quote="Revenue ($ in millions) (in thousands): $205.82")
    refused(a, "more than one|exactly one", quote="Revenue in millions, restated in millions: $205.82")
    refused(a, "scale must be", scale="hundreds")
    refused(a, "scale must be", scale="Millions ")  # exact words only
    refused(a, "scale must be", scale=6)


def test_the_value_must_be_in_the_quote_as_written_and_carry_no_scale_of_its_own():
    a = actions()
    add(a)
    refused(a, "not in the quote|does not appear", value="205.8")  # a prefix of what the quote says
    refused(a, "not in the quote|does not appear", value="206")
    refused(a, "own scale|already", value="205M", quote="Revenue ($ in millions): $205M")
    refused(a, "own scale|already", value="205.82 million")
    refused(a, "plain", value="-")
    refused(a, "not in the quote|does not appear", value="205.82", quote="Revenue ($ in millions): $1205.82")


def test_scale_only_for_amounts_and_never_derived():
    a = actions()
    add(a)
    refused(a, "applies only to", field="years_in_business", value="12", quote="Years (in thousands): 12")
    refused(a, "derived", kind="derived", note="205.82 x margin")


def test_an_unscaled_figure_is_unchanged():
    a = actions()
    add(a)
    saved(a, fig())
    f = listing(a).outside_used["revenue"]
    assert f.shown_value == "$1,500,000" and listing(a).revenue == 1_500_000


# B62's checks run unchanged on the figure behind the scale phrase
GBP = dict(value="£205.82", quote="Revenue (£ in millions): £205.82", scale="millions", currency="GBP", year=2024,
           as_of="2024")


def test_a_scaled_figure_in_pounds_is_converted_after_scaling():
    a = actions()
    add(a)
    saved(a, fig(**GBP))
    u = listing(a).outside_used["revenue"]
    assert u.converted and u.usd == pytest.approx(205_820_000 * 1.25)
    assert u.amount == "£205.82 million (source states figures in millions)"
    assert u.kind == "derived" and "converted from £205.82 million" in u.chip
    assert listing(a).revenue == pytest.approx(257_275_000)


@pytest.mark.parametrize("over, match", [
    ({"quote": "Revenue (in millions): 205.82"}, "currency"),  # the quote must name the currency
    ({"year": 2023, "as_of": "2024"}, "does not fit"),  # year must fit as_of
    ({"year": 2019, "as_of": "2019"}, "no GBP exchange rate for 2019"),
    ({"currency": "EUR"}, "£"),  # a marker for another currency
    ({"kind": "estimate", "value": "£205.82"}, None),  # kinds are unchanged: estimate is accepted for revenue
    ({"quote": "Revenue (£ in millions): £205.82 and £205.82"}, "more than once"),
    ({"quote": "Revenue (£ in millions) (m): £205.82"}, "scale or unit"),  # a stray second scale
])
def test_b62_checks_still_apply_to_a_scaled_figure(over, match):
    a = actions()
    add(a)
    if match is None:
        saved(a, fig(**{**GBP, **over}))
        return
    with pytest.raises(ActionError, match=match):
        saved(a, fig(**{**GBP, **over}))


def test_asking_price_keeps_its_kind_rule_with_a_scale():
    a = actions()
    add(a, asking_price="")
    with pytest.raises(ActionError, match="reported"):
        saved(a, fig(field="asking_price", kind="estimate", value="2.5", quote="Price (in millions): 2.5",
                     scale="millions"))


# storage, reload, upload, display
def test_saved_scale_is_checked_on_load_and_upload():
    a = actions()
    add(a)
    saved(a, fig(**MILLIONS))
    with a.store.change() as data:
        figs = data["listings"][0]["outside"]
        check_outside(figs)
        clean_saved([dict(f) for f in figs], SPEC, TODAY)  # an upload re-checks every figure
        for bad in ("hundreds", 6, ""):
            with pytest.raises(PortfolioError):
                check_outside([{**figs[0], "scale": bad}])
        with pytest.raises(PortfolioError):
            clean_saved([{**figs[0], "quote": "Revenue: $205.82"}], SPEC, TODAY)  # the phrase is gone


def test_the_memo_and_listing_text_show_the_label():
    a = actions()
    add(a)
    saved(a, fig(**MILLIONS))
    r = a.results()[0]
    assert "205.82 million (source states figures in millions)" in render_memo(1, 1, r, SPEC, TODAY)


def test_scale_phrases_helper():
    assert [(set(p.names)) for p in scale_phrases("Revenue ($ in millions): 5")] == [{"millions"}]
    assert scale_phrases("Revenue: $5") == []
    assert len(scale_phrases("in thousands ... $000")) == 2
    assert [set(p.names) for p in scale_phrases("(in thousands) and in millions")] == [{"thousands"}, {"millions"}]
    (p,) = scale_phrases("Revenue (£ thousands): 5")  # only the scale word is taken out; the sign stays
    assert "Revenue (£ thousands): 5"[p.words[0][0]:p.words[0][1]] == "thousands"


def test_the_texts_name_scale():
    from equanta import connector
    assert '"scale"' in connector.INSTRUCTIONS or "scale" in connector.INSTRUCTIONS
    import inspect
    src = inspect.getsource(connector.build_server)
    assert "thousands" in src and "millions" in src and "billions" in src


# --- review fixes: H1 the currency inside a scale phrase counts ---

def gbp(**over):
    return fig(**{"value": "12,500", "scale": "thousands", "currency": "GBP", "year": 2024, "as_of": "2024",
                  "quote": "Revenue (£ thousands): 12,500", **over})


def test_a_currency_sign_inside_the_scale_phrase_is_the_quotes_currency():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="£|not US dollars"):
        saved(a, fig(value="12,500", scale="thousands", quote="Revenue (£ thousands): 12,500"))  # no currency
    saved(a, gbp())
    u = listing(a).outside_used["revenue"]
    assert u.converted and u.usd == pytest.approx(12_500_000 * 1.25) and u.amount.startswith("£12,500 thousand")
    with pytest.raises(ActionError, match="€|not US dollars"):
        saved(a, fig(value="12.5", scale="millions", quote="Revenue (€ millions) 12.5"))
    with pytest.raises(ActionError, match="\\$"):  # conflicting markers
        saved(a, gbp(value="12,500", quote="Turnover £12,500 ($ thousands)"))
    with pytest.raises(ActionError, match="currency"):  # GBP stated, the quote names none
        saved(a, gbp(quote="Revenue (in thousands): 12,500"))


def test_a_currency_word_in_the_phrase_must_agree_with_the_stated_currency():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="pounds|GBP"):
        saved(a, fig(value="12,500", scale="thousands", quote="Revenue (thousands of pounds): 12,500"))  # as dollars
    saved(a, gbp(quote="Revenue (thousands of pounds): 12,500"))
    assert listing(a).revenue == pytest.approx(15_625_000)


def test_a_dollar_phrase_still_saves_in_dollars():
    a = actions()
    add(a)
    saved(a, fig(value="12,500", scale="thousands", quote="Revenue ($000): $12,500"))
    assert listing(a).revenue == pytest.approx(12_500_000)


# --- H2 digits next to the value, and no bare "000" ---

@pytest.mark.parametrize("value", ["500", "1", "000"])
def test_digits_next_to_the_value_across_a_separator_are_refused(value):
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="digits|another number|not in the quote|not a plain"):
        saved(a, fig(value=value, scale="thousands", quote="Revenue (in thousands) $1 500 000"))
    with pytest.raises(ActionError, match="digits|another number|not in the quote"):
        saved(a, fig(value=value, scale="thousands", quote="Revenue (in thousands) $1'500'000"))


def test_a_value_glued_to_a_letter_is_refused():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="glued|scale of its own"):
        saved(a, fig(value="205.82", scale="millions", quote="Revenue (in millions): $205.82x"))


# --- M2 one clause, one number, a sane size ---

def test_the_phrase_and_the_value_must_be_in_one_clause():
    a = actions()
    add(a)
    for quote, value, scale in [
        ("Revenue $5,200,000. Headcount (in thousands): 3", "3", "thousands"),
        ("Revenue $5,200,000. Headcount (in thousands): 3", "5,200,000", "thousands"),
        ("Revenue (in thousands). Total 205.8", "205.8", "thousands"),
        ("Revenue (in thousands); total 205.8", "205.8", "thousands"),
        ("Revenue (in thousands)? total 205.8", "205.8", "thousands"),
        ("Revenue 205.8! Costs (in thousands)", "205.8", "thousands"),
    ]:
        with pytest.raises(ActionError):
            saved(a, fig(value=value, scale=scale, quote=quote))
    saved(a, fig(value="205.8", scale="thousands", quote="Revenue (in thousands): 205.8"))  # decimals are not ends


@pytest.mark.parametrize("quote", [
    "Revenue (in thousands) 205.8 up from 190.2",
    "Revenue 205.8 (in thousands), costs 100",
    "Revenue (in thousands): 205.8 vs 190",
])
def test_another_amount_in_the_quote_is_refused(quote):
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="another number"):
        saved(a, fig(value="205.8", scale="thousands", quote=quote))


@pytest.mark.parametrize("quote", [
    "Revenue for 2024 (in thousands): 205.8",
    "Revenue in December 2024 (in thousands): 205.8",
    "Revenue 31 December 2024 (in thousands): 205.8",
    "FY2024 revenue (in thousands): 205.8",
    "FY 2024 revenue (in thousands) 205.8",
    "Revenue (in thousands) in 2024: 205.8",
])
def test_a_year_or_a_date_is_not_another_amount(quote):
    a = actions()
    add(a)
    saved(a, fig(value="205.8", scale="thousands", quote=quote, as_of="2025"))
    assert listing(a).revenue == pytest.approx(205_800)


def test_a_year_that_is_not_after_a_month_or_in_or_for_is_another_number():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="another number"):
        saved(a, fig(value="205.8", scale="thousands", quote="Revenue 2024 (in thousands): 205.8"))


def test_a_scaled_figure_above_the_cap_or_with_its_own_comma_groups_is_refused():
    a = actions()
    add(a)
    with pytest.raises(ActionError, match="33,500,000|too large|already"):
        saved(a, fig(value="33,500,000", scale="thousands", quote="Revenue $33,500,000 in thousands"))
    with pytest.raises(ActionError, match="more than|above|too large"):
        saved(a, fig(value="10.5", scale="billions", quote="Revenue (in billions): 10.5"))
    saved(a, fig(value="9.9", scale="billions", quote="Revenue (in billions): 9.9"))  # under the cap
    assert listing(a).revenue == pytest.approx(9.9e9)
    assert SPEC.sanity.max_scaled_amount == 10_000_000_000


# --- Low: a saved scale with a lettered value is refused on load ---

def test_a_saved_scale_with_a_lettered_value_is_refused_on_load():
    a = actions()
    add(a)
    saved(a, fig(**MILLIONS))
    with a.store.change() as data:
        f = data["listings"][0]["outside"][0]
        for bad in ("$1.8M", "205.82 million", "-5", ""):
            with pytest.raises(PortfolioError):
                check_outside([{**f, "value": bad}])
