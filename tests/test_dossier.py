"""The buyer's dossier: desk research saved next to a listing. Display only: it never changes a score,
a rank or a red flag. The limits are pinned to SPEC; the shipped config must carry the same ones."""

import copy
import csv
import io
import json
import re

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta import portfolio
from equanta.actions import ActionError, Actions
from equanta.config import ConfigError, parse_config
from equanta.dossier import ANSWERS, LABELS, SECTION_KEYS, check_dossier
from equanta.export import ranked_csv
from equanta.glance import glance
from equanta.importcheck import check_import
from equanta.page import render_page
from equanta.portfolio import PortfolioError, to_listings
from equanta.report import DISCLAIMER
from equanta.research import TOPICS
from equanta.scoring import score_all
from equanta.store import FileStore, MemoryStore
from equanta.verdict import verdict, verdict_sources
from equanta.web.views import listing as listing_view
from equanta.web.views.common import e

TODAY = "2026-12-01"
URL = "https://example.com/listing/1"
SRC = [{"title": "Companies House", "url": "https://find-and-update.company-information.service.gov.uk/c/1"}]
EVIL = '<script>alert(1)</script> "q" & more'
BASE = dict(name="Harbor HVAC", asking_price="$600,000", sde="200k", revenue="1.5M", industry="hvac",
            years_in_business="12", reason_for_sale="Retiring")
QUOTES = {"asking_price": "Asking price: $600,000", "sde": "SDE: 200k", "revenue": "Revenue: 1.5M",
          "years_in_business": "12 years"}


def actions(cfg=SPEC) -> Actions:
    return Actions(MemoryStore(), cfg, today=lambda: TODAY)


def add(a: Actions, source_url: str = URL, **over) -> int:
    return a.add_listing({**BASE, **over}, QUOTES, source_url).listing_id


def point(text="Corporate tax is 9% above AED 375,000.", label="reported", sources=None, **kw) -> dict:
    # a fresh copy of the source list each time: tests edit what they build
    return {"text": text, "label": label, "sources": copy.deepcopy(SRC) if sources is None else sources, **kw}


def section(key="country", points=None, meaning=("Tax is not the problem.",), **kw) -> dict:
    return {"key": key, "title": kw.pop("title", ""), "points": [point()] if points is None else points,
            "buyer_meaning": list(meaning), **kw}


def row(*cells, label="reported", sources=None, **kw) -> dict:
    # every table row has its own label and source
    return {"cells": list(cells) or ["Loans", "Ask for the loan terms"], "label": label,
            "sources": copy.deepcopy(SRC) if sources is None else sources, **kw}


def table(title="Risk register", **kw) -> dict:
    return {"title": title, "columns": ["Risk", "Check"], "rows": [row()], "sources": copy.deepcopy(SRC), **kw}


def dossier(**over) -> dict:
    d = {"researchers": 4, "brand": "Harbor Heating",
         "verdict": {"answer": "turnaround_only", "summary": "Only as a turnaround, at a token price.",
                     "price_note": "Target 0 to 1m cash; walk away above 3m.",
                     "deciders": ["Who carries the loans", "Franchise consent", "2026 trading"]},
         "sections": [section("country", [point(), point("Staff gratuity is accrued.", "derived", [],
                                                         note="21 days a year, 5 years")]),
                      section("questions", [{"text": "What is for sale?", "label": "", "sources": []}]),
                      section("risks", [point("Funding gap.", "estimate")], ("Ask first.",))],
         "tables": [table(section="risks"), table("Comparables")]}
    d.update(over)
    if "tables" not in over:  # a table may only name a section the dossier has
        have = {s["key"] for s in d["sections"]}
        d["tables"] = [{k: v for k, v in t.items() if k != "section" or v in have} for t in d["tables"]]
    return d


def saved(a: Actions, lid: int, **over) -> dict:
    a.save_dossier(lid, dossier(**over))
    return a.store.read()["listings"][0]["dossier"]


def refused(d, match, cfg=SPEC):
    a = actions(cfg)
    lid = add(a)
    with pytest.raises(ActionError, match=match):
        a.save_dossier(lid, d)
    assert "dossier" not in a.store.read()["listings"][0]  # a refused save changes nothing


# --- config ---

def test_spec_has_the_dossier_limits():
    d = SPEC.dossier
    assert (d.point_max_chars, d.line_max_chars, d.cell_max_chars) == (600, 400, 200)
    assert (d.max_points_per_section, d.max_rows_per_table, d.max_columns) == (25, 20, 6)
    assert (d.max_tables, d.max_deciders, d.max_meaning_lines, d.max_total_chars) == (3, 3, 5, 40000)
    assert d.url_max_chars == 500


def test_researchers_cap_is_seven_on_the_shipped_config_and_four_in_the_frozen_spec():
    assert DEFAULT.research.max_researchers == 7 and SPEC.research.max_researchers == 4
    assert DEFAULT.research.max_findings == SPEC.research.max_findings == 12


def test_the_three_new_research_topics():
    assert {"country", "competitors", "valuation"} <= set(TOPICS)


def _data():
    import tomllib
    return tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("key,value", [
    ("point_max_chars", 0), ("line_max_chars", -1), ("cell_max_chars", 1.5), ("max_points_per_section", True),
    ("max_rows_per_table", "20"), ("max_columns", 0), ("max_tables", 0), ("max_deciders", 0),
    ("max_meaning_lines", 0), ("max_total_chars", 0), ("url_max_chars", 0),
])
def test_bad_dossier_settings_are_refused(key, value):
    data = _data()
    data["dossier"][key] = value
    with pytest.raises(ConfigError, match=key):
        parse_config(data)


def test_dossier_section_is_required_and_every_key_is_needed():
    data = _data()
    del data["dossier"]
    with pytest.raises(ConfigError, match="dossier"):
        parse_config(data)
    data = _data()
    del data["dossier"]["max_tables"]
    with pytest.raises(ConfigError, match="max_tables"):
        parse_config(data)


def test_every_dossier_number_has_a_source_or_assumption_marker():
    text = (ROOT / "config.toml").read_text(encoding="utf-8")
    block = text[text.index("[dossier]"):text.index("[outside]")]
    keys = [l for l in block.splitlines() if "=" in l and not l.lstrip().startswith("#")]
    assert len(keys) == 18
    for line in keys:
        assert "ASSUMPTION" in line or "spec" in line, line


def test_shipped_config_gives_the_same_dossier_limits_as_the_spec_file():
    assert DEFAULT.dossier == SPEC.dossier


# --- the store ---

def test_a_dossier_is_stored_next_to_the_listing_never_in_its_text():
    a = actions()
    lid = add(a)
    d = saved(a, lid)
    entry = a.store.read()["listings"][0]
    assert d["date"] == TODAY and d["researchers"] == 4 and d["brand"] == "Harbor Heating"
    assert "dossier" not in entry["fields"] and entry["fields"]["name"] == "Harbor HVAC"
    assert [s["key"] for s in d["sections"]] == ["country", "risks", "questions"]  # fixed order
    assert d["sections"][0]["title"] == "Country: tax, law and costs"  # a blank title gets the standard one


def test_a_new_save_replaces_the_old_dossier():
    a = actions()
    lid = add(a)
    saved(a, lid)
    d = saved(a, lid, sections=[section("market", [point("Market is crowded.", "benchmark")])], tables=[])
    assert [s["key"] for s in d["sections"]] == ["market"] and d["tables"] == []


def _everything(a: Actions) -> list:
    # scores, rank order, flags, the action verdict and the At a glance lists
    return [(r.listing.row, r.total, r.full_total, r.red_flags, r.has_data_issues, r.flags, r.shown_flags,
             verdict(r, SPEC), verdict_sources(r, SPEC), glance(r, SPEC)) for r in a.results()]


def test_a_dossier_never_changes_a_score_a_rank_a_flag_the_verdict_or_the_glance_lists():
    a = actions()
    lid = add(a)
    a.add_listing({**BASE, "name": "Beta Co"}, QUOTES, URL + "/2")
    before = _everything(a)
    saved(a, lid)
    assert _everything(a) == before
    assert [r.listing.row for r in a.results()] == [r[0] for r in before]


def test_a_portfolio_without_a_dossier_loads_as_before():
    a = actions()
    add(a)
    doc = a.store.read()
    assert "dossier" not in doc["listings"][0]
    portfolio.validate(doc)
    assert to_listings(doc)[0].dossier == {}


def test_a_file_store_round_trip(tmp_path):
    store = FileStore(tmp_path / "portfolio.json")
    a = Actions(store, SPEC, today=lambda: TODAY)
    lid = add(a)
    a.save_dossier(lid, dossier())
    assert FileStore(tmp_path / "portfolio.json").read()["listings"][0]["dossier"]["verdict"]["answer"] == "turnaround_only"


def test_a_hand_edited_file_with_a_bad_dossier_is_refused_on_load():
    a = actions()
    lid = add(a)
    saved(a, lid)
    for edit in (lambda d: d.update(verdict="x"),
                 lambda d: d["verdict"].update(answer="maybe"),
                 lambda d: d["sections"][0].update(key="weather"),
                 lambda d: d["sections"][0]["points"][0]["sources"][0].update(url="javascript:alert(1)"),
                 lambda d: d["sections"][0]["points"][0].update(sources=[]),  # reported with no source
                 lambda d: d["tables"][0]["rows"][0]["cells"].pop(),
                 lambda d: d["tables"][0]["rows"][0].update(sources=[]),
                 lambda d: d["tables"][0]["rows"][0].update(label=""),
                 lambda d: d["verdict"].update(answer=["buy"]),
                 lambda d: d["sections"][0].update(key={"a": 1}),
                 lambda d: d.update(date="not a date"),
                 lambda d: d.update(researchers=True)):
        doc = copy.deepcopy(a.store.read())
        edit(doc["listings"][0]["dossier"])
        with pytest.raises(PortfolioError, match="dossier"):
            portfolio.validate(doc)


JUNK = (["x"], {"k": "v"}, 5, 1.5, True, None, [], {}, [[]], "")


def _paths(node, path=()):
    # every dict key and list position in a saved dossier
    if isinstance(node, dict):
        for k, v in node.items():
            yield path + (k,)
            yield from _paths(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield path + (i,)
            yield from _paths(v, path + (i,))


def test_a_wrong_type_in_any_saved_field_is_an_unreadable_portfolio_never_a_crash():
    a = actions()
    lid = add(a)
    saved(a, lid)
    base = a.store.read()
    n = 0
    for path in _paths(base["listings"][0]["dossier"]):
        for junk in JUNK:
            doc = copy.deepcopy(base)
            node = doc["listings"][0]["dossier"]
            for step in path[:-1]:
                node = node[step]
            node[path[-1]] = junk
            n += 1
            try:
                portfolio.validate(doc)  # may pass (a harmless edit) or say "unreadable"; nothing else
            except PortfolioError:
                pass
    assert n > 500
    for junk in JUNK:  # the whole dossier as junk
        doc = copy.deepcopy(base)
        doc["listings"][0]["dossier"] = junk
        try:
            portfolio.validate(doc)
        except PortfolioError:
            pass


def test_a_bad_dossier_in_the_file_is_exit_2_on_the_command_line(tmp_path):
    from equanta import cli
    a = Actions(FileStore(tmp_path), SPEC, today=lambda: TODAY)
    lid = add(a)
    a.save_dossier(lid, dossier())
    path = tmp_path / portfolio.FILE_NAME
    doc = json.loads(path.read_text())
    doc["listings"][0]["dossier"]["verdict"]["answer"] = ["buy"]
    path.write_text(json.dumps(doc))
    assert cli.main(["list", "--dir", str(tmp_path)]) == 2


# --- saving: the checks ---

def test_the_answer_must_be_one_of_the_four():
    assert set(ANSWERS) == {"buy", "buy_if", "turnaround_only", "pass"}
    bad = dossier()
    bad["verdict"]["answer"] = "maybe"
    refused(bad, "answer must be one of")
    for answer in ANSWERS:
        a = actions()
        lid = add(a)
        assert saved(a, lid, verdict={**dossier()["verdict"], "answer": answer})["verdict"]["answer"] == answer


def test_unknown_parts_are_refused_at_every_level():
    for edit in (lambda d: d.update(secret="x"),
                 lambda d: d["verdict"].update(secret="x"),
                 lambda d: d["sections"][0].update(secret="x"),
                 lambda d: d["sections"][0]["points"][0].update(secret="x"),
                 lambda d: d["sections"][0]["points"][0]["sources"][0].update(secret="x"),
                 lambda d: d["tables"][0].update(secret="x")):
        d = dossier()
        edit(d)
        refused(d, "unknown parts")


def test_a_point_needs_a_label_and_a_source_unless_it_is_our_maths_or_an_assumption():
    refused(dossier(sections=[section("market", [point(label="")])]), "needs a label")
    refused(dossier(sections=[section("market", [point(label="rumour")])]), "needs a label")
    for label in ("reported", "estimate", "benchmark"):
        refused(dossier(sections=[section("market", [point(label=label, sources=[])])]), "at least one source")
    for label in ("derived", "assumption"):  # no source is fine, but the working is needed
        refused(dossier(sections=[section("market", [point(label=label, sources=[])])]), "note with the working")
        a = actions()
        lid = add(a)
        d = saved(a, lid, sections=[section("market", [point(label=label, sources=[], note="2m x 10%")])])
        assert d["sections"][0]["points"][0]["note"] == "2m x 10%"
    assert set(LABELS) == {"reported", "derived", "estimate", "benchmark", "assumption"}


def test_questions_and_gaps_may_be_plain_lines_but_other_sections_may_not():
    a = actions()
    lid = add(a)
    d = saved(a, lid, sections=[section("questions", [{"text": "What is for sale?"}]),
                                section("gaps", [{"text": "Court records not searched."}])])
    assert all(p["label"] == "" and p["sources"] == [] for s in d["sections"] for p in s["points"])
    refused(dossier(sections=[section("valuation", [{"text": "No label here."}])]), "needs a label")


def test_a_question_or_gap_with_a_number_needs_a_label_and_a_source_like_any_point():
    for key in ("questions", "gaps"):
        refused(dossier(sections=[section(key, [{"text": "What happens to the EUR 22.1m of loans?"}])]), "holds a number")
        refused(dossier(sections=[section(key, [{"text": "Is it 2026 trading?", "label": "reported"}])]), "at least one source")
        refused(dossier(sections=[section(key, [{"text": "Is the 5% fee right?", "label": "derived"}])]), "note with the working")
        a = actions()
        lid = add(a)
        d = saved(a, lid, sections=[section(key, [
            {"text": "Loans of EUR 22.1m are owed to Ring.", "label": "reported", "sources": copy.deepcopy(SRC)},
            {"text": "About 40 stores?", "label": "derived", "sources": [], "note": "count of the list"},
            {"text": "Is the loan waived?", "label": "", "sources": []}])])
        assert [p["label"] for p in d["sections"][0]["points"]] == ["reported", "derived", ""]


@pytest.mark.parametrize("text", [
    "Is the label required by Prop 65?", "Is Prop 65 a risk?", "Section 179 and depreciation",
    "Is it covered by Rule 10b-5?", "Prop 65 not checked.", "Is the deduction under Section 179?",
    "Did the seller claim Section 179 on the vans?",
    "Any exposure from past investors under Rule 10b-5?",
    "What happened to trading in July 2026?",
    "Since 1993, was the brand ever sold?",
    "July 2026", "in 2024", "since 1993", "Did sales fall in 2023?", "Dec 2025: were accounts filed?",
    "Was the site closed during 2019?", "Was the site closed from 2019 until 2021?", "in 2024 the margin fell", "in 2024 the margin fell, why?",
    "Since 2000 and before the sale, was the brand ever sold?", "in 2024 ", "by 2030 or later?",
])
def test_a_year_or_a_law_number_in_a_question_or_gap_needs_no_label(text):
    a = actions()
    lid = add(a)
    for key in ("questions", "gaps"):
        d = saved(a, lid, sections=[section(key, [{"text": text}])])
        assert d["sections"][0]["points"][0]["label"] == ""


@pytest.mark.parametrize("text,number", [
    ("Is the $2.5M price firm?", "$2.5M"),
    ("What are the 14 stores worth?", "14"),
    ("Is 5% the right fee?", "5%"),
    ("Revenue 500 thousand a month?", "500 thousand"),
    ("Is the price 1,200,000?", "1,200,000"),
    ("Is the price 2012,500?", "2012,500"),
    ("Is a $2012 deposit due?", "$2012"),
    ("Is it in 2024 yen?", "2024"),                 # after a year only a known word may follow
    ("Is it in 2024 rupees?", "2024"),
    ("Is it in 2024 pesos?", "2024"),
    ("Is it in 2024 baht?", "2024"),
    ("Is it in 2024 bucks?", "2024"),
    ("Is it in 2024 Rs?", "2024"),
    ("Is it in ₹2024?", "2024"),
    ("Is it in 2024 ₹?", "2024"),
    ("Is it since 2000 ¢?", "2000"),
    ("Is it in 2024 R?", "2024"),
    ("Is it in 2024 kr?", "2024"),
    ("Is it in 2024 zł?", "2024"),
    ("Is it in US$2024?", "$2024"),
    ("Is it in 2024 US$?", "2024"),
    ("Is it in 2024 bp?", "2024"),
    ("Is it in 2024 pts?", "2024"),
    ("Is it in 2024 points?", "2024"),
    ("Is it in 2024 pp?", "2024"),
    ("Is it in 2024×?", "2024"),
    ("Is it in 2024 ×?", "2024"),
    ("Is it in 2024 ?", "2024"),
        ("Is it in 2024 and-10?", "2024"),
    ("Is the deposit 2000 USD?", "2000"),
    ("Is the price CHF 2000?", "2000"),
    ("Is the price ₹2000?", "2000"),
    ("Is it 2000 dollars?", "2000"),
    ("Is the rent 2000/month?", "2000"),
    ("2000bps", "2000"),
    ("Is 2024x right?", "2024"),
    ("Is -2000 the loss?", "2000"),
    ("Is the rent in 2000/month?", "2000"),     # the same probes, with a lead word in front
    ("Is it in 2000bps?", "2000"),
    ("Is it in 2024x?", "2024"),
    ("Is it in -2000?", "2000"),
    ("Is it in ₹2000?", "2000"),
    ("Is it in 2000 CHF?", "2000"),
    ("Is it in 2000 usd?", "2000"),
    ("Is the price in 2000 dollars?", "2000"),
    ("Is the price in 2000 USD?", "2000"),
    ("Is it up in 2000 %?", "2000 %"),
    ("Is it fixed in $2000?", "$2000"),
    ("Was it 2000 in total?", "2000"),            # not after a month or lead word
    ("Accounts for 2024 not found.", "2024"),
    ("Is the lease signed (2026)?", "2026"),
    ("Order 2500 units a month?", "2500"),
    ("Item 9999 sells?", "9999"),
    ("Bill 1500 owed?", "1500"),
    ("Part 1-9999", "1"),
    ("Form 990 filed?", "990"),
    ("Rule 1000-2000-3000 applies?", "1000"),
    ("Rule 5 dollars a month?", "5"),
    ("Rule 5 yen", "5"),
    ("Section 179 bucks", "179"),
    ("Prop 65 pts", "65"),
    ("Section 179 %", "179 %"),
    ("Prop 65k", "65k"),
    ("Rule 5 USD", "5"),
    ("Rule 5 million", "5 million"),
    ("Is Revenue 500 right?", "500"),
    ("Revenue 500 not confirmed.", "500"),
    ("Is prop 65 right?", "65"),            # a law word must be capitalised as written
    ("Is Form 99000 filed?", "99000"),
    ("Was 1799 the founding year?", "1799"),
    ("Was 2101 the year?", "2101"),
    ("Is it 2012% of sales?", "2012%"),
    ("Is it 2012k a year?", "2012k"),
    ("Prop 65.5 applies?", "65.5"),
    ("Section 17900 applies?", "17900"),
    ("Did sales reach 2.5 in 2024?", "2.5"),
])
def test_any_other_number_in_a_question_or_gap_still_needs_a_label(text, number):
    for key in ("questions", "gaps"):
        refused(dossier(sections=[section(key, [{"text": text}])]), f'holds a number \\("{re.escape(number)}"\\)')


def test_a_refused_point_names_its_place_and_its_number():
    pts = [{"text": "What is for sale?"}, {"text": "Is the label required by Prop 65?"},
           {"text": "Is the $2.5M price firm, and is it final?"}]
    with pytest.raises(ActionError) as e:
        a = actions()
        a.save_dossier(add(a), dossier(sections=[section("questions", pts)]))
    msg = str(e.value)
    assert "point 3" in msg and "Is the $2.5M price firm" in msg and '("$2.5M")' in msg
    assert "Prop 65" not in msg


def test_the_number_check_is_one_function_used_by_save_and_by_the_saved_file_check():
    from equanta import dossier as dm
    assert dm.number_needing_label("Is the label required by Prop 65?", SPEC) is None
    assert dm.number_needing_label("Is the $2.5M price firm?", SPEC) == "$2.5M"
    # a saved file with a bare "$2.5M" question is unreadable once the limits are given
    def file_with(text):
        return {"date": TODAY, "researchers": 1, "brand": "", "verdict": {
                    "answer": "buy", "summary": "s", "price_note": "p", "deciders": ["a"]},
                "sections": [{"key": "questions", "title": "Q", "buyer_meaning": ["x"],
                              "points": [{"text": text, "label": "", "sources": []}]}], "tables": []}
    check_dossier(file_with("Is the label required by Prop 65?"), SPEC)
    with pytest.raises(PortfolioError):
        check_dossier(file_with("Is the $2.5M price firm?"), SPEC)
    with pytest.raises(PortfolioError):
        check_dossier(file_with("Revenue 500 is firm."), SPEC)


def _edited_question(text):
    a = actions()
    lid = add(a)
    saved(a, lid)
    doc = copy.deepcopy(a.store.read())
    q = next(s for s in doc["listings"][0]["dossier"]["sections"] if s["key"] == "questions")
    q["points"] = [{"text": text, "label": "", "sources": []}]
    return doc


@pytest.mark.parametrize("text", ["Is the $2.5M price firm?", "Revenue 500 is firm.", "What are the 14 stores worth?"])
def test_a_hand_edited_unlabelled_number_in_a_question_is_refused_on_load(text):
    with pytest.raises(PortfolioError, match="dossier"):
        portfolio.validate(_edited_question(text))


@pytest.mark.parametrize("text", ["Is the label required by Prop 65?", "Trading in 2026 not seen.", "Is it covered by Rule 10b-5?"])
def test_a_year_or_law_number_a_save_accepts_loads_back(text):
    portfolio.validate(_edited_question(text))


def test_with_no_limits_at_all_a_loaded_file_gets_the_strictest_rule(monkeypatch):
    from equanta import dossier as dm
    monkeypatch.setattr(dm, "_shipped_config", lambda: None)
    portfolio.validate(_edited_question("Is the lease signed?"))
    with pytest.raises(PortfolioError, match="dossier"):
        portfolio.validate(_edited_question("Is the label required by Prop 65?"))
    with pytest.raises(PortfolioError, match="dossier"):
        portfolio.validate(_edited_question("Trading in 2026 not seen."))


def test_a_load_uses_the_active_config_so_it_is_never_stricter_than_the_save(monkeypatch):
    import dataclasses
    loose = dataclasses.replace(SPEC, dossier=dataclasses.replace(
        SPEC.dossier, law_words=SPEC.dossier.law_words + ("Revenue",), year_last=2200))
    text = "Is it Revenue 500, and what about in 2150?"
    a = actions(loose)
    lid = add(a)
    d = saved(a, lid, sections=[section("questions", [{"text": text}])])  # the looser config saves it
    assert d["sections"][0]["points"][0]["text"] == text
    doc = a.store.read()
    portfolio.validate(doc, loose)  # and loads it back under the same config
    with pytest.raises(PortfolioError, match="dossier"):
        portfolio.validate(doc, SPEC)  # the stricter config would not
    with pytest.raises(PortfolioError, match="dossier"):
        portfolio.validate(doc)  # nor would the shipped defaults


def test_a_file_store_reads_with_its_config(tmp_path):
    import dataclasses
    loose = dataclasses.replace(SPEC, dossier=dataclasses.replace(
        SPEC.dossier, law_words=SPEC.dossier.law_words + ("Revenue",)))
    a = Actions(FileStore(tmp_path, loose), loose, today=lambda: TODAY)
    lid = add(a)
    a.save_dossier(lid, dossier(sections=[section("questions", [{"text": "Is it Revenue 500?"}])]))
    assert FileStore(tmp_path, loose).read()["listings"][0]["dossier"]  # loads under the saving config
    with pytest.raises(PortfolioError, match="dossier"):
        FileStore(tmp_path, SPEC).read()


def test_the_year_range_law_words_and_quote_length_come_from_config():
    d = SPEC.dossier
    assert (d.year_first, d.year_last, d.law_number_max_digits, d.point_words) == (1800, 2100, 4, 6)
    assert {"Prop", "Section", "Rule", "Directive"} <= set(d.law_words)
    assert not {"Revenue", "Order", "Item", "Bill", "Part", "Code", "Act", "Form", "Title", "Schedule"} & set(d.law_words)
    assert {"in", "since"} <= set(d.year_lead_words) and {"and", "until", "not"} <= set(d.follow_words)
    assert DEFAULT.dossier.law_words == d.law_words


@pytest.mark.parametrize("key,value", [
    ("year_first", 0), ("year_first", 999), ("year_last", 3000), ("year_last", 1800), ("law_number_max_digits", 7),
    ("year_lead_words", []), ("year_lead_words", ["In"]), ("follow_words", ["And"]), ("follow_words", []), ("law_number_max_digits", 0), ("point_words", True),
    ("law_words", []), ("law_words", ["section"]), ("law_words", "Section"), ("law_words", ["Section 1"]),
])
def test_bad_law_and_year_settings_are_refused(key, value):
    data = _data()
    data["dossier"][key] = value
    with pytest.raises(ConfigError, match=key):
        parse_config(data)


def test_every_table_row_needs_its_own_label_and_source_like_a_point():
    refused(dossier(tables=[table(rows=[row(label="")])]), "needs a label")
    refused(dossier(tables=[table(rows=[row(label="rumour")])]), "needs a label")
    for label in ("reported", "estimate", "benchmark"):
        refused(dossier(tables=[table(rows=[row(label=label, sources=[])])]), "at least one source")
    for label in ("derived", "assumption"):
        refused(dossier(tables=[table(rows=[row(label=label, sources=[])])]), "note with the working")
    refused(dossier(tables=[table(rows=[row(sources=[{"title": "t", "url": "ftp://x"}])])]), "source link")
    refused(dossier(tables=[table(rows=[row(secret="x")])]), "unknown parts")
    # a table-level source is an extra: it does not stand in for a row's own
    refused(dossier(tables=[table(rows=[row(sources=[])], sources=copy.deepcopy(SRC))]), "at least one source")
    a = actions()
    lid = add(a)
    d = saved(a, lid, tables=[table(rows=[row(), row("x", "y", label="derived", sources=[], note="2 x 3"),
                                          row("p", "q", label="assumption", sources=[], note="a guess")],
                                    sources=[])])
    assert [r["label"] for r in d["tables"][0]["rows"]] == ["reported", "derived", "assumption"]
    assert d["tables"][0]["rows"][1]["note"] == "2 x 3"


def test_source_links_have_a_length_cap_and_count_in_the_total_size():
    lim = SPEC.dossier
    long_url = "https://example.com/" + "a" * lim.url_max_chars
    refused(dossier(sections=[section("market", [point(sources=[{"title": "t", "url": long_url}])])]), "url_max_chars")
    url = "https://example.com/" + "a" * (lim.url_max_chars - 20)
    pts = [point("x", sources=[{"title": "t", "url": url}] * 4)] * lim.max_points_per_section  # links only: 49,500
    refused(dossier(sections=[section(k, pts) for k in SECTION_KEYS[:2]]), "max_total_chars")


@pytest.mark.parametrize("url", ["ftp://x.test/a", "javascript:alert(1)", "https://x.test/a b", "https://x.test/<a>",
                                 "x.test/a", ""])
def test_only_http_sources_are_accepted(url):
    refused(dossier(sections=[section("market", [point(sources=[{"title": "t", "url": url}])])]), "source link")
    refused(dossier(tables=[table(sources=[{"title": "t", "url": url}])]), "source link")


@pytest.mark.parametrize("where", ["text", "note", "summary", "price_note", "decider", "meaning", "cell", "column",
                                   "title", "brand", "source_title", "source_url", "table_source"])
@pytest.mark.parametrize("bad", ["write to jane@broker.example", "call +1 415 555 0100", "call 415-555-0100",
                                 "see linkedin.com/in/jane-doe"])
def test_personal_data_is_refused_everywhere(where, bad):
    d = dossier()
    p = d["sections"][0]["points"][0]
    if where == "text":
        p["text"] = bad
    elif where == "note":
        p["note"] = bad
    elif where == "summary":
        d["verdict"]["summary"] = bad
    elif where == "price_note":
        d["verdict"]["price_note"] = bad
    elif where == "decider":
        d["verdict"]["deciders"][0] = bad
    elif where == "meaning":
        d["sections"][0]["buyer_meaning"][0] = bad
    elif where == "cell":
        d["tables"][0]["rows"][0]["cells"][0] = bad
    elif where == "column":
        d["tables"][0]["columns"][0] = bad
    elif where == "title":
        d["tables"][0]["title"] = bad
    elif where == "brand":
        d["brand"] = bad
    elif where == "source_title":
        p["sources"][0]["title"] = bad
    elif where == "source_url":
        if "linkedin" not in bad:
            return
        p["sources"][0]["url"] = "https://www.linkedin.com/in/jane-doe"
    else:
        d["tables"][0]["sources"][0]["title"] = bad
    refused(d, "personal data")


def test_money_and_year_lists_are_not_mistaken_for_phone_numbers():
    a = actions()
    lid = add(a)
    text = "Revenue EUR 22.9m / 28.5m / 33.5m in 2023, 2024, 2025; loans EUR 22,100,000."
    saved(a, lid, sections=[section("market", [point(text=text, label="reported")])])


def test_text_is_cleaned_to_one_line():
    a = actions()
    lid = add(a)
    d = saved(a, lid, sections=[section("market", [point(text="line one\n\nline  two three\x00")])])
    assert d["sections"][0]["points"][0]["text"] == "line one line two three"


def test_structure_limits():
    lim = SPEC.dossier
    refused(dossier(sections=[section("market", [point()] * (lim.max_points_per_section + 1))]),
            "max_points_per_section")
    refused(dossier(sections=[section("market", [point("x" * (lim.point_max_chars + 1))])]), "point_max_chars")
    refused(dossier(sections=[section("market", meaning=["x"] * (lim.max_meaning_lines + 1))]), "max_meaning_lines")
    refused(dossier(sections=[section("market", meaning=[])]), "max_meaning_lines")
    bad = dossier()
    bad["verdict"]["deciders"] = ["x"] * (lim.max_deciders + 1)
    refused(bad, "max_deciders")
    bad = dossier()
    bad["verdict"]["deciders"] = []
    refused(bad, "max_deciders")
    bad = dossier()
    bad["verdict"]["summary"] = "x" * (lim.line_max_chars + 1)
    refused(bad, "line_max_chars")
    refused(dossier(tables=[table()] * (lim.max_tables + 1)), "max_tables")
    refused(dossier(tables=[table(rows=[row("a", "b")] * (lim.max_rows_per_table + 1))]), "max_rows_per_table")
    refused(dossier(tables=[table(rows=[])]), "max_rows_per_table")
    refused(dossier(tables=[table(columns=list("abcdefg"), rows=[row(*"abcdefg")])]), "max_columns")
    refused(dossier(tables=[table(rows=[row("x" * (lim.cell_max_chars + 1), "b")])]), "cell_max_chars")
    refused(dossier(tables=[table(rows=[row("only one cell")])]), "one per column")
    refused(dossier(tables=[table(rows=[row("a", 5)])]), "must be text")
    refused(dossier(tables=[table(rows=[["a", "b"]])]), "must be an object")


def test_total_size_is_limited():
    big = [point("x" * SPEC.dossier.point_max_chars)] * SPEC.dossier.max_points_per_section  # 15,000 characters
    sections = [section(k, big) for k in SECTION_KEYS[:3]]  # 45,000 characters
    refused(dossier(sections=sections), "max_total_chars")


def test_sections_need_a_known_key_used_once_and_the_dossier_needs_one():
    refused(dossier(sections=[section("weather")]), "key must be one of")
    refused(dossier(sections=[section("market"), section("market")]), "once")
    refused(dossier(sections=[]), "at least one section")
    refused(dossier(sections=[section("market", [])]), "at least one point")
    refused(dossier(sections="x", tables=[]), "must be a list")


def test_a_table_may_name_a_section_only_when_the_dossier_has_it():
    refused(dossier(tables=[table(section="valuation")]), "its section must be")
    a = actions()
    lid = add(a)
    d = saved(a, lid)
    assert [t.get("section") for t in d["tables"]] == ["risks", None]


def test_researchers_and_shape_of_the_whole():
    refused(dossier(researchers=0), "researchers must be")
    refused(dossier(researchers=SPEC.research.max_researchers + 1), "max_researchers")
    refused(dossier(researchers="4"), "researchers must be")
    refused(dossier(researchers=True), "researchers must be")
    a = actions()
    lid = add(a)
    with pytest.raises(ActionError, match="must be an object"):
        a.save_dossier(lid, "x")
    with pytest.raises(ActionError, match="no listing #9"):
        a.save_dossier(9, dossier())
    saved(a, lid, researchers=SPEC.research.max_researchers)


def test_every_dossier_check_accepts_what_it_saved():
    a = actions()
    lid = add(a)
    d = saved(a, lid)
    check_dossier(d)
    check_dossier({})


# --- display: the memo ---

def test_the_memo_has_a_buyers_dossier_with_the_header_the_verdict_and_the_exact_disclaimer():
    a = actions()
    lid = add(a)
    saved(a, lid)
    memo = a.get_memo(lid)
    assert "## Buyer's dossier" in memo
    assert "Desk research from public sources. Not verified with the seller." in memo
    assert "**Desk research view: Only as a turnaround.**" in memo and "Target 0 to 1m cash" in memo
    assert "Would we buy it" not in memo
    assert "Equanta's screening verdict above is " in memo
    # the not-advice line sits directly under the verdict card (after its last decider)
    assert "3. 2026 trading\n\nScreening only, not financial advice.\n" in memo
    assert "1. Who carries the loans" in memo and "3. 2026 trading" in memo
    assert "[Reported] Corporate tax is 9%" in memo and "[Our maths] Staff gratuity" in memo
    assert "Working: 21 days a year, 5 years" in memo
    assert "<https://find-and-update.company-information.service.gov.uk/c/1>" in memo
    assert "**What it means for you:**" in memo and "| Risk | Check | Basis | Source |" in memo
    assert memo.index("### Country") < memo.index("### Risk register") < memo.index("### Questions for the seller")
    assert memo.index("**Risk register**") < memo.index("### Questions")  # a table sits in its own section
    assert "**Comparables**" in memo.split("### Questions for the seller")[1]  # no section: after them all
    assert memo.rstrip().endswith(DISCLAIMER)


def test_a_memo_without_a_dossier_has_no_dossier_section():
    a = actions()
    lid = add(a)
    assert "dossier" not in a.get_memo(lid).lower()


def test_hostile_text_is_escaped_in_the_memo():
    a = actions()
    lid = add(a)
    saved(a, lid, sections=[section("market", [point(text=EVIL, sources=[{"title": EVIL, "url": SRC[0]["url"]}])],
                                    meaning=[EVIL])],
          tables=[table(rows=[row(EVIL, "x | y")])])
    memo = a.get_memo(lid)
    assert "<script>" not in memo and "\\<script\\>" in memo
    assert "x \\| y" in memo


# --- display: the listing page, the portfolio page file, the export ---

def _kw():
    return dict(nonce="n0nce", csrf="csrf", account="me@x.test")


def _page(a: Actions) -> str:
    results = a.results()
    return listing_view.render(1, len(results), results[0], SPEC, TODAY, **_kw())


def test_the_listing_page_shows_the_verdict_card_and_folded_sections():
    a = actions()
    lid = add(a)
    saved(a, lid)
    html = _page(a)
    assert "Buyer&#x27;s dossier" in html or "Buyer's dossier" in html
    card = html[html.index('class="dverdict'):html.index("</ol>", html.index('class="dverdict')) + 5]
    assert "Only as a turnaround" in card and "Target 0 to 1m cash" in card and "Who carries the loans" in card
    assert "Desk research from public sources. Not verified with the seller." in html
    assert html.index("Working in its favour") < html.index("Buyer") and html.index("dossier") < html.index(">Red flags")
    # every section is folded except the seller questions; its "What it means for you" lines sit outside the fold
    folds = re.findall(r'<details class="dtog"[^>]*>', html)
    assert len(folds) == 3 and [("open" in f) for f in folds] == [False, False, True]  # country, risks, questions
    assert html.count("What it means for you") == 3
    assert html.index("Tax is not the problem.") < html.index("<details class=\"dtog\"")
    # the label chips, in plain words
    for word in ("Reported", "Our maths", "Estimate"):
        assert f'>{word}</span>' in html
    # a table is its own scrolling, keyboard-reachable box
    assert 'class="tblwrap" tabindex="0" role="region"' in html and "Risk register, scrolls sideways" in html
    assert "never changes a score, a rank or a red flag" in html


def test_a_dossier_adds_no_inline_style_script_or_handler_and_hostile_text_is_text():
    a = actions()
    lid = add(a)
    saved(a, lid, sections=[section("market", [point(text=EVIL, sources=[{"title": EVIL, "url": SRC[0]["url"]}])],
                                    meaning=[EVIL])], tables=[table(rows=[row(EVIL, EVIL)])],
          verdict={**dossier()["verdict"], "summary": EVIL, "price_note": EVIL, "deciders": [EVIL]}, brand=EVIL)
    html = _page(a)
    assert "<script>alert(1)</script>" not in html and e(EVIL) in html
    part = html[html.index('class="card mt-24 dossier"'):]
    part = part[:part.index("</section>")]
    assert "style=" not in part and "onclick" not in part and "<script" not in part


def test_a_page_without_a_dossier_is_unchanged():
    a = actions()
    add(a)
    assert "dossier" not in _page(a).lower()


def test_the_portfolio_page_file_shows_the_dossier_without_a_script():
    a = actions()
    lid = add(a)
    saved(a, lid, sections=[section("market", [point(text=EVIL)])])
    html = render_page(a.results(), SPEC, ids=[1], today=TODAY)
    assert "Buyer&#x27;s dossier" in html or "Buyer's dossier" in html
    assert "Only as a turnaround" in html and "Desk research from public sources" in html
    assert "<script>alert(1)</script>" not in html and e(EVIL) in html
    assert "<script" not in html.lower().replace("<script>alert(1)</script>", "")


def test_the_csv_has_a_dossier_column_with_the_answer_and_date():
    a = actions()
    one = add(a, name="Alpha Co")
    a.add_listing({**BASE, "name": "Beta Co"}, QUOTES, URL + "/2")
    saved(a, one)
    text = ranked_csv(a.results(), SPEC)
    assert text.splitlines()[0].split(",")[-1] == "dossier"
    rows = {r["name"]: r for r in csv.DictReader(io.StringIO(text))}
    assert rows["Alpha Co"]["dossier"] == f"turnaround_only {TODAY}" and rows["Beta Co"]["dossier"] == ""


# --- the connector, the web API, the online path, an upload ---

def test_connector_round_trip(tmp_path):
    import asyncio
    pytest.importorskip("mcp")
    from equanta.connector import build_server

    server = build_server(ROOT / "config.toml", tmp_path / "equanta")

    def call(tool, **args):
        result = asyncio.run(server.call_tool(tool, args))
        assert not result.is_error, result.content
        return result.content[0].text

    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert "save_dossier" in tools
    desc = tools["save_dossier"].description
    assert "Never include personal details" in desc and "never changes a score" in desc
    assert tools["save_dossier"].annotations.destructive_hint is False
    call("add_listing", **{k: v for k, v in BASE.items()}, source_url=URL, quotes=QUOTES)
    text = call("save_dossier", listing_id=1, dossier=dossier())
    assert "Saved the buyer's dossier for ID 1: Only as a turnaround" in text and "3 sections" in text
    memo = call("get_memo", listing_id=1)
    assert "## Buyer's dossier" in memo and DISCLAIMER in memo
    from mcp.server.mcpserver.exceptions import ToolError
    bad = dossier()
    bad["sections"][0]["points"][0]["sources"] = [{"title": "t", "url": "ftp://x"}]
    with pytest.raises(ToolError, match="source link"):
        asyncio.run(server.call_tool("save_dossier", {"listing_id": 1, "dossier": bad}))


def test_the_api_saves_a_dossier_and_refuses_bad_ones():
    from test_web_api import World
    w = World()
    status, body, _ = w.add()
    assert status == 200
    lid = body["id"]
    status, body, _ = w.post(f"/api/listings/{lid}/dossier", {"dossier": dossier()})
    assert status == 200 and "Saved the buyer's dossier" in body["message"]
    _, one_listing, _ = w.get(f"/api/listings/{lid}")
    assert "## Buyer's dossier" in one_listing["memo"]
    assert w.stores["alice"].read()["listings"][0]["dossier"]["date"]
    assert w.stores["bob"].read()["listings"] == []
    bad = dossier()
    bad["sections"][0]["points"][0]["text"] = "mail me at a@b.example"
    status, body, _ = w.post(f"/api/listings/{lid}/dossier", {"dossier": bad})
    assert status == 400 and "personal data" in body["error"]
    assert w.post(f"/api/listings/{lid}/dossier", {"dossier": "x"})[0] == 400
    assert w.post(f"/api/listings/{lid}/dossier", {})[0] == 400
    assert w.send("GET", f"/api/listings/{lid}/dossier")[0] == 405
    assert w.post(f"/api/listings/{lid}/dossier", {"dossier": dossier()}, user=None)[0] == 401
    assert w.post("/api/listings/999/dossier", {"dossier": dossier()})[0] == 400


def test_a_dossier_fits_in_the_api_body_limit():
    size = len(json.dumps({"dossier": dossier()}).encode())
    assert size < DEFAULT.online.max_body_bytes
    full = dossier(sections=[section(k, [point("x" * DEFAULT.dossier.point_max_chars)] * 20) for k in SECTION_KEYS[:3]])
    assert len(json.dumps({"dossier": full}).encode()) < DEFAULT.online.max_body_bytes


def test_remote_actions_save_a_dossier_through_the_api_and_match_file_mode(tmp_path):
    import test_remote as tr
    w = tr.World(tmp_path)
    local = Actions(MemoryStore(), DEFAULT)
    w.remote.add_listing(tr.FIELDS, tr.QUOTES, tr.URL)
    local.add_listing(tr.FIELDS, tr.QUOTES, tr.URL)
    online_text = w.remote.save_dossier(1, dossier())
    local_text = local.save_dossier(1, dossier())
    assert online_text == local_text and "Saved the buyer's dossier for ID 1" in online_text
    sent = [c for c in w.opener.calls if c.path == "/api/listings/1/dossier"]
    assert len(sent) == 1 and sent[0].method == "POST" and json.loads(sent[0].body) == {"dossier": dossier()}
    assert "## Buyer's dossier" in w.remote.get_memo(1)
    assert [r.total for r in w.remote.results()] == [r.total for r in local.results()]
    backup = json.loads((w.backup / "online-backup.json").read_text())
    assert backup["listings"][0]["dossier"]["verdict"]["answer"] == "turnaround_only"
    bad = dossier()
    bad["sections"][0]["points"][0]["sources"] = []
    with pytest.raises(ActionError, match="at least one source"):
        w.remote.save_dossier(1, bad)


def _doc():
    a = actions(DEFAULT)
    lid = add(a)
    a.save_dossier(lid, dossier())
    return a.store.read()


def test_an_uploaded_portfolio_keeps_its_dossier_when_clean():
    doc = _doc()
    assert check_import(portfolio.validate(copy.deepcopy(doc)), DEFAULT) == doc


def test_an_uploaded_dossier_must_already_be_in_the_cleaned_form_it_is_stored_in():
    for edit in (lambda d: d["sections"][0]["points"][0].update(text="two  spaces\tand a tab"),
                 lambda d: d["sections"][0]["points"][0].update(label="Reported"),
                 lambda d: d["sections"][0].update(title=""),
                 lambda d: d["sections"].reverse(),
                 lambda d: d.update(brand=""),
                 lambda d: d["tables"][0].update(section=""),
                 lambda d: d["verdict"].update(answer="Pass")):
        doc = _doc()
        edit(doc["listings"][0]["dossier"])
        with pytest.raises(PortfolioError):
            check_import(portfolio.validate(doc), DEFAULT)
    for date in ("yesterday", "2026-13-40", "", "20261201"):
        doc = _doc()
        doc["listings"][0]["dossier"]["date"] = date
        with pytest.raises(PortfolioError):
            check_import(portfolio.validate(doc), DEFAULT)


def test_an_uploaded_portfolio_with_a_bad_dossier_or_unknown_key_is_refused():
    for edit in (lambda d: d.update(secret="x"),
                 lambda d: d["verdict"].update(secret="x"),
                 lambda d: d["sections"][0]["points"][0].update(secret="x"),
                 lambda d: d["tables"][0]["sources"][0].update(secret="x"),
                 lambda d: d["tables"][0]["rows"][0].update(secret="x"),
                 lambda d: d["tables"][0]["rows"][0].update(sources=[]),
                 lambda d: d["sections"][0]["points"][0].update(text="mail jane@broker.example"),
                 lambda d: d.update(researchers=DEFAULT.research.max_researchers + 1),
                 lambda d: d["sections"][0]["points"][0].update(text="x" * (DEFAULT.dossier.point_max_chars + 1)),
                 lambda d: d["verdict"].update(summary="a\x00b")):
        doc = _doc()
        edit(doc["listings"][0]["dossier"])
        with pytest.raises(PortfolioError) as err:
            check_import(portfolio.validate(doc), DEFAULT)
        assert "jane@broker" not in str(err.value) and "secret" not in str(err.value)  # fixed text


def test_research_can_use_the_new_topics_and_seven_researchers():
    a = actions(DEFAULT)
    lid = add(a)
    for topic in ("country", "competitors", "valuation"):
        a.save_research(lid, "deep", [{"topic": topic, "text": "A fact.", "sources": SRC}], researchers=7)
    with pytest.raises(ActionError, match="max_researchers"):
        a.save_research(lid, "deep", [{"topic": "country", "text": "A fact.", "sources": SRC}], researchers=8)


# --- table rows show their own label, working and source ---

def test_every_table_row_shows_its_label_working_and_source_in_the_memo_and_on_both_pages():
    a = actions()
    lid = add(a)
    saved(a, lid, tables=[table(sources=[], rows=[
        row("Loans", "Ask", label="reported"),
        row("Gap", "Fund", label="derived", sources=[], note="2 x 3 = 6")])])
    memo = a.get_memo(lid)
    assert "| Loans | Ask | Reported | " in memo and SRC[0]["url"] in memo.split("| Loans | Ask |")[1].split("\n")[0]
    assert "| Gap | Fund | Our maths (2 x 3 = 6) |" in memo
    html = _page(a)
    box = html[html.index('class="tblwrap"'):]
    box = box[:box.index("</table>")]
    assert ">Basis</th>" in box and ">Source</th>" in box
    assert ">Reported</span>" in box and ">Our maths</span>" in box and "2 x 3 = 6" in box
    assert f'href="{SRC[0]["url"]}"' in box and "Companies House" in box
    page_file = render_page(a.results(), SPEC, ids=[1], today=TODAY)
    assert "2 x 3 = 6" in page_file and ">Basis</th>" in page_file and SRC[0]["url"] in page_file


def test_an_untitled_long_link_is_saved_without_a_title_passes_the_upload_check_and_shows_as_its_link():
    link = "https://example.com/" + "a" * 200  # 220 characters: under the link cap, over the title cap
    assert len(link) == 220 and len(link) > DEFAULT.research.source_title_max_chars
    a = actions(DEFAULT)
    lid = add(a)
    d = saved(a, lid, sections=[section("market", [point(sources=[{"url": link}])])],
              tables=[table(rows=[row(sources=[{"title": "", "url": link}])], sources=[{"url": link}])])
    assert d["sections"][0]["points"][0]["sources"] == [{"title": "", "url": link}]  # not the link as a title
    doc = a.store.read()
    assert check_import(portfolio.validate(copy.deepcopy(doc)), DEFAULT) == doc  # accepted, unchanged
    assert f": <{link}>" in a.get_memo(lid)
    html = listing_view.render(1, 1, a.results()[0], DEFAULT, TODAY, **_kw())
    assert f'href="{link}"' in html and f">{link}</a>" in html
    assert f'href="{link}"' in render_page(a.results(), DEFAULT, today=TODAY)


def test_an_untitled_link_counts_once_in_the_total_size():
    lim = SPEC.dossier
    url = "https://example.com/" + "a" * (lim.url_max_chars - 20)
    n = lim.max_total_chars // (len(url) + 1) - 1  # as many links as fit once, with room for the 1-char texts
    pts = [point("x", sources=[{"url": url}]) for _ in range(n)]
    per = lim.max_points_per_section
    sections = [section(k, pts[i * per:(i + 1) * per]) for i, k in enumerate(SECTION_KEYS) if pts[i * per:(i + 1) * per]]
    a = actions()
    lid = add(a)
    saved(a, lid, sections=sections, tables=[])
    doc = a.store.read()
    assert check_import(portfolio.validate(copy.deepcopy(doc)), SPEC) == doc  # re-checking adds nothing


def test_a_tables_row_label_is_a_small_chip_and_its_sources_are_numbered_links_listed_below():
    a = actions()
    lid = add(a)
    other = [{"title": "Gulf News", "url": "https://gulfnews.com/a"}]
    saved(a, lid, tables=[table(sources=[], rows=[
        row("Loans", "Ask", label="reported"),
        row("Gap", "Fund", label="derived", sources=[], note="2 x 3 = 6"),
        row("Fee", "Ask", label="estimate", sources=SRC + other)])])
    html = _page(a)
    box = html[html.index('class="tblwrap"'):]
    table_html, after = box[:box.index("</table>")], box[box.index("</table>"):]
    assert ">Basis</th>" in table_html and ">Source</th>" in table_html
    assert 'title="2 x 3 = 6">Our maths</span>' in table_html  # the working is the chip's hover text
    assert "2 x 3 = 6" not in table_html.replace('title="2 x 3 = 6"', "")
    assert f'title="Companies House" aria-label="Source 1: Companies House"' in table_html and ">[1]</a>" in table_html
    assert ">[2]</a>" in table_html and 'title="Gulf News"' in table_html
    assert "Working: Gap: 2 x 3 = 6" in after  # a footnote line under the table
    assert after.index('class="dsources') < after.index("</div></details>") and "Gulf News</a></li>" in after
    assert ">Companies House</a></li>" in after


# --- review fixes: plain labels, desk view, no "no research" under a dossier ---

def test_toggles_are_named_by_what_is_inside_not_points():
    a = actions()
    lid = add(a)
    saved(a, lid)
    html = _page(a)
    assert "Show 2 findings" in html and "Show 1 question" in html and "Show 1 risk" in html
    assert "The evidence" not in html and "Show 4 points" not in html and "Show 1 point" not in html
    page_file = render_page(a.results(), SPEC, ids=[1], today=TODAY)
    assert "Show 2 findings" in page_file and "Show 1 question" in page_file and "The evidence" not in page_file


def test_the_page_file_opens_the_questions_section_only():
    a = actions()
    lid = add(a)
    saved(a, lid)
    html = render_page(a.results(), SPEC, ids=[1], today=TODAY)
    assert re.findall(r"<details( open)?><summary>Show", html) == ["", "", " open"]


def test_the_dossier_verdict_is_a_desk_view_tied_to_the_main_verdict_and_not_advice():
    a = actions()
    lid = add(a)
    saved(a, lid)
    r = a.results()[0]
    label = verdict(r, SPEC).label
    for html in (_page(a), render_page(a.results(), SPEC, today=TODAY)):
        assert "Would we buy it" not in html and "Desk research view" in html
        assert f"Equanta&#x27;s screening verdict above is {label}." in html
        # the exact line sits straight after the verdict card's deciders
        assert re.search(r"</ol>\s*(</div>)?\s*<p class=\"[^\"]*\">Screening only, not financial advice\.</p>", html)


def test_research_box_points_at_the_dossier_instead_of_saying_none():
    a = actions()
    lid = add(a)
    saved(a, lid)
    page = _page(a)
    assert "See the buyer&#x27;s dossier above." in page and "No research yet" not in page and "none yet" not in page
    page_file = render_page(a.results(), SPEC, ids=[1], today=TODAY)
    assert "See the buyer&#x27;s dossier above." in page_file and "No research yet" not in page_file
    assert page_file.index("Buyer's dossier") < page_file.index("See the buyer&#x27;s dossier above.")  # "above" is true


def test_without_a_dossier_the_research_box_still_says_none_yet():
    a = actions()
    add(a)
    assert "none yet" in _page(a)
    assert "No research yet" in render_page(a.results(), SPEC, ids=[1], today=TODAY)
