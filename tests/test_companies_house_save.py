"""B58 save path: turnover from UK filed accounts fills a listing's revenue, saved by code in pounds.

Code reads the iXBRL scale and decimals and builds the figure; it then goes through the same
currency checks as any figure in another currency. Claude never types the number. No network:
a fake opener answers with small hand-made accounts files. Rates and years come from SPEC (GBP 2024)."""

import asyncio
import pytest

from conftest import SPEC
from equanta import companies_house as ch
from equanta.actions import ActionError, Actions
from equanta.config import ConfigError, parse_config
from equanta.outside import FILED_BY, check_outside, clean_saved, is_filed_figure, set_outside
from equanta.portfolio import PortfolioError
from equanta.remote import RemoteActions
from equanta.store import MemoryStore
from test_companies_house import CONFIG_FILE, KEY, FakeKeys, FakeOpener, routes
from test_outside import BASE, URL

CFG = SPEC.companies_house
TODAY = "2025-06-01"
NAME = "FAKEVILLE WIDGETS LTD"
HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
      xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
      xmlns:core="http://xbrl.frc.org.uk/fr/2023-01-01/core">
<body><div style="display:none"><ix:header><ix:resources>
<xbrli:context id="cur"><xbrli:entity><xbrli:identifier scheme="x">00000001</xbrli:identifier></xbrli:entity>
 <xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:unit id="GBP"><xbrli:measure>iso4217:GBP</xbrli:measure></xbrli:unit>
<xbrli:unit id="EUR"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>
</ix:resources></ix:header></div>
<p>{header}</p>
<table><tr><td>Turnover</td><td>{fact}</td></tr></table></body></html>"""


def accounts(text="12,500", scale='scale="3"', decimals='decimals="-3"', unit="GBP", start="2024-01-01",
             end="2024-12-31", header="", extra="", tag="core:TurnoverRevenue", fact=None) -> bytes:
    fact = fact if fact is not None else (
        f'<ix:nonFraction name="{tag}" contextRef="cur" unitRef="{unit}" {decimals} {scale}>{text}</ix:nonFraction>')
    return HEAD.format(start=start, end=end, header=header, fact=fact + extra).encode()


def lookup(content: bytes, made_up="2024-12-31"):
    opener = FakeOpener(routes(content=content, made_up=made_up))
    return ch.lookup("00000001", CFG, KEY, opener)


def figures(content: bytes, name=NAME, made_up="2024-12-31"):
    return ch.filed_figures(lookup(content, made_up), name, CFG)


def refused(content: bytes, words: str, name=NAME, made_up="2024-12-31"):
    with pytest.raises(ch.HouseError, match=words):
        figures(content, name, made_up)


def actions() -> Actions:
    a = Actions(MemoryStore(), SPEC, today=lambda: TODAY)
    fields = {**BASE}
    quotes = {"asking_price": "Asking price: $600,000", "sde": "SDE: 200k", "years_in_business": "12 years"}
    a.add_listing(fields, quotes, URL)
    return a


# 1. scale 3 and "12,500" is 12.5 million pounds; the quote shows the full amount and the audit trail
def test_scale_is_applied_by_code_and_the_figure_is_saved_in_pounds_then_converted():
    (f,) = figures(accounts())
    assert f["field"] == "revenue" and f["kind"] == "reported" and f["currency"] == "GBP"
    assert f["value"] == "£12,500,000"
    assert f["quote"] == ("Turnover £12,500,000 (filed as 12,500 with scale 3 and decimals -3, "
                          "period 2024-01-01 to 2024-12-31)")
    assert f["as_of"] == "2024-12-31" and f["year"] == "2024"
    assert f["source_title"] == "Companies House filed accounts, company 00000001"
    assert f["source_url"].startswith("https://find-and-update.company-information.service.gov.uk/company/00000001/")
    a = actions()
    a.save_filed_figures(1, [f])
    r = a.results()[0]
    used = r.listing.outside_used["revenue"]
    assert used.converted and used.amount == "£12,500,000" and used.kind == "derived"  # B62 labels a conversion derived
    assert used.usd == pytest.approx(12_500_000 * 1.25)  # SPEC GBP 2024
    assert r.listing.revenue == pytest.approx(15_625_000)


# 2. decimals must agree with the scale
def test_decimals_must_agree_with_scale():
    (f,) = figures(accounts(text="1.2", scale='scale="6"', decimals='decimals="-5"'))
    assert f["value"] == "£1,200,000" and "filed as 1.2 with scale 6 and decimals -5" in f["quote"]
    refused(accounts(text="1.2", scale='scale="6"', decimals='decimals="0"'), "decimals")
    refused(accounts(text="1.2", scale='scale="6"', decimals=""), "decimals")
    refused(accounts(text="1.2", scale='scale="6"', decimals='decimals="INF"'), "decimals")


def test_exact_unscaled_figure_has_no_duplicate_digits_in_the_quote():
    (f,) = figures(accounts(text="1,234,500", scale="", decimals='decimals="0"'))
    assert f["value"] == "£1,234,500"
    assert f["quote"] == "Turnover £1,234,500 (filed in full with scale 0 and decimals 0, period 2024-01-01 to 2024-12-31)"
    actions().save_filed_figures(1, [f])  # passes the strict amount checks (the amount is there once)
    (g,) = figures(accounts(text="1,234,500", scale='scale="0"', decimals='decimals="INF"'))
    assert g["value"] == "£1,234,500"


# 3. a header that says thousands while the fact has no scale: the filer left it off
@pytest.mark.parametrize("header", ["£'000", "Amounts in thousands", "£000", "Figures in millions of pounds",
                                    "£ million"])
def test_header_with_no_scale_is_refused(header):
    refused(accounts(text="12,500", scale="", decimals='decimals="0"', header=header), "header|thousands|millions")


def test_header_with_a_matching_scale_is_fine():
    (f,) = figures(accounts(header="£'000"))
    assert f["value"] == "£12,500,000"


# 4. decimals that cannot be true for the digits shown
def test_amount_must_be_a_multiple_of_what_decimals_claims():
    refused(accounts(text="12,500", scale='scale="0"', decimals='decimals="-3"'), "decimals")


# 5. unit and scale
def test_other_units_and_scales_are_refused():
    refused(accounts(unit="EUR"), "pounds|GBP")
    refused(accounts(text="12.5", scale='scale="9"', decimals='decimals="-8"'), "scale")
    refused(accounts(scale='scale="abc"'), "format")  # an unreadable scale: the number is skipped
    refused(accounts(text="12,500", scale='scale="-3"', decimals='decimals="-3"'), "scale")


# H3: scale and decimals are read once, strictly; any other way of writing them skips the number
@pytest.mark.parametrize("scale", ['scale=" 9"', 'scale="+3"', 'scale="3.0"', 'scale=" 3"', 'scale="3 "',
                                   'scale="٣"', 'scale="0x3"', 'scale=""', 'scale="1000"'])
def test_a_scale_written_any_other_way_means_the_number_is_not_read(scale):
    assert ch.parse_ixbrl(accounts(scale=scale), CFG).skipped == 1
    refused(accounts(scale=scale, decimals='decimals="0"'), "format|not filed")


@pytest.mark.parametrize("decimals", ['decimals=" 0"', 'decimals="+0"', 'decimals="0.0"', 'decimals="inf"',
                                      'decimals="- 3"', 'decimals=""'])
def test_decimals_written_any_other_way_means_the_number_is_not_read(decimals):
    assert ch.parse_ixbrl(accounts(decimals=decimals), CFG).skipped == 1
    refused(accounts(decimals=decimals), "format|not filed")


def test_a_clean_scale_and_decimals_are_read_as_one_number_for_both_amount_and_fact():
    parsed = ch.parse_ixbrl(accounts(text="12,500", scale='scale="3"', decimals='decimals="-3"'), CFG)
    (fact,) = parsed.facts
    assert fact.scale == 3 and fact.amount == 12_500_000 and fact.decimals == "-3" and parsed.skipped == 0
    assert ch.parse_ixbrl(accounts(scale='scale="-3"', decimals='decimals="-3"'), CFG).facts[0].amount == 12.5


# 6. period and year
def test_period_must_be_about_a_year_and_gives_the_midpoint_year():
    refused(accounts(start="2024-07-01", end="2024-12-31"), "year|period")
    (f,) = figures(accounts(start="2023-04-01", end="2024-03-31"), made_up="2024-03-31")
    assert f["year"] == "2023" and f["as_of"] == "2024-03-31"  # B62 allows the year before for an early year end
    (g,) = figures(accounts(start="2024-04-01", end="2025-03-31"), made_up="2025-03-31")
    assert g["year"] == "2024"
    (h,) = figures(accounts(start="2024-01-01", end="2024-12-31"))
    assert h["year"] == "2024"


def test_a_fiscal_year_not_in_the_rate_table_is_refused_by_the_currency_checks():
    (f,) = figures(accounts(start="2020-01-01", end="2020-12-31"), made_up="2020-12-31")
    with pytest.raises(ActionError, match="no GBP exchange rate for 2020"):
        actions().save_filed_figures(1, [f])


# 7. who and what: name, number, no turnover, two values, negative
def test_name_mismatch_and_bad_numbers_are_refused_before_any_request():
    refused(accounts(), "does not match", name="Some Other Company Ltd")
    (f,) = figures(accounts(), name="  fakeville   widgets ltd ")  # case and spacing are ignored
    assert f["value"] == "£12,500,000"
    opener = FakeOpener({})
    with pytest.raises(ch.HouseError, match="company number"):
        ch.save_lookup("Fakeville Widgets", NAME, CFG, KEY, opener)
    with pytest.raises(ch.HouseError):
        ch.save_lookup("12345678901", NAME, CFG, KEY, opener)
    assert opener.calls == []


def test_no_turnover_filed_saves_nothing_and_says_why():
    refused(accounts(tag="core:NetAssetsLiabilities"), "Turnover was not filed")


def test_two_values_and_negative_turnover_are_refused():
    twice = '<ix:nonFraction name="core:TurnoverRevenue" contextRef="cur" unitRef="GBP" decimals="-3" scale="3">13,000</ix:nonFraction>'
    refused(accounts(extra=twice), "more than one")
    refused(accounts(text="12,500", fact=('<ix:nonFraction name="core:TurnoverRevenue" contextRef="cur" unitRef="GBP" '
                                          'decimals="-3" scale="3" sign="-">12,500</ix:nonFraction>')), "negative|not above")


def test_profit_and_net_assets_are_never_saved():
    extra = ('<ix:nonFraction name="core:ProfitLoss" contextRef="cur" unitRef="GBP" decimals="0">56,789</ix:nonFraction>')
    result = ch.filed_figures(lookup(accounts(extra=extra)), NAME, CFG)
    assert [f["field"] for f in result] == ["revenue"]


# 8. the guard on typed figures stays; the code path passes
CH_LINK = ("https://find-and-update.company-information.service.gov.uk/company/00000001/"
           "filing-history/TX1/document?format=pdf&download=0")


@pytest.mark.parametrize("over", [
    {"value": "£12,500,000", "quote": "Turnover £12,500,000", "currency": "GBP", "year": "2024"},
    {"value": "12,500", "quote": "Turnover £12,500", "currency": "GBP", "year": "2024"},
])
def test_typed_figures_from_a_filed_document_are_refused(over):
    figure = {"field": "revenue", "kind": "reported", "source_url": CH_LINK, "source_title": "Companies House",
              "as_of": "2024-12-31", **over}
    with pytest.raises(PortfolioError, match="in pounds"):
        set_outside({"listings": [{"id": 1}]}, 1, [figure], TODAY, SPEC)


@pytest.mark.parametrize("where", ["value", "quote", "note"])  # value and quote hold the "$" already
def test_a_dollar_sign_no_longer_skips_the_filed_link_guard(where):
    # P79: a "$" anywhere used to skip the guard, so a typed figure with a filed-document link saved
    figure = {"field": "revenue", "kind": "reported", "source_url": CH_LINK, "source_title": "Companies House",
              "as_of": "2024-12-31", "value": "$12,500", "quote": "Turnover $12,500"}
    if where == "note":
        figure["note"] = "typed from the accounts in $"
    with pytest.raises(PortfolioError, match="in pounds"):
        set_outside({"listings": [{"id": 1}]}, 1, [figure], TODAY, SPEC)
    with pytest.raises(PortfolioError, match="in pounds"):
        clean_saved([figure], SPEC, TODAY)  # and the upload check holds the same line


def test_a_dollar_figure_with_an_ordinary_link_still_passes():
    figure = {"field": "revenue", "kind": "reported", "source_url": URL, "source_title": "Registry",
              "as_of": "2024-12-31", "value": "$12,500", "quote": "Turnover $12,500"}
    assert set_outside({"listings": [{"id": 1}]}, 1, [figure], TODAY, SPEC)


def test_the_same_figure_passes_by_code_and_is_refused_typed():
    (f,) = figures(accounts())
    data = {"listings": [{"id": 1}]}
    assert set_outside(data, 1, [f], TODAY, SPEC, filed=True)
    with pytest.raises(PortfolioError, match="in pounds"):
        set_outside(data, 1, [f], TODAY, SPEC)


def test_the_figure_still_meets_every_currency_check():
    (f,) = figures(accounts())
    for edit, words in [({"quote": f["quote"].replace("£", "")}, "currency"),
                        ({"year": "2019"}, "does not fit"),
                        ({"currency": "EUR"}, "£")]:
        data = {"listings": [{"id": 1}]}
        with pytest.raises(PortfolioError, match=words):
            set_outside(data, 1, [{**f, **edit}], TODAY, SPEC, filed=True)


# P79: the filed_by mark
def filed_entry() -> dict:
    (f,) = figures(accounts())
    return set_outside({"listings": [{"id": 1}]}, 1, [f], TODAY, SPEC, filed=True)[0]


def test_only_the_code_path_writes_the_mark():
    saved = filed_entry()
    assert saved["filed_by"] == FILED_BY == "companies_house" and is_filed_figure(saved, SPEC)
    check_outside([saved])  # a marked figure reloads clean
    typed = {"field": "revenue", "kind": "reported", "source_url": URL, "source_title": "Registry",
             "as_of": "2024-12-31", "value": "$12,500", "quote": "Turnover $12,500"}
    (plain,) = set_outside({"listings": [{"id": 1}]}, 1, [typed], TODAY, SPEC)
    assert "filed_by" not in plain and not is_filed_figure(plain, SPEC)


@pytest.mark.parametrize("filed", [False, True])
def test_a_typed_figure_cannot_carry_the_mark(filed):
    (f,) = figures(accounts())
    with pytest.raises(PortfolioError, match="filed_by"):
        set_outside({"listings": [{"id": 1}]}, 1, [{**f, "filed_by": FILED_BY}], TODAY, SPEC, filed=filed)


def test_an_uploaded_mark_is_refused():
    saved = filed_entry()
    with pytest.raises(PortfolioError, match="filed_by"):
        clean_saved([saved], SPEC, TODAY)  # filed figures stay off upload


def test_the_link_alone_does_not_make_a_figure_filed():
    saved = filed_entry()
    old = {k: v for k, v in saved.items() if k != "filed_by"}
    assert is_filed_figure(old, SPEC)  # an old Mac-saved figure: the exact code-built shape
    for edit in ({"kind": "derived"}, {"currency": "EUR"}, {"note": "typed by hand"}, {"value": "99"},
                 {"quote": "Turnover £12,500,000"}, {"field": "sde"}, {"source_url": URL}, {"scale": "thousands"}):
        assert not is_filed_figure({**old, **edit}, SPEC), edit
    assert not is_filed_figure({**old, "value": "$12,500", "quote": "Turnover $12,500"}, SPEC)
    assert not is_filed_figure({**saved, "filed_by": "someone"}, SPEC)


def test_a_bad_mark_in_a_saved_file_is_refused():
    saved = filed_entry()
    for bad in ("someone", 1, None):
        with pytest.raises(PortfolioError, match="unexpected outside figures"):
            check_outside([{**saved, "filed_by": bad}])


def test_an_old_filed_figure_without_the_mark_still_loads_and_fills_the_blank():
    a = actions()
    (f,) = figures(accounts())
    a.save_filed_figures(1, [f])
    with a.store.change() as data:
        data["listings"][0]["outside"] = [{k: v for k, v in data["listings"][0]["outside"][0].items()
                                           if k != "filed_by"}]
    with a.store.change() as data:
        check_outside(data["listings"][0]["outside"])  # loads
        assert is_filed_figure(data["listings"][0]["outside"][0], SPEC)
    assert "£12,500,000" in a.results()[0].listing.outside_used["revenue"].chip


# 9. kept on reload and upload checks; shown with the original amount and rate
def test_saved_figure_survives_reload_and_shows_the_original_and_rate():
    (f,) = figures(accounts())
    a = actions()
    msg = a.save_filed_figures(1, [f])
    assert "Saved 1 outside figure" in msg and "Filled a blank" in msg
    used = a.results()[0].listing.outside_used["revenue"]
    assert "£12,500,000" in used.chip and "1.25" in used.chip and used.chip.startswith("Derived 2024")
    from equanta.outside import check_outside
    with a.store.change() as data:
        check_outside(data["listings"][0]["outside"])


# 10. the tool: not offered a flag, refuses online mode, saves through the connector
def test_tool_saves_through_the_connector_and_takes_no_figure(tmp_path):
    pytest.importorskip("mcp")
    from equanta.connector import build_server
    server = build_server(CONFIG_FILE, tmp_path / "eq", house_keychain=FakeKeys(KEY),
                          house_opener=FakeOpener(routes(content=accounts(start="2023-04-01", end="2024-03-31"),
                                                         made_up="2024-03-31")))
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    props = set(tools["save_uk_company_figures"].input_schema["properties"])
    assert props == {"listing_id", "company_number", "company_name"}
    assert tools["save_uk_company_figures"].annotations.read_only_hint is False
    asyncio.run(server.call_tool("add_listing", {
        "name": "Fakeville", "revenue": "", "asking_price": "$600,000", "sde": "200k", "industry": "hvac",
        "years_in_business": "12", "reason_for_sale": "Retiring", "source_url": URL,
        "quotes": {"asking_price": "Asking price: $600,000", "sde": "SDE: 200k", "years_in_business": "12 years"}}))
    result = asyncio.run(server.call_tool("save_uk_company_figures", {
        "listing_id": 1, "company_number": "1", "company_name": NAME}))
    text = result.content[0].text
    assert not result.is_error and "Saved 1 outside figure" in text and "filed as 12,500 with scale 3" in text
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="does not match"):
        asyncio.run(server.call_tool("save_uk_company_figures", {
            "listing_id": 1, "company_number": "1", "company_name": "Other Ltd"}))


def test_online_mode_refuses_before_any_request():
    class Site:
        def __getattr__(self, name):
            raise AssertionError("no request")
    remote = RemoteActions.__new__(RemoteActions)
    with pytest.raises(ActionError, match="disconnected"):
        remote.save_filed_figures(1, [])


def test_tool_refuses_online_mode_without_calling_companies_house(tmp_path):
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError
    from equanta.config import load_config
    from equanta.connection import keychain_account, save_connection
    from equanta.connector import build_server
    from test_connector import FakeKeychain
    from test_remote import SITE, World
    world = World(tmp_path / "world", load_config(CONFIG_FILE))
    folder = tmp_path / "eq"
    save_connection(folder, SITE)
    opener = FakeOpener({})
    server = build_server(CONFIG_FILE, folder, keychain=FakeKeychain({keychain_account(SITE, folder): world.key}),
                          opener=world.opener, house_keychain=FakeKeys(KEY), house_opener=opener)
    with pytest.raises(ToolError, match="disconnected"):
        asyncio.run(server.call_tool("save_uk_company_figures", {
            "listing_id": 1, "company_number": "1", "company_name": NAME}))
    assert opener.calls == [] and not (folder / "portfolio.json").exists()


# settings and texts
def test_settings_are_checked():
    import tomllib
    raw = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    for key, bad in [("allowed_scales", []), ("allowed_scales", [-3]), ("allowed_scales", ["3"]),
                     ("annual_days_min", 0), ("annual_days_max", 100), ("source_title", "no number"),
                     ("source_title", "{number} {other}")]:
        data = {**raw, "companies_house": {**raw["companies_house"], key: bad}}
        with pytest.raises(ConfigError, match=f"companies_house.{key}|annual_days"):
            parse_config(data)


def test_texts_no_longer_say_dollars_only():
    from equanta import connector
    assert "US dollar figures only" not in connector.INSTRUCTIONS
    assert "save_uk_company_figures" in connector.INSTRUCTIONS
    assert "US dollar" not in ch.CAUTION and "save_uk_company_figures" in ch.CAUTION
    from conftest import ROOT
    assert "does not take yet" not in (ROOT / "config.toml").read_text(encoding="utf-8")


# P79 follow-ups
def typed_old() -> dict:
    # a figure saved before P79: typed "$" with a Companies House filed-document link, no mark
    return {"field": "revenue", "value": "$12,500", "kind": "reported", "quote": "Turnover $12,500",
            "source_url": CH_LINK, "source_title": "Companies House", "as_of": "2024-12-31", "added": TODAY}


UNFETCHED = "This figure links to a UK filing but wasn't fetched from it; check the source."


def _with_old_figures(*figs):
    a = actions()
    with a.store.change() as data:
        data["listings"][0]["outside"] = list(figs)
    return a


def test_an_old_typed_figure_with_a_filing_link_loads_scores_the_same_and_warns():
    from equanta.memo import render_memo
    from equanta.page import render_page
    from equanta.web.views import listing as listing_view
    from equanta.web.views.common import e
    a = _with_old_figures(typed_old())
    (r,) = a.results()
    assert r.listing.outside_used["revenue"].value == "$12,500"  # loads and still fills the blank
    control = _with_old_figures({**typed_old(), "source_url": URL})  # same figure, ordinary link
    (c,) = control.results()
    assert r.total == c.total and r.raw_total == c.raw_total
    kw = dict(nonce="n0nce", csrf="csrf", account="me@x.test")
    assert UNFETCHED in render_memo(1, 1, r, SPEC, TODAY)
    assert e(UNFETCHED) in listing_view.render(1, 1, r, SPEC, TODAY, **kw)
    assert e(UNFETCHED) in render_page([r], SPEC, today=TODAY)
    assert UNFETCHED not in render_memo(1, 1, c, SPEC, TODAY)


def test_a_code_built_filed_figure_has_no_warning_marked_or_old():
    from equanta.memo import render_memo
    a = actions()
    (f,) = figures(accounts())
    a.save_filed_figures(1, [f])
    assert UNFETCHED not in render_memo(1, 1, a.results()[0], SPEC, TODAY)
    with a.store.change() as data:
        fig = data["listings"][0]["outside"][0]
        data["listings"][0]["outside"] = [{k: v for k, v in fig.items() if k != "filed_by"}]
    assert UNFETCHED not in render_memo(1, 1, a.results()[0], SPEC, TODAY)


def test_upload_of_an_old_typed_figure_with_a_filing_link_names_that_reason():
    from equanta.importcheck import check_import
    from test_importcheck import doc
    d = doc()
    d["listings"][0]["outside"] = [{k: v for k, v in typed_old().items()}]
    with pytest.raises(PortfolioError, match="Companies House filing") as e:
        check_import(d, SPEC)
    assert "currency" not in str(e.value) and "Listing #1" in str(e.value)


def test_an_uploaded_filed_by_key_is_refused_by_the_import_check():
    from equanta.importcheck import check_import
    from test_importcheck import doc
    d = doc()
    d["listings"][0]["outside"] = [filed_entry()]
    with pytest.raises(PortfolioError, match="Companies House filing"):
        check_import(d, SPEC)


def test_the_quote_may_say_decimals_inf_in_any_case():
    (f,) = figures(accounts(text="1,234,500", scale='scale="0"', decimals='decimals="INF"'))
    saved = set_outside({"listings": [{"id": 1}]}, 1, [f], TODAY, SPEC, filed=True)[0]
    old = {k: v for k, v in saved.items() if k != "filed_by"}
    assert is_filed_figure(old, SPEC)
    assert is_filed_figure({**old, "quote": old["quote"].replace("decimals INF", "decimals inf")}, SPEC)


def test_a_hand_added_mark_on_another_figure_is_not_filed():
    saved = filed_entry()
    assert is_filed_figure(saved, SPEC)
    usd = {**typed_old(), "filed_by": FILED_BY}
    assert not is_filed_figure(usd, SPEC)  # dollars, not code-built
    assert not is_filed_figure({**usd, "source_url": URL, "currency": "GBP", "year": "2024"}, SPEC)  # no filing link
    assert not is_filed_figure({**saved, "scale": "thousands"}, SPEC)
    assert not is_filed_figure({**saved, "source_url": URL}, SPEC)
