"""Supabase versions of the portfolio store, key store, usage counter, site counters, early-access list, used-once list
and the weekly-email switch.

They talk to PostgREST over plain urllib with the server's service key.
Errors carry the status and PostgREST's error code only: never the key, the
URL or the query.
"""

import contextlib
import copy
import datetime
import http.client
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator

from .. import portfolio
from ..portfolio import PortfolioError
from ..store import ConflictError, _dump
from .counters import valid_row
from .early_access import EarlyAccessFull, is_unsub_key
from .keys import TooManyKeysError, is_key_id, key_id


class RestError(PortfolioError):
    """A database call failed. Holds the HTTP status (None if no reply) and the PostgREST code.

    The call may or may not have gone through, so callers must not say "not saved".
    """

    unavailable = True

    def __init__(self, status: int | None, code: str | None = None, reason: str = ""):
        self.status = status
        self.code = code
        details = []
        if status is not None:
            details.append(f"status {status}")
        if code:
            details.append(f"code {code}")
        if reason:
            details.append(reason)
        super().__init__("Can't reach the online portfolio right now" + (f" ({', '.join(details)})" if details else ""))


# PostgREST and Postgres codes look like "23505" or "PGRST116"
_CODE = re.compile(r"[A-Za-z0-9_]{1,20}")
# plain http is for a local test server only
_LOCAL_HOSTS = ("127.0.0.1", "localhost")
_LOG = logging.getLogger(__name__)
# set once the missing add_key function has been logged
_ADD_KEY_MISSING_LOGGED = False


def _error_code(body: bytes) -> str | None:
    try:
        code = json.loads(body).get("code")
    except (ValueError, AttributeError):
        return None
    return code if isinstance(code, str) and _CODE.fullmatch(code) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would resend the service key to the new host."""

    def redirect_request(self, *args, **kwargs):
        return None


def make_opener() -> urllib.request.OpenerDirector:
    """No redirects, and no proxy settings from the environment (HTTPS_PROXY and the like)."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


_OPENER = make_opener()


class Rest:
    """One PostgREST endpoint, called with the service key."""

    def __init__(self, base_url: str, service_key: str, timeout: float):
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme == "http" and parts.hostname not in _LOCAL_HOSTS:
            raise ValueError("The database URL must use https:// (http:// is for localhost only)")
        if parts.scheme not in ("http", "https"):
            raise ValueError("The database URL must start with https://")
        self._base = base_url.rstrip("/")
        self._key = service_key
        self._timeout = timeout

    def request(
        self, method: str, table: str, query: dict[str, str],
        body: dict | None = None, prefer: str | None = None,
    ) -> list:
        url = f"{self._base}/rest/v1/{table}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {
            "apikey": self._key,
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json",
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if prefer:
            headers["Prefer"] = prefer
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _OPENER.open(req, timeout=self._timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            code = _error_code(e.read())
            if e.code == 409:
                raise ConflictError() from None
            raise RestError(e.code, code) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            # the exception text can hold the URL, so only its type is kept
            raise RestError(None, reason=type(getattr(e, "reason", e)).__name__) from None
        if not raw.strip():
            return []
        try:
            out = json.loads(raw)
        except ValueError:
            raise RestError(None, reason="reply was not JSON") from None
        return out if isinstance(out, list) else [out]


class SupabaseStore:
    """One user's portfolio, a single row in `portfolios`, saved with a version check."""

    label = "online"

    def __init__(self, rest: Rest, user_id: str, cfg=None):
        self._rest = rest
        self._user = user_id
        self._cfg = cfg  # the active config, for the saved dossier check

    def _row(self) -> dict | None:
        rows = self._rest.request(
            "GET", "portfolios",
            {"select": "doc,version", "user_id": f"eq.{self._user}"},
        )
        return rows[0] if rows else None

    def read(self) -> dict:
        row = self._row()
        return portfolio.empty() if row is None else portfolio.validate(row["doc"], self._cfg)

    @contextlib.contextmanager
    def change(self) -> Iterator[dict]:
        row = self._row()
        data = portfolio.empty() if row is None else copy.deepcopy(portfolio.validate(row["doc"], self._cfg))
        before = _dump(data)
        yield data
        if _dump(data) == before:
            return
        portfolio.validate(data, self._cfg)  # a bad document is never sent
        if row is None:
            # a 409 here means someone saved first
            self._rest.request(
                "POST", "portfolios", {},
                body={"user_id": self._user, "doc": data, "version": 1},
                prefer="return=representation",
            )
            return
        saved = self._rest.request(
            "PATCH", "portfolios",
            {"user_id": f"eq.{self._user}", "version": f"eq.{row['version']}"},
            body={"doc": data, "version": row["version"] + 1},
            prefer="return=representation",
        )
        if not saved:
            raise ConflictError()

    def delete(self) -> None:
        # the row itself goes; the filter is always this user's id
        self._rest.request("DELETE", "portfolios", {"user_id": f"eq.{self._user}"}, prefer="return=minimal")


def _add_key_missing(e: RestError) -> bool:
    """True only when PostgREST says the add_key function doesn't exist (404 with PGRST202)."""
    global _ADD_KEY_MISSING_LOGGED
    if e.status != 404 or e.code != "PGRST202":
        return False
    if not _ADD_KEY_MISSING_LOGGED:
        _ADD_KEY_MISSING_LOGGED = True
        _LOG.warning("The add_key database function is missing (%s); using count-then-insert. Run schema.sql.", type(e).__name__)
    return True


class KeyExistsError(PortfolioError):
    """That key hash is already stored."""


class SupabaseKeys:
    """Personal key hashes in `api_keys`. Revoking sets revoked_at."""

    def __init__(self, rest: Rest):
        self._rest = rest

    def user_for(self, key_hash: str) -> str | None:
        rows = self._rest.request(
            "GET", "api_keys",
            {"select": "user_id", "key_hash": f"eq.{key_hash}", "revoked_at": "is.null"},
        )
        return rows[0]["user_id"] if rows else None

    def add(self, user_id: str, key_hash: str, label: str, limit: int | None = None) -> None:
        # the primary key refuses a repeated hash (a 409 from the database)
        try:
            if limit is not None:
                # one SQL function counts and inserts under a per-user lock, so parallel calls can't pass the limit
                try:
                    rows = self._rest.request(
                        "POST", "rpc/add_key", {},
                        body={"p_user": user_id, "p_hash": key_hash, "p_label": label, "p_max": limit})
                except RestError as e:
                    if not _add_key_missing(e):
                        raise
                    self._count_then_insert(user_id, key_hash, label, limit)
                    return
                if rows != [True]:
                    raise TooManyKeysError()
                return
            self._insert(user_id, key_hash, label)
        except ConflictError:
            raise KeyExistsError("That key already exists.") from None

    def _insert(self, user_id: str, key_hash: str, label: str) -> None:
        self._rest.request(
            "POST", "api_keys", {},
            body={"key_hash": key_hash, "user_id": user_id, "label": label},
            prefer="return=minimal",
        )

    def _count_then_insert(self, user_id: str, key_hash: str, label: str, limit: int) -> None:
        # old way, used only while the add_key function is missing: two calls, so parallel adds can slip past the limit
        live = self._rest.request(
            "GET", "api_keys",
            {"select": "key_hash", "user_id": f"eq.{user_id}", "revoked_at": "is.null", "limit": str(limit)},
        )
        if len(live) >= limit:
            raise TooManyKeysError()
        self._insert(user_id, key_hash, label)

    def revoke(self, user_id: str, key_hash: str) -> bool:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        rows = self._rest.request(
            "PATCH", "api_keys",
            {"key_hash": f"eq.{key_hash}", "user_id": f"eq.{user_id}", "revoked_at": "is.null"},
            body={"revoked_at": now},
            prefer="return=representation",
        )
        return bool(rows)


    def list(self, user_id: str) -> list[tuple[str, str, str]]:
        rows = self._rest.request(
            "GET", "api_keys",
            {"select": "key_hash,label,created_at", "user_id": f"eq.{user_id}",
             "revoked_at": "is.null", "order": "created_at.asc"},
        )
        return [(key_id(r["key_hash"]), r.get("label") or "", (r.get("created_at") or "")[:10]) for r in rows]

    def revoke_id(self, user_id: str, key_id: str) -> bool:
        if not is_key_id(key_id):  # only 16 hex characters ever reach the query
            return False
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        rows = self._rest.request(
            "PATCH", "api_keys",
            {"key_hash": f"like.{key_id}*", "user_id": f"eq.{user_id}", "revoked_at": "is.null"},
            body={"revoked_at": now},
            prefer="return=representation",
        )
        return bool(rows)

    def revoke_all(self, user_id: str) -> None:
        # rows stay (revoked_at is set), so a wrong allow-list can be undone by hand; the filter is always this user's id
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._rest.request(
            "PATCH", "api_keys", {"user_id": f"eq.{user_id}", "revoked_at": "is.null"},
            body={"revoked_at": now}, prefer="return=minimal",
        )

    def delete_user(self, user_id: str) -> None:
        # live and revoked rows alike; the filter is always this user's id
        self._rest.request("DELETE", "api_keys", {"user_id": f"eq.{user_id}"}, prefer="return=minimal")


class SupabaseUsage:
    """Screens per user per month in `usage`. bump is one atomic SQL call."""

    def __init__(self, rest: Rest):
        self._rest = rest

    def count(self, user_id: str, month: str) -> int:
        rows = self._rest.request(
            "GET", "usage",
            {"select": "screens", "user_id": f"eq.{user_id}", "month": f"eq.{month}"},
        )
        return rows[0]["screens"] if rows else 0

    def bump(self, user_id: str, month: str) -> int:
        rows = self._rest.request(
            "POST", "rpc/bump_usage", {}, body={"p_user": user_id, "p_month": month},
        )
        n = rows[0] if rows else None
        if not isinstance(n, int) or isinstance(n, bool):
            raise RestError(None, reason="bump_usage gave no count")
        return n

    def delete_user(self, user_id: str) -> None:
        self._rest.request("DELETE", "usage", {"user_id": f"eq.{user_id}"}, prefer="return=minimal")


class SupabaseCounters:
    """Daily site counters in `site_counters`. bump is one atomic SQL call that also drops rows older than `oldest`."""

    def __init__(self, rest: Rest):
        self._rest = rest

    def bump(self, day: str, kind: str, oldest: str) -> None:
        self._rest.request("POST", "rpc/bump_counter", {}, body={"p_day": day, "p_kind": kind, "p_oldest": oldest})

    def rows(self, since: str) -> list[tuple[str, str, int]]:
        rows = self._rest.request(
            "GET", "site_counters", {"select": "day,kind,count", "day": f"gte.{since}", "order": "day.asc"})
        return [(r["day"], r["kind"], r["count"]) for r in rows
                if isinstance(r, dict) and valid_row(r.get("day"), r.get("kind"), r.get("count"))]


class SupabaseEarlyAccess:
    """Early-access emails in `early_access`. An email is stored once; a repeat is ignored."""

    def __init__(self, rest: Rest, page_rows: int, max_rows: int):
        self._rest = rest
        self._page = page_rows  # rows asked for per call; the database may send fewer
        self._max = max_rows  # the list never grows past this

    def full(self) -> bool:
        # is there a row at position max_rows? (one small read, no row counting)
        rows = self._rest.request(
            "GET", "early_access", {"select": "email", "limit": "1", "offset": str(self._max - 1)})
        return bool(rows)

    def add(self, email: str, when: str, key: str) -> bool:
        if self.full():
            # a stored email is not a new row: it is never refused, and a row with no key still gets one
            rows = self._rest.request("GET", "early_access",
                                      {"select": "unsub_key", "email": f"eq.{email}", "limit": "1"})
            if not rows:
                raise EarlyAccessFull()
            if not rows[0].get("unsub_key"):
                self._give_key(email, key)
            return False
        # ignore-duplicates answers with no row when the email was already there
        rows = self._rest.request(
            "POST", "early_access", {"on_conflict": "email"},
            body={"email": email, "requested_at": when, "unsub_key": key},
            prefer="resolution=ignore-duplicates,return=representation",
        )
        if not rows:  # a repeat keeps its key; one from before keys existed gets this one
            self._give_key(email, key)
        return bool(rows)

    def _give_key(self, email: str, key: str) -> None:
        # only a row with no key is touched; a key already there is never replaced
        self._rest.request("PATCH", "early_access", {"email": f"eq.{email}", "unsub_key": "is.null"},
                           body={"unsub_key": key})

    def remove_key(self, key: str) -> bool:
        if not is_unsub_key(key):  # nothing odd goes into the query
            return False
        # only the key comes back, so the deleted row's email is never read
        rows = self._rest.request("DELETE", "early_access", {"unsub_key": f"eq.{key}", "select": "unsub_key"},
                                  prefer="return=representation")
        return bool(rows)

    def has_key(self, key: str) -> bool:
        if not is_unsub_key(key):
            return False
        rows = self._rest.request("GET", "early_access", {"select": "unsub_key", "unsub_key": f"eq.{key}", "limit": "1"})
        return bool(rows)

    def _pages(self, columns: str) -> list[dict]:
        # the database may cap a reply below the limit asked for, so read on until a page comes back empty
        out: list[dict] = []
        while True:
            rows = self._rest.request(
                "GET", "early_access",
                {"select": columns, "order": "requested_at.asc,email.asc",
                 "limit": str(self._page), "offset": str(len(out))},
            )
            if not rows:
                return out
            seen = {r["email"] for r in out}
            if all(r["email"] in seen for r in rows):  # the offset was ignored: stop rather than loop for ever
                raise RestError(None, reason="list did not advance")
            out += rows

    def all(self) -> list[tuple[str, str]]:
        return [(r["email"], r.get("requested_at") or "") for r in self._pages("email,requested_at")]

    def recipients(self) -> list[tuple[str, str]]:
        return [(r["email"], r.get("unsub_key") or "") for r in self._pages("email,unsub_key")]


class SupabaseDoNotEmail:
    """Keys of people who unsubscribed, in `do_not_email`. Only a key and a date: never an address."""

    def __init__(self, rest: Rest):
        self._rest = rest

    def add(self, key: str, when: str) -> None:
        if not is_unsub_key(key):  # nothing odd goes into the body
            raise ValueError("not an unsubscribe key")
        # ignore-duplicates: a repeat keeps the first date and is not an error
        self._rest.request("POST", "do_not_email", {"on_conflict": "unsub_key"},
                           body={"unsub_key": key, "added_at": when},
                           prefer="resolution=ignore-duplicates,return=minimal")

    def has(self, key: str) -> bool:
        if not is_unsub_key(key):
            return False
        rows = self._rest.request("GET", "do_not_email", {"select": "unsub_key", "unsub_key": f"eq.{key}", "limit": "1"})
        return bool(rows)


class SupabaseDigest:
    """The weekly email: the switch per account in `digest_prefs`, and the weeks handled in `digest_sent` (state
    'sent' or 'empty', with the date). Only ids, a flag, a week label, a state and a date are stored here: never
    an address or any listing text."""

    def __init__(self, rest: Rest, page_rows: int):
        self._rest = rest
        self._page = page_rows  # rows asked for per call; the database may send fewer

    def is_on(self, user_id: str) -> bool:
        rows = self._rest.request("GET", "digest_prefs", {"select": "enabled", "user_id": f"eq.{user_id}", "limit": "1"})
        return bool(rows) and rows[0].get("enabled") is True

    def set_on(self, user_id: str, on: bool) -> None:
        self._rest.request("POST", "digest_prefs", {"on_conflict": "user_id"},
                           body={"user_id": user_id, "enabled": bool(on)},
                           prefer="resolution=merge-duplicates,return=minimal")

    def _ids(self, table: str, query: dict[str, str]) -> list[str]:
        # read on until a page comes back empty (the database may cap a reply below the limit asked for)
        out: list[str] = []
        while True:
            rows = self._rest.request("GET", table, {"select": "user_id", "order": "user_id.asc", **query,
                                                      "limit": str(self._page), "offset": str(len(out))})
            if not rows:
                return out
            ids = [r["user_id"] for r in rows if isinstance(r, dict) and isinstance(r.get("user_id"), str)]
            if not ids or set(ids) <= set(out):  # the offset was ignored: stop rather than loop for ever
                raise RestError(None, reason="list did not advance")
            out += ids

    def due(self, week: str) -> list[str]:
        sent = set(self._ids("digest_sent", {"week": f"eq.{week}"}))  # sent or empty: either way, done for the week
        return [u for u in self._ids("digest_prefs", {"enabled": "eq.true"}) if u not in sent]

    def last_sent(self, user_id: str) -> str:
        rows = self._rest.request("GET", "digest_sent", {"select": "sent_on", "user_id": f"eq.{user_id}",
                                                         "state": "eq.sent", "order": "sent_on.desc", "limit": "1"})
        day = rows[0].get("sent_on") if rows and isinstance(rows[0], dict) else ""
        return day if isinstance(day, str) else ""

    def record(self, user_id: str, week: str, state: str, day: str) -> None:
        # ignore-duplicates: a repeat keeps the first record and is not an error
        self._rest.request("POST", "digest_sent", {"on_conflict": "user_id,week"},
                           body={"user_id": user_id, "week": week, "state": state, "sent_on": day},
                           prefer="resolution=ignore-duplicates,return=minimal")

    def delete_user(self, user_id: str) -> None:
        for table in ("digest_prefs", "digest_sent"):  # the filter is always this user's id
            try:
                self._rest.request("DELETE", table, {"user_id": f"eq.{user_id}"}, prefer="return=minimal")
            except RestError as e:
                # a table that is not there (the SQL was not run yet) has nothing to delete
                if e.status != 404 and e.code != "PGRST205":
                    raise


class SupabaseUsedOnce:
    """Claimed pairs in `connect_used`. The primary key lets only the first claim of a pair in."""

    def __init__(self, rest: Rest, clock: Callable[[], float] = time.time):
        self._rest = rest
        self._clock = clock

    @staticmethod
    def _stamp(epoch: float) -> str:
        return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat(timespec="seconds")

    def claim(self, pair: str, until_epoch: float) -> bool:
        # expired pairs go first, so the table stays small and an old pair can be claimed again
        self._rest.request("DELETE", "connect_used", {"expires_at": f"lt.{self._stamp(self._clock())}"},
                           prefer="return=minimal")
        # ignore-duplicates answers with no row when the pair was already there
        rows = self._rest.request(
            "POST", "connect_used", {"on_conflict": "pair"},
            body={"pair": pair, "expires_at": self._stamp(until_epoch)},
            prefer="resolution=ignore-duplicates,return=representation",
        )
        return bool(rows)
