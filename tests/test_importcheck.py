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
    d["listings"][0]["ratings"]["hands_off"]["evidence"] = ["https://example.com/report"]  # no own link to cite
    assert check_import(validate(d), DEFAULT)


def test_ids_and_next_id_stay_below_the_last_18_digit_number():
    top = 10**(importcheck.MAX_ID_DIGITS - 1)  # adds can then never reach a 19-digit ID
    d = doc()
    d["listings"][0]["id"] = 10**18  # 19 digits
    d["next_id"] = 10**18 + 1
    assert refused(d) == importcheck.ID_TOO_BIG
    d = doc()
    d["next_id"] = top + 1
    assert refused(d) == importcheck.ID_TOO_BIG
    d = doc()
    d["listings"][0]["id"] = top  # next_id would have to be above it, so too big
    d["next_id"] = top + 1
    assert refused(d) == importcheck.ID_TOO_BIG


def test_next_id_at_the_limit_is_fine():
    top = 10**(importcheck.MAX_ID_DIGITS - 1)
    d = doc()
    d["listings"][0]["id"] = top - 1
    d["next_id"] = top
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
    d["archived"][0]["ratings"]["hands_off"]["evidence"] = [d["listings"][0]["source_url"]]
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


# --- bad text anywhere ---

BAD_TEXTS = {"nul": "ab\x00cd", "lone surrogate": "ab\ud800cd"}


@pytest.mark.parametrize("bad", BAD_TEXTS.values(), ids=BAD_TEXTS)
def test_nul_and_lone_surrogate_refused_in_values(bad):
    places = [
        lambda d: d["listings"][0]["fields"].update(name=bad),
        lambda d: d["listings"][0]["quotes"].update(sde=bad),
        lambda d: d["listings"][0].update(note=bad),
        lambda d: d["archived"][0].update(note=bad),
        lambda d: d["listings"][0]["history"][0]["changes"].update(sde=["a", bad]),
        lambda d: d["listings"][0]["research"]["deep"]["findings"][0].update(text=bad),
        lambda d: d["listings"][0]["ratings"]["hands_off"].update(reason=bad),
    ]
    for edit in places:
        d = doc()
        edit(d)
        assert refused(d) == importcheck.BAD_TEXT


@pytest.mark.parametrize("bad", BAD_TEXTS.values(), ids=BAD_TEXTS)
def test_nul_and_lone_surrogate_refused_in_keys(bad):
    # on its own, whatever the other checks do
    with pytest.raises(PortfolioError) as e:
        importcheck._check_text({"listings": [{"extra": {bad: 1}}]})
    assert str(e.value) == importcheck.BAD_TEXT


def test_ordinary_text_with_accents_and_emoji_is_fine():
    d = doc()
    d["listings"][0]["note"] = "Café owner, très bien \U0001f600 \u2014 call back"
    assert check_import(validate(d), DEFAULT)


# --- the limits research and ratings are saved under ---

def test_too_many_findings_refused():
    d = doc()
    run = d["listings"][0]["research"]["deep"]
    run["findings"] = [run["findings"][0]] * (DEFAULT.research.max_findings + 1)
    assert "findings" in refused(d)


def test_too_many_sources_in_a_finding_refused():
    d = doc()
    f = d["listings"][0]["research"]["deep"]["findings"][0]
    f["sources"] = [{"title": "t", "url": f"https://example.com/s{i}"}
                    for i in range(DEFAULT.research.max_sources_per_finding + 1)]
    assert "sources" in refused(d)


def test_findings_and_sources_at_the_limit_are_fine():
    d = doc()
    f = d["listings"][0]["research"]["deep"]["findings"][0]
    f["sources"] = [{"title": "t", "url": f"https://example.com/s{i}"}
                    for i in range(DEFAULT.research.max_sources_per_finding)]
    d["listings"][0]["research"]["deep"]["findings"] = [f] * DEFAULT.research.max_findings
    assert check_import(validate(d), DEFAULT)


@pytest.mark.parametrize("n", [0, -1, DEFAULT.research.max_researchers + 1])
def test_researchers_outside_the_range_refused(n):
    d = doc()
    d["listings"][0]["research"]["deep"]["researchers"] = n
    assert "researchers" in refused(d)


@pytest.mark.parametrize("n", [1, DEFAULT.research.max_researchers])
def test_researchers_in_range_fine(n):
    d = doc()
    d["listings"][0]["research"]["deep"]["researchers"] = n
    assert check_import(validate(d), DEFAULT)


def test_rating_evidence_must_be_the_listings_own_link_or_its_research_source():
    d = doc()
    r = d["listings"][0]["ratings"]["hands_off"]
    r["evidence"] = ["https://example.com/report"]  # a saved research source of this listing
    assert check_import(validate(d), DEFAULT)
    r["evidence"] = [d["listings"][0]["source_url"] + "?utm_source=x"]  # same page, tracking added
    assert check_import(validate(d), DEFAULT)
    r["evidence"] = ["https://example.com/elsewhere"]
    assert "evidence" in refused(d)
    r["evidence"] = [d["listings"][1]["source_url"]]  # another listing's link is not this one's
    assert "evidence" in refused(d)


def test_too_many_evidence_links_refused():
    d = doc()
    d["listings"][0]["ratings"]["hands_off"]["evidence"] = (
        [d["listings"][0]["source_url"]] * (DEFAULT.research.max_sources_per_finding + 1))
    assert "evidence" in refused(d)


def test_archived_listings_are_held_to_the_same_limits():
    d = doc()
    d["archived"][0]["ratings"]["hands_off"]["evidence"] = ["https://example.com/elsewhere"]
    assert "evidence" in refused(d)
