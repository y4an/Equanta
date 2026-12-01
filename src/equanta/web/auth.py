"""Sign-in for the hosted site.

`Auth` is the interface the pages use. `MemoryAuth` is for tests and the local
preview. `SupabaseAuth` talks to Supabase Auth (GoTrue) over plain urllib.

Wrong credentials are never an error: those calls return None. `AuthError`
means sign-in itself is unavailable (network failure, 5xx, or a reply we can't
use). Errors carry a status and a short code only: never a token, a password,
the anon key or the URL.
"""

import base64
import hashlib
import hmac
import http.client
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from ..portfolio import PortfolioError
from .supabase import _LOCAL_HOSTS, _NoRedirect, make_opener  # noqa: F401 (tests reach _NoRedirect here)

# RFC 7636: a PKCE verifier is 43 to 128 characters from A-Z a-z 0-9 - . _ ~
_VERIFIER_BYTES = 64  # token_urlsafe(64) is 86 characters, inside the range
_VERIFIER_MAX_CHARS = 128
# tokens go into an HTTP header, so only token characters are allowed
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]+")
# GoTrue error codes look like "invalid_credentials"
_CODE = re.compile(r"[A-Za-z0-9_]{1,40}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Session:
    """One signed-in login. The tokens never show in repr or str."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    user_id: str
    email: str
    expires_at: int  # unix seconds


_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def session_id_of(access_token: object) -> str:
    """The `session_id` claim of an access token (Supabase puts one in every token, and it stays the same
    through refreshes of one login), or "" when there is none. Only read it from a token the service has just
    accepted or issued: the signature is not checked here."""
    if not isinstance(access_token, str):
        return ""
    parts = access_token.split(".")
    if len(parts) != 3:
        return ""
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, UnicodeDecodeError):
        return ""
    sid = claims.get("session_id") if isinstance(claims, dict) else None
    return sid if isinstance(sid, str) and _SESSION_ID.fullmatch(sid) else ""


class AuthError(PortfolioError):
    """Sign-in is unavailable. Holds the HTTP status (None if no reply) and the error code."""

    unavailable = True

    def __init__(self, status: int | None = None, code: str | None = None, reason: str = ""):
        self.status = status
        self.code = code
        details = []
        if status is not None:
            details.append(f"status {status}")
        if code:
            details.append(f"code {code}")
        if reason:
            details.append(reason)
        super().__init__("Can't reach sign-in right now" + (f" ({', '.join(details)})" if details else ""))


@runtime_checkable
class Auth(Protocol):
    google_enabled: bool

    def password(self, email: str, password: str) -> Session | None: ...

    def google_start(self, redirect_to: str) -> tuple[str, str]:
        """Return the page to send the browser to, and the PKCE verifier to keep."""
        ...

    def google_finish(self, code: str, verifier: str) -> Session | None: ...

    def user(self, access_token: str) -> tuple[str, str] | None:
        """Return (user_id, email), or None if the token is invalid or expired."""
        ...

    def refresh(self, refresh_token: str) -> Session | None: ...

    def sign_out(self, access_token: str) -> None:
        """Best effort. Never raises."""
        ...


def _same(a: object, b: object) -> bool:
    # constant-time compare; anything that is not text never matches
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return hmac.compare_digest(a.encode(), b.encode())


def _email_key(email: object) -> str | None:
    return email.strip().casefold() if isinstance(email, str) else None


def _check_redirect(redirect_to: object) -> str:
    if not isinstance(redirect_to, str):
        raise ValueError("The sign-in return address must be a web address.")
    parts = urllib.parse.urlsplit(redirect_to)
    if parts.scheme not in ("http", "https") or not parts.hostname or any(ord(c) < 32 or ord(c) == 127 for c in redirect_to):
        raise ValueError("The sign-in return address must be a web address.")
    return redirect_to


class MemoryAuth:
    """One account, kept in memory. For tests and a local preview, never for go-live."""

    def __init__(
        self, email: str, password: str, user_id: str = "local", google_enabled: bool = False,
        clock: Callable[[], float] = time.time, *, ttl_seconds: int,
    ):
        self._email = _email_key(email) or ""
        self._email_shown = email
        self._password = password
        self._user_id = user_id
        self.google_enabled = google_enabled
        self._clock = clock
        self._ttl = ttl_seconds
        self._access: dict[str, tuple[int, str]] = {}  # access token -> (expires_at, refresh token)
        self._refresh: dict[str, str] = {}  # refresh token -> its access token
        self._codes: dict[str, str] = {}  # google code -> verifier
        self._deleted = False  # set by delete_user

    def _issue(self, session_id: str | None = None) -> Session:
        """A new token pair. A login gets a new session id; a refresh keeps its login's id, as Supabase does."""
        now = int(self._clock())
        sid = session_id or secrets.token_hex(8)
        claims = base64.urlsafe_b64encode(json.dumps({"session_id": sid}).encode()).decode().rstrip("=")
        access, refresh = f"mem.{claims}.{secrets.token_urlsafe(32)}", secrets.token_urlsafe(32)
        expires_at = now + self._ttl
        self._access[access] = (expires_at, refresh)
        self._refresh[refresh] = access
        return Session(access, refresh, self._user_id, self._email_shown, expires_at)

    def _drop(self, access: str | None = None, refresh: str | None = None) -> None:
        if access is not None:
            _, refresh = self._access.pop(access, (0, refresh))
        if refresh is not None:
            access = self._refresh.pop(refresh, access)
            self._access.pop(access, None)

    def password(self, email: str, password: str) -> Session | None:
        # both are always compared, so a wrong email takes as long as a wrong password
        ok_email = _same(_email_key(email), self._email)
        ok_password = _same(password, self._password)
        return self._issue() if (ok_email & ok_password & (not self._deleted)) else None

    def google_start(self, redirect_to: str) -> tuple[str, str]:
        if not self.google_enabled:
            raise ValueError("Google sign-in is not set up.")
        _check_redirect(redirect_to)
        code, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(_VERIFIER_BYTES)[:_VERIFIER_MAX_CHARS]
        self._codes[code] = verifier
        sep = "&" if "?" in redirect_to else "?"
        return f"{redirect_to}{sep}{urllib.parse.urlencode({'code': code})}", verifier

    def google_finish(self, code: str, verifier: str) -> Session | None:
        # a code works once, even when the verifier is wrong
        expected = self._codes.pop(code, None) if isinstance(code, str) else None
        if expected is None or not _same(verifier, expected):
            return None
        return self._issue()

    def user(self, access_token: str) -> tuple[str, str] | None:
        entry = self._access.get(access_token) if isinstance(access_token, str) else None
        if entry is None:
            return None
        if int(self._clock()) >= entry[0]:
            del self._access[access_token]  # the refresh token stays good, as with Supabase
            return None
        return self._user_id, self._email_shown

    def refresh(self, refresh_token: str) -> Session | None:
        if not isinstance(refresh_token, str) or refresh_token not in self._refresh:
            return None
        sid = session_id_of(self._refresh[refresh_token])
        self._drop(refresh=refresh_token)  # rotation: the old pair stops working
        return self._issue(sid)

    def sign_out(self, access_token: str) -> None:
        if isinstance(access_token, str):
            self._drop(access=access_token)

    def email_for(self, user_id: str) -> str | None:
        return self._email_shown if user_id == self._user_id and not self._deleted else None

    def delete_user(self, user_id: str) -> None:
        # the one account is gone: no password works and every login ends. Safe to repeat.
        if user_id == self._user_id:
            self._deleted = True
            self._access.clear()
            self._refresh.clear()
            self._codes.clear()


class _Rejected(Exception):
    """Supabase answered with an error status. Internal: callers turn it into None or AuthError."""

    def __init__(self, status: int, code: str | None):
        super().__init__(status)
        self.status = status
        self.code = code

    def error(self) -> AuthError:
        return AuthError(self.status, self.code)


def _gotrue_code(e: urllib.error.HTTPError, max_bytes: int) -> str | None:
    try:
        code = json.loads(e.read(max_bytes + 1)).get("error_code")
    except (ValueError, AttributeError, OSError, http.client.HTTPException):
        return None
    return code if isinstance(code, str) and _CODE.fullmatch(code) else None


def _check_base_url(url: str) -> urllib.parse.SplitResult:
    """The parsed sign-in URL, or a ValueError that never repeats it."""
    try:
        parts = urllib.parse.urlsplit(url)
        hostname, _ = parts.hostname, parts.port
    except (ValueError, AttributeError):
        raise ValueError("The sign-in URL must start with https://") from None
    if parts.scheme == "http" and hostname not in _LOCAL_HOSTS:
        raise ValueError("The sign-in URL must use https:// (http:// is for localhost only)")
    if parts.scheme not in ("http", "https") or not hostname:
        raise ValueError("The sign-in URL must start with https://")
    if "@" in parts.netloc or "?" in url or "#" in url:
        raise ValueError("The sign-in URL must be plain: no user name, query or fragment")
    return parts


class SupabaseAuth:
    """Supabase Auth over REST, called with the public (anon) key."""

    def __init__(
        self, url: str, anon_key: str, opener=None, clock: Callable[[], float] = time.time,
        *, timeout: float, max_response_bytes: int, google_enabled: bool = True,
    ):
        # the messages never repeat the url or the key
        parts = _check_base_url(url)
        if not isinstance(anon_key, str) or not _TOKEN.fullmatch(anon_key):
            raise ValueError("The sign-in key is missing or has odd characters")
        self._base = url.rstrip("/")
        self.origin = f"{parts.scheme}://{parts.netloc}"  # for a page's form-action rule
        self._anon = anon_key
        self._opener = opener if opener is not None else make_opener()
        self._clock = clock
        self._timeout = timeout
        self._max = max_response_bytes
        self.google_enabled = google_enabled

    # one HTTP call: returns the JSON object, or raises _Rejected / AuthError
    def _call(self, method: str, path: str, body: dict | None = None, bearer: str | None = None) -> dict:
        headers = {"apikey": self._anon, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        req = urllib.request.Request(self._base + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                raw = resp.read(self._max + 1)
        except urllib.error.HTTPError as e:
            raise _Rejected(e.code, self._error_code(e)) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            # the exception text can hold the URL or a header value, so only its type is kept
            raise AuthError(None, reason=type(getattr(e, "reason", e)).__name__) from None
        if len(raw) > self._max:
            raise AuthError(None, reason="reply too large") from None
        try:
            out = json.loads(raw)
        except ValueError:
            raise AuthError(None, reason="reply was not JSON") from None
        if not isinstance(out, dict):
            raise AuthError(None, reason="reply was not an object") from None
        return out

    def _error_code(self, e: urllib.error.HTTPError) -> str | None:
        return _gotrue_code(e, self._max)

    def _session(self, data: dict) -> Session:
        user = data.get("user")
        user = user if isinstance(user, dict) else {}
        access, refresh = data.get("access_token"), data.get("refresh_token")
        user_id, email = user.get("id"), user.get("email")
        if not all(isinstance(v, str) and v for v in (access, refresh, user_id, email)):
            raise AuthError(None, reason="reply had no session")
        expires_at = data.get("expires_at")
        if not _positive_number(expires_at):
            expires_in = data.get("expires_in")
            if not _positive_number(expires_in):
                raise AuthError(None, reason="reply had no expiry")
            expires_at = self._clock() + expires_in
        return Session(access, refresh, user_id, email, int(expires_at))

    def _session_call(self, path: str, body: dict, none_when: Callable[[_Rejected], bool]) -> Session | None:
        try:
            return self._session(self._call("POST", path, body))
        except _Rejected as r:
            if none_when(r):
                return None
            raise r.error() from None

    def password(self, email: str, password: str) -> Session | None:
        if not isinstance(email, str) or not isinstance(password, str) or not email or not password:
            return None
        return self._session_call(
            "/auth/v1/token?grant_type=password", {"email": email, "password": password},
            lambda r: r.status in (400, 401),
        )

    def google_start(self, redirect_to: str) -> tuple[str, str]:
        if not self.google_enabled:
            raise ValueError("Google sign-in is not set up.")
        _check_redirect(redirect_to)
        verifier = secrets.token_urlsafe(_VERIFIER_BYTES)[:_VERIFIER_MAX_CHARS]
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        query = urllib.parse.urlencode({
            "provider": "google", "redirect_to": redirect_to,
            "code_challenge": challenge, "code_challenge_method": "s256",
        })
        return f"{self._base}/auth/v1/authorize?{query}", verifier

    def google_finish(self, code: str, verifier: str) -> Session | None:
        if not isinstance(code, str) or not isinstance(verifier, str) or not code or not verifier:
            return None
        # a used or expired code can come back as 404 flow_state_not_found
        return self._session_call(
            "/auth/v1/token?grant_type=pkce", {"auth_code": code, "code_verifier": verifier},
            lambda r: r.status in (400, 401, 403)
            or (r.status == 404 and r.code in ("flow_state_not_found", "flow_state_expired")),
        )

    def user(self, access_token: str) -> tuple[str, str] | None:
        if not isinstance(access_token, str) or not _TOKEN.fullmatch(access_token):
            return None
        try:
            data = self._call("GET", "/auth/v1/user", bearer=access_token)
        except _Rejected as r:
            if r.status in (401, 403) or (r.status == 404 and r.code == "user_not_found"):  # a deleted user is signed out
                return None
            raise r.error() from None
        user_id, email = data.get("id"), data.get("email")
        if not all(isinstance(v, str) and v for v in (user_id, email)):
            raise AuthError(None, reason="reply had no user")
        return user_id, email

    def refresh(self, refresh_token: str) -> Session | None:
        if not isinstance(refresh_token, str) or not refresh_token:
            return None
        return self._session_call(
            "/auth/v1/token?grant_type=refresh_token", {"refresh_token": refresh_token},
            lambda r: r.status in (400, 401),
        )

    def sign_out(self, access_token: str) -> None:
        if not isinstance(access_token, str) or not _TOKEN.fullmatch(access_token):
            return
        try:
            self._call("POST", "/auth/v1/logout?scope=local", bearer=access_token)
        except Exception:  # best effort: the site forgets the login either way
            pass


class SupabaseAdmin:
    """Removes a Supabase Auth user, called with the service role key (never the public key).

    Errors carry a status and a short code only: never the key, the URL or a user id.
    """

    def __init__(self, url: str, service_key: str, opener=None, *, timeout: float, max_response_bytes: int):
        _check_base_url(url)
        if not isinstance(service_key, str) or not _TOKEN.fullmatch(service_key):
            raise ValueError("The service key is missing or has odd characters")
        self._base = url.rstrip("/")
        self._key = service_key
        self._opener = opener if opener is not None else make_opener()
        self._timeout = timeout
        self._max = max_response_bytes

    def email_for(self, user_id: str) -> str | None:
        """The user's email, or None if there is no such user (or the id is not a UUID). Errors are AuthErrors."""
        if not isinstance(user_id, str) or not _UUID.fullmatch(user_id.lower()):
            return None
        path = f"/auth/v1/admin/users/{user_id.lower()}"
        headers = {"apikey": self._key, "Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        req = urllib.request.Request(self._base + path, headers=headers, method="GET")
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                raw = resp.read(self._max + 1)
        except urllib.error.HTTPError as e:
            code = _gotrue_code(e, self._max)
            if e.code == 404 and code == "user_not_found":
                return None
            raise AuthError(e.code, code) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            raise AuthError(None, reason=type(getattr(e, "reason", e)).__name__) from None
        try:
            email = json.loads(raw).get("email") if len(raw) <= self._max else None
        except (ValueError, AttributeError):
            email = None
        if not isinstance(email, str) or not email:
            raise AuthError(None, reason="reply had no email")
        return email

    def delete_user(self, user_id: str) -> None:
        """Delete the user for good. A user that is already gone counts as done, so a retry is safe."""
        # Supabase user ids are UUIDs; anything else is refused before a call, so it can never change the path
        if not isinstance(user_id, str) or not _UUID.fullmatch(user_id.lower()):
            raise AuthError(None, reason="odd user id")
        path = f"/auth/v1/admin/users/{user_id.lower()}"
        headers = {"apikey": self._key, "Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        req = urllib.request.Request(self._base + path, headers=headers, method="DELETE")
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                resp.read(self._max + 1)
        except urllib.error.HTTPError as e:
            code = _gotrue_code(e, self._max)
            if e.code == 404 and code == "user_not_found":
                return
            raise AuthError(e.code, code) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            raise AuthError(None, reason=type(getattr(e, "reason", e)).__name__) from None


def _positive_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
