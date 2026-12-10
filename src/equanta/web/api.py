"""The web API: a plain WSGI app for the website, the Chrome extension and the Mac.

JSON in, JSON out, one personal key per user. It calls the same Actions the
connector does, so replies and refusals match. It logs nothing, and page text,
keys and request bodies are never put in a reply. The reader client is passed in.
"""

import datetime
import json
import re
from collections.abc import Callable
from http import HTTPStatus

from ..actions import MAYBE_SAVED, ActionError, Actions
from ..config import Config
from ..criteria import parse_criteria
from ..importcheck import MAX_ID_DIGITS, check_import
from ..memo import render_memo
from ..portfolio import PortfolioError, checked_link, validate
from ..report import DISCLAIMER
from ..store import ConflictError, Store
from ..verdict import verdict
from .auth import AuthError
from .keys import KeyStore, authenticate, key_in
from .reader import ReaderError, read_fields
from .counters import MemoryCounterStore, SiteCounters
from .usage import Usage

AUTH_ERROR = "Sign in again: the key is missing or not valid."
NOT_ALLOWED = "This account is not set up to use Equanta yet."
SIGNIN_BUSY = "Sign-in is busy right now. Try again shortly."
TOO_MANY = "Too many requests from your connection just now. Try again shortly."
SCREEN_OFF = ("Screening on the site isn't switched on yet. Screen this tab with Claude on your Mac instead "
              "(the Equanta connector).")
LIMIT_ERROR = "Monthly limit reached. Screen with Claude on your Mac (the Equanta connector)."
TOO_LARGE = "That request is too large."
IMPORT_TOO_LARGE = "The portfolio is too large to upload in one go."
QUEUE_TOO_LARGE = "That page is too large to save."
NOT_JSON = "The request body must be JSON."
SERVER_ERROR = (
    "Something went wrong on our side. It may not have been saved; "
    "check the portfolio before trying again."
)
NOT_READ = (
    "Not read from the page (quote not found): {names}. "
    "A saved value, if any, was kept; check these on the listing."
)

_STATUS_TEXT = {
    200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
    409: "Conflict", 413: "Payload Too Large", 415: "Unsupported Media Type",
    429: "Too Many Requests", 500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable",
}


class _Refuse(Exception):
    """Stop and reply with this status and message."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _bad(message: str) -> _Refuse:
    return _Refuse(400, message)


def _this_month() -> str:
    return datetime.date.today().strftime("%Y-%m")


def listing_json(r, rank: int, cfg: Config) -> dict:
    """One ranked listing, as the API shows it."""
    m = r.metrics
    flags = r.flags
    return {
        "id": r.listing.row,
        "rank": rank,
        "name": r.listing.label,
        "industry": r.listing.industry or "",
        "status": r.listing.status,
        "next_action": r.listing.next_action,
        "next_action_due": r.listing.next_action_due,  # YYYY-MM-DD or blank
        "status_history": r.listing.status_history,
        "source_url": r.listing.source_url,
        "gone": r.listing.gone,  # the date it was marked gone, or blank
        "on_paper": r.total,
        "full_picture": r.full_total,
        "capped": bool(r.capped or r.full_capped),
        "on_paper_capped": bool(r.capped),
        "full_picture_capped": bool(r.full_capped),
        "verdict": verdict(r, cfg).label,
        "flags": flags,
        "multiple": m.multiple,
        "dscr": m.dscr,
        "cash_return": m.cash_return,
    }


# --- reading the request ---

def _text(body: dict, key: str, required: bool = False, default: str | None = "") -> str | None:
    if key not in body or body[key] is None:
        if required:
            raise _bad(f"{key} is required.")
        return default
    if not isinstance(body[key], str):
        raise _bad(f"{key} must be text.")
    if required and not body[key].strip():
        raise _bad(f"{key} is required.")
    return body[key]


def _text_map(body: dict, key: str, required: bool = False) -> dict[str, str]:
    value = body.get(key)
    if value is None and not required:
        return {}
    if not isinstance(value, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                          for k, v in value.items()):
        raise _bad(f"{key} must be an object of text values.")
    return value


def _flag(body: dict, key: str, default: bool) -> bool:
    value = body.get(key, default)
    if not isinstance(value, bool):
        raise _bad(f"{key} must be true or false.")
    return value


def _fields_and_quotes(body: dict) -> tuple[dict[str, str], dict[str, str], str]:
    return _text_map(body, "fields", required=True), _text_map(body, "quotes"), _text(body, "source_url")


# --- the app ---

class _App:
    def __init__(self, cfg: Config, stores: Callable[[str], Store], keys: KeyStore, usage: Usage,
                 reader_client, month: Callable[[], str], counters: SiteCounters, guard=None):
        self.cfg, self.stores, self.keys = cfg, stores, keys
        self.guard = guard  # the site: says whether a key's owner may still use it (None: no check)
        self.counters = counters
        self.usage, self.client, self.month = usage, reader_client, month
        # (path pattern, {method: handler}); handlers take (actions, body, *path args)
        ints = rf"([0-9]{{1,{MAX_ID_DIGITS}}})"
        self.routes = [
            (re.compile(r"/api/screen"), {"POST": self.screen}),
            (re.compile(r"/api/listings"), {"POST": self.add, "GET": self.list}),
            (re.compile(rf"/api/listings/{ints}"), {"GET": self.one}),
            (re.compile(rf"/api/listings/{ints}/status"), {"POST": self.status}),
            (re.compile(rf"/api/listings/{ints}/research"), {"POST": self.research}),
            (re.compile(rf"/api/listings/{ints}/ratings"), {"POST": self.ratings}),
            (re.compile(rf"/api/listings/{ints}/outside"), {"POST": self.outside}),
            (re.compile(rf"/api/listings/{ints}/addbacks"), {"POST": self.addbacks}),
            (re.compile(r"/api/profile/cash"), {"POST": self.cash}),
            (re.compile(r"/api/profile/criteria"), {"POST": self.criteria}),
            (re.compile(rf"/api/listings/{ints}/dossier"), {"POST": self.dossier}),
            (re.compile(rf"/api/listings/{ints}/gone"), {"POST": self.gone}),
            (re.compile(rf"/api/listings/{ints}/clear"), {"POST": self.clear}),
            (re.compile(rf"/api/listings/{ints}/remove"), {"POST": self.remove}),
            (re.compile(rf"/api/listings/{ints}/restore"), {"POST": self.restore}),
            (re.compile(r"/api/queue"), {"POST": self.queue_save, "GET": self.queue_list}),
            (re.compile(rf"/api/queue/{ints}"), {"GET": self.queue_one}),
            (re.compile(rf"/api/queue/{ints}/remove"), {"POST": self.queue_remove}),
            (re.compile(r"/api/export"), {"GET": self.export}),
            (re.compile(r"/api/import"), {"POST": self.upload}),
        ]

    # routing

    def _match(self, method: str, path: str):
        allowed = None
        for pattern, handlers in self.routes:
            found = pattern.fullmatch(path)
            if not found:
                continue
            if method in handlers:
                return handlers[method], [int(g) for g in found.groups()]
            allowed = handlers
        if allowed:
            raise _Refuse(405, "That method is not allowed here.")
        raise _Refuse(404, "Not found.")

    def _body(self, environ, limit: int, too_large: str) -> dict:
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            raise _bad("The request length is not valid.") from None
        if length < 0:
            raise _bad("The request length is not valid.")
        if length > limit:
            raise _Refuse(413, too_large)  # checked before anything is read
        raw = environ["wsgi.input"].read(length) if length else b""
        if not raw.strip():
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):  # includes bad UTF-8
            raise _Refuse(415, NOT_JSON) from None
        if not isinstance(body, dict):
            raise _bad("The request body must be a JSON object.")
        return body

    # one request

    def handle(self, environ) -> tuple[int, dict, list[tuple[str, str]]]:
        extra: list[tuple[str, str]] = []
        try:
            method = environ.get("REQUEST_METHOD", "GET")
            try:
                handler, args = self._match(method, environ.get("PATH_INFO", ""))
            except _Refuse as e:
                if e.status == 405:
                    extra.append(("Allow", self._allow(environ.get("PATH_INFO", ""))))
                raise
            header = environ.get("HTTP_AUTHORIZATION")
            user = None
            if key_in(header, self.cfg.site.token_max_chars):  # junk is refused with no lookup
                if self.guard is not None:
                    wait = self.guard.api_throttle(environ)
                    if wait:
                        extra.append(("Retry-After", str(wait)))
                        raise _Refuse(429, TOO_MANY)
                user = authenticate(header, self.keys)
            if user is None:
                raise _Refuse(401, AUTH_ERROR)
            self._check_owner(user)
            if handler == self.screen and self.client is None:
                # no reader: refuse before the body is read or any use is counted (only a signed-in caller gets here)
                raise _Refuse(503, SCREEN_OFF)
            body = {}
            if method == "POST":
                if handler == self.upload:  # a whole portfolio gets a bigger limit
                    body = self._body(environ, self.cfg.online.import_max_bytes, IMPORT_TOO_LARGE)
                elif handler == self.queue_save:  # a saved page has its own, smaller limit
                    body = self._body(environ, self.cfg.queue.body_max_bytes, QUEUE_TOO_LARGE)
                else:
                    body = self._body(environ, self.cfg.online.max_body_bytes, TOO_LARGE)
            actions = Actions(self.stores(user), self.cfg)
            return 200, handler(actions, user, body, *args), extra
        except _Refuse as e:
            return e.status, {"error": e.message}, extra
        except ConflictError as e:
            return 409, {"error": str(e)}, extra
        except ActionError as e:
            if e.unavailable:
                return 502, {"error": str(e)}, extra
            return (409 if e.conflict else 400), {"error": str(e)}, extra
        except ReaderError as e:
            return 502, {"error": str(e)}, extra
        except Exception:  # never show what went wrong inside
            return 500, {"error": SERVER_ERROR}, extra

    def _check_owner(self, user: str) -> None:
        # a key outlives the user's place on the allow-list unless this is asked on each request
        if self.guard is None:
            return
        try:
            allowed = self.guard.api_allows(user)
        except AuthError:  # sign-in could not say (down, or rate-limiting us): the keys stay, the caller retries
            raise _Refuse(503, SIGNIN_BUSY) from None
        if not allowed:
            raise _Refuse(403, NOT_ALLOWED)

    def _allow(self, path: str) -> str:
        for pattern, handlers in self.routes:
            if pattern.fullmatch(path):
                return ", ".join(handlers)
        return ""

    def __call__(self, environ, start_response):
        status, body, extra = self.handle(environ)
        # screening switched off (no reader key) is a setting, not a fault, so it is not counted as an error
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR and body.get("error") != SCREEN_OFF:
            self.counters.add("error_5xx")
        payload = json.dumps({**body, "disclaimer": DISCLAIMER}).encode("utf-8")
        start_response(f"{status} {_STATUS_TEXT[status]}", [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(payload))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            *extra,
        ])
        return [payload]

    # handlers

    def _shown(self, actions: Actions, listing_id: int) -> dict:
        # only called after a save, so an outage here means the save may not have landed
        try:
            results = actions.results()
        except ActionError as e:
            if e.unavailable:
                raise ActionError(f"{e}.{MAYBE_SAVED}", unavailable=True) from None
            raise
        except PortfolioError as e:
            if getattr(e, "unavailable", False):
                raise ActionError(f"{e}.{MAYBE_SAVED}", unavailable=True) from None
            raise
        for rank, r in enumerate(results, 1):
            if r.listing.row == listing_id:
                return listing_json(r, rank, self.cfg)
        raise ActionError(f"No listing with ID {listing_id}.")

    def screen(self, actions, user, body):
        page_text = _text(body, "page_text", required=True)
        source_url = _text(body, "source_url")
        try:
            checked_link(source_url)  # a bad link is refused before any Claude call
        except PortfolioError as e:
            raise _bad(str(e)) from None
        # count first, so a failed Claude call still counts and nobody can race past the cap
        if self.usage.bump(user, self.month()) > self.cfg.online.monthly_screens_max:
            raise _Refuse(429, LIMIT_ERROR)
        self.counters.add("screen")  # a screen that passed the cap; a failed Claude call below still counts
        fields, quotes, not_read = read_fields(page_text, source_url, self.client, self.cfg.online)
        saved = actions.add_listing(fields, quotes, source_url)
        message = saved.text
        if not_read:
            message += "\n" + NOT_READ.format(names=", ".join(not_read))
        return {"id": saved.listing_id, "message": message, "not_read": not_read,
                "listing": self._shown(actions, saved.listing_id)}

    def add(self, actions, user, body):
        fields, quotes, source_url = _fields_and_quotes(body)
        saved = actions.add_listing(fields, quotes, source_url)
        return {"id": saved.listing_id, "message": saved.text, "listing": self._shown(actions, saved.listing_id)}

    def list(self, actions, user, body):
        return {"listings": [listing_json(r, i, self.cfg) for i, r in enumerate(actions.results(), 1)]}

    def one(self, actions, user, body, listing_id):
        results = actions.results()
        for rank, r in enumerate(results, 1):
            if r.listing.row == listing_id:
                return {"listing": listing_json(r, rank, self.cfg),
                        "memo": render_memo(rank, len(results), r, self.cfg)}
        raise ActionError(f"No listing with ID {listing_id}.")

    def status(self, actions, user, body, listing_id):
        return {"message": actions.set_status(
            listing_id, _text(body, "status"), _text(body, "note", default=None),
            _text(body, "next_action", default=None), _text(body, "next_action_due", default=None),
            _flag(body, "clear_next", False))}

    def research(self, actions, user, body, listing_id):
        findings = body.get("findings")
        if not isinstance(findings, list):
            raise _bad("findings must be a list.")
        researchers = body.get("researchers", 1)
        if not isinstance(researchers, int) or isinstance(researchers, bool):
            raise _bad("researchers must be a whole number.")
        depth = _text(body, "depth", required=True)
        return {"message": actions.save_research(listing_id, depth, findings, researchers, _text(body, "brand"))}

    def ratings(self, actions, user, body, listing_id):
        ratings = body.get("ratings")
        if not isinstance(ratings, dict):
            raise _bad("ratings must be an object.")
        return {"message": actions.save_ratings(listing_id, ratings)}

    def outside(self, actions, user, body, listing_id):
        figures = body.get("figures")
        if not isinstance(figures, list):
            raise _bad("figures must be a list.")
        return {"message": actions.save_outside_figures(listing_id, figures)}

    def addbacks(self, actions, user, body, listing_id):
        if _flag(body, "clear", False):
            return {"message": actions.clear_addbacks(listing_id)}
        rows = body.get("rows")
        if not isinstance(rows, list):
            raise _bad("rows must be a list.")
        return {"message": actions.save_addbacks(listing_id, rows, _text(body, "as_of"))}

    def cash(self, actions, user, body):
        if "cash" not in body:
            raise _bad("cash is required (a number, or null to remove it).")
        cash = body["cash"]
        if cash is not None and (isinstance(cash, bool) or not isinstance(cash, (int, float))):
            raise _bad("cash must be a number, or null to remove it.")
        return {"message": actions.set_buyer_cash(cash)}

    def criteria(self, actions, user, body):
        if "criteria" not in body:
            raise _bad("criteria is required (an object, or null to remove it).")
        raw = body["criteria"]
        if raw is None:
            return {"message": actions.set_criteria(None)}
        try:
            c = parse_criteria(raw, self.cfg)
        except ValueError as e:
            raise _bad(f"Not saved: {e}") from None
        return {"message": actions.set_criteria(c)}

    def dossier(self, actions, user, body, listing_id):
        dossier = body.get("dossier")
        if not isinstance(dossier, dict):
            raise _bad("dossier must be an object.")
        return {"message": actions.save_dossier(listing_id, dossier)}

    def gone(self, actions, user, body, listing_id):
        return {"message": actions.mark_gone(listing_id, _flag(body, "gone", True))}

    def clear(self, actions, user, body, listing_id):
        fields = body.get("fields")
        if not isinstance(fields, list) or any(not isinstance(f, str) for f in fields):
            raise _bad("fields must be a list of field names.")
        return {"message": actions.clear_fields(listing_id, fields)}

    def remove(self, actions, user, body, listing_id):
        return {"message": actions.remove(listing_id)}

    def restore(self, actions, user, body, listing_id):
        return {"message": actions.restore(listing_id)}

    # the queue: pages the extension saves for Claude on the Mac. Replies never hold a page's title or text,
    # except the one route that gives a page back to its owner. Nothing here is logged.

    def queue_save(self, actions, user, body):
        saved = actions.queue_add(_text(body, "url", required=True), _text(body, "title"),
                                  _text(body, "text", required=True))
        return {"message": saved.message, "count": saved.count, "max": self.cfg.queue.items_max,
                "replaced": saved.replaced, "truncated": saved.truncated, "already_saved": saved.already_saved}

    def queue_list(self, actions, user, body):
        items = actions.queue_list()
        return {"items": items, "count": len(items), "max": self.cfg.queue.items_max,
                "text_max_chars": self.cfg.queue.text_max_chars, "screen_on": self.client is not None}

    def queue_one(self, actions, user, body, item_id):
        return {"item": actions.queue_item(item_id)}

    def queue_remove(self, actions, user, body, item_id):
        return {"message": actions.queue_remove(item_id)}

    def export(self, actions, user, body):
        return {"portfolio": actions.store.read()}

    def upload(self, actions, user, body):
        # one-time move of a whole portfolio into an empty online one
        try:
            doc = check_import(validate(body.get("portfolio"), self.cfg), self.cfg)
        except PortfolioError as e:
            raise _bad(str(e)) from None
        actions.import_portfolio(doc)
        n, archived = len(doc["listings"]), len(doc.get("archived", []))
        return {"message": f"Uploaded {n} listing{'' if n == 1 else 's'} ({archived} archived).", "count": n}


def make_app(cfg: Config, stores: Callable[[str], Store], keys: KeyStore, usage: Usage,
             reader_client, month: Callable[[], str] = _this_month, counters: SiteCounters | None = None, guard=None):
    """The WSGI app. stores(user_id) gives that user's own store. `counters` gets the daily site counts.
    `guard` (the site) has api_allows(user_id), which checks the allow-list for a key's owner, and
    api_throttle(environ), the seconds a caller must wait before another key lookup (0: go on)."""
    counters = counters or SiteCounters(MemoryCounterStore(), cfg.usage.keep_months)
    return _App(cfg, stores, keys, usage, reader_client, month, counters, guard)
