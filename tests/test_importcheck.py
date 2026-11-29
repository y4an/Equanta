"""The strict check for a portfolio uploaded to the online store (stricter than a local file)."""

import copy

import pytest

from conftest import DEFAULT
from equanta import importcheck
from equanta.importcheck import check_import
from equanta.portfolio import PortfolioError, validate

FIELDS = {"name": "Harbor Pest Control", "asking_price": "$1.1M", "revenue": "2.4 million", "sde": "380k",
          "industry": "pest control", "years_in_business": "14", "reason_for_sale": "Retiring",
          "seller_financing_pct": "10%"}


def listing(n, **extra):
    return {
        "id": n, "added": "2026-11-01", "source_url": f"https://example.com/listing/{n}",
        "fields": {**FIELDS, "name": f"Business {n}"}, "quotes": {"sde": "Cash Flow: $380K"},
        "status": "contacted", "note": "Called the broker", "status_changed": "2026-11-02",
        "history": [{"date": "2026-11-03", "changes": {"sde": ["300k", "380k"]}, "quotes": {"sde": "old"}}],
        "gone": "", "last_checked": "2026-11-03",
        "research": {"deep": {"date": "2026-11-04", "researchers": 4, "brand": "Harbor", "findings": [
            {"topic": "market", "text": "Steady demand.", "signal": "good",
             "sources": [{"title": "Report", "url": "https://example.com/report"}]}]}},
        "ratings": {"hands_off": {"score": 85, "date": "2026-11-05", "reason": "A manager runs routes.",
                                   "evidence": [f"https://example.com/listing/{n}"]}},
        **extra,
    }


def doc():
    archived = listing(3, removed="2026-11-06")
    return {"version": 1, "next_id": 4, "listings": [listing(1), listing(2)], "archived": [archived]}


def refused(d):
    # validate first, as the API does; then the strict check must refuse
    with pytest.raises(PortfolioError) as e:
        check_import(validate(d), DEFAULT)
    return str(e.value)


def test_a_full_good_document_passes_and_is_returned_as_is():
    d = doc()
    before = copy.deepcopy(d)
    assert check_import(validate(d), DEFAULT) is d
    assert d == before


def test_an_empty_portfolio_passes():
    assert check_import(validate({"version": 1, "next_id": 1, "listings": []}), DEFAULT)


UNKNOWN_PLACES = {
    "top": lambda d: d.update(extra=1),
    "listing": lambda d: d["listings"][0].update(extra=1),
    "archived listing": lambda d: d["archived"][0].update(extra=1),
    "history": lambda d: d["listings"][0]["history"][0].update(extra=1),
    "research run": lambda d: d["listings"][0]["research"]["deep"].update(extra=1),
    "finding": lambda d: d["listings"][0]["research"]["deep"]["findings"][0].update(extra=1),
    "source": lambda d: d["listings"][0]["research"]["deep"]["findings"][0]["sources"][0].update(extra=1),
    "rating": lambda d: d["listings"][0]["ratings"]["hands_off"].update(extra=1),
}


@pytest.mark.parametrize("place", UNKNOWN_PLACES)
def test_unknown_key_refused_at_every_level(place):
    d = doc()
    UNKNOWN_PLACES[place](d)
    assert refused(d) == importcheck.UNKNOWN_KEY


def test_a_deeply_nested_value_under_an_unknown_key_is_refused_without_a_crash():
    deep = []
    for _ in range(600):
        deep = [deep]
    d = doc()
    d["listings"][0]["extra"] = deep
    assert refused(d) == importcheck.UNKNOWN_KEY


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_numbers_refused(bad):
    d = doc()
    d["listings"][0]["ratings"]["hands_off"]["score"] = bad
    # the strict check must refuse on its own, whatever validate does
    with pytest.raises(PortfolioError) as e:
        check_import(d, DEFAULT)
    assert str(e.value) == importcheck.NOT_FINITE


@pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://example.com/x", "https://exa mple.com", "//x.com/y"])
def test_unsafe_listing_link_refused(url):
    d = doc()
    d["listings"][0]["source_url"] = url
    assert refused(d) == importcheck.UNSAFE_LINK


def test_blank_listing_link_allowed():
    d = doc()
    d["listings"][0]["source_url"] = ""
    assert check_import(validate(d), DEFAULT)


def test_id_with_more_than_18_digits_refused():
    d = doc()
    d["listings"][0]["id"] = 10**18  # 19 digits
    d["next_id"] = 10**18 + 1
    assert refused(d) == importcheck.ID_TOO_BIG
    d = doc()
    d["next_id"] = 10**18
    assert refused(d) == importcheck.ID_TOO_BIG


def test_id_with_18_digits_is_fine():
    d = doc()
    d["listings"][0]["id"] = 10**18 - 2
    d["next_id"] = 10**18 - 1
    assert check_import(validate(d), DEFAULT)


def test_next_id_must_be_above_every_id_including_archived():
    d = doc()
    d["next_id"] = 3  # the archived listing is #3
    with pytest.raises(PortfolioError):
        validate(d)  # the local-file check already says so
    with pytest.raises(PortfolioError) as e:
        check_import(d, DEFAULT)  # and the strict check does not depend on it
    assert str(e.value) == importcheck.NEXT_ID


def test_same_link_twice_among_live_listings_refused():
    d = doc()
    d["listings"][1]["source_url"] = d["listings"][0]["source_url"] + "?utm_source=x"  # same page
    assert refused(d) == importcheck.DUPLICATE_LINK


def test_same_link_in_the_archive_is_fine():
    d = doc()
    d["archived"][0]["source_url"] = d["listings"][0]["source_url"]
    assert check_import(validate(d), DEFAULT)


def test_overlong_texts_refused():
    cases = [
        lambda d: d["listings"][0].update(note="n" * (DEFAULT.note_max_chars + 1)),
        lambda d: d["archived"][0].update(note="n" * (DEFAULT.note_max_chars + 1)),
        lambda d: d["listings"][0]["ratings"]["hands_off"].update(
            reason="r" * (DEFAULT.factors.reason_max_chars + 1)),
        lambda d: d["listings"][0]["research"]["deep"]["findings"][0].update(
            text="t" * (DEFAULT.research.finding_max_chars + 1)),
        lambda d: d["listings"][0]["research"]["deep"]["findings"][0]["sources"][0].update(
            title="s" * (DEFAULT.research.source_title_max_chars + 1)),
    ]
    for edit in cases:
        d = doc()
        edit(d)
        assert refused(d) == importcheck.TOO_LONG


def test_texts_at_the_limit_are_fine():
    d = doc()
    d["listings"][0]["note"] = "n" * DEFAULT.note_max_chars
    d["listings"][0]["ratings"]["hands_off"]["reason"] = "r" * DEFAULT.factors.reason_max_chars
    assert check_import(validate(d), DEFAULT)


def test_refusals_never_echo_the_document():
    d = doc()
    d["listings"][0]["source_url"] = "javascript:SECRET-TEXT"
    assert "SECRET" not in refused(d)
    d = doc()
    d["listings"][0]["SECRET-KEY"] = 1
    assert "SECRET" not in refused(d)
