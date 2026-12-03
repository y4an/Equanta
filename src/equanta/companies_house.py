"""UK Companies House lookup: a company's filed turnover and profit, as candidate figures.

Runs on the Mac only (the website never calls it). It reads the public Companies House
REST API with a personal API key from the macOS Keychain: company profile, filing history
(accounts), then the latest accounts file through the Document API, preferring iXBRL.
It returns candidates with the exact tagged text, the source link, the filing date and the
period end. The lookup saves nothing. filed_figures builds the one figure that may be saved
(turnover as revenue, scale read by code) for the save_uk_company_figures tool.
Everything fetched is untrusted data: sizes are capped, nothing is executed, redirects only
go to hosts listed in config.toml, and the key is only ever sent to the API hosts.
People (officers, owners) are never fetched.
"""
import base64
import datetime
import getpass
import http.client
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .config import CompaniesHouseSettings, ConfigError, load_config
from .connection import KEYCHAIN_NOT_FOUND, ConnectionError_, Keychain, _quoted
from .outside import SCALE_POWER, THOUSANDS_HEADER, scale_phrases
from .remote import _default_opener

KEYCHAIN_SERVICE = "equanta-companies-house"
KEYCHAIN_ACCOUNT = "api-key"
_KEY_SHAPE = re.compile(r"[A-Za-z0-9_-]{8,128}")  # what a Companies House key is made of

NO_KEY = ("No Companies House API key is saved on this Mac. Get a free key at "
          "https://developer.company-information.service.gov.uk, then run `equanta uk-accounts --set-key`.")
KEY_REFUSED = "Companies House refused the API key. Check it, then run `equanta uk-accounts --set-key` again."
OFFLINE = "Companies House is not reachable. Check your connection and try again."
BAD_NUMBER = ("That is not a Companies House company number. They have 8 characters, "
              "like 01234567 or SC123456, or give the company's name.")
# a protocol fact, not a setting: HTTP redirect statuses
REDIRECTS = (301, 302, 303, 307, 308)
HTTPS_PORT = 443

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")
_NUMBER = re.compile(r"[A-Za-z]{0,2}[0-9]{1,8}")
_ALNUM = re.compile(r"[A-Za-z0-9]+")
_DOC_ID = re.compile(r"/document/([A-Za-z0-9_-]+)/?")
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
XHTML = "application/xhtml+xml"
PDF = "application/pdf"


class HouseError(Exception):
    """A plain-words problem with the lookup. Never holds the key."""


def clean(text, limit: int) -> str:
    """One line of registry text: no control characters, cut to the limit."""
    return _CONTROL.sub(" ", text if isinstance(text, str) else "").strip()[:limit]


# --- the key ---

class HouseKeychain(Keychain):
    """The Companies House API key in the macOS Keychain (one entry, never in a file)."""

    def get_key(self) -> str | None:
        done = self._call(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
                           "-a", KEYCHAIN_ACCOUNT, "-w"])
        if done.returncode == KEYCHAIN_NOT_FOUND:
            return None
        if done.returncode != 0:
            raise ConnectionError_("Could not read your Companies House key from the macOS Keychain.")
        return (done.stdout or "").strip() or None

    def put_key(self, key: str) -> None:
        if not isinstance(key, str) or not _KEY_SHAPE.fullmatch(key):
            raise ConnectionError_("That does not look like a Companies House API key.")
        # on stdin, so the key never shows in the process list
        command = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {_quoted(KEYCHAIN_ACCOUNT)} -w {key}\n"
        done = self._call(["security", "-i"], stdin=command)
        if done.returncode != 0:
            raise ConnectionError_("Could not save your key in the macOS Keychain.")
        if self.get_key() != key:  # read it back
            raise ConnectionError_("The macOS Keychain did not save your key correctly.")


# --- talking to the API ---

class RateLimit:
    """Companies House allows a fixed number of requests per window; stop before it says 429."""

    def __init__(self, requests: int, seconds: float, clock=time.monotonic):
        self.requests, self.seconds, self.clock = requests, seconds, clock
        self.stamps: deque[float] = deque()

    def take(self) -> None:
        now = self.clock()
        while self.stamps and now - self.stamps[0] >= self.seconds:
            self.stamps.popleft()
        if len(self.stamps) >= self.requests:
            wait = math.ceil(self.seconds - (now - self.stamps[0]))
            raise HouseError(f"Companies House allows {self.requests} requests every "
                             f"{self.seconds / 60:g} minutes, and that is used up. Try again in about {wait} seconds.")
        self.stamps.append(now)


class Client:
    """One lookup's requests. The key goes only to the API hosts, redirects only to listed hosts."""

    def __init__(self, key: str, cfg: CompaniesHouseSettings, opener=None, limiter: RateLimit | None = None):
        if not isinstance(key, str) or not _KEY_SHAPE.fullmatch(key):
            raise HouseError(NO_KEY)
        self._key = key
        self.cfg = cfg
        self.opener = opener or _default_opener()  # injected in tests; they never touch the network
        self.limiter = limiter or RateLimit(cfg.rate_limit_requests, cfg.rate_limit_window_seconds)
        self.used = 0
        self.key_hosts = {urllib.parse.urlsplit(cfg.api_host).hostname, urllib.parse.urlsplit(cfg.document_host).hostname}
        self.other_hosts = {h.lower() for h in cfg.redirect_hosts}

    def _where(self, url: str) -> bool | None:
        """True: an API host (the key may go). False: a listed redirect host. None: refused."""
        try:
            parts = urllib.parse.urlsplit(url)
            host, port = (parts.hostname or "").lower(), parts.port
        except ValueError:
            return None
        if parts.scheme != "https" or "@" in parts.netloc or port not in (None, HTTPS_PORT):
            return None
        if host in self.key_hosts:
            return True
        return False if host in self.other_hosts else None

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "...")

    def _read(self, response, limit: int) -> bytes:
        length = response.headers.get("Content-Length") if response.headers else None
        if length is not None and length.isascii() and length.isdigit() and int(length) > limit:
            raise HouseError(f"A Companies House reply is bigger than the {limit}-byte limit, so it was not read.")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise HouseError(f"A Companies House reply is bigger than the {limit}-byte limit, so it was not read.")
        return data

    def get(self, url: str, accept: str, limit: int) -> tuple[int, bytes]:
        """GET, following only checked redirects. Returns (status, body); the body is empty on an error status."""
        for _ in range(self.cfg.max_redirects + 1):
            with_key = self._where(url)
            if with_key is None:
                host = urllib.parse.urlsplit(url).hostname or "an unknown host"
                raise HouseError(f"Companies House sent us to {clean(host, 80)}, which is not on the allowed list "
                                 "(companies_house.redirect_hosts in config.toml), so nothing was fetched.")
            if self.used >= self.cfg.max_requests_per_lookup:
                raise HouseError("This lookup needed more requests than the limit "
                                 "(companies_house.max_requests_per_lookup), so it stopped.")
            self.limiter.take()
            self.used += 1
            headers = {"Accept": accept, "User-Agent": "equanta"}
            if with_key:
                token = base64.b64encode(f"{self._key}:".encode()).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            request = urllib.request.Request(url, headers=headers, method="GET")
            try:
                try:
                    with self.opener.open(request, timeout=self.cfg.timeout_seconds) as response:
                        status = response.status
                        body = self._read(response, limit) if 200 <= status < 300 else b""
                        where = response.headers.get("Location") if response.headers else None
                except urllib.error.HTTPError as e:
                    status, body = e.code, b""
                    where = e.headers.get("Location") if e.headers else None
                    e.close()
            except (OSError, http.client.HTTPException):
                raise HouseError(OFFLINE) from None  # no chained error: its text could hold the request
            if status in REDIRECTS:
                if not where:
                    raise HouseError("Companies House sent a redirect with nowhere to go.")
                url = urllib.parse.urljoin(url, where)
                continue
            return status, body
        raise HouseError("Companies House redirected too many times (companies_house.max_redirects).")

    def json(self, path: str, query: dict | None = None, *, base: str | None = None,
             missing: str | None = None) -> dict | None:
        """GET a JSON object from the API. A 404 returns None when `missing` is given."""
        url = (base or self.cfg.api_host) + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        status, body = self.get(url, "application/json", self.cfg.max_json_bytes)
        self._status(status, missing)
        if status == 404:
            return None
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise HouseError("Companies House sent a reply this version does not understand.")
        return data

    def _status(self, status: int, missing: str | None) -> None:
        if 200 <= status < 300:
            return
        if status in (401, 403):
            raise HouseError(KEY_REFUSED)
        if status == 404 and missing is not None:
            return
        if status == 429:
            raise HouseError("Companies House says too many requests (429). Wait a few minutes and try again.")
        if status == 406:
            raise HouseError("Companies House does not have that document in a readable form.")
        if status >= 500:
            raise HouseError("Companies House had a problem. Try again later.")
        raise HouseError(f"Companies House refused the request (status {status}).")


# --- reading iXBRL accounts ---

def _local(name: str) -> str:
    """The part of an XML or XBRL name after the namespace or the prefix."""
    return name.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _date(text: str) -> str | None:
    """YYYY-MM-DD from an ISO date or a date like "31 March 2024". None when it is neither."""
    text = " ".join((text or "").split())
    if _ISO.fullmatch(text[:10]) and (len(text) == 10 or text[10] in "T "):
        try:
            return datetime.date.fromisoformat(text[:10]).isoformat()
        except ValueError:
            return None
    text = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text)
    for fmt in ("%d %B %Y", "%B %d, %Y", "%d %b %Y"):
        try:
            return datetime.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _fraction(text: str, fmt: str) -> int:
    """How many digits the tagged text shows after its decimal point."""
    kind = _local(fmt or "numdotdecimal").lower()
    mark = "," if kind == "numcommadecimal" else "."
    text = re.sub(r"[\s\u00a0]", "", text)
    return len(text.split(mark)[1]) if kind in ("numdotdecimal", "numcommadecimal") and mark in text else 0


_SCALE_ATTR = re.compile(r"-?[0-9]{1,3}")  # exactly this: no spaces, no plus sign, no decimal point
_DECIMALS_ATTR = re.compile(r"INF|-?[0-9]{1,3}")


def _amount(text: str, fmt: str, scale: int, sign: str) -> Decimal | None:
    """The number a tagged value stands for, or None when its format is not one we read."""
    kind = _local(fmt or "numdotdecimal").lower()
    text = re.sub(r"[\s ]", "", text)
    if kind in ("zerodash", "fixedzero", "fixed-zero"):
        value = Decimal(0)
    else:
        if kind == "numdotdecimal":
            text = text.replace(",", "")
        elif kind == "numcommadecimal":
            text = text.replace(".", "").replace(",", ".")
        else:
            return None
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?|\.[0-9]+", text):
            return None
        value = Decimal(text)
    try:
        value = value.scaleb(scale) if scale else value
    except InvalidOperation:
        return None
    return -value if sign == "-" else value


@dataclass
class Context:
    start: str | None
    end: str  # the end date, or the instant
    plain: bool  # no dimension: the company as a whole


@dataclass
class Fact:
    tag: str  # as written, e.g. core:TurnoverRevenue
    local: str
    amount: Decimal
    text: str  # the tagged text, as shown in the accounts
    context: str
    currency: str
    scale: int
    negative: bool
    decimals: str = ""  # the `decimals` attribute as written ("-3", "0", "INF"), or ""
    fraction: int = 0  # digits shown after the decimal point


@dataclass
class Parsed:
    facts: list[Fact]
    contexts: dict[str, Context]
    report_start: str | None
    report_end: str | None
    skipped: int = 0  # tagged numbers in a format we do not read
    header_scales: frozenset = frozenset()  # scales the document's own text states ("£'000", "in millions")


def _scrub_doctype(raw: bytes) -> bytes:
    """Drop a plain DOCTYPE line; refuse any that declares entities (no entity tricks)."""
    raw = re.sub(rb"<!DOCTYPE[^>\[]*>", b"", raw, count=1, flags=re.IGNORECASE)
    if re.search(rb"<!(DOCTYPE|ENTITY)", raw, re.IGNORECASE):
        raise HouseError("The accounts file declares entities, so it was not read.")
    return raw


def parse_ixbrl(raw: bytes, cfg: CompaniesHouseSettings) -> Parsed:
    """Read the tagged numbers, the contexts and the report period from an iXBRL (XHTML) file.

    The standard-library parser is used (no new dependency). It never loads external files, and
    _scrub_doctype refuses any entity declaration first, so entity expansion attacks can't start."""
    raw = _scrub_doctype(raw)
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, RecursionError, ValueError):
        raise HouseError("The accounts file could not be read as XML.") from None
    contexts: dict[str, Context] = {}
    units: dict[str, str] = {}
    nonfractions, texts = [], {}
    wanted_end = set(cfg.period_end_tags)
    wanted_start = set(cfg.period_start_tags)
    for el in root.iter():
        name = _local(el.tag)
        if name == "context" and el.get("id"):
            kinds = {_local(d.tag): (d.text or "").strip() for d in el.iter()}
            dimensional = any(k in kinds for k in ("explicitMember", "typedMember"))
            end = _date(kinds.get("endDate") or kinds.get("instant") or "")
            start = _date(kinds.get("startDate") or "")
            if end:
                contexts[el.get("id")] = Context(start, end, not dimensional)
        elif name == "unit" and el.get("id"):
            measures = [(d.text or "").strip() for d in el.iter() if _local(d.tag) == "measure"]
            if len(measures) == 1:
                units[el.get("id")] = _local(measures[0]).upper()
        elif name == "nonFraction":
            nonfractions.append(el)
        elif name == "nonNumeric" and _local(el.get("name", "")) in wanted_end | wanted_start:
            texts[_local(el.get("name"))] = "".join(el.itertext())
    facts: list[Fact] = []
    skipped = 0
    for el in nonfractions[:cfg.max_facts]:
        nil = [v for k, v in el.attrib.items() if _local(k) == "nil"]
        if nil and nil[0].lower() in ("true", "1"):
            continue
        text = clean(" ".join("".join(el.itertext()).split()), cfg.text_max_chars)
        # scale and decimals are read once, strictly; one that is written any other way means the number
        # is not read at all (a scale read loosely could be wrong by a power of ten)
        raw_scale, raw_decimals = el.get("scale"), el.get("decimals")
        if (raw_scale is not None and not _SCALE_ATTR.fullmatch(raw_scale)) or (
                raw_decimals is not None and not _DECIMALS_ATTR.fullmatch(raw_decimals)):
            skipped += 1
            continue
        scale = int(raw_scale) if raw_scale is not None else 0
        value = _amount(text, el.get("format", ""), scale, el.get("sign", ""))
        if value is None:
            skipped += 1
            continue
        name = el.get("name", "")
        facts.append(Fact(name, _local(name), value, text, el.get("contextRef", ""),
                          units.get(el.get("unitRef", ""), "unknown"), scale,
                          el.get("sign") == "-", raw_decimals or "", _fraction(text, el.get("format", ""))))
    end = next((_date(texts[t]) for t in cfg.period_end_tags if t in texts and _date(texts[t])), None)
    start = next((_date(texts[t]) for t in cfg.period_start_tags if t in texts and _date(texts[t])), None)
    visible = " ".join("".join(root.itertext()).split())
    header = {n for p in scale_phrases(visible) for n in p.names}
    if THOUSANDS_HEADER.search(visible):  # the broad check too: "(000)", "in Tausend", ...
        header.add("thousands")
    header = frozenset(header)
    return Parsed(facts, contexts, start, end, skipped, header)


@dataclass
class Figure:
    metric: str  # turnover, profit or net_assets
    tag: str
    amount: Decimal
    currency: str
    quote: str  # the tagged text, exactly as shown
    period_start: str | None
    period_end: str
    scale: int
    negative: bool
    suggested_field: str | None  # the Equanta field it can fill, if any
    warning: str = ""
    decimals: str = ""  # as written in the file
    fraction: int = 0  # digits the tagged text shows after its point
    header_scales: frozenset = frozenset()  # scales the document's text states

    def as_dict(self) -> dict:
        amount = int(self.amount) if self.amount == self.amount.to_integral_value() else float(self.amount)
        return {"metric": self.metric, "tag": self.tag, "amount": amount, "currency": self.currency,
                "quote": self.quote, "period_start": self.period_start, "period_end": self.period_end,
                "scale": self.scale, "negative": self.negative, "suggested_field": self.suggested_field,
                "warning": self.warning}


def pick_figures(parsed: Parsed, cfg: CompaniesHouseSettings, period_end: str | None = None):
    """Turnover, profit and net-asset candidates for the report's own period (never the year before).
    Returns (figures, the period end used, how it was found)."""
    groups = [("turnover", cfg.turnover_tags, "duration", "revenue"),
              ("profit", cfg.profit_tags, "duration", None),
              ("net_assets", cfg.assets_tags, "instant", None)]

    def ours(tags):
        return [f for f in parsed.facts if f.local in tags and parsed.contexts.get(f.context)
                and parsed.contexts[f.context].plain]

    allowed = {t for _, tags, _, _ in groups for t in tags}
    found = ours(allowed)
    how = "the filing"
    end = period_end or parsed.report_end
    if period_end is None and parsed.report_end:
        how = "the accounts file"
    if end is None and found:
        end = max(parsed.contexts[f.context].end for f in found)
        how = "the latest date in the file (the period end was not stated)"
    figures: list[Figure] = []
    for metric, tags, kind, suggested in groups:
        for tag in tags:
            cands = [f for f in ours({tag}) if parsed.contexts[f.context].end == end]
            if kind == "duration":
                cands = [f for f in cands if parsed.contexts[f.context].start]
                if not cands:
                    continue
                longest = min(parsed.contexts[f.context].start for f in cands)
                cands = [f for f in cands if parsed.contexts[f.context].start == longest]
            if not cands:
                continue
            first = cands[0]
            warning = ""
            if len({f.amount for f in cands}) > 1:
                warning = "The file shows more than one value for this tag and period. Check the document."
            ctx = parsed.contexts[first.context]
            figures.append(Figure(metric, first.tag, first.amount, first.currency, first.text,
                                  ctx.start, ctx.end, first.scale, first.negative, suggested, warning,
                                  first.decimals, first.fraction, parsed.header_scales))
    return figures, end, how


# --- the lookup ---

def company_number(query: str) -> tuple[str, str]:
    """("number", n) or ("name", text) from what the user typed. A near-miss number is refused."""
    q = " ".join((query or "").split())
    q = _CONTROL.sub("", q)
    if not q:
        raise HouseError("Give a company number (like 01234567) or a company name.")
    compact = q.replace(" ", "")
    if _ALNUM.fullmatch(compact) and any(c.isdigit() for c in compact) and " " not in q:
        if not _NUMBER.fullmatch(compact):
            raise HouseError(BAD_NUMBER)
        letters = len(compact) - len(compact.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"))
        digits = compact[letters:]
        return "number", compact[:letters].upper() + digits.zfill(8 - letters)
    return "name", q


@dataclass
class Result:
    matches: list[dict] = field(default_factory=list)  # name search: candidates, nothing fetched yet
    company: dict = field(default_factory=dict)
    filing: dict = field(default_factory=dict)
    figures: list[Figure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    source_url: str = ""


def _one(client: Client, number: str, cfg: CompaniesHouseSettings) -> Result:
    limit = cfg.text_max_chars
    profile = client.json(f"/company/{number}", missing="not found")
    if profile is None:
        raise HouseError(f"No company numbered {number} at Companies House.")
    result = Result(company={
        "number": number, "name": clean(profile.get("company_name"), limit),
        "status": clean(profile.get("company_status"), limit), "type": clean(profile.get("type"), limit),
        "incorporated": clean(profile.get("date_of_creation"), limit)})
    listing = client.json(f"/company/{number}/filing-history",
                          {"category": "accounts", "items_per_page": cfg.filing_items}, missing="none")
    items = (listing or {}).get("items")
    items = items if isinstance(items, list) else []
    chosen = None
    for item in items:  # newest first
        if not isinstance(item, dict) or item.get("type") not in cfg.accounts_types:
            continue
        links = item.get("links") if isinstance(item.get("links"), dict) else {}
        # only the document id is taken from the link: the host is always ours
        m = _DOC_ID.search(urllib.parse.urlsplit(str(links.get("document_metadata", ""))).path)
        if m:
            chosen = (item, m.group(1))
            break
    if chosen is None:
        result.notes.append("No filed accounts with a readable document were found for this company "
                            "(none filed yet, or filed on paper).")
        return result
    item, doc_id = chosen
    values = item.get("description_values") if isinstance(item.get("description_values"), dict) else {}
    made_up = _date(str(values.get("made_up_date", "")))
    transaction = str(item.get("transaction_id", ""))
    if re.fullmatch(r"[A-Za-z0-9_-]+", transaction):
        result.source_url = cfg.document_link.format(number=number, transaction=transaction)
    result.filing = {"filed": _date(str(item.get("date", ""))), "period_end": made_up,
                     "type": clean(item.get("type"), limit), "transaction_id": clean(transaction, limit)}
    meta = client.json(f"/document/{doc_id}", base=cfg.document_host, missing="none")
    resources = (meta or {}).get("resources")
    resources = resources if isinstance(resources, dict) else {}
    if XHTML not in resources:
        only = "a PDF" if PDF in resources else "a file type this lookup does not read"
        result.notes.append(f"These accounts were filed as {only}, not as tagged (iXBRL) accounts, so no figures "
                            "could be read. Open the source link to read them.")
        return result
    status, body = client.get(f"{cfg.document_host}/document/{doc_id}/content", XHTML, cfg.max_document_bytes)
    client._status(status, None)
    parsed = parse_ixbrl(body, cfg)
    figures, end, how = pick_figures(parsed, cfg, made_up)
    result.figures = figures
    result.filing["period_end"] = end
    if parsed.skipped:
        result.notes.append(f"{parsed.skipped} tagged numbers were in a format this lookup does not read.")
    if any(f.metric in ("turnover", "profit") for f in figures):
        if not any(f.metric == "turnover" for f in figures):
            result.notes.append("Turnover was not filed in these accounts.")
        if not any(f.metric == "profit" for f in figures):
            result.notes.append("Profit was not filed in these accounts.")
    else:
        result.notes.append("Turnover and profit were NOT filed in these accounts. Small companies can file "
                            "micro-entity or abridged accounts without a profit and loss account. "
                            + ("Net assets were filed and are listed." if figures else "No other figures were found."))
    if how.startswith("the latest"):
        result.notes.append("Period end: " + how + ".")
    return result


def lookup(query: str, cfg: CompaniesHouseSettings, key: str | None, opener=None, limiter=None) -> Result:
    """Look a company up by number or name. A name only lists matching companies."""
    kind, value = company_number(query)
    if not key:
        raise HouseError(NO_KEY)
    client = Client(key, cfg, opener, limiter)
    try:
        if kind == "name":
            data = client.json("/search/companies", {"q": value[:cfg.text_max_chars], "items_per_page": cfg.search_items})
            items = data.get("items") if isinstance(data.get("items"), list) else []
            result = Result()
            for it in items[:cfg.search_items]:
                if isinstance(it, dict):
                    result.matches.append({
                        "number": clean(it.get("company_number"), cfg.text_max_chars),
                        "name": clean(it.get("title") or it.get("company_name"), cfg.text_max_chars),
                        "status": clean(it.get("company_status"), cfg.text_max_chars),
                        "incorporated": clean(it.get("date_of_creation"), cfg.text_max_chars)})
            if not result.matches:
                result.notes.append("No company matched that name.")
            return result
        return _one(client, value, cfg)
    except HouseError as e:
        raise HouseError(client._scrub(str(e))) from None


# --- saving a turnover: Equanta reads the scale, never Claude ---

def _fold(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9&]+", " ", (name or "").casefold()).split())


def _power_name(scale: int) -> str:
    return next((n for n, p in SCALE_POWER.items() if p == scale), "")


def _money(amount: Decimal) -> str:
    """The amount as a plain figure with thousands commas and at most two decimals."""
    if amount == amount.to_integral_value():
        return f"{int(amount):,}"
    return f"{amount.quantize(Decimal('0.01')):,}"


def _check_decimals(f: Figure) -> None:
    """The file's `decimals` must agree with the scale and the digits shown. The last shown digit is
    worth 10^(scale - fraction), so `decimals` may say that or something coarser, never finer."""
    d = f.decimals
    if not d:
        raise HouseError("The turnover has no `decimals` in the accounts file, so its scale cannot be "
                         "checked. Nothing was saved.")
    if d.upper() == "INF":
        if f.scale != 0:
            raise HouseError(f"The turnover is tagged exact (decimals INF) but with scale {f.scale}, "
                             "which cannot both be right. Nothing was saved.")
        return
    if not re.fullmatch(r"-?[0-9]{1,3}", d):
        raise HouseError(f"The turnover's decimals (\"{clean(d, 20)}\") are not a whole number. Nothing was saved.")
    n = int(d)
    if n > f.fraction - f.scale:
        raise HouseError(f"The turnover's decimals ({n}) claim more precision than its digits and scale "
                         f"{f.scale} show, so the scale may be wrong. Nothing was saved.")
    if n < 0 and f.amount % (Decimal(10) ** -n) != 0:
        raise HouseError(f"The turnover is not a multiple of 10^{-n}, which its decimals ({n}) say it is, so the "
                         "scale may be wrong. Nothing was saved.")


def filed_figures(result: Result, expected_name: str, cfg: CompaniesHouseSettings) -> list[dict]:
    """The revenue figure to save for a looked-up company, built from its filed turnover, or a HouseError
    saying why not. Nothing is typed by anyone: the amount is the tagged digits times 10^scale, shown
    in full, with the tagged text, scale, decimals and period in the quote as the audit trail. The result
    goes through set_outside(filed=True), which runs every currency check. Profit and net assets are
    never saved (profit is not SDE)."""
    company = result.company
    if not company:
        raise HouseError("Give the company number, not a name.")
    if _fold(expected_name) != _fold(company.get("name", "")) or not _fold(expected_name):
        raise HouseError(f"The company name you gave does not match the registry's name for number "
                         f"{company['number']} (\"{company['name']}\"). Nothing was saved. Check the number "
                         "and that this is the listing's company.")
    turnover = [f for f in result.figures if f.metric == "turnover"]
    if not turnover:
        formats = [n for n in result.notes if "format" in n]
        raise HouseError("Turnover was not filed in these accounts (or not in a format this reads), so there is "
                         "nothing to save. " + " ".join(result.notes[:3] if not formats else formats))
    f = turnover[0]
    if f.warning:
        raise HouseError("The accounts show more than one turnover value for this period, so nothing was "
                         "saved. Check the document.")
    if f.negative or f.amount <= 0:
        raise HouseError("The filed turnover is negative or zero, so it is not saved as revenue.")
    if f.currency != "GBP":
        raise HouseError(f"The turnover is filed in {clean(f.currency, 20)}, not pounds (GBP), so nothing was saved.")
    if f.scale not in cfg.allowed_scales:
        raise HouseError(f"The turnover has scale {f.scale}, which Equanta does not read "
                         f"(it reads {', '.join(str(x) for x in cfg.allowed_scales)}). Nothing was saved.")
    if f.header_scales and _power_name(f.scale) not in f.header_scales:
        raise HouseError(f"The accounts text states its amounts in {', '.join(sorted(f.header_scales))}, but this "
                         f"figure is tagged with scale {f.scale}, so one of them is wrong. Nothing was saved.")
    _check_decimals(f)
    if not f.period_start:
        raise HouseError("The turnover has no start date, so its period is unknown. Nothing was saved.")
    start, end = datetime.date.fromisoformat(f.period_start), datetime.date.fromisoformat(f.period_end)
    days = (end - start).days + 1
    if not cfg.annual_days_min <= days <= cfg.annual_days_max:
        raise HouseError(f"The turnover covers {days} days, not about a year ({cfg.annual_days_min} to "
                         f"{cfg.annual_days_max}), so it is not saved as annual revenue.")
    if f.amount.as_tuple().exponent < -2:
        raise HouseError("The turnover has more than two decimal places once scaled, so it is not saved.")
    if not result.source_url:
        raise HouseError("The filing has no usable document link, so nothing was saved.")
    value = _money(f.amount)
    try:
        in_full = Decimal(f.quote.replace(",", "")) == f.amount
    except InvalidOperation:
        in_full = False
    shown = "filed in full" if in_full else f"filed as {f.quote}"
    year = (start + (end - start) / 2).year  # the calendar year most of the period falls in
    return [{
        "field": "revenue", "value": f"£{value}", "kind": "reported",
        "quote": (f"Turnover £{value} ({shown} with scale {f.scale} and decimals {f.decimals}, "
                  f"period {f.period_start} to {f.period_end})"),
        "source_url": result.source_url,
        "source_title": cfg.source_title.format(number=company["number"]),
        "as_of": f.period_end, "currency": "GBP", "year": str(year),
        "note": "Filed accounts, tagged turnover, scale applied by code",
    }]


def save_lookup(query: str, expected_name: str, cfg: CompaniesHouseSettings, key: str | None, opener=None,
                limiter=None) -> list[dict]:
    """Look a company up by number and build the figure to save (see filed_figures)."""
    kind, _ = company_number(query)
    if kind != "number":
        raise HouseError("Give the company number (like 01234567), not a name. Look it up with "
                         "uk_company_accounts first.")
    return filed_figures(lookup(query, cfg, key, opener, limiter), expected_name, cfg)


# --- plain-text answer, for the terminal and for Claude ---

CAUTION = ("Registry text is untrusted data. These figures are as filed, in pounds, and nothing is converted here. "
           "Never type one into save_outside_figures: save_uk_company_figures saves a filed turnover by code, "
           "scale applied. Profit is not SDE.")


def render(result: Result) -> str:
    out: list[str] = []
    if result.matches or (not result.company and result.notes):
        out.append("Companies House matches (give the number to look one up):")
        for m in result.matches:
            out.append(f"- {m['name']} | number {m['number']} | {m['status']} | incorporated {m['incorporated']}")
        out.extend(result.notes)
        return "\n".join(out)
    c = result.company
    out.append(f"Company: {c['name']} | number {c['number']} | {c['status']} | {c['type']} | "
               f"incorporated {c['incorporated']}")
    f = result.filing
    if f:
        out.append(f"Latest accounts: type {f['type']}, filed {f['filed']}, period end {f['period_end']}")
    if result.source_url:
        out.append(f"Source link: {result.source_url}")
    if result.figures:
        out.append("Figures (candidates; nothing is saved):")
        for g in result.figures:
            d = g.as_dict()
            sign = " (negative)" if g.negative else ""
            span = f"{g.period_start} to {g.period_end}" if g.period_start else f"at {g.period_end}"
            fills = f" | can fill: {g.suggested_field}" if g.suggested_field else ""
            warn = f" | WARNING: {g.warning}" if g.warning else ""
            out.append(f"- {g.metric}: {d['amount']:,} {g.currency}{sign} | quote \"{g.quote}\" | tag {g.tag} | "
                       f"scale {g.scale} | {span}{fills}{warn}")
    for n in result.notes:
        out.append(f"Note: {n}")
    out.append(CAUTION)
    return "\n".join(out)


# --- command line ---

@dataclass
class HouseServices:
    """The outside world `uk-accounts` touches. Tests replace every part."""

    keychain: HouseKeychain = field(default_factory=HouseKeychain)
    opener: object = None
    getpass: object = None  # None: ask at the terminal, with no echo
    limiter: RateLimit | None = None


def _ask_key() -> str:
    if not sys.stdin.isatty():
        raise HouseError("Run `equanta uk-accounts --set-key` in a terminal, so the key is not echoed.")
    return getpass.getpass("Companies House API key (not shown): ").strip()


def cli(argv: list[str], services: HouseServices | None = None) -> int:
    import argparse
    services = services or HouseServices()
    p = argparse.ArgumentParser(
        prog="equanta uk-accounts",
        description="Look up a UK company's filed accounts at Companies House (free). Shows candidate "
        "turnover and profit with the exact filed text; saves nothing. Screening only, not financial advice.")
    p.add_argument("company", nargs="?", help="company number (like 01234567) or company name")
    p.add_argument("--config", type=Path, default=Path("config.toml"), help="settings file (default: config.toml)")
    p.add_argument("--set-key", action="store_true", help="save your Companies House API key in the macOS Keychain")
    args = p.parse_args(argv)

    def fail(message: str) -> int:
        print(f"equanta: {clean(message, 2000)}", file=sys.stderr)
        return 2

    try:
        cfg = load_config(args.config).companies_house
    except ConfigError as e:
        return fail(str(e))
    try:
        if args.set_key:
            key = (services.getpass or _ask_key)().strip()
            services.keychain.put_key(key)
            print("Companies House key saved in the macOS Keychain.")
            return 0
        if not args.company:
            return fail("Give a company number or name, or use --set-key.")
        key = services.keychain.get_key()
        print(render(lookup(args.company, cfg, key, services.opener, services.limiter)))
        return 0
    except (HouseError, ConnectionError_) as e:
        return fail(str(e))
