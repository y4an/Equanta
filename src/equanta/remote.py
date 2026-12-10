"""Online mode on the Mac: a small API client and RemoteActions.

RemoteActions has the same methods as Actions, so the connector and the CLI can
use either. Writes go to the site. Reads fetch the whole portfolio, keep a
private backup copy, and score it here with this Mac's config.toml, so the text
matches file mode. A network or sign-in problem is a plain ActionError; it never
falls back to the local portfolio file. The key goes only in the Authorization
header and is never put in a message.
"""
import http.client
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .actions import MAYBE_SAVED, ActionError, Actions, Saved
from .config import Config
from .criteria import Criteria, criteria_to_dict
from .connection import checked_site
from .portfolio import PortfolioError, load, save, validate
from .scoring import ScoreResult
from .store import MemoryStore

SIGN_IN_AGAIN = "Sign in again: run `equanta login`."
OFFLINE = "Equanta online is not reachable. Check your connection; nothing was saved locally."
# a write may have reached the site before the network failed
OFFLINE_WRITE = OFFLINE + MAYBE_SAVED
BACKUP_FILE = "online-backup.json"
PREV_BACKUP_FILE = "online-backup.prev.json"  # the copy before the latest one
EMPTY_KEPT = ("The online portfolio came back with no listings, so the backup copy "
              f"({BACKUP_FILE}) was not replaced. Check the site; the older copy is still there.")
UNEXPECTED = "Equanta online sent a reply this version does not understand."
REDIRECTED = "Equanta online redirected the request, which is not followed. Check the site address."
UNREADABLE = "Equanta online sent a portfolio this version can't read."
SERVER_PROBLEM = "Equanta online had a problem. It may not have been saved; check the portfolio before trying again."
BAD_REQUEST = "Equanta online refused the request."
FILED_OFFLINE_ONLY = ("Filed UK accounts can only be saved while this Mac is disconnected from Equanta online "
                      "(run `equanta logout`, save the figure, then log in again). Nothing was saved.")
ERROR_CAP = 2000  # safety cap on server text shown to the user, not a tunable

_KEY_CHARS = re.compile(r"[A-Za-z0-9_-]+")  # what a personal key is made of
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect becomes an HTTPError, so the key is never forwarded


def _default_opener():
    # no redirects, and no proxy settings from the environment
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


class ApiClient:
    """Calls the Equanta API with a personal key. JSON in, JSON out."""

    def __init__(self, site: str, key: str, timeout: float, opener=None):
        self.site = checked_site(site)
        if not isinstance(key, str) or not _KEY_CHARS.fullmatch(key):
            raise ActionError(SIGN_IN_AGAIN)
        self._key = key
        self.timeout = timeout
        self.opener = opener or _default_opener()  # injected in tests; they never touch the network

    def get(self, path: str) -> dict:
        return self._call("GET", path, None)

    def post(self, path: str, body: dict) -> dict:
        return self._call("POST", path, body)

    def _clean(self, text: str) -> str:
        # the key must never show, whatever the server echoes back
        text = text.replace(self._key, "...")
        return _CONTROL.sub(" ", text).strip()[:ERROR_CAP]

    def _server_error(self, raw: bytes) -> str | None:
        try:
            error = json.loads(raw.decode("utf-8")).get("error")
        except (ValueError, AttributeError, RecursionError):
            return None
        cleaned = self._clean(error) if isinstance(error, str) else ""
        return cleaned or None

    def _call(self, method: str, path: str, body: dict | None) -> dict:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json",
                   "User-Agent": "equanta"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.site + path, data=data, headers=headers, method=method)
        try:
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    status, raw = response.status, response.read()
            except urllib.error.HTTPError as e:
                status = e.code
                try:
                    raw = e.read()
                except OSError:
                    raw = b""
                finally:
                    e.close()
        except (OSError, http.client.HTTPException):
            # no chained error: its text could hold the request
            raise ActionError(OFFLINE if method == "GET" else OFFLINE_WRITE, unavailable=True) from None
        return self._answer(status, raw)

    def _answer(self, status: int, raw: bytes) -> dict:
        if 200 <= status < 300:
            try:
                reply = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                reply = None
            if not isinstance(reply, dict):
                raise ActionError(UNEXPECTED, unavailable=True)
            return reply
        if 300 <= status < 400:
            raise ActionError(REDIRECTED, unavailable=True)
        error = self._server_error(raw)
        if status == 401:
            raise ActionError(SIGN_IN_AGAIN)
        if status == 409:
            raise ActionError(error or BAD_REQUEST, conflict=True)
        if status >= 500:
            raise ActionError(error or SERVER_PROBLEM, unavailable=True)
        raise ActionError(error or BAD_REQUEST)


def _message(reply: dict) -> str:
    message = reply.get("message")
    if not isinstance(message, str):
        raise ActionError(UNEXPECTED, unavailable=True)
    return message


class RemoteActions:
    """The same methods as Actions, answered by the online portfolio."""

    def __init__(self, client: ApiClient, cfg: Config, backup_dir: Path):
        self.client = client
        self.cfg = cfg
        self.backup_dir = Path(backup_dir)
        self.label = f"online ({client.site})"
        self._said_empty = False  # the "kept the old backup" notice shows once

    # writes: the site does the change and says what happened

    def _write(self, path: str, body: dict) -> str:
        return _message(self.client.post(path, body))

    def add_listing(self, fields: dict[str, str], quotes: dict[str, str], source_url: str = "") -> Saved:
        reply = self.client.post("/api/listings",
                                 {"fields": fields, "quotes": quotes or {}, "source_url": source_url})
        listing_id = reply.get("id")
        if not isinstance(listing_id, int) or isinstance(listing_id, bool):
            raise ActionError(UNEXPECTED, unavailable=True)
        return Saved(listing_id, _message(reply))

    def set_status(self, listing_id: int, status: str = "", note: str | None = None,
                   next_action: str | None = None, next_action_due: str | None = None,
                   clear_next: bool = False) -> str:
        body: dict = {"status": status}
        if note is not None:
            body["note"] = note
        if next_action is not None:
            body["next_action"] = next_action
        if next_action_due is not None:
            body["next_action_due"] = next_action_due
        if clear_next:
            body["clear_next"] = True
        return self._write(f"/api/listings/{int(listing_id)}/status", body)

    def save_research(self, listing_id: int, depth: str, findings: list[dict],
                      researchers: int = 1, brand: str = "") -> str:
        return self._write(f"/api/listings/{int(listing_id)}/research",
                           {"depth": depth, "findings": findings, "researchers": researchers, "brand": brand})

    def save_ratings(self, listing_id: int, ratings: dict[str, dict]) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/ratings", {"ratings": ratings})

    def save_outside_figures(self, listing_id: int, figures: list[dict]) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/outside", {"figures": figures})

    def save_filed_figures(self, listing_id: int, figures: list[dict]) -> str:
        # the site cannot tell figures built by code from typed ones, and a flag from this Mac must never
        # skip a check the site makes, so a filed figure is saved only in file mode
        raise ActionError(FILED_OFFLINE_ONLY)

    def save_dossier(self, listing_id: int, dossier: dict) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/dossier", {"dossier": dossier})

    def save_addbacks(self, listing_id: int, rows: list[dict], as_of: str = "") -> str:
        return self._write(f"/api/listings/{int(listing_id)}/addbacks", {"rows": rows, "as_of": as_of})

    def clear_addbacks(self, listing_id: int) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/addbacks", {"clear": True})

    def set_buyer_cash(self, amount: float | None) -> str:
        return self._write("/api/profile/cash", {"cash": amount})

    def set_criteria(self, c: Criteria | None) -> str:
        return self._write("/api/profile/criteria", {"criteria": None if c is None or c.empty() else criteria_to_dict(c)})

    def mark_gone(self, listing_id: int, gone: bool = True) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/gone", {"gone": gone})

    def clear_fields(self, listing_id: int, fields: list[str]) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/clear", {"fields": fields})

    def remove(self, listing_id: int) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/remove", {})

    def restore(self, listing_id: int) -> str:
        return self._write(f"/api/listings/{int(listing_id)}/restore", {})

    # the queue: pages saved from the browser. Reads go to their own routes, so the page text is
    # fetched only when asked for and is never put in the backup copy.

    def queue_list(self) -> list[dict]:
        items = self.client.get("/api/queue").get("items")
        if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
            raise ActionError(UNEXPECTED, unavailable=True)
        return items

    def queue_item(self, item_id: int) -> dict:
        item = self.client.get(f"/api/queue/{int(item_id)}").get("item")
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            raise ActionError(UNEXPECTED, unavailable=True)
        return item

    def queue_remove(self, item_id: int) -> str:
        return self._write(f"/api/queue/{int(item_id)}/remove", {})

    # reads: fetch it all, keep a backup, score here

    def _local_view(self) -> Actions:
        reply = self.client.get("/api/export")
        try:
            doc = validate(reply.get("portfolio"), self.cfg)
        except PortfolioError:
            raise ActionError(UNREADABLE, unavailable=True) from None
        doc.pop("queue", None)  # waiting pages are untrusted page text: not scored, not kept in the backup
        try:
            self._keep_backup(doc)  # private; only after the reply checked out
        except OSError as e:
            raise ActionError(f"Can't write the backup copy of your online portfolio ({e.strerror}).") from None
        store = MemoryStore(doc)
        store.label = self.label
        return Actions(store, self.cfg)

    def _keep_backup(self, doc: dict) -> None:
        path = self.backup_dir / BACKUP_FILE
        try:
            old = load(path, self.cfg)  # a missing file is an empty portfolio
        except PortfolioError:
            old = None  # damaged: replace it, and don't keep it as the previous copy
        if old is not None and old["listings"]:
            if not doc["listings"] and not doc.get("archived"):
                # never swap a backup that has listings for an empty one
                # (removed listings sit in "archived", so removing is not empty)
                if not self._said_empty:
                    self._said_empty = True
                    print(EMPTY_KEPT, file=sys.stderr)
                return
            if old != doc:
                save(self.backup_dir / PREV_BACKUP_FILE, old)
        save(path, doc)

    def show_portfolio(self) -> str:
        return self._local_view().show_portfolio()

    def get_memo(self, listing_id: int) -> str:
        return self._local_view().get_memo(listing_id)

    def buyer_cash(self) -> float | None:
        return self._local_view().buyer_cash()

    def criteria(self) -> Criteria | None:
        return self._local_view().criteria()

    def results(self) -> list[ScoreResult]:
        return self._local_view().results()
