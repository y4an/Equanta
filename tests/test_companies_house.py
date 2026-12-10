"""The Companies House lookup. No network: a fake opener answers from hand-written payloads."""
import asyncio
import io
import json
import urllib.error
from decimal import Decimal
from email.message import Message
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta import companies_house as ch
from equanta.companies_house import HouseError, HouseKeychain, HouseServices, RateLimit
from equanta.connection import ConnectionError_

CFG = DEFAULT.companies_house
FIX = Path(__file__).parent / "fixtures" / "companies_house"
FULL = (FIX / "full_accounts.xhtml").read_bytes()
MICRO = (FIX / "micro_accounts.xhtml").read_bytes()
KEY = "fake-key-1234-abcd"
API, DOC = CFG.api_host, CFG.document_host
IMAGES = "https://" + CFG.redirect_hosts[0]
PAGE = IMAGES + "/file/abc"


def msg(**headers):
    m = Message()
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    return m


class Response:
    def __init__(self, status, body=b"", headers=None):
        self.status, self.body, self.headers = status, body, headers or msg()

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Routes: full URL -> (status, body bytes or dict, headers). Records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def open(self, request, timeout=None):
        url = request.full_url
        self.calls.append((url, {k.lower(): v for k, v in request.header_items()}, timeout))
        status, body, headers = self.routes[url] if url in self.routes else (404, b"", msg())
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        if 300 <= status < 400 or status >= 400:
            raise urllib.error.HTTPError(url, status, "x", headers, io.BytesIO(body))
        return Response(status, body, headers)


def ok(body, **headers):
    return 200, body, msg(**headers)


def routes(number="00000001", content=FULL, resources=None, filing_type="AA", made_up="2024-03-31"):
    doc = "DOC123"
    resources = {ch.XHTML: {"content_length": len(content)}} if resources is None else resources
    item = {"category": "accounts", "type": filing_type, "date": "2024-06-01", "transaction_id": "TX1",
            "description_values": {"made_up_date": made_up},
            "links": {"document_metadata": f"https://frontend-doc-api.company-information.service.gov.uk/document/{doc}"}}
    return {
        f"{API}/company/{number}": ok({"company_name": "FAKEVILLE WIDGETS LTD", "company_status": "active",
                                       "type": "ltd", "date_of_creation": "2012-03-05"}),
        f"{API}/company/{number}/filing-history?category=accounts&items_per_page={CFG.filing_items}":
            ok({"items": [item]}),
        f"{DOC}/document/{doc}": ok({"resources": resources}),
        f"{DOC}/document/{doc}/content": (302, b"", msg(Location=PAGE)),
        PAGE: ok(content),
    }


def run(query="00000001", opener=None, key=KEY, **kw):
    opener = opener or FakeOpener(routes(**kw))
    return ch.lookup(query, CFG, key, opener), opener


# --- reading the accounts ---

def test_turnover_and_profit_with_scale_sign_and_period():
    result, _ = run()
    by = {f.tag: f for f in result.figures}
    t = by["core:TurnoverRevenue"]
    assert t.amount == Decimal(1234500) and t.quote == "1,234.5" and t.scale == 3  # scale 3: 1,234.5 thousand
    assert (t.period_start, t.period_end, t.currency) == ("2023-04-01", "2024-03-31", "GBP")
    assert t.suggested_field == "revenue"
    assert by["core:OperatingProfitLoss"].amount == Decimal(-12000) and by["core:OperatingProfitLoss"].negative
    assert by["core:ProfitLoss"].amount == Decimal(56789) and by["core:ProfitLoss"].suggested_field is None
    assert by["core:NetAssetsLiabilities"].amount == Decimal(300000)


def test_prior_year_and_dimensional_values_are_not_picked():
    figures = run()[0].figures
    assert all(f.period_end == "2024-03-31" for f in figures)
    assert 999999 not in [f.amount for f in figures] and 1100000 not in [f.amount for f in figures]
    assert len([f for f in figures if f.metric == "turnover"]) == 1


def test_period_end_from_the_file_when_the_filing_has_none():
    result, _ = run(made_up="")
    assert result.filing["period_end"] == "2024-03-31"  # "31 March 2024" in the file


def test_period_end_falls_back_to_latest_date_and_says_so():
    stripped = FULL.replace(b"31 March 2024", b"not a date")
    result, _ = run(content=stripped, made_up="")
    assert result.filing["period_end"] == "2024-03-31"
    assert any("not stated" in n for n in result.notes)


def test_unreadable_formats_are_skipped_and_counted():
    parsed = ch.parse_ixbrl(FULL, CFG)
    assert parsed.skipped == 1  # the numspacecomma value


def test_micro_accounts_without_profit_and_loss():
    result, _ = run(number="00000002", query="2", content=MICRO, made_up="2024-06-30")
    assert [f.metric for f in result.figures] == ["net_assets"]
    assert any("NOT filed" in n for n in result.notes)
    text = ch.render(result)
    assert "net_assets: 8,421 GBP" in text and "Turnover and profit were NOT filed" in text


def test_only_one_of_turnover_or_profit_filed_is_said():
    only_turnover = FULL.replace(b"core:ProfitLoss", b"core:Skip").replace(b"core:OperatingProfitLoss", b"core:Skip")
    result, _ = run(content=only_turnover)
    assert any(n == "Profit was not filed in these accounts." for n in result.notes)


def test_pdf_only_filing_returns_no_figures_and_the_link():
    result, opener = run(resources={ch.PDF: {"content_length": 10}})
    assert result.figures == [] and "PDF" in result.notes[0]
    assert "/company/00000001/filing-history/TX1/document" in result.source_url
    assert not any(u.endswith("/content") for u, _, _ in opener.calls)


def test_no_accounts_filed():
    r = routes()
    r[f"{API}/company/00000001/filing-history?category=accounts&items_per_page={CFG.filing_items}"] = (404, b"", msg())
    result, _ = run(opener=FakeOpener(r))
    assert result.figures == [] and "No filed accounts" in result.notes[0]


def test_filing_type_that_is_not_accounts_is_ignored():
    result, _ = run(filing_type="AA01")
    assert result.figures == [] and "No filed accounts" in result.notes[0]


def test_entity_declarations_are_refused():
    evil = b'<?xml version="1.0"?><!DOCTYPE html [<!ENTITY a "aaaa">]><html>&a;</html>'
    with pytest.raises(HouseError, match="entities"):
        ch.parse_ixbrl(evil, CFG)
    with pytest.raises(HouseError, match="could not be read"):
        ch.parse_ixbrl(b"<html><unclosed>", CFG)


def test_script_text_never_reaches_the_answer():
    text = ch.render(run()[0])
    assert "never run" not in text and "alert" not in text


def test_conflicting_values_for_one_tag_get_a_warning():
    doubled = FULL.replace(b"</table>", b'<ix:nonFraction xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" '
                           b'name="core:ProfitLoss" contextRef="cur" unitRef="GBP" decimals="0">1</ix:nonFraction></table>')
    figures = run(content=doubled)[0].figures
    assert [f for f in figures if f.tag == "core:ProfitLoss"][0].warning


# --- company number or name ---

@pytest.mark.parametrize("given,expect", [
    ("00000001", ("number", "00000001")), ("1", ("number", "00000001")), ("sc123456", ("number", "SC123456")),
    ("Fakeville Widgets", ("name", "Fakeville Widgets")), ("Tesco", ("name", "Tesco")),
    ("Acme 2000 Ltd", ("name", "Acme 2000 Ltd"))])
def test_number_or_name(given, expect):
    assert ch.company_number(given) == expect


@pytest.mark.parametrize("bad", ["123456789012", "ABC12345", "", "   "])
def test_bad_company_number(bad):
    with pytest.raises(HouseError):
        ch.company_number(bad)


def test_bad_number_makes_no_request():
    opener = FakeOpener({})
    with pytest.raises(HouseError, match="not a Companies House"):
        ch.lookup("123456789012", CFG, KEY, opener)
    assert opener.calls == []


def test_unknown_company_says_so():
    with pytest.raises(HouseError, match="No company numbered 00000009"):
        ch.lookup("9", CFG, KEY, FakeOpener({}))


def test_name_only_lists_matches_and_fetches_no_accounts():
    url = f"{API}/search/companies?q=Fakeville&items_per_page={CFG.search_items}"
    opener = FakeOpener({url: ok({"items": [
        {"company_number": "00000001", "title": "FAKEVILLE WIDGETS LTD", "company_status": "active",
         "date_of_creation": "2012-03-05", "address": {"address_line_1": "1 Fake St"}}]})})
    result = ch.lookup("Fakeville", CFG, KEY, opener)
    text = ch.render(result)
    assert "FAKEVILLE WIDGETS LTD | number 00000001" in text and "Fake St" not in text
    assert len(opener.calls) == 1


def test_people_endpoints_are_never_called():
    opener = run()[1]
    assert not any(w in u for u, _, _ in opener.calls for w in ("officers", "persons-with-significant-control"))


# --- the key and what goes on the wire ---

def test_key_goes_as_basic_auth_to_api_hosts_only():
    import base64
    _, opener = run()
    sent = {u: h.get("authorization") for u, h, _ in opener.calls}
    expect = "Basic " + base64.b64encode(f"{KEY}:".encode()).decode()
    assert sent[f"{API}/company/00000001"] == expect
    assert sent[f"{DOC}/document/DOC123"] == expect and sent[f"{DOC}/document/DOC123/content"] == expect
    assert sent[PAGE] is None  # never to the file host
    assert all(t == CFG.timeout_seconds for _, _, t in opener.calls)
    assert opener.calls[-2][1]["accept"] == ch.XHTML


def test_no_key_is_a_clear_error_and_no_request():
    opener = FakeOpener({})
    with pytest.raises(HouseError, match="--set-key"):
        ch.lookup("1", CFG, None, opener)
    assert opener.calls == []


def test_key_refused_by_the_server():
    r = routes()
    r[f"{API}/company/00000001"] = (401, b"", msg())
    with pytest.raises(HouseError, match="refused the API key") as e:
        run(opener=FakeOpener(r))
    assert KEY not in str(e.value)


# --- redirects, sizes, errors, limits ---

def test_redirect_off_the_allowed_hosts_is_refused():
    r = routes()
    r[f"{DOC}/document/DOC123/content"] = (302, b"", msg(Location="https://evil.example.com/x"))
    opener = FakeOpener(r)
    with pytest.raises(HouseError, match="evil.example.com"):
        run(opener=opener)
    assert all("evil" not in u for u, _, _ in opener.calls)  # never fetched


@pytest.mark.parametrize("target", ["http://" + "document-api-images-live.ch.gov.uk/x",
                                    "https://user@document-api-images-live.ch.gov.uk/x",
                                    "https://document-api-images-live.ch.gov.uk:8443/x",
                                    "https://document-api-images-live.ch.gov.uk.evil.com/x"])
def test_redirect_must_be_plain_https_to_a_listed_host(target):
    r = routes()
    r[f"{DOC}/document/DOC123/content"] = (302, b"", msg(Location=target))
    with pytest.raises(HouseError):
        run(opener=FakeOpener(r))


def test_redirect_loop_is_cut():
    r = routes()
    r[f"{DOC}/document/DOC123/content"] = (302, b"", msg(Location=f"{DOC}/document/DOC123/content"))
    with pytest.raises(HouseError, match="too many times|more requests"):
        run(opener=FakeOpener(r))


def test_oversize_document_is_refused_by_header_and_by_body():
    r = routes()
    r[PAGE] = ok(FULL, Content_Length=str(CFG.max_document_bytes + 1))
    with pytest.raises(HouseError, match="bigger than"):
        run(opener=FakeOpener(r))
    r[PAGE] = ok(b"x" * (CFG.max_document_bytes + 1))
    with pytest.raises(HouseError, match="bigger than"):
        run(opener=FakeOpener(r))


def test_oversize_json_is_refused():
    r = routes()
    r[f"{API}/company/00000001"] = ok(b"{" + b" " * CFG.max_json_bytes + b"}")
    with pytest.raises(HouseError, match="bigger than"):
        run(opener=FakeOpener(r))


@pytest.mark.parametrize("status,words", [(429, "429"), (500, "problem"), (503, "problem"), (400, "status 400")])
def test_api_errors_are_plain(status, words):
    r = routes()
    r[f"{API}/company/00000001"] = (status, b"secret body", msg())
    with pytest.raises(HouseError, match=words) as e:
        run(opener=FakeOpener(r))
    assert "secret body" not in str(e.value)


@pytest.mark.parametrize("boom", [TimeoutError("timed out"), urllib.error.URLError("no route"), ConnectionResetError()])
def test_timeouts_and_network_errors(boom):
    class Down:
        def open(self, request, timeout=None):
            raise boom
    with pytest.raises(HouseError, match="not reachable") as e:
        ch.lookup("1", CFG, KEY, Down())
    assert e.value.__cause__ is None and KEY not in str(e.value)


def test_non_json_reply_is_not_understood():
    r = routes()
    r[f"{API}/company/00000001"] = ok(b"<html>nope</html>")
    with pytest.raises(HouseError, match="does not understand"):
        run(opener=FakeOpener(r))


def test_rate_limit_stops_before_the_server_does():
    now = [0.0]
    limiter = RateLimit(3, 300, lambda: now[0])
    opener = FakeOpener(routes())
    with pytest.raises(HouseError, match="used up"):
        ch.lookup("1", CFG, KEY, opener, limiter)  # needs 5 requests
    assert len(opener.calls) == 3
    now[0] = 301  # the window has passed
    limiter.take()


def test_per_lookup_request_cap():
    from dataclasses import replace
    tight = replace(CFG, max_requests_per_lookup=2)
    with pytest.raises(HouseError, match="max_requests_per_lookup"):
        ch.lookup("1", tight, KEY, FakeOpener(routes()))


def test_text_from_the_registry_is_cleaned():
    r = routes()
    r[f"{API}/company/00000001"] = ok({"company_name": "BAD\x1b[31m\nNAME " + "x" * 500, "company_status": "active",
                                       "type": "ltd", "date_of_creation": "2012-03-05"})
    result, _ = run(opener=FakeOpener(r))
    assert "\x1b" not in result.company["name"] and "\n" not in result.company["name"]
    assert len(result.company["name"]) <= CFG.text_max_chars


# --- the Keychain and the command ---

class FakeRun:
    def __init__(self, stored=None, code=0):
        self.stored, self.code, self.calls = stored, code, []

    def __call__(self, args, input=None, **kw):
        self.calls.append((args, input))
        out = ""
        if args[:2] == ["security", "find-generic-password"]:
            if self.stored is None:
                return type("R", (), {"returncode": 44, "stdout": ""})()
            out = self.stored + "\n"
        elif args[:2] == ["security", "-i"]:
            self.stored = input.split(" -w ")[1].strip()
        return type("R", (), {"returncode": self.code, "stdout": out})()


def test_keychain_read_uses_its_own_service():
    run_ = FakeRun(stored=KEY)
    assert HouseKeychain(run_).get_key() == KEY
    assert "equanta-companies-house" in run_.calls[0][0] and "-w" in run_.calls[0][0]
    assert HouseKeychain(FakeRun()).get_key() is None


def test_keychain_failure_is_plain():
    with pytest.raises(ConnectionError_, match="Could not read"):
        HouseKeychain(FakeRun(stored="x", code=1)).get_key()


def test_keychain_put_sends_key_on_stdin_never_in_arguments():
    run_ = FakeRun()
    HouseKeychain(run_).put_key(KEY)
    args, stdin = run_.calls[0]
    assert KEY not in " ".join(args) and KEY in stdin and "equanta-companies-house" in stdin
    for bad in ("", "short", "has space in it!!", "x;rm -rf"):
        with pytest.raises(ConnectionError_):
            HouseKeychain(FakeRun()).put_key(bad)


class FakeKeys:
    def __init__(self, key=None):
        self.key, self.put = key, None

    def get_key(self):
        return self.key

    def put_key(self, key):
        self.put = key


CONFIG_FILE = Path(__file__).resolve().parents[1] / "config.toml"


def cli(args, keys=None, opener=None, ask=None):
    services = HouseServices(keychain=keys or FakeKeys(KEY), opener=opener, getpass=ask)
    return ch.cli([*args, "--config", str(CONFIG_FILE)], services)


def test_cli_prints_figures(capsys):
    assert cli(["00000001"], opener=FakeOpener(routes())) == 0
    out = capsys.readouterr().out
    assert "FAKEVILLE WIDGETS LTD" in out and "turnover: 1,234,500 GBP" in out and "1,234.5" in out
    assert "save_uk_company_figures" in out and KEY not in out


def test_cli_missing_key_exit_2(capsys):
    assert cli(["1"], keys=FakeKeys(None), opener=FakeOpener({})) == 2
    assert "--set-key" in capsys.readouterr().err


def test_cli_bad_number_and_no_argument_exit_2(capsys):
    assert cli(["123456789012"], opener=FakeOpener({})) == 2
    assert cli([], opener=FakeOpener({})) == 2


def test_cli_set_key_stores_without_echo(capsys):
    keys = FakeKeys()
    assert cli(["--set-key"], keys=keys, ask=lambda: f" {KEY} ") == 0
    out = capsys.readouterr()
    assert keys.put == KEY and KEY not in out.out + out.err


def test_cli_set_key_refuses_a_non_terminal(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli(["--set-key"], keys=FakeKeys()) == 2
    assert "terminal" in capsys.readouterr().err


def test_main_routes_uk_accounts(capsys):
    from equanta.cli import main
    house = HouseServices(keychain=FakeKeys(KEY), opener=FakeOpener(routes()))
    assert main(["uk-accounts", "1", "--config", str(CONFIG_FILE)], house=house) == 0
    assert "FAKEVILLE" in capsys.readouterr().out


def test_cli_without_config_flag_uses_shipped_config_from_other_folder(tmp_path, monkeypatch, capsys):
    # no --config and no config.toml here: the shipped one is found (offline, fake key store)
    monkeypatch.chdir(tmp_path)
    house = HouseServices(keychain=FakeKeys(KEY), opener=FakeOpener(routes()))
    assert ch.cli(["1"], house) == 0
    assert "FAKEVILLE" in capsys.readouterr().out


# --- the connector tool ---

def test_connector_tool_returns_the_answer_and_saves_nothing(tmp_path):
    pytest.importorskip("mcp")
    from equanta.connector import build_server
    server = build_server(CONFIG_FILE, tmp_path / "eq", house_keychain=FakeKeys(KEY),
                          house_opener=FakeOpener(routes()))
    result = asyncio.run(server.call_tool("uk_company_accounts", {"company": "1"}))
    assert not result.is_error and "turnover: 1,234,500 GBP" in result.content[0].text
    assert not (tmp_path / "eq" / "portfolio.json").exists()
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert tools["uk_company_accounts"].annotations.read_only_hint is True


def test_connector_tool_errors_are_tool_errors(tmp_path):
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError
    from equanta.connector import build_server
    server = build_server(CONFIG_FILE, tmp_path / "eq", house_keychain=FakeKeys(None), house_opener=FakeOpener({}))
    with pytest.raises(ToolError, match="--set-key"):
        asyncio.run(server.call_tool("uk_company_accounts", {"company": "1"}))


# --- saving: pound figures are refused for now ---

def test_pound_figures_from_companies_house_cannot_be_saved_as_outside_figures():
    from equanta.outside import set_outside
    from equanta.portfolio import PortfolioError
    data = {"listings": [{"id": 1}]}
    figure = {"field": "revenue", "value": "1,234,500", "kind": "reported", "quote": "Turnover 1,234,500",
              "source_url": "https://find-and-update.company-information.service.gov.uk/company/00000001/"
                            "filing-history/TX1/document?format=pdf&download=0",
              "source_title": "Companies House", "as_of": "2024-03-31"}
    with pytest.raises(PortfolioError, match="in pounds"):
        set_outside(data, 1, [figure], "2026-12-01", DEFAULT)
    figure["source_url"] = "https://example.com/annual-report"
    assert set_outside(data, 1, [figure], "2026-12-01", DEFAULT)  # other sources are unchanged


# --- settings ---

def test_settings_are_checked():
    import tomllib
    from equanta.config import ConfigError, parse_config
    raw = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    for key, bad in [("api_host", "http://api.example.gov.uk"), ("redirect_hosts", ["a b"]), ("max_facts", 0),
                     ("turnover_tags", []), ("document_link", "https://x.gov.uk/{number}"),
                     ("source_host_suffix", "gov.uk"), ("source_path_marker", "filing"), ("timeout_seconds", 0)]:
        data = {**raw, "companies_house": {**raw["companies_house"], key: bad}}
        with pytest.raises(ConfigError, match=f"companies_house.{key}"):
            parse_config(data)
