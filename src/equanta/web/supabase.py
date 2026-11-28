"""Supabase versions of the portfolio store, key store and usage counter.

They talk to PostgREST over plain urllib with the server's service key.
Errors carry the status and PostgREST's error code only: never the key, the
URL or the query.
"""

import contextlib
import copy
import datetime
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator

from .. import portfolio
from ..store import ConflictError, _dump


class RestError(Exception):
    """A database call failed. Holds the HTTP status (None if no reply) and the PostgREST code."""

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
        super().__init__("Database call failed" + (f" ({', '.join(details)})" if details else ""))


def _error_code(body: bytes) -> str | None:
    try:
        code = json.loads(body).get("code")
    except (ValueError, AttributeError):
        return None
    return code if isinstance(code, str) else None


class Rest:
    """One PostgREST endpoint, called with the service key."""

    def __init__(self, base_url: str, service_key: str, timeout: float):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("The database URL must start with http:// or https://")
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
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            code = _error_code(e.read())
            if e.code == 409:
                raise ConflictError() from None
            raise RestError(e.code, code) from None
        except (urllib.error.URLError, OSError) as e:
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

    def __init__(self, rest: Rest, user_id: str):
        self._rest = rest
        self._user = user_id

    def _row(self) -> dict | None:
        rows = self._rest.request(
            "GET", "portfolios",
            {"select": "doc,version", "user_id": f"eq.{self._user}"},
        )
        return rows[0] if rows else None

    def read(self) -> dict:
        row = self._row()
        return portfolio.empty() if row is None else portfolio.validate(row["doc"])

    @contextlib.contextmanager
    def change(self) -> Iterator[dict]:
        row = self._row()
        data = portfolio.empty() if row is None else copy.deepcopy(portfolio.validate(row["doc"]))
        before = _dump(data)
        yield data
        if _dump(data) == before:
            return
        portfolio.validate(data)  # a bad document is never sent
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

    def add(self, user_id: str, key_hash: str, label: str) -> None:
        # the primary key refuses a repeated hash: that surfaces as ConflictError
        self._rest.request(
            "POST", "api_keys", {},
            body={"key_hash": key_hash, "user_id": user_id, "label": label},
            prefer="return=minimal",
        )

    def revoke(self, user_id: str, key_hash: str) -> bool:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        rows = self._rest.request(
            "PATCH", "api_keys",
            {"key_hash": f"eq.{key_hash}", "user_id": f"eq.{user_id}", "revoked_at": "is.null"},
            body={"revoked_at": now},
            prefer="return=representation",
        )
        return bool(rows)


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
