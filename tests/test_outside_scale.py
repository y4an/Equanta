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
    ("thousands", "(in thousands)"), ("thousands", "$000"), ("thousands", "'000"), ("thousands", "000s"),
    ("thousands", "($ thousands)"), ("millions", "in millions"), ("millions", "($ millions)"),
    ("millions", "$ in millions"), ("millions", "(in millions)"), ("billions", "in billions"),
])
def test_the_phrases_that_state_a_scale(scale, phrase):
    a = actions()
    add(a)
    saved(a, fig(value="12.5", quote=f"Revenue {phrase}: 12.5", scale=scale))
    power = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}[scale]
    assert listing(a).revenue == pytest.approx(12.5 * power)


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
    assert [(set(n)) for _, _, n in scale_phrases("Revenue ($ in millions): 5")] == [{"millions"}]
    assert scale_phrases("Revenue: $5") == []
    assert len(scale_phrases("in thousands ... $000")) == 2
    assert [set(n) for _, _, n in scale_phrases("(in thousands) and in millions")] == [{"thousands"}, {"millions"}]


def test_the_texts_name_scale():
    from equanta import connector
    assert '"scale"' in connector.INSTRUCTIONS or "scale" in connector.INSTRUCTIONS
    import inspect
    src = inspect.getsource(connector.build_server)
    assert "thousands" in src and "millions" in src and "billions" in src
