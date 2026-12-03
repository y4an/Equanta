"""Outside figures (B57): real figures found outside a listing fill its blanks and count in its
score, each labelled and capped by how far it can be trusted. Pinned to SPEC, whose [outside]
numbers are the approved ones (weights 1 / .75 / .5 / .25, cap 60, old after 3 years)."""

import copy
import io
import json
from dataclasses import replace
from wsgiref.util import setup_testing_defaults

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta import portfolio
from equanta.actions import ActionError, Actions
from equanta.config import ConfigError, parse_config
from equanta.export import COLUMNS, ranked_csv
from equanta.importcheck import check_import
from equanta.memo import render_memo
from equanta.outside import check_outside
from equanta.portfolio import PortfolioError, to_listings
from equanta.report import DISCLAIMER, ranked_table
from equanta.scoring import completeness, score_all
from equanta.store import FileStore, MemoryStore
from equanta.web.views import listing as listing_view, portfolio as portfolio_view
from equanta.web.views.common import e

TODAY = "2026-12-01"
URL = "https://example.com/listing/1"
CH = "https://find-and-update.company-information.service.gov.uk/company/123"
ZI = "https://www.zoominfo.com/c/harbor"
EVIL = '<script>alert(1)</script> "q" \'s\' & more'
BASE = dict(name="Harbor HVAC", asking_price="$600,000", sde="200k", industry="hvac",
            years_in_business="12", reason_for_sale="Retiring")
QUOTES = {"asking_price": "Asking price: $600,000", "sde": "SDE: 200k", "years_in_business": "12 years"}


def actions(cfg=SPEC) -> Actions:
    return Actions(MemoryStore(), cfg, today=lambda: TODAY)


def add(a: Actions, source_url: str = URL, **over) -> int:
    fields = {**BASE, **over}
    quotes = {k: v for k, v in QUOTES.items() if k in fields and fields[k] == BASE.get(k)}
    for k, v in fields.items():  # a quote for any other number the test sets
        if k in ("asking_price", "revenue", "sde", "years_in_business") and k not in quotes and v:
            quotes[k] = f"{k}: {v}"
    return a.add_listing(fields, quotes, source_url).listing_id


def fig(field="revenue", value="$1,500,000", kind="reported", quote="Turnover: $1,500,000",
        title="Companies House", as_of="2025", url=CH, **kw) -> dict:
    return {"field": field, "value": value, "kind": kind, "quote": quote, "source_title": title,
            "as_of": as_of, "source_url": url, **kw}


def scored(a: Actions):
    return a.results()


def one(a: Actions):
    return a.results()[0]


# --- config ---

def test_spec_has_the_outside_numbers():
    o = SPEC.outside
    assert (o.weight_reported, o.weight_derived, o.weight_estimate, o.weight_benchmark) == (1.0, 0.75, 0.5, 0.25)
    assert o.estimate_cap == 60 and o.stale_years == 3
    assert [o.weight(k) for k in ("reported", "derived", "estimate", "benchmark")] == [1.0, 0.75, 0.5, 0.25]


def _data(path="config.toml"):
    import tomllib
    from conftest import ROOT
    return tomllib.loads((ROOT / path).read_text(encoding="utf-8"))


@pytest.mark.parametrize("key,value", [
    ("weight_reported", 1.5), ("weight_benchmark", -0.1), ("weight_estimate", 0.9),  # rises above derived
    ("estimate_cap", 101), ("stale_years", -1), ("max_figures", 0), ("title_max_chars", 1.5),
    ("chip_title_max_chars", 0), ("note_max_chars", True), ("url_max_chars", 0), ("url_max_chars", 2.5),
])
def test_bad_outside_settings_are_refused(key, value):
    data = _data()
    data["outside"][key] = value
    with pytest.raises(ConfigError):
        parse_config(data)


def test_outside_section_is_required():
    data = _data()
    del data["outside"]
    with pytest.raises(ConfigError, match="outside"):
        parse_config(data)


def test_every_outside_number_has_a_source_or_assumption_marker():
    from conftest import ROOT
    text = (ROOT / "config.toml").read_text(encoding="utf-8")
    block = text[text.index("[outside]"):text.index("[sanity]")]
    keys = [l for l in block.splitlines() if "=" in l and not l.lstrip().startswith("#")]
    assert len(keys) == 11
    for line in keys:
        if not line.startswith("weight_reported"):  # a filing counts in full: the section note says so
            assert "ASSUMPTION" in line, line
    assert "Chairman, 2026-12-01" in block  # who set the spec (the internal board id is not in this public file)


# --- the store: separate from listing text, re-parsed on every read ---

def test_figures_are_stored_next_to_the_listing_never_in_its_text():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig()])
    data = a.store.read()
    entry = data["listings"][0]
    assert entry["fields"]["revenue"] == ""  # listing text untouched
    saved = entry["outside"][0]
    assert saved["field"] == "revenue" and saved["value"] == "$1,500,000" and saved["kind"] == "reported"
    assert saved["quote"] == "Turnover: $1,500,000" and saved["source_url"] == CH
    assert saved["source_title"] == "Companies House" and saved["as_of"] == "2025" and saved["added"] == TODAY


def test_figures_are_reparsed_on_every_read():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig()])
    assert one(a).listing.revenue == 1_500_000
    # a hand edit of the saved value changes the next read
    with a.store.change() as data:
        data["listings"][0]["outside"][0]["value"] = "2M"
    assert one(a).listing.revenue == 2_000_000
    # an edit that no longer parses is skipped, not trusted
    with a.store.change() as data:
        data["listings"][0]["outside"][0]["value"] = "lots"
    r = one(a)
    assert r.listing.revenue is None and not r.listing.outside_used


def test_saving_the_same_field_source_and_date_replaces_it_others_stay():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(), fig("sde", "$250,000", quote="Profit $250,000", title="Press")])
    a.save_outside_figures(lid, [fig(value="$1,600,000", quote="Turnover: $1,600,000")])
    figs = a.store.read()["listings"][0]["outside"]
    assert sorted((f["field"], f["value"]) for f in figs) == [("revenue", "$1,600,000"), ("sde", "$250,000")]


def test_figure_limit_applies_to_the_whole_saved_list():
    cfg = replace(SPEC, outside=replace(SPEC.outside, max_figures=2))
    a = actions(cfg)
    lid = add(a)
    a.save_outside_figures(lid, [fig(as_of="2025"), fig(as_of="2024")])
    with pytest.raises(ActionError, match="limit"):
        a.save_outside_figures(lid, [fig(as_of="2023")])
    with pytest.raises(ActionError, match="limit"):
        a.save_outside_figures(lid, [fig(as_of=str(y)) for y in (2020, 2021, 2022)])


def test_source_link_length_capped():
    n = SPEC.outside.url_max_chars
    assert n == 500
    at = "https://example.com/" + "a" * (n - 20)
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(url=at)])  # at the limit: accepted
    with pytest.raises(ActionError, match=r"outside\.url_max_chars"):
        a.save_outside_figures(lid, [fig(url=at + "a" * 21)])


def test_an_uploaded_figure_with_an_over_limit_link_is_refused():
    n = SPEC.outside.url_max_chars
    at = "https://example.com/" + "a" * (n - 20)
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(url=at)])
    doc = a.store.read()
    assert check_import(portfolio.validate(copy.deepcopy(doc)), SPEC) == doc
    doc["listings"][0]["outside"][0]["source_url"] = at + "a" * 21
    with pytest.raises(PortfolioError):
        check_import(portfolio.validate(copy.deepcopy(doc)), SPEC)


def test_a_hand_edited_file_with_a_bad_figure_is_refused_on_load(tmp_path):
    a = Actions(FileStore(tmp_path), SPEC, today=lambda: TODAY)
    lid = add(a)
    a.save_outside_figures(lid, [fig()])
    path = tmp_path / "portfolio.json"
    doc = json.loads(path.read_text())
    doc["listings"][0]["outside"][0]["source_url"] = "javascript:alert(1)"
    path.write_text(json.dumps(doc))
    with pytest.raises(PortfolioError):
        portfolio.load(path)


def test_saved_file_shape_check():
    check_outside([])
    with pytest.raises(PortfolioError):
        check_outside("x")
    with pytest.raises(PortfolioError):
        check_outside([{"field": "name"}])


# --- filling: the listing's own figure wins, then best kind, then newest ---

def test_a_blank_field_takes_the_outside_figure_and_clears_its_missing_flag():
    a = actions()
    lid = add(a)
    assert any(i.field == "revenue" for i in one(a).listing.issues)
    a.save_outside_figures(lid, [fig()])
    r = one(a)
    assert r.listing.revenue == 1_500_000
    assert not any(i.field == "revenue" for i in r.listing.issues)
    assert r.metrics.price_to_revenue == pytest.approx(0.4)
    assert r.listing.outside_used["revenue"].source_title == "Companies House"


def test_an_unreadable_listing_field_takes_the_outside_figure():
    a = actions()
    lid = add(a, revenue="lots")
    a.save_outside_figures(lid, [fig()])
    r = one(a)
    assert r.listing.revenue == 1_500_000 and not r.listing.issues


def test_a_field_the_listing_filled_always_wins():
    a = actions()
    lid = add(a, revenue="1.2M")
    msg = a.save_outside_figures(lid, [fig()])
    r = one(a)
    assert r.listing.revenue == 1_200_000 and not r.listing.outside_used
    assert r.listing.outside and not r.listing.outside[0].used  # kept, not used
    assert "not used" in msg.lower()
    assert not r.uses_outside


def test_best_kind_beats_newer_figure_then_newest_as_of_breaks_a_tie():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [
        fig(kind="estimate", value="$1,900,000", quote="Revenue $1,900,000", title="ZoomInfo", as_of="2026", url=ZI),
        fig(kind="reported", value="$1,400,000", quote="Turnover $1,400,000", as_of="2024", url=CH + "/a"),
    ])
    assert one(a).listing.revenue == 1_400_000  # reported over a newer estimate
    a.save_outside_figures(lid, [fig(kind="reported", value="$1,500,000", quote="Turnover $1,500,000",
                                     as_of="2025", url=CH + "/b")])
    assert one(a).listing.revenue == 1_500_000  # same kind: the newest as_of


def test_an_old_reported_figure_ranks_as_derived_against_a_fresh_one():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [
        fig(kind="reported", value="$1,100,000", quote="Turnover $1,100,000", as_of="2020", url=CH + "/old"),
        fig(kind="estimate", value="$1,900,000", quote="Revenue $1,900,000", title="ZoomInfo", as_of="2026", url=ZI),
    ])
    r = one(a)
    assert r.listing.revenue == 1_100_000  # old reported counts as derived, still better than an estimate
    assert r.listing.outside_used["revenue"].eff_kind == "derived"


def test_figures_go_through_the_same_sanity_checks_as_listing_text():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(value="$10,000", quote="Turnover $10,000")])  # below the SDE
    r = one(a)
    assert any("SDE is larger than revenue" in f for f in r.red_flags)


def test_an_outside_established_year_gives_years_in_business_when_years_are_blank():
    a = actions()
    lid = add(a, years_in_business="")
    a.save_outside_figures(lid, [fig("established_year", "2012", quote="Incorporated 2012",
                                     as_of="2024")])
    r = one(a)
    assert r.listing.years_in_business == 14 and r.listing.outside_used["years_in_business"].field == "established_year"
    assert not any(i.field == "years_in_business" for i in r.listing.issues)


def test_asking_price_from_a_reported_figure_fills_a_blank_price():
    a = actions()
    lid = add(a, asking_price="")
    a.save_outside_figures(lid, [fig("asking_price", "$650,000", quote="Deal value: $650,000",
                                     title="Press release", url="https://news.example/deal")])
    r = one(a)
    assert r.listing.asking_price == 650_000 and r.metrics.multiple == pytest.approx(3.25)


# --- kind weights, the cap and the stale down-weight ---

@pytest.mark.parametrize("kind,have", [("reported", 8), ("derived", 7.75), ("estimate", 7.5), ("benchmark", 7.25)])
def test_completeness_counts_an_outside_field_by_its_kind_weight(kind, have):
    a = actions()
    lid = add(a)
    extra = {"note": "1.5M = 1,500,000 per the accounts"} if kind == "derived" else {}
    a.save_outside_figures(lid, [fig(kind=kind, **extra)])
    r = one(a)
    assert completeness(r.listing, SPEC.outside) == (have, 8)
    part = next(p for p in r.parts if p.name == "Data completeness")
    assert part.score == pytest.approx(100 * have / 8)
    assert part.raw == f"{have:g}/8 fields"


def test_without_outside_figures_completeness_is_unchanged():
    a = actions()
    add(a)
    assert completeness(one(a).listing, SPEC.outside) == (7, 8)


def test_an_old_figure_counts_one_kind_lower_and_says_so():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(as_of="2020")])  # reported, 6 years old
    r = one(a)
    f = r.listing.outside_used["revenue"]
    assert (f.kind, f.eff_kind, f.stale) == ("reported", "derived", True)
    assert completeness(r.listing, SPEC.outside) == (7.75, 8)
    assert "old figure" in f.chip
    assert "old figure" in render_memo(1, 1, r, SPEC, TODAY)


def test_a_figure_inside_the_limit_is_not_old_and_the_bottom_kind_stays_put():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(as_of="2024")])  # two years
    assert one(a).listing.outside_used["revenue"].eff_kind == "reported"
    a.save_outside_figures(lid, [fig(kind="benchmark", as_of="2000", url=ZI, title="Trade body", value="$1,000,000",
                                     quote="Typical $1,000,000")])
    old = [f for f in one(a).listing.outside if f.kind == "benchmark"][0]
    assert old.stale and old.eff_kind == "benchmark"


STRONG = dict(asking_price="$400,000", sde="200k", years_in_business="15", industry="hvac")


def _strong(kind, **kw):
    a = actions()
    lid = add(a, **STRONG)
    a.save_outside_figures(lid, [fig(kind=kind, **kw)])
    return a, one(a)


@pytest.mark.parametrize("kind", ["estimate", "benchmark"])
def test_an_estimate_or_benchmark_caps_both_scores(kind):
    _, r = _strong(kind)
    assert r.raw_total > SPEC.outside.estimate_cap  # without the cap it would score higher
    assert r.capped and r.cap == 60 and r.cap_kind == "outside"
    assert r.total == 60 and r.full_total <= 60
    assert "capped at 60" in r.cap_reason


@pytest.mark.parametrize("kind,extra", [("reported", {}), ("derived", {"note": "1.5M = 1,500,000 per the accounts"})])
def test_reported_or_derived_figures_have_no_cap(kind, extra):
    _, r = _strong(kind, **extra)
    assert r.cap is None and not r.capped and r.total > SPEC.outside.estimate_cap


def test_the_cap_only_follows_price_revenue_or_sde():
    a = actions()
    lid = add(a, **STRONG, revenue="1.5M")
    a.save_outside_figures(lid, [fig("years_in_business", "20", kind="estimate", quote="Around 20 years",
                                     title="ZoomInfo", url=ZI)])
    r = one(a)  # years are the listing's own, so the estimate is unused and nothing caps
    assert r.cap is None
    b = actions()
    lid = add(b, **{**STRONG, "years_in_business": ""}, revenue="1.5M")
    b.save_outside_figures(lid, [fig("years_in_business", "20", kind="estimate", quote="Around 20 years",
                                     title="ZoomInfo", url=ZI)])
    r = one(b)  # an estimated age is flagged and kept in the issues group, but price/revenue/SDE are not estimates
    assert r.listing.years_in_business == 20 and r.cap is None and r.has_data_issues


def test_an_old_derived_sde_counts_as_an_estimate_and_caps():
    a = actions()
    lid = add(a, **{**STRONG, "sde": ""}, revenue="1.5M")
    a.save_outside_figures(lid, [fig("sde", "$200,000", kind="derived", quote="Operating profit $200,000",
                                     as_of="2020", note="reported profit 200,000", title="Annual report")])
    r = one(a)
    assert r.listing.outside_used["sde"].eff_kind == "estimate"
    assert r.cap_kind == "outside" and r.has_data_issues


def test_the_lower_cap_wins_when_the_margin_cap_also_applies():
    a = actions()
    lid = add(a, **STRONG)
    # revenue 300k with sde 200k is a 67% margin: the margin cap (50) is lower than the outside cap (60)
    a.save_outside_figures(lid, [fig(kind="estimate", value="$300,000", quote="Revenue $300,000",
                                     title="ZoomInfo", url=ZI)])
    r = one(a)
    assert r.cap == 50 and r.cap_kind == "margin"
    assert any("Revenue is an estimate (ZoomInfo), check it" in f for f in r.flags)  # still listed


def test_a_configured_outside_cap_below_the_margin_cap_binds_and_restates_the_flag():
    cfg = replace(SPEC, outside=replace(SPEC.outside, estimate_cap=40))
    a = actions(cfg)
    lid = add(a, **STRONG)
    a.save_outside_figures(lid, [fig(kind="estimate", title="ZoomInfo", url=ZI)])
    r = one(a)
    assert r.cap == 40 and r.cap_kind == "outside"
    assert r.flags[0] == r.cap_reason and sum("is an estimate" in f for f in r.flags) == 1  # said once


# --- ranking: the data-issues group ---

def test_reported_and_derived_figures_clear_missing_but_estimates_keep_the_warning():
    a = actions()
    l1 = add(a, source_url=URL + "/1", name="Reported Co")
    l2 = add(a, source_url=URL + "/2", name="Estimate Co", sde="250k", asking_price="$500,000")
    l3 = add(a, source_url=URL + "/3", name="Derived Co", sde="180k", asking_price="$450,000")
    a.save_outside_figures(l1, [fig()])
    a.save_outside_figures(l2, [fig(kind="estimate", title="ZoomInfo", url=ZI)])
    a.save_outside_figures(l3, [fig(kind="derived", note="1.5M = 1,500,000 in the accounts")])
    by = {r.listing.name: r for r in a.results()}
    assert not by["Reported Co"].has_data_issues and not by["Derived Co"].has_data_issues
    assert by["Estimate Co"].has_data_issues
    assert any("Revenue is an estimate (ZoomInfo), check it" in f for f in by["Estimate Co"].flags)
    # clean rows rank above the warned row, however it scores
    order = [r.listing.name for r in a.results()]
    assert order.index("Estimate Co") == len(order) - 1


def test_a_benchmark_keeps_the_row_in_the_issues_group_with_its_flag_line():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(kind="benchmark", title="Trade body", url=ZI)])
    r = one(a)
    assert r.has_data_issues
    assert any("Revenue is a benchmark (Trade body), check it" in f for f in r.flags)


# --- saving: the checks ---

def refused(a: Actions, lid: int, figure: dict, match: str):
    before = copy.deepcopy(a.store.read())
    with pytest.raises(ActionError, match=match):
        a.save_outside_figures(lid, [figure])
    assert a.store.read() == before  # nothing saved


def test_a_value_that_is_not_in_its_quote_is_refused():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value="$1,500,000", quote="Turnover: $1,900,000"), "does not appear in the quote")
    refused(a, lid, fig(value="$1,500,000", quote="Turnover rose"), "does not appear in the quote")
    refused(a, lid, fig(quote=""), "no quote")


def test_the_quote_check_is_the_listing_quote_check():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(value="1.5M", quote="Turnover of $1.5 million")])  # same reading as a listing
    refused(a, lid, fig(value="-5", quote="Turnover 5", as_of="2024", url=CH + "/n"), "does not appear")
    refused(a, lid, fig(value="lots", quote="lots of money"), "not a value")


def test_a_negative_revenue_is_not_a_value_for_revenue():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value="-$50,000", quote="Turnover -$50,000"), "not a value")


def test_a_derived_figure_needs_its_arithmetic_and_may_show_the_result_there():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(kind="derived"), "needs a note")
    a.save_outside_figures(lid, [fig(kind="derived", value="$180,000", quote="Turnover $1.8M, margin 10%",
                                     note="turnover 1.8M x reported margin 10% = $180,000", field="revenue")])
    refused(a, lid, fig(kind="derived", value="$999,000", quote="Turnover $1.8M, margin 10%", as_of="2024",
                        note="turnover 1.8M x 10% = 180,000"), "does not appear")


@pytest.mark.parametrize("url", ["ftp://example.com/x", "javascript:alert(1)", "file:///etc/passwd",
                                 "example.com/x", "https://exa mple.com/x", "https://example.com/<x>", ""])
def test_only_http_sources_are_accepted(url):
    a = actions()
    lid = add(a)
    refused(a, lid, fig(url=url), "link|source")


@pytest.mark.parametrize("field,value,quote,kind", [
    ("asking_price", "$650,000", "Valued at $650,000", "estimate"),
    ("asking_price", "$650,000", "Valued at $650,000", "benchmark"),
    ("asking_price", "$650,000", "Deal $650,000, from 10 x $65,000", "derived"),
    ("sde", "$200,000", "Profit $200,000", "estimate"),
    ("sde", "$200,000", "Profit $200,000", "benchmark"),
    ("years_in_business", "12", "12 years", "benchmark"),
])
def test_each_field_accepts_only_its_allowed_kinds(field, value, quote, kind):
    a = actions()
    lid = add(a, asking_price="", sde="", years_in_business="")
    refused(a, lid, fig(field, value, kind, quote, note="note 12"), "accepts only")


def test_asking_price_is_reported_only_and_says_why():
    a = actions()
    lid = add(a, asking_price="")
    with pytest.raises(ActionError, match="never estimates what a business is worth"):
        a.save_outside_figures(lid, [fig("asking_price", "$650,000", "estimate", "Valued at $650,000")])
    a.save_outside_figures(lid, [fig("asking_price", "$650,000", "reported", "Deal value $650,000")])


def test_unknown_fields_kinds_and_parts_are_refused():
    a = actions()
    lid = add(a)
    refused(a, lid, fig("employees", "50", quote="50 staff"), "field must be one of")
    refused(a, lid, fig(kind="rumour"), "kind must be one of")
    refused(a, lid, {**fig(), "extra": "x"}, "unknown parts")
    refused(a, lid, fig(as_of="last year"), "as_of")
    refused(a, lid, fig(as_of="2999"), "as_of")
    refused(a, lid, fig(as_of="2025-02-30"), "as_of")
    refused(a, lid, fig(as_of="1600"), "as_of")
    with pytest.raises(ActionError):
        a.save_outside_figures(lid, [])
    with pytest.raises(ActionError):
        a.save_outside_figures(99, [fig()])
    with pytest.raises(ActionError):
        a.save_outside_figures(lid, ["revenue"])


@pytest.mark.parametrize("bad", [
    {"quote": "Turnover $1,500,000, contact jane.doe@example.com"},
    {"quote": "Turnover $1,500,000, call +44 20 7946 0958"},
    {"quote": "Turnover $1,500,000, call (555) 123-4567"},
    {"quote": "Turnover $1,500,000 555-123-4567"},
    {"source_url": "https://www.linkedin.com/in/jane-doe"},
    {"source_title": "Jane Doe jane@example.com"},
])
def test_personal_data_is_refused(bad):
    a = actions()
    lid = add(a)
    refused(a, lid, fig(**bad), "personal data")


def test_money_and_year_lists_are_not_mistaken_for_phone_numbers():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(quote="Turnover 2024 2023 2022 $1,500,000 $1,400,000")])


def test_text_is_cleaned_to_one_line_and_title_falls_back_to_the_host():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(quote="Turnover:\n\t$1,500,000\x00 ", title="")])
    f = a.store.read()["listings"][0]["outside"][0]
    assert f["quote"] == "Turnover: $1,500,000" and f["source_title"] == "find-and-update.company-information.service.gov.uk"


def test_limits_on_title_note_and_quote_length():
    a = actions()
    lid = add(a)
    refused(a, lid, fig(title="x" * (SPEC.outside.title_max_chars + 1)), "outside.title_max_chars")
    refused(a, lid, fig(kind="derived", note="y" * (SPEC.outside.note_max_chars + 1)), "outside.note_max_chars")
    refused(a, lid, fig(quote="Turnover $1,500,000 " + "z" * 600), "quote too long")


def test_research_never_changes_a_score_but_outside_figures_do():
    a = actions()
    lid = add(a)
    before = one(a).total
    a.save_research(lid, "quick", [{"topic": "market", "text": "Revenue is $1,500,000.",
                                    "sources": [{"title": "t", "url": "https://example.com/r"}]}])
    assert one(a).total == before
    a.save_outside_figures(lid, [fig()])
    assert one(a).total != before


# --- display ---

def _with_figures():
    a = actions()
    l1 = add(a, source_url=URL + "/1", name="Alpha Co")
    l2 = add(a, source_url=URL + "/2", name="Beta Co", sde="250k", asking_price="$500,000")
    add(a, source_url=URL + "/3", name="Gamma Co", revenue="1.2M")
    a.save_outside_figures(l1, [fig()])
    a.save_outside_figures(l2, [fig(kind="estimate", value="$1,900,000", quote="Revenue $1,900,000",
                                    title="ZoomInfo", as_of="2025", url=ZI)])
    return a


def test_the_table_marks_outside_rows_and_warns_on_estimates():
    a = _with_figures()
    table = a.show_portfolio()
    lines = table.splitlines()
    head = next(l for l in lines if l.startswith("| Rank"))
    col = [c.strip() for c in head.strip("|").split("|")].index("Data")
    rows = {line.split("|")[3].strip(): line.strip("|").split("|")[col].strip()
            for line in lines if line.startswith("| ") and "Co" in line and not line.startswith("| Rank")}
    assert rows["Alpha Co"] == "◇"  # reported: marked, not warned
    assert rows["Beta Co"] == "⚠◇"  # estimate: warned and marked
    assert rows["Gamma Co"] == ""  # no outside figure and complete: nothing to mark
    assert "◇ = uses outside figures" in table
    assert "Revenue is an estimate (ZoomInfo), check it" in table


def test_the_memo_has_an_outside_figures_section_with_every_figure_and_the_exact_disclaimer():
    a = _with_figures()
    memo = a.get_memo(next(r.listing.row for r in a.results() if r.listing.name == "Beta Co"))
    assert "## Outside figures" in memo
    assert "Revenue: $1,900,000" in memo and "Estimate 2025 · ZoomInfo" in memo and "as of 2025" in memo
    assert 'Quote: "Revenue $1,900,000"' in memo and f"Source: <{ZI}>" in memo
    assert "filled the blank in Revenue" in memo and "counted as estimate, weight 50%" in memo
    assert "◇ outside: Estimate 2025 · ZoomInfo" in memo  # the inputs table says it too
    assert memo.count(DISCLAIMER) == 2  # near the top, and the closing line
    assert memo.rstrip().endswith(DISCLAIMER)
    assert "Revenue is an estimate (ZoomInfo), check it" in memo


def test_a_memo_without_figures_has_no_outside_section():
    a = actions()
    lid = add(a)
    assert "Outside figures" not in a.get_memo(lid)


def test_a_figure_the_listing_overrides_is_shown_as_not_used():
    a = actions()
    lid = add(a, revenue="1.2M")
    a.save_outside_figures(lid, [fig()])
    memo = a.get_memo(lid)
    assert "Not used" in memo and "◇ outside" not in memo


def test_hostile_text_is_escaped_in_the_memo():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(quote=f"Turnover $1,500,000 {EVIL}", title=EVIL.replace("'", ""))])
    memo = a.get_memo(lid)
    assert "<script>" not in memo and "\\<script\\>" in memo


def test_csv_has_a_figures_from_column():
    a = _with_figures()
    results = a.results()
    text = ranked_csv(results, SPEC)
    header, *rows = [line for line in text.splitlines()]
    assert header.split(",")[-2] == "figures_from" and COLUMNS[-2] == "figures_from"  # dossier comes after it
    import csv
    parsed = {r["name"]: r for r in csv.DictReader(io.StringIO(text))}
    assert parsed["Alpha Co"]["figures_from"] == "revenue: Reported 2025 · Companies House"
    assert parsed["Beta Co"]["figures_from"] == "revenue: Estimate 2025 · ZoomInfo"
    assert parsed["Gamma Co"]["figures_from"] == ""


def test_csv_figures_from_is_safe_to_open_in_a_spreadsheet():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(title="=HYPERLINK(\"http://x\")")])
    import csv
    row = next(csv.DictReader(io.StringIO(ranked_csv(a.results(), SPEC))))
    assert not row["figures_from"].startswith(("=", "+", "-", "@"))


def _html(a: Actions, name: str):
    results = a.results()
    rank, r = next((i, r) for i, r in enumerate(results, 1) if r.listing.name == name)
    kw = dict(nonce="n0nce", csrf="csrf", account="me@x.test")
    return listing_view.render(rank, len(results), r, SPEC, TODAY, **kw), portfolio_view.render(results, [], SPEC, TODAY, **kw)


def test_listing_and_portfolio_pages_show_chips_and_the_marker():
    a = _with_figures()
    page, port = _html(a, "Beta Co")
    assert "◇ Uses outside figures" in page
    assert "Estimate 2025 · ZoomInfo" in page and "Outside figures" in page
    assert "An outside figure, not from the listing." in page
    assert "Revenue is an estimate (ZoomInfo), check it" in page
    assert "Estimate 2025 · ZoomInfo" in port and "◇" in port
    assert "Reported 2025 · Companies House" in port
    assert "marks a number found outside the listing" in port


def test_a_long_source_title_is_cut_in_the_portfolio_chip_but_whole_on_hover():
    a = actions()
    lid = add(a)
    long = "Annual accounts " + "x" * (SPEC.outside.title_max_chars - 16)
    assert len(long) == SPEC.outside.title_max_chars
    a.save_outside_figures(lid, [fig(title=long)])
    page, port = _html(a, "Harbor HVAC")
    cut = SPEC.outside.chip_title_max_chars
    shown = long[: cut - 1] + "…"
    assert f"Reported 2025 · {shown}</span>" in port
    assert long not in port.replace(f"Reported 2025 · {long}", "", 1)  # whole only in the hover title
    assert f'title="Found outside the listing: Reported 2025 · {long}"' in port
    assert long in page  # the listing page still shows it whole


def test_a_short_source_title_is_not_cut():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(title="Companies House")])
    _, port = _html(a, "Harbor HVAC")
    assert "Reported 2025 · Companies House</span>" in port


CSS = (ROOT / "src" / "equanta" / "web" / "static" / "style.css").read_text(encoding="utf-8")


def _rule(selector: str) -> str:
    """The body of the first CSS rule that starts with this exact selector."""
    start = CSS.index(selector + " {")
    return CSS[start:CSS.index("}", start)]


def test_data_chips_wrap_so_a_long_source_cannot_push_the_page_sideways():
    wrap = [r for r in CSS.split("\n") if r.startswith(".chip--data { height: auto")]
    assert wrap and all(t in wrap[0] for t in ("white-space: normal", "overflow-wrap: anywhere", "max-width: 100%"))
    assert "min-width: 0" in _rule(".row__main, .row__sub")


def test_every_chip_in_a_portfolio_row_wraps_inside_the_business_column():
    rule = _rule(".row__sub .chip")
    assert "white-space: normal" in rule and "max-width: 100%" in rule and "height: auto" in rule



    a = actions()
    lid = add(a, **STRONG)
    a.save_outside_figures(lid, [fig(kind="estimate", title="ZoomInfo", url=ZI)])
    page, port = _html(a, "Harbor HVAC")
    assert "outside figure nobody has checked" in page and "inflated SDE" not in page
    assert "rests on an outside estimate or benchmark" in port


def test_hostile_text_is_escaped_on_the_pages_and_adds_no_inline_script_or_style():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(quote=f"Turnover $1,500,000 {EVIL}", title=EVIL.replace("'", ""))])
    page, port = _html(a, "Harbor HVAC")
    for html in (page, port):
        assert "<script>alert(1)</script>" not in html
    assert e(EVIL.replace("'", "")) in page
    section = page[page.index("Outside figures<span"):]
    section = section[:section.index("</details>")]
    assert "style=" not in section and "onclick" not in section and "<script" not in section


def test_a_page_without_figures_is_unchanged():
    a = actions()
    add(a)
    page, port = _html(a, "Harbor HVAC")
    assert "Outside figures" not in page and "◇" not in port and "◇" not in page


# --- the connector, and the online path ---

def test_connector_round_trip(tmp_path):
    import asyncio
    pytest.importorskip("mcp")
    from conftest import ROOT
    from equanta.connector import build_server

    server = build_server(ROOT / "config.toml", tmp_path / "equanta")

    def call(tool, **args):
        result = asyncio.run(server.call_tool(tool, args))
        assert not result.is_error, result.content
        return result.content[0].text

    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert "save_outside_figures" in tools
    assert "Never include personal details" in tools["save_outside_figures"].description
    call("add_listing", name="Harbor HVAC", asking_price="$600,000", sde="200k", industry="hvac",
         years_in_business="12", reason_for_sale="Retiring", source_url=URL,
         quotes={"asking_price": "Asking price: $600,000", "sde": "SDE: 200k", "years_in_business": "12 years"})
    text = call("save_outside_figures", listing_id=1, figures=[fig(as_of="2025")])
    assert "Saved 1 outside figure for ID 1" in text and "Filled a blank: Revenue" in text
    assert "Reported 2025 · Companies House" in text
    memo = call("get_memo", listing_id=1)
    assert "## Outside figures" in memo and DISCLAIMER in memo
    assert "◇" in call("show_portfolio")
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="does not appear in the quote"):
        asyncio.run(server.call_tool("save_outside_figures", {"listing_id": 1, "figures": [
            fig(value="$9,999,999", as_of="2024", url=CH + "/x")]}))


def test_the_api_saves_figures_and_refuses_bad_ones():
    from test_web_api import LISTING_FIELDS, QUOTES as API_QUOTES, URL as API_URL, World
    w = World()
    fields = {**LISTING_FIELDS, "revenue": ""}
    quotes = {k: v for k, v in API_QUOTES.items() if k != "revenue"}
    status, body, _ = w.post("/api/listings", {"fields": fields, "quotes": quotes, "source_url": API_URL})
    assert status == 200
    lid = body["id"]
    status, body, _ = w.post(f"/api/listings/{lid}/outside", {"figures": [fig()]})
    assert status == 200 and "Saved 1 outside figure" in body["message"] and "Companies House" in body["message"]
    _, one_listing, _ = w.get(f"/api/listings/{lid}")
    assert "## Outside figures" in one_listing["memo"]
    # the figure lives inside the user's own portfolio document
    assert w.stores["alice"].read()["listings"][0]["outside"][0]["value"] == "$1,500,000"
    assert w.stores["bob"].read()["listings"] == []  # nobody else's portfolio changed
    status, body, _ = w.post(f"/api/listings/{lid}/outside", {"figures": [fig(value="$7", url=CH + "/q")]})
    assert status == 400 and "does not appear" in body["error"]
    assert w.post(f"/api/listings/{lid}/outside", {"figures": "x"})[0] == 400
    assert w.post(f"/api/listings/{lid}/outside", {})[0] == 400
    assert w.send("GET", f"/api/listings/{lid}/outside")[0] == 405
    assert w.post(f"/api/listings/{lid}/outside", {"figures": [fig()]}, user=None)[0] == 401
    assert w.post("/api/listings/999/outside", {"figures": [fig()]})[0] == 400


def test_remote_actions_save_figures_through_the_api_and_match_file_mode(tmp_path):
    import test_remote as tr
    w = tr.World(tmp_path)
    fields = {**tr.FIELDS, "revenue": ""}
    quotes = {k: v for k, v in tr.QUOTES.items() if k != "revenue"}
    local = Actions(MemoryStore(), DEFAULT)
    w.remote.add_listing(fields, quotes, tr.URL)
    local.add_listing(fields, quotes, tr.URL)
    online_text = w.remote.save_outside_figures(1, [fig()])
    local_text = local.save_outside_figures(1, [fig()])
    assert online_text == local_text and "Filled a blank: Revenue (Reported 2025 · Companies House)" in online_text
    sent = [c for c in w.opener.calls if c.path == "/api/listings/1/outside"]
    assert len(sent) == 1 and sent[0].method == "POST"
    assert json.loads(sent[0].body) == {"figures": [fig()]}
    # reads score it here, like file mode, and the figure is in the backup copy of the online portfolio
    assert w.remote.get_memo(1) == local.get_memo(1) and "## Outside figures" in w.remote.get_memo(1)
    assert [r.total for r in w.remote.results()] == [r.total for r in local.results()]
    backup = json.loads((w.backup / "online-backup.json").read_text())
    assert backup["listings"][0]["outside"][0]["source_title"] == "Companies House"
    # a refusal from the site comes back as the same plain message
    with pytest.raises(ActionError, match="does not appear in the quote"):
        w.remote.save_outside_figures(1, [fig(value="$9,999,999", as_of="2024", url=CH + "/z")])


# --- an uploaded portfolio ---

def _doc_with_figure():
    a = actions(DEFAULT)
    lid = add(a)
    a.save_outside_figures(lid, [fig()])
    return a.store.read()


def test_an_uploaded_portfolio_keeps_its_figures_when_they_are_clean():
    doc = _doc_with_figure()
    assert check_import(portfolio.validate(copy.deepcopy(doc)), DEFAULT) == doc


def test_an_uploaded_portfolio_with_a_bad_figure_or_unknown_key_is_refused():
    for edit in (lambda f: f.update(kind="estimate", field="asking_price"),
                 lambda f: f.update(value="$9,999,999"),
                 lambda f: f.update(secret="x")):
        doc = _doc_with_figure()
        edit(doc["listings"][0]["outside"][0])
        with pytest.raises(PortfolioError) as err:
            check_import(portfolio.validate(doc), DEFAULT)
        assert "9,999,999" not in str(err.value)  # fixed text: never repeats the document


def test_shipped_config_gives_the_same_outside_numbers_as_the_spec_file():
    # the exchange rates differ on purpose: the spec file holds its own test rates
    assert replace(DEFAULT.outside, fx=None) == replace(SPEC.outside, fx=None)


# --- review fixes ---

def _sde_blank():
    a = actions()
    return a, add(a, sde="", revenue="1.8M")


def test_a_derived_figure_cannot_hide_a_benchmark_in_its_note():
    a, lid = _sde_blank()
    bad = fig("sde", "900,000", "derived", "revenue $1.8M", note="1.8M x 50% benchmark margin = 900,000",
              title="Annual report")
    refused(a, lid, bad, "benchmark|industry|average|typical|median|not in the quote")


def test_every_other_number_in_a_derived_note_must_be_in_the_quote():
    a, lid = _sde_blank()
    refused(a, lid, fig("sde", "900,000", "derived", "Revenue $1.8M", note="1.8M x 50% = 900,000"),
            "not in the quote")
    # the same sum with every input in the quote is accepted
    a.save_outside_figures(lid, [fig("sde", "900,000", "derived", "Revenue $1.8M, reported margin 50%",
                                     note="1.8M x 50% = 900,000")])
    assert one(a).listing.sde == 900_000


@pytest.mark.parametrize("word", ["benchmark", "industry average", "typical margin", "median", "Industry"])
def test_a_derived_note_with_margin_words_is_refused(word):
    a, lid = _sde_blank()
    refused(a, lid, fig("sde", "900,000", "derived", "Revenue $1.8M, margin 50%",
                        note=f"1.8M x 50% {word} = 900,000"), "benchmark|industry|average|typical|median")


@pytest.mark.parametrize("quote,value", [
    ("Revenue €33.5M", "33.5M"), ("Revenue EUR 33.5m", "33.5m"), ("Revenue £2.1m", "2.1m"),
    ("Revenue AED 120m", "120m"), ("Revenue ¥500M", "500M"), ("Revenue ₹40M", "40M"),
    ("Revenue CHF 12m", "12m"), ("Revenue C$4M", "4M"), ("Revenue 5M GBP", "5M"),
])
def test_a_foreign_marker_without_a_currency_code_is_refused(quote, value):
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value=value, quote=quote), "this figure is in ")
    refused(a, lid, fig("sde", value, quote=quote, as_of="2024"), "not US dollars")
    assert not a.store.read()["listings"][0].get("outside")


@pytest.mark.parametrize("quote,value", [
    ("Revenue Rs 2.1M", "2.1M"), ("Revenue Rs.2.1M", "2.1M"), ("Revenue 45 kr", "45"), ("Revenue kr 45m", "45m"),
    ("Revenue 9m zł", "9m"), ("Revenue zł9m", "9m"), ("Revenue Rp 900m", "900m"), ("Revenue RM2.1m", "2.1m"),
    ("Revenue R$2.1m", "2.1m"), ("Revenue Dhs 120m", "120m"), ("Revenue Dh 120m", "120m"),
    ("Revenue SR 8m", "8m"), ("Revenue QR 8m", "8m"), ("Revenue KD 3m", "3m"), ("Revenue BD 3m", "3m"),
    ("Revenue Fr. 12m", "12m"), ("Revenue 12m Fr", "12m"), ("Revenue R2.1m", "2.1m"), ("Revenue R 2.1m", "2.1m"),
    ("Revenue 40m Rs", "40m"),
])
def test_more_local_markers_next_to_an_amount_without_a_currency_code_are_refused(quote, value):
    a = actions()
    lid = add(a)
    refused(a, lid, fig(value=value, quote=quote), "this figure is in ")


@pytest.mark.parametrize("quote,value", [
    ("Revenue $2.1M", "$2.1M"), ("Revenue US$2.1M", "2.1M"), ("Revenue 2,100,000", "2,100,000"),
    ("R&D spend and revenue $2.1M", "$2.1M"), ("Rachel reports revenue 2,100,000", "2,100,000"),
    ("Revenue 2,100,000 in the Rural region", "2,100,000"), ("FY Rs revenue is not stated; $2.1M", "$2.1M"),
])
def test_dollar_and_plain_amounts_and_ordinary_words_still_pass(quote, value):
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig(value=value, quote=quote)])


def test_the_currency_refusal_names_the_currency_and_a_dollar_quote_still_passes():
    a = actions()
    lid = add(a)
    with pytest.raises(ActionError, match="in £"):
        a.save_outside_figures(lid, [fig(value="2.1m", quote="Revenue £2.1m")])
    with pytest.raises(ActionError, match="in EUR"):
        a.save_outside_figures(lid, [fig(value="33.5m", quote="Revenue EUR 33.5m")])
    a.save_outside_figures(lid, [fig(value="$2.1m", quote="Revenue $2.1m")])
    a.save_outside_figures(lid, [fig(value="2.1m", quote="Revenue US$2.1m", as_of="2024")])


def test_a_currency_word_in_a_years_quote_is_not_an_amount():
    a = actions()
    lid = add(a, years_in_business="")
    a.save_outside_figures(lid, [fig("years_in_business", "12", quote="Trading for 12 years in the euro area")])


def _rate_all(a, lid):
    a.save_ratings(lid, {k: {"score": 100, "reason": "Checked.", "evidence": [URL]}
                         for k in ("hands_off", "risk_exposure", "durability", "claims")})


def _full_capped_only():
    a = actions(replace(SPEC, outside=replace(SPEC.outside, estimate_cap=100)))
    lid = add(a)
    a.save_outside_figures(lid, [fig(kind="estimate", title="ZoomInfo", url=ZI)])
    _rate_all(a, lid)
    raw = one(a).raw_total
    cfg = replace(SPEC, outside=replace(SPEC.outside, estimate_cap=raw + 1))
    return Actions(a.store, cfg, today=lambda: TODAY)


def test_the_cap_legends_also_show_when_only_the_full_picture_is_capped():
    a = _full_capped_only()
    r = one(a)
    assert not r.capped and r.full_capped and r.cap_kind == "outside"
    assert "Score capped: price, revenue or SDE rests on an outside estimate" in a.show_portfolio()
    port = _html(a, "Harbor HVAC")[1]
    assert "rests on an outside estimate or benchmark" in port


def test_the_margin_cap_legend_also_shows_when_only_the_full_picture_is_capped():
    a = actions()
    lid = add(a, **STRONG, revenue="300k")  # a 67% margin, so the margin cap
    _rate_all(a, lid)
    r = one(a)
    assert r.cap_kind == "margin" and r.full_capped
    assert "SDE is over the configured share of revenue" in a.show_portfolio()


def test_a_saved_kind_the_field_does_not_allow_is_an_unreadable_portfolio(tmp_path):
    a = Actions(FileStore(tmp_path), SPEC, today=lambda: TODAY)
    lid = add(a, asking_price="")
    a.save_outside_figures(lid, [fig("asking_price", "$650,000", "reported", "Deal value $650,000")])
    path = tmp_path / "portfolio.json"
    doc = json.loads(path.read_text())
    saved = doc["listings"][0]["outside"][0]
    saved["kind"] = "estimate"
    path.write_text(json.dumps(doc))
    with pytest.raises(PortfolioError):
        portfolio.load(path)
    with pytest.raises(PortfolioError):
        check_outside([{**saved, "field": "sde", "kind": "benchmark"}])


def _unreadable():
    a = actions()
    lid = add(a)
    a.save_outside_figures(lid, [fig()])
    with a.store.change() as data:
        data["listings"][0]["outside"][0]["value"] = "lots"  # a hand edit that no longer parses
    return a, lid


def test_an_unreadable_saved_figure_says_so_not_that_the_listing_has_its_own():
    from equanta.page import render_page
    a, lid = _unreadable()
    f = one(a).listing.outside[0]
    assert f.unreadable and not f.used
    memo = a.get_memo(lid)
    assert "Can't be read" in memo and "the listing has its own figure" not in memo
    page, _ = _html(a, "Harbor HVAC")
    assert "Can&#x27;t be read" in page and "the listing has its own figure" not in page
    local = render_page(a.results(), SPEC)
    assert "Can&#x27;t be read" in local and "Not used." not in local


def test_a_readable_figure_the_listing_overrides_is_not_unreadable():
    a = actions()
    lid = add(a, revenue="1.2M")
    a.save_outside_figures(lid, [fig()])
    f = one(a).listing.outside[0]
    assert not f.unreadable and not f.used


def test_completeness_keeps_full_precision():
    from equanta.models import Listing, OutsideFigure
    o = replace(SPEC.outside, weight_estimate=0.123456789)
    used = OutsideFigure("revenue", "1", "estimate", "estimate", False, "q", "https://x.test", "t", "2025", "", "",
                         True, False)
    have, total = completeness(Listing(row=1, outside=[used]), o)
    assert have == pytest.approx(7 + 0.123456789, abs=1e-12) and have != round(have, 4)
