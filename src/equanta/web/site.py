"""The website: server-rendered pages as a plain WSGI app.

Pages are pure functions in `views/`; this file does the plumbing: sign-in
sessions, CSRF checks, security headers, forms, and the same Actions the API
and the connector use. It logs one fixed line when the early-access list can't be written
(never an email), and it never puts a token, a password,
page text or an internal error in a reply or a link.
"""

import datetime
import hashlib
import hmac
import http
import importlib
import importlib.resources
import csv
import io
import ipaddress
import json
import logging
import re
import math
import os
import secrets
import threading
import time
import urllib.parse
from collections.abc import Callable
from html import escape

from .. import portfolio
from ..actions import ActionError, Actions
from ..config import Config, analytics_path_ok, is_https_origin
from ..criteria import Criteria, Fit, evaluate, parse_criteria
from ..export import BOM, FORMULA_START, ranked_csv
from ..portfolio import PortfolioError, to_listings
from ..report import DISCLAIMER
from ..scoring import score_all
from ..store import ConflictError, Store
from . import assets
from .allowed import AllowedUsers
from .auth import _TOKEN, Auth, AuthError, Session, session_id_of
from .nextpath import decode_cookie, encode_cookie
from .views.listing import ROW_FIELDS as ADDBACK_ROW_FIELDS
from .views.common import DELETE_ACCOUNT_PHRASE, Chrome, mailto, plural, reset_chrome, use_chrome
from .early_access import (UNSUB_KEY, UNSUB_TAG, DoNotEmail, EarlyAccess, EarlyAccessFull, MemoryDoNotEmail,
                           MemoryEarlyAccess, tag_ok, unsubscribe_key)
from .keys import KeyStore, TooManyKeysError, hash_key, is_key_id, key_id, new_key
from .counters import MemoryCounterStore, SiteCounters, since_day, summarize
from .digest_run import DigestStore, MemoryDigestStore
from .failure import failure_text
from .usage import Usage
from .used_once import MemoryUsedOnce, UsedOnce
from .views.layout import BACK, DASHBOARD_PATH, MARK, STATEMENT, bare, notice_body, page as shell_page
from .views import seo
from .views.marketing import ANALYTICS_STUB, analytics_html, notice_page

_NONCE_BYTES = 16  # a fresh page nonce: 128 random bits
_CSRF_BYTES = 16  # the random half of a CSRF pair: 128 random bits
_MIN_SECRET_BYTES = 16  # a signing secret shorter than this is refused
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,4096}")  # what a cookie token may hold
_CSRF_VALUE = re.compile(rf"[0-9a-f]{{{_CSRF_BYTES * 2}}}")
_CODE = re.compile(r"[A-Za-z0-9._~-]{1,2048}")  # a Google sign-in code
_HOST = re.compile(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")
_ADDRESS = re.compile(r"[0-9A-Fa-f:.]{1,45}")  # an IPv4 or IPv6 address as text
_PORT_FIRST, _PORT_LAST = 1024, 65535  # a listener port: above the well-known range, up to the last port
_PORT = re.compile(r"[0-9]{1,5}")  # ASCII digits only
_STATE = re.compile(r"[A-Za-z0-9_-]{32,64}")  # the Mac's random handoff value (token_urlsafe(32) is 43)
_LOOPBACK = "http://127.0.0.1"  # where the Mac's login listener runs
_FORM_TYPE = "application/x-www-form-urlencoded"
_LOG = logging.getLogger(__name__)
_HTML = "text/html; charset=utf-8"
CONNECT_PATH = "/connect/mac"
SECURITY_PATH = "/.well-known/security.txt"  # RFC 9116 section 3
_RETRY_STATUSES = (http.HTTPStatus.BAD_GATEWAY, http.HTTPStatus.SERVICE_UNAVAILABLE)  # replies that say "try again"

_STATIC = {  # the app's own files in web/static/
    "style.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
_MK_TYPES = {  # the public page's files: mk-<letters, digits, dashes>.<one of these> (no web fonts)
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "svg": "image/svg+xml",
    "png": "image/png",
    "webp": "image/webp",
}
_MK_FILE = re.compile(rf"mk-[a-z0-9-]+\.({'|'.join(_MK_TYPES)})")
# a plain address: no quotes or comments, and no leading symbol (a spreadsheet reads =, +, - or @ as a formula)
_LOCAL = r"[a-z0-9][a-z0-9.!#$%&'*+/=?^_`{|}~-]*"
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_EMAIL = re.compile(rf"{_LOCAL}@(?:{_LABEL}\.)+[a-z](?:[a-z0-9-]*[a-z0-9])?")
_FORMULA_START = FORMULA_START
_DOWNLOAD_PAGES = {"/portfolio.csv": "/portfolio"}  # a signed-out download goes back to the page that links it

BAD_SIGNIN = "That email and password do not match. Check them and try again."
EMAIL_TOO_LONG = "That email address is too long."
NOT_ALLOWED = "This account is not set up to use Equanta yet."
AUTH_BUSY = "Too many requests from your connection just now. Please try again shortly."
SIGNIN_BUSY = "Sign-in is busy right now. Please try again shortly."
GOOGLE_OFF = "Google sign-in is not set up."
GOOGLE_STALE = "That Google sign-in link expired or was already used. Choose Continue with Google to start again."
GOOGLE_CANCELLED = "Google sign-in was cancelled. You can try again, or sign in with your email and password."
SESSION_ENDED = "Your session ended, sign in again."
FORM_BAD = "That form could not be read. Reload the page and try again."
CSRF_FAILED = "That request could not be checked. Reload the page and try again."
SERVER_ERROR = "Something went wrong on our side. Nothing was shown or changed that you did not ask for."
UNAVAILABLE = "The portfolio can't be reached right now. Try again in a moment."
SIGNIN_DOWN = "Sign-in is unavailable right now. Try again in a moment."
BAD_EMAIL = "That email address doesn't look right. Check it and try again."
EMAIL_SPACES = "Enter an email address without spaces."
EMAIL_BUSY = "Too many tries. Please wait a few minutes and try again."
EARLY_DOWN = "We couldn't save that just now. Please try again in a minute."
UNSUB_DOWN = "We couldn't remove your address just now. Please try again in a moment."
UNSUB_BUSY = "Too many requests from your connection. Please try again later."
UNSUB_ASK = ("Your email address and the date you asked will be deleted from the early-access list. "
             "You won't get any more emails from us.")
UNSUB_DONE = ("We've deleted your email address from the early-access list. "
              "We keep only a scrambled code made from it, so you won't be emailed again. "
              "A copy the owner already downloaded as a CSV export isn't affected.")
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
SECONDS_PER_DAY = 86400
# the sign-in clock cookie: keep flag, sign-in time, last-seen time (unix seconds), the user id, the login's
# session id (empty when the access token has none) and an HMAC over those five. The user and session are
# in the signature, so a clock made for one login does not fit another.
_LIFE_ID = r"[A-Za-z0-9_-]"
_LIFE = re.compile(rf"([01])\.([0-9]{{1,12}})\.([0-9]{{1,12}})\.({_LIFE_ID}{{1,64}})\.({_LIFE_ID}{{0,64}})\.([0-9a-f]{{64}})")
# why a sign-in was ended, as the fixed word in /signin?expired=<word>; "1" is the general one: a sign-in with
# no good clock (made before clocks were kept, or a changed or missing cookie) and a login the service dropped
ENDED_GENERAL, ENDED_CAP, ENDED_IDLE, ENDED_DAY = "1", "cap", "idle", "day"
_ENDED_FLAGS = (ENDED_GENERAL, ENDED_CAP, ENDED_IDLE, ENDED_DAY)
ACCESS_FORMS = ("hero", "close", "pricing")  # the early-access forms on the public pages; the first is the default
PLAN_FORMS = ("pricing",)  # the one on /pricing; the others are on the front page
PLAN_CHOICES = ("gold", "diamond")  # the plan radio on /pricing (not stored: the list keeps addresses only)
MAC_COPY = "A copy on your Mac, if you have one, is not touched."
SAVED = "Saved."
_ADDBACKS_PATH = re.compile(r"/listing/[0-9]{1,18}/addbacks")
_ROW_FIELD = re.compile(r"(?:label|amount|category)_([0-9]{1,9})")  # a field of one add-back row, by its row number
CASH_SAVED = "Saved. Your cash stays in your own account."
CASH_CLEARED = "Removed the cash you can put in."
CASH_BAD = "The cash must be a plain number above 0, like 150000 or 150,000 (no $, k, minus sign or letters)."
CRITERIA_SAVED = "Saved. Each listing now shows how it fits."
CRITERIA_CLEARED = "Removed what you're looking for."
CRITERIA_EMPTY = "Fill in at least one box, or tick an industry. To remove what you saved, use Remove all."
# the three typed boxes of that form, and the words an error about each uses
CRITERIA_AMOUNTS = {"max_price": "highest asking price", "min_cash_flow": "least yearly earnings",
                    "max_owner_hours": "most hours a week the owner works"}
BAD_CONNECT_HEAD = "This connect link isn't complete or isn't valid."
BAD_CONNECT = "On your Mac, run `equanta login` again to get a new one."
ALREADY_APPROVED = "Already approved. Run `equanta login` again."
CONNECT_DOWN = "Connecting is unavailable right now. Nothing was approved. Try again in a moment, then run `equanta login` again."
# notices shown after a redirect; the page picks one by a fixed word, never from query text
SETTINGS_DONE = {
    "revoked": "Key revoked. Anything using it stops working.",
    "mac": "This Mac is connected.",
    "cash": CASH_SAVED,
    "cleared": CASH_CLEARED,
    "criteria": CRITERIA_SAVED,
    "criteria_cleared": CRITERIA_CLEARED,
    "weekly_on": "The weekly email is on. You'll get it once a week, and only in a week with something to say.",
    "weekly_off": "The weekly email is off.",
    "deleted": f"Your saved listings are deleted and your online portfolio is now empty. Your account, keys and sign-in are still here. {MAC_COPY}",
}
WEEKLY_BAD = "That choice could not be read. Use one of the buttons."
WEEKLY_DOWN = "We couldn't save that just now. Nothing changed. Try again in a moment."
ACCOUNT_DELETE_DOWN = ("We couldn't finish deleting your account just now. Some of your data may already be gone. "
                       "It is safe to try again, and the second try picks up where this one stopped.")
ACCOUNT_DELETE_OFF = "Deleting an account is not set up on this site, so nothing was deleted."
ACCOUNT_GONE_TITLE = "Your account is deleted"
ACCOUNT_GONE_HEAD = "Your account is deleted. You are signed out."
ACCOUNT_GONE = "We deleted your saved listings, your keys, your usage counts and your sign-in."
ACCOUNT_GONE_MAC_TITLE = "Also clear Equanta from your Mac"
# one paragraph per line; the Mac files are the user's own, so they were not touched
ACCOUNT_GONE_MAC = ("The Equanta folder on your Mac (`~/Equanta`, or the folder you chose with `--dir`) was not touched. "
                    "Those are your own files, including `online-backup.json` if you connected this Mac.\n"
                    "To remove them, drag that folder to the Bin, or run `rm -r ~/Equanta` in Terminal.\n"
                    "The key stored in your Mac's Keychain no longer works; `equanta logout` removes it.")
ACCOUNT_GONE_LIST = ("The early-access list is separate and was not changed. "
                     "To leave that list, use the unsubscribe link in any email from us.")
UNSUB_MISSING_HEAD = "This unsubscribe link isn't valid"
UNSUB_MISSING = "It may be old or copied wrong."
UNSUB_MISSING_WRITE = "To stop emails, write to {contact}."  # added only when the site has a contact address


class _Out:
    """One reply, before the standard headers are added."""

    def __init__(self, status: int, body: bytes = b"", ctype: str = _HTML,
                 headers: list[tuple[str, str]] | None = None, cache: str | None = None,
                 form_to: str = "", referrer: str = ""):
        self.referrer = referrer  # a Referrer-Policy for this reply; "" keeps the site's own
        self.status, self.body, self.ctype = status, body, ctype
        self.headers = headers or []
        self.cache = cache  # a Cache-Control value; None means no-store
        self.form_to = form_to  # one extra place a form on this page may post to (the Mac handoff only)
        self.retry = True  # a 502 or 503 says when to try again; False where trying again cannot help


class _Stop(Exception):
    """Stop now and send this reply."""

    def __init__(self, out: _Out):
        super().__init__()
        self.out = out


class _Busy(_Stop):
    """Too many sign-in checks from one address: the 'try again' reply."""


class _Limiter:
    """Counts sign-in tries per key, in memory only. Keys are hashes, never raw emails.

    A key may have `limit` tries in any `lockout` seconds. A try is counted before
    the password is checked and given back if the password was right, so parallel
    wrong tries cannot all slip past the check. Tries made while locked are not
    counted, so the lock does not grow. A restart forgets everything, which is fine
    for a small personal site.
    """

    def __init__(self, lockout: int, max_tracked: int, clock: Callable[[], float]):
        self.lockout, self.max_tracked, self.clock = lockout, max_tracked, clock
        self._hits: dict[bytes, list[float]] = {}  # key -> times of recent tries, least recently used first
        self._next_sweep = clock() + lockout
        self._lock = threading.Lock()

    def _recent(self, key: bytes, now: float) -> list[float]:
        return [t for t in self._hits.get(key, ()) if now - t < self.lockout]

    def _sweep(self, now: float) -> None:
        # forget keys with nothing left to remember, so the table stays small
        for key in [k for k in self._hits if not self._recent(k, now)]:
            del self._hits[key]

    def attempt(self, limits: list[tuple[bytes, int]]) -> tuple[int, float]:
        """Count one try on every key. Returns (seconds to wait, stamp). Wait is 0 when
        the try was counted and may go on; otherwise nothing was counted."""
        with self._lock:
            now = self.clock()
            if now >= self._next_sweep:  # at most once per lockout
                self._sweep(now)
                self._next_sweep = now + self.lockout
            wait = 0.0
            for key, limit in limits:
                recent = self._recent(key, now)
                if len(recent) >= limit:  # free again when enough old tries expire
                    wait = max(wait, recent[len(recent) - limit] + self.lockout - now)
            if wait > 0:
                return math.ceil(wait), now
            for key, _ in limits:
                recent = self._recent(key, now) + [now]
                self._hits.pop(key, None)
                while len(self._hits) >= self.max_tracked:  # full: drop the oldest
                    del self._hits[next(iter(self._hits))]
                self._hits[key] = recent
            return 0, now

    def refund(self, keys: list[bytes], stamp: float) -> None:
        """Give back the try counted at `stamp` (the password was right, or never checked)."""
        with self._lock:
            for key in keys:
                times = self._hits.get(key)
                if times and stamp in times:
                    times.remove(stamp)

    def cleared(self, key: bytes) -> None:
        with self._lock:
            self._hits.pop(key, None)


def _digest(*parts: str) -> bytes:
    # a fixed-size key, so long or odd emails cannot bloat the limiter's table
    return hashlib.sha256("\0".join(parts).encode("utf-8", "surrogatepass")).digest()


def _unsub_path(path: str) -> bool:
    return path == "/unsubscribe" or path.startswith("/unsubscribe/")


_QUERY_SECRET_PATHS = ("/connect/mac", "/auth/callback")  # their address holds a one-time value (state, code)


def _private_address(path: str) -> bool:
    # addresses that hold a private code, so no page-view counter may see them
    return _unsub_path(path) or path in _QUERY_SECRET_PATHS


def _today() -> str:
    return datetime.date.today().isoformat()


class _RealViews:
    """The real page modules, imported when first used."""

    def __getattr__(self, name: str):
        return importlib.import_module(f"equanta.web.views.{name}")


_failure = failure_text  # what may be logged about a store error: its type, and a database status and code


def _stamp(seconds: float) -> str:
    # when a request came in: UTC, to the second
    moment = datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)
    return moment.isoformat(timespec="seconds")


def _clean_label(text: str, limit: int) -> str:
    # one line of plain text, capped
    text = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(text.split())[:limit]


def _span(seconds: int) -> str:
    """A length of time in plain words: 30 days, 24 hours."""
    if seconds % SECONDS_PER_DAY == 0 and seconds >= 2 * SECONDS_PER_DAY:
        return plural(seconds // SECONDS_PER_DAY, "day")
    if seconds % SECONDS_PER_HOUR == 0:
        return plural(seconds // SECONDS_PER_HOUR, "hour")
    return plural(math.ceil(seconds / SECONDS_PER_MINUTE), "minute")


class _Req:
    """One request: its cookies, nonce, CSRF pair and the cookies to send back."""

    def __init__(self, site: "_Site", environ: dict):
        self.site, self.environ = site, environ
        self.method = environ.get("REQUEST_METHOD", "GET").upper()
        self.path = environ.get("PATH_INFO", "") or "/"
        self.nonce = secrets.token_urlsafe(_NONCE_BYTES)
        self.set_cookies: list[str] = []
        self.cookies = self._parse_cookies(environ.get("HTTP_COOKIE", ""))
        # The sign-in clock lives in the eq_ses cookie, signed with the site secret: the "keep me signed in"
        # choice, the moment of sign-in and the last visit. A value that is missing, old-format or changed fails
        # the check and reads as None, and a sign-in with no good clock is ended (see _Site.session). A refresh
        # keeps the signed sign-in time, so nothing can lengthen a sign-in past its cap.
        # (keep, signed in, seen, user id, session id) or None
        self.life = site.read_life(self.cookies.get(site.cookie_name("ses"), ""))
        self.keep = bool(self.life and self.life[0])
        # for the CSRF cookie only: a visitor with no clock keeps the long one
        self.session_only = bool(self.life and not self.life[0])
        self.life_sent = False  # the clock cookie was already written on this request
        self.ended = ""  # why this request ended a sign-in ("" if it did not)
        self._csrf: str | None = None
        self._form: dict[str, str] | None = None
        self._all: dict[str, list[str]] = {}  # every value of every field, in the order sent
        self.user: tuple[str, str] | None = None
        self.access: str | None = None  # the access token this request ended up with
        self._checked = False

    @staticmethod
    def _parse_cookies(header: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for pair in header.split(";"):
            name, sep, value = pair.strip().partition("=")
            if sep and name and name not in out:
                out[name] = value.strip()
        return out

    def cookie(self, base: str) -> str:
        value = self.cookies.get(self.site.cookie_name(base), "")
        return value if _TOKEN.fullmatch(value) else ""

    def query(self) -> dict[str, str]:
        raw = self.environ.get("QUERY_STRING", "")
        try:
            pairs = urllib.parse.parse_qs(raw, keep_blank_values=True, max_num_fields=self.site.cfg.site.form_max_fields)
        except ValueError:
            return {}
        return {k: v[0] for k, v in pairs.items()}

    # CSRF: a random value lives in a cookie; the form carries its HMAC

    def _csrf_random(self) -> str:
        if self._csrf is None:
            sent = self.cookies.get(self.site.cookie_name("csrf"), "")
            if _CSRF_VALUE.fullmatch(sent):
                self._csrf = sent
            else:
                self.new_csrf()
        return self._csrf

    def new_csrf(self) -> None:
        self._csrf = secrets.token_hex(_CSRF_BYTES)
        self.site.add_cookie(self, "csrf", self._csrf, self.site.lifetime(self.session_only))

    @property
    def csrf(self) -> str:
        """The value to put in a form's hidden csrf field."""
        return self.site.sign(self._csrf_random())

    def csrf_ok(self) -> bool:
        sent = self.cookies.get(self.site.cookie_name("csrf"), "")
        if not _CSRF_VALUE.fullmatch(sent):
            return False
        return hmac.compare_digest(self.form().get("csrf", "").encode(), self.site.sign(sent).encode())

    # the form body

    def form(self) -> dict[str, str]:
        if self._form is not None:
            return self._form
        site = self.site
        ctype = self.environ.get("CONTENT_TYPE", "").split(";")[0].strip().lower()
        if ctype != _FORM_TYPE:
            raise _Stop(site.message(self, 415, "That form was not understood", FORM_BAD))
        try:
            length = int(self.environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = -1
        if length < 0:
            raise _Stop(site.message(self, 400, "That form was not understood", FORM_BAD))
        if length > site.cfg.site.form_max_bytes:
            raise _Stop(site.message(self, 413, "That form is too large", "Shorten it and try again."))
        raw = self.environ["wsgi.input"].read(length) if length else b""
        try:
            fields = site.cfg.site.form_max_fields
            if _ADDBACKS_PATH.fullmatch(self.path):  # the add-back form has a row of fields per add-back
                fields += site.cfg.addbacks.max_rows * len(ADDBACK_ROW_FIELDS)
            if self.path == "/settings/criteria":  # one checkbox for each industry that may be ticked
                fields += site.cfg.criteria.max_industries
            pairs = urllib.parse.parse_qs(raw.decode("utf-8"), keep_blank_values=True, max_num_fields=fields)
        except (ValueError, UnicodeDecodeError):
            raise _Stop(site.message(self, 400, "That form was not understood", FORM_BAD)) from None
        self._form = {k: v[0] for k, v in pairs.items()}
        self._all = pairs
        return self._form

    def form_values(self, name: str) -> list[str]:
        """Every value sent for one field (a row of checkboxes sends one each), in the order sent."""
        self.form()
        return list(self._all.get(name, []))

    def keep_choice(self) -> bool:
        """The sign-in box: kept if any `keep` value is "1". A ticked box sends keep=1 then the hidden keep=0;
        an unticked box sends only keep=0. No field at all (an older client) is kept, as sign-in always was."""
        self.form()
        values = self._all.get("keep")
        return values is None or "1" in values


class _Shell:
    """What the page shell asks for (views/common.py Chrome), read from the request when a page is drawn,
    so it is right after the session was checked. The form token is read only for a signed-in visitor:
    reading it sets the CSRF cookie."""

    def __init__(self, site: "_Site", req: "_Req"):
        self._site, self._req = site, req

    @property
    def contact(self) -> str:
        return self._site.cfg.site.contact_email

    @property
    def account(self) -> str:
        return self._req.user[1] if self._req.user else ""

    @property
    def owner(self) -> bool:
        return bool(self._req.user) and self._site.is_owner(*self._req.user)

    @property
    def csrf(self) -> str:
        return self._req.csrf if self._req.user else ""


class _Site:
    def __init__(self, cfg: Config, stores: Callable[[str], Store], auth: Auth, keys: KeyStore, *,
                 secret: bytes, secure_cookies: bool, allowed_users, tag: str, config_text: str,
                 today: Callable[[], str], views, public_origin: str, clock: Callable[[], float],
                 early_access: EarlyAccess, used_once: UsedOnce, owners, do_not_email: DoNotEmail,
                 screening: bool = True, usage: Usage | None = None, account_remover=None,
                 counters: SiteCounters | None = None, digest_store: DigestStore | None = None):
        if not isinstance(secret, bytes) or len(secret) < _MIN_SECRET_BYTES:
            raise ValueError("The site secret must be at least 16 random bytes.")
        if secure_cookies and not public_origin:  # a live site must know its own address
            raise ValueError("A live site (secure_cookies) needs public_origin, such as https://equanta.example.")
        if secure_cookies and not is_https_origin(public_origin):  # no path, slash, userinfo, query or fragment
            raise ValueError("public_origin must be an https origin like https://equanta.example (no path or trailing slash).")
        if secure_cookies and allowed_users is None:  # a live site must say who may sign in
            raise ValueError("A live site (secure_cookies) needs allowed_users, the accounts that may sign in.")
        if secure_cookies and owners is None:  # a live site must say who owns it (who may see the early-access list)
            raise ValueError("A live site (secure_cookies) needs owners, the accounts that may see the early-access list.")
        self.cfg, self.stores, self.auth, self.keys = cfg, stores, auth, keys
        self.secret, self.secure, self.tag = secret, secure_cookies, tag
        self.config_text, self.today = config_text, today
        self.screening = screening  # false: the site has no reader, so its pages must not say it screens
        self.views = views if views is not None else _RealViews()
        self.public_origin = public_origin.rstrip("/")
        self.allowed = None if allowed_users is None else {str(u).strip().casefold() for u in allowed_users}
        self.owners = {str(u).strip().casefold() for u in owners or ()}  # none given: nobody owns it
        self._notes = None
        self.limiter = _Limiter(cfg.site.signin_lockout_seconds, cfg.site.signin_max_tracked, clock)
        self.clock = clock
        self.auth_limiter = _Limiter(cfg.site.auth_window_seconds, cfg.site.signin_max_tracked, clock)
        if early_access is None:
            if secure_cookies:  # a live site must say where requests are kept, or a restart loses them
                raise ValueError("A live site (secure_cookies) needs early_access, where early-access emails are kept.")
            early_access = MemoryEarlyAccess(cfg.site.early_access_max_rows)
        self.early_access = early_access
        self.early_limiter = _Limiter(cfg.site.early_access_window_seconds, cfg.site.signin_max_tracked, clock)
        self.unsub_limiter = _Limiter(cfg.site.unsubscribe_window_seconds, cfg.site.signin_max_tracked, clock)
        if used_once is None:
            if secure_cookies:  # a live site must keep approvals where every server instance sees them
                raise ValueError("A live site (secure_cookies) needs used_once, where approved connect links are kept.")
            used_once = MemoryUsedOnce(cfg.site.signin_max_tracked, clock)
        self.used_once = used_once
        if do_not_email is None:
            if secure_cookies:  # a live site must remember opt-outs, or a restart would forget them
                raise ValueError("A live site (secure_cookies) needs do_not_email, where unsubscribed keys are kept.")
            do_not_email = MemoryDoNotEmail()
        self.do_not_email = do_not_email
        # what "Delete my account" needs besides the stores and keys: the usage counts, and a way to remove the
        # sign-in user. A live site must have both; a local one without them refuses the route and deletes nothing.
        self.usage = usage
        # the weekly email's switch per account (and the weeks already sent); in memory when not given
        self.digest_store = digest_store if digest_store is not None else MemoryDigestStore()
        # daily site counters (numbers only); a site without a store keeps them in memory, so a test can look
        self.counters = counters or SiteCounters(MemoryCounterStore(), cfg.usage.keep_months, clock)
        self.account_remover = account_remover if account_remover is not None else (
            auth if callable(getattr(auth, "delete_user", None)) else None)
        # keys carry only a user id, so the email behind it is asked of the sign-in service (kept briefly)
        self.gate = AllowedUsers(self.allowed, getattr(self.account_remover, "email_for", None),
                                 cfg.site.allow_check_seconds, cfg.site.signin_max_tracked, clock)
        if secure_cookies and self.usage is None:  # a live site must be able to clear usage counts on Delete my account
            raise ValueError("A live site (secure_cookies) needs usage, where monthly screen counts are kept.")
        if secure_cookies and self.account_remover is None:  # ... and remove the sign-in user
            raise ValueError("A live site (secure_cookies) needs account_remover, which deletes the sign-in user.")
        # Chrome checks form-action on every redirect of the Google sign-in post
        sources = ["'self'"]
        if auth.google_enabled:
            sources += [o for o in (getattr(auth, "origin", ""), cfg.site.google_origin) if o]
        self.form_action = " ".join(dict.fromkeys(sources))
        ints = r"([0-9]{1,18})"
        # (path, {method: handler}, needs a session)
        self.routes = [
            (re.compile(r"/"), {"GET": self.root}, False),
            (re.compile(DASHBOARD_PATH), {"GET": self.home}, True),
            (re.compile(r"/about"), {"GET": self.about_page}, False),
            (re.compile(r"/early-access"), {"POST": self.request_access}, False),
            (re.compile(r"/pricing"), {"GET": self.pricing_page}, False),
            (re.compile(r"/privacy"), {"GET": self.privacy_page}, False),
            (re.compile(r"/sample"), {"GET": self.sample_page}, False),
            (re.compile(rf"/unsubscribe/({UNSUB_KEY.pattern})/({UNSUB_TAG.pattern})"),
             {"GET": self.unsubscribe_page, "POST": self.unsubscribe_now}, False),
            (re.compile(r"/portfolio"), {"GET": self.portfolio_page}, True),
            (re.compile(r"/portfolio\.csv"), {"GET": self.portfolio_csv}, True),
            (re.compile(rf"/listing/{ints}"), {"GET": self.listing_page}, True),
            (re.compile(rf"/listing/{ints}/status"), {"POST": self.status}, True),
            (re.compile(rf"/listing/{ints}/addbacks"), {"POST": self.addbacks}, True),
            (re.compile(rf"/listing/{ints}/addbacks/clear"), {"POST": self.addbacks_clear}, True),
            (re.compile(rf"/listing/{ints}/remove"), {"POST": self.remove}, True),
            (re.compile(rf"/listing/{ints}/restore"), {"POST": self.restore}, True),
            (re.compile(rf"/queue/{ints}/remove"), {"POST": self.queue_remove}, True),
            (re.compile(r"/settings"), {"GET": self.settings_page}, True),
            (re.compile(r"/settings/cash"), {"POST": self.cash}, True),
            (re.compile(r"/settings/criteria"), {"POST": self.criteria}, True),
            (re.compile(r"/settings/weekly-email"), {"POST": self.weekly_email}, True),
            (re.compile(r"/settings/keys"), {"POST": self.create_key}, True),
            (re.compile(r"/settings/keys/([0-9a-f]{16})/revoke"), {"POST": self.revoke_key}, True),
            (re.compile(r"/settings/delete-all"), {"POST": self.delete_all}, True),
            (re.compile(r"/settings/delete-account"), {"POST": self.delete_account}, True),
            (re.compile(r"/account-deleted"), {"GET": self.account_deleted}, False),
            (re.compile(re.escape(CONNECT_PATH)), {"GET": self.connect_page, "POST": self.connect_approve}, True),
            (re.compile(r"/export"), {"GET": self.export}, True),
            (re.compile(r"/settings/early-access\.csv"), {"GET": self.early_access_csv}, True),
            (re.compile(r"/settings/usage"), {"GET": self.usage_page}, True),
            (re.compile(r"/signin"), {"GET": self.signin_page, "POST": self.signin}, False),
            (re.compile(r"/signin/google"), {"POST": self.google_start}, False),
            (re.compile(r"/auth/callback"), {"GET": self.google_callback}, False),
            (re.compile(r"/signout"), {"POST": self.signout}, False),
            (re.compile(r"/static/([^/]+)"), {"GET": self.static}, False),
            (re.compile(r"/robots\.txt"), {"GET": self.robots}, False),
            (re.compile(r"/sitemap\.xml"), {"GET": self.sitemap}, False),
            (re.compile(re.escape(SECURITY_PATH)), {"GET": self.security_txt}, False),
            (re.compile(re.escape(seo.MANIFEST_PATH)), {"GET": self.manifest}, False),
            (re.compile("|".join(re.escape(p) for p in seo.ICON_FILES)), {"GET": self.icon}, False),
        ]

    # --- small helpers ---

    def cookie_name(self, base: str) -> str:
        # __Host- pins a cookie to this exact host over https
        return f"{'__Host-' if self.secure else ''}eq_{base}"

    def sign(self, value: str) -> str:
        return hmac.new(self.secret, b"csrf|" + value.encode(), "sha256").hexdigest()

    def add_cookie(self, req: _Req, base: str, value: str, max_age: int | None) -> None:
        parts = [f"{self.cookie_name(base)}={value}", "Path=/", "HttpOnly", "SameSite=Lax"]
        if self.secure:
            parts.append("Secure")
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        req.set_cookies.append("; ".join(parts))

    def lifetime(self, session_only: bool) -> int | None:
        """Max-Age for the CSRF cookie: None (gone when the browser closes) or the kept sign-in's length."""
        return None if session_only else self.cfg.site.cookie_max_age_seconds

    # --- the sign-in clock ---

    def _life_mac(self, text: str) -> str:
        return hmac.new(self.secret, b"life|" + text.encode(), "sha256").hexdigest()

    def life_value(self, keep: bool, start: int, seen: int, user_id: str, session_id: str) -> str:
        body = f"{int(keep)}.{start}.{seen}.{user_id}.{session_id}"
        return f"{body}.{self._life_mac(body)}"

    def read_life(self, raw: str) -> tuple[bool, int, int, str, str] | None:
        """(keep, signed in at, last seen, user id, session id) from a clock cookie, or None if it is missing,
        in an old format, or does not match its signature."""
        found = _LIFE.fullmatch(raw or "")
        if not found:
            return None
        keep, start, seen, uid, sid, mac = found.groups()
        if not hmac.compare_digest(mac.encode(), self._life_mac(f"{keep}.{start}.{seen}.{uid}.{sid}").encode()):
            return None
        return keep == "1", int(start), int(seen), uid, sid

    def life_end(self, life: tuple[bool, int, int, str, str] | None, now: float) -> str:
        """Why this sign-in is over ("" if it is not). No clock, or a clock that fails its check, is over."""
        if life is None:
            return ENDED_GENERAL
        keep, start, seen = life[:3]
        site = self.cfg.site
        if keep:
            if now - start >= site.cookie_max_age_seconds:
                return ENDED_CAP
            if now - seen >= site.signin_idle_seconds:
                return ENDED_IDLE
        elif now - start >= site.signin_session_cap_seconds:
            return ENDED_DAY
        return ""

    @staticmethod
    def _bound(life: tuple[bool, int, int, str, str] | None, user_id: str, access_token: str) -> bool:
        """True when the signed clock was made for this user and this login. The service has just named both
        (it accepted the token, or issued it), so they are not the browser's word."""
        return life is not None and life[3] == user_id and life[4] == session_id_of(access_token)

    def _cookie_age(self, keep: bool, start: int, now: float) -> int | None:
        """Max-Age for a sign-in cookie: none for an unticked sign-in (gone when the browser closes), else what
        is left of the cap."""
        if not keep:
            return None
        return max(1, int(self.cfg.site.cookie_max_age_seconds - (now - start)))

    def _limits_words(self) -> str:
        """The sign-in limits in plain words, for the privacy page."""
        site = self.cfg.site
        return (f"{_span(site.cookie_max_age_seconds)} after you sign in if you keep it, "
                f"{_span(site.signin_idle_seconds)} without a visit, "
                f"or {_span(site.signin_session_cap_seconds)} if you do not")

    def ended_text(self, code: str) -> str:
        """The plain words for a sign-in that ended, from a fixed word only."""
        site = self.cfg.site
        if code == ENDED_CAP:
            return f"You were signed out after {_span(site.cookie_max_age_seconds)}. Sign in again."
        if code == ENDED_IDLE:
            return f"You were signed out after {_span(site.signin_idle_seconds)} without a visit. Sign in again."
        if code == ENDED_DAY:
            return f"You were signed out after {_span(site.signin_session_cap_seconds)}. Sign in again."
        return SESSION_ENDED

    def clear_cookie(self, req: _Req, base: str) -> None:
        self.add_cookie(req, base, "", 0)

    def csp(self, nonce: str, form_to: str = "") -> str:
        # form_to is only ever set by the Mac handoff page; every other page gets the plain policy
        form_action = f"'self' {form_to}" if form_to else self.form_action
        return (f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self'; img-src 'self'; "
                f"connect-src 'self'; manifest-src 'self'; form-action {form_action}; base-uri 'none'; frame-ancestors 'none'")

    def _analytics(self) -> dict:
        # given to the public pages only when analytics is on, so they are unchanged when it is off
        s = self.cfg.site
        # checked again here: a Config built in code skips the loader's check
        ok = s.analytics_enabled and analytics_path_ok(s.analytics_script_path)
        return {"analytics": s.analytics_script_path} if ok else {}

    def _screening(self) -> dict:
        # given to the pages only when site screening is off, so custom page functions are unaffected when it is on
        return {} if self.screening else {"screening": False}

    def _count_page_view(self, req: _Req, out: _Out) -> None:
        """Put Vercel's page-view script at the end of an HTML page, when it is switched on. The public pages
        already carry it (they know when to explain it on the privacy page), so those are left as they are.
        Unsubscribe and Mac-connect pages never get it: their address holds a private key or one-time value."""
        path = self._analytics().get("analytics")
        if not path or out.ctype != _HTML or _private_address(req.path):
            return
        page = out.body.decode("utf-8")
        if ANALYTICS_STUB in page or "</body>" not in page:
            return
        head, _, tail = page.rpartition("</body>")
        out.body = f"{head}{analytics_html(req.nonce, path)}\n</body>{tail}".encode("utf-8")

    def own_origin(self, req: _Req) -> str:
        if self.public_origin:
            return self.public_origin
        host = req.environ.get("HTTP_HOST", "")
        if not _HOST.fullmatch(host):
            raise _Stop(self.message(req, 400, "That address is not valid", SERVER_ERROR))
        scheme = "https" if self.secure else req.environ.get("wsgi.url_scheme", "http")
        return f"{scheme}://{host}"

    def is_allowed(self, user_id: str, email: str) -> bool:
        return self.allowed is None or user_id.casefold() in self.allowed or email.casefold() in self.allowed

    def api_allows(self, user_id: str) -> bool:
        """For the API: may this key's owner still use the site? When not, their keys are revoked."""
        if self.gate.allows(user_id):
            return True
        # revoke, never delete: a wrong allow-list must not wipe keys. If the store is down the answer is still no.
        try:
            self.keys.revoke_all(user_id)
        except Exception as exc:  # the log line has the type, status and code only
            _LOG.warning("revoking keys of a removed user failed: %s", _failure(exc))
        return False

    def is_owner(self, user_id: str, email: str) -> bool:
        """An owner who may also sign in. Owners see the early-access list, which holds other people's emails."""
        return self.is_allowed(user_id, email) and (user_id.casefold() in self.owners or email.casefold() in self.owners)

    def html(self, page: str, status: int = 200) -> _Out:
        return _Out(status, page.encode("utf-8"))

    def redirect(self, location: str) -> _Out:
        return _Out(303, b"", headers=[("Location", location)])

    def _known_user(self, req: _Req, status: int) -> None:
        """Find out who is signed in, so an error page can draw the right bar. Never raises, and never
        calls the sign-in service for a server error (it may be the thing that is down)."""
        if req._checked or status >= http.HTTPStatus.INTERNAL_SERVER_ERROR:
            return
        if not (req.cookie("at") or req.cookie("rt")):
            return
        try:
            self.session(req)
        except Exception:  # sign-in down, or an account that may not enter: the page is drawn signed out
            pass

    def message(self, req: _Req, status: int, title: str, text: str, link: tuple[str, str] | None = None,
                heading: str = "") -> _Out:
        """A small plain page for errors and refusals: the full bar and footer, a sentence, and the ways
        out (the page asked for, home, and the contact address)."""
        self._known_user(req, status)
        csrf = req.csrf  # the page sets the CSRF cookie, as the privacy page says
        home = DASHBOARD_PATH if req.user else "/"  # signed in, home is the dashboard
        link = link or (home, "Back to Equanta")
        links = [(escape(link[0], quote=True), link[1])]
        if link[0] != home:
            links.append((home, "Home"))
        if mailto(self.cfg.site.contact_email):
            links.append((mailto(self.cfg.site.contact_email), "Contact"))
        if req.user:
            body = notice_body(heading or title, text, links)
            current = "settings" if req.path == CONNECT_PATH else ""  # Connect this Mac is reached from Settings
            page = shell_page(title, current, body, nonce=req.nonce, csrf=csrf, account=req.user[1], tag=self.tag)
        else:
            page = notice_page(nonce=req.nonce, title=title, text=text, links=links, heading=heading)
        return self.html(page, status)

    def not_found(self, req: _Req) -> _Out:
        if _unsub_path(req.path):  # a wrong key page sends no referrer and sets no cookie either
            return self._unsub_invalid(req, 404)
        return self.message(req, 404, "Page not found", "The link may be old or mistyped.",
                            heading="There's nothing here.")

    def shown(self, req: _Req) -> dict:
        """The keyword arguments every signed-in page takes."""
        return {"nonce": req.nonce, "csrf": req.csrf, "account": req.user[1], "tag": self.tag}

    # --- sessions ---

    def _set_session(self, req: _Req, s: Session, login: bool = False, keep: bool = True) -> None:
        """Send the session cookies. A new login says whether to keep it (`keep`) and starts the sign-in clock.
        A refresh keeps the choice and the sign-in time from the signed clock cookie and only moves the last
        visit, so a refresh never extends the cap."""
        for token in (s.access_token, s.refresh_token):
            if not _TOKEN.fullmatch(token):  # would not survive a cookie
                raise AuthError(None, reason="odd token")
        now = int(self.clock())
        if login:
            req.keep, req.session_only = keep, not keep
            start, uid, sid = now, s.user_id, session_id_of(s.access_token)
            if not re.fullmatch(_LIFE_ID + "{1,64}", uid):  # would not survive the clock cookie
                raise AuthError(None, reason="odd user id")
        else:
            if req.life is None:  # session() ends a sign-in with no good clock before it gets here
                raise AuthError(None, reason="no sign-in clock")
            start, uid, sid = req.life[1], req.life[3], req.life[4]  # session() has checked these are this login's
        age = self._cookie_age(req.keep, start, now)
        self._send_life(req, start, now, age, uid, sid)
        self.add_cookie(req, "at", s.access_token, age)
        self.add_cookie(req, "rt", s.refresh_token, age)
        if login:
            req.new_csrf()  # a new login gets a new CSRF pair
        req.user, req.access, req._checked = (s.user_id, s.email), s.access_token, True

    def _send_life(self, req: _Req, start: int, now: int, age: int | None, uid: str, sid: str) -> None:
        # the clock cookie is sent with the session cookies, so it lives exactly as long as they do
        self.add_cookie(req, "ses", self.life_value(req.keep, start, now, uid, sid), age)
        req.life, req.life_sent = (req.keep, start, now, uid, sid), True

    def _clear_session(self, req: _Req) -> None:
        self.clear_cookie(req, "at")
        self.clear_cookie(req, "rt")
        self.clear_cookie(req, "ses")
        req.user, req.access, req._checked = None, None, True

    def session(self, req: _Req) -> tuple[str, str] | None:
        """The signed-in user, or None. Tries one refresh. Raises AuthError if sign-in is down."""
        if req._checked:
            return req.user
        at, rt = req.cookie("at"), req.cookie("rt")
        at_ok, rt_ok = self._shaped(at), self._shaped(rt)  # a cookie that cannot be a token costs no call
        if at_ok or rt_ok:
            why = self.life_end(req.life, self.clock())  # the caps come first: an old sign-in is never refreshed
            if why:
                return self._end_session(req, why, at, rt)
            self._auth_budget(req)
        user = self.auth.user(at) if at_ok else None
        token = at
        fresh = None
        if user is None and rt_ok:
            fresh = self.auth.refresh(rt)
            if fresh is not None:
                user, token = (fresh.user_id, fresh.email), fresh.access_token
        # The service has now named the user and the login. The clock must have been made for them: a clock
        # moved from another sign-in, or another user, is refused and this login is ended.
        if user is not None and not self._bound(req.life, user[0], token):
            return self._end_session(req, ENDED_GENERAL, at, rt, token)
        if fresh is not None:
            self._set_session(req, fresh)
        if user is not None and not self.is_allowed(*user):
            self._clear_session(req)  # first, so an outage below still ends in the sign-out, not a 502 loop
            try:
                self.auth.sign_out(token)
                self.keys.revoke_all(user[0])  # their personal keys stop too (revoked, not deleted)
            except Exception as exc:  # the log line has the type, status and code only
                _LOG.warning("sign-out of a removed user failed: %s", _failure(exc))
            raise _Stop(self.message(req, 403, "Not available", NOT_ALLOWED, ("/signin", "Sign in")))
        if user is None:
            if at or rt:
                self._clear_session(req)  # stale cookies
            req._checked = True
            return None
        req.user, req.access, req._checked = user, token, True
        if not req.life_sent:  # a visit with no refresh still moves the last-seen time
            start = req.life[1]
            now = int(self.clock())
            self._send_life(req, start, now, self._cookie_age(req.keep, start, now), req.life[3], req.life[4])
        return user

    def _end_session(self, req: _Req, why: str, at: str, rt: str, token: str = "") -> None:
        """A sign-in past its cap or idle limit, or with a clock that does not fit it: end it on the server too,
        clear the cookies, say why. `token` is a live access token the service already gave (the check that found
        the mismatch spent it), so it is signed out as is."""
        if token:
            self.auth.sign_out(token)  # best effort, never raises; the call was already counted
        else:
            try:
                self._auth_budget(req)  # an address over its limit skips the server call; the cookies still go
            except _Busy:
                pass
            else:
                self._end_on_server(at, rt)
        self._clear_session(req)
        req.ended = why
        return None

    def _end_on_server(self, at: str, rt: str) -> None:
        """Revoke this login at the sign-in service (Supabase sign-out, this session only). The access token may
        have run out, and the service refuses to sign out with one, so a refresh token is traded for a fresh
        access token first. Best effort: the cookies are cleared either way."""
        token = ""
        try:
            if self._shaped(rt):
                fresh = self.auth.refresh(rt)
                token = fresh.access_token if fresh else ""
        except Exception as exc:  # the access token below is still tried
            _LOG.warning("refreshing a login to end it failed: %s", _failure(exc))
        if not token and self._shaped(at):
            token = at
        if token:
            self.auth.sign_out(token)  # best effort, never raises

    def _shaped(self, token: str | None) -> bool:
        return bool(token) and len(token) <= self.cfg.site.token_max_chars and _TOKEN.fullmatch(token) is not None

    def _auth_budget(self, req: _Req) -> None:
        """Count one sign-in check against this address. Over the limit: a 'try again' page, no call made."""
        key = _digest("auth-address", self._client_address(req))
        wait, _ = self.auth_limiter.attempt([(key, self.cfg.site.auth_max_per_window)])
        if wait:
            raise _Busy(self._busy(req, AUTH_BUSY, wait))

    def _busy(self, req: _Req, text: str, wait: int) -> _Out:
        req._checked = True  # the page is drawn signed out, with no further sign-in call
        out = self.message(req, 429, "Try again shortly", text)
        out.headers.append(("Retry-After", str(wait)))
        return out

    def api_throttle(self, environ) -> int:
        """For the API: count one key lookup against the caller's address. Seconds to wait; 0 means go on."""
        key = _digest("key-address", self._address(environ))
        return self.auth_limiter.attempt([(key, self.cfg.site.auth_max_per_window)])[0]

    # --- the request ---

    def _check_origin(self, req: _Req) -> None:
        expected = self.own_origin(req).casefold()
        origin = req.environ.get("HTTP_ORIGIN")
        referer = req.environ.get("HTTP_REFERER")
        if origin is not None:
            ok = origin.strip().casefold() == expected
        elif referer is not None:
            parts = urllib.parse.urlsplit(referer)
            ok = f"{parts.scheme}://{parts.netloc}".casefold() == expected
        else:  # neither header: only a request with no session may go on (the sign-in form)
            ok = not (req.cookie("at") or req.cookie("rt"))
        if not ok:
            raise _Stop(self.message(req, 403, "Request refused", CSRF_FAILED))

    def handle(self, req: _Req) -> _Out:
        method = "GET" if req.method == "HEAD" else req.method
        handlers, needs_session, args = None, True, []
        allowed_methods: list[str] = []
        for pattern, table, session in self.routes:
            found = pattern.fullmatch(req.path)
            if not found:
                continue
            allowed_methods = list(table)
            if method in table:
                handlers, needs_session, args = table[method], session, list(found.groups())
                break
        if handlers is None:
            if allowed_methods:
                if _unsub_path(req.path):  # keeps the key off referrers and sets no cookie
                    out = self._unsub_out(req, 405, "Not allowed", "That page does not take this kind of request.")
                else:
                    out = self.message(req, 405, "Not allowed", "That page does not take this kind of request.")
                out.headers.append(("Allow", ", ".join(allowed_methods)))
                return out
            return self.not_found(req)
        # a mail provider's one-click POST has no cookie and may have no Origin: the unguessable key is the authority
        if method == "POST" and handlers != self.unsubscribe_now:
            self._check_origin(req)
            if not req.csrf_ok():
                raise _Stop(self.message(req, 403, "Request refused", CSRF_FAILED))
        if needs_session and self.session(req) is None:
            return self._to_signin(req, method)
        return handlers(req, *args)

    # --- coming back to the page that was asked for ---

    def _wish_limit(self) -> int:
        return self.cfg.site.next_path_max_chars

    def _session_page(self, path: str) -> bool:
        """True for a page that needs sign-in and answers GET: the only kind a sign-in may return to."""
        return any(pattern.fullmatch(path) and "GET" in table and needs
                   for pattern, table, needs in self.routes)

    def _remember(self, req: _Req) -> None:
        """Keep the page just asked for in a short cookie (a safe path only, never from a link or a form)."""
        query = req.environ.get("QUERY_STRING", "")
        if req.path in _DOWNLOAD_PAGES:  # a file download is not a page to land on: go to its page instead
            wish = _DOWNLOAD_PAGES[req.path]
        else:
            wish = req.path + (f"?{query}" if query else "")
        value = encode_cookie(wish, self._wish_limit())
        if value:
            self.add_cookie(req, "next", value, self.cfg.site.signin_next_seconds)
        elif req.cookie("next"):
            self.clear_cookie(req, "next")

    def _landing(self, req: _Req) -> str:
        """Where to go after signing in: the remembered page if it is a safe path to a sign-in page, else
        the dashboard. The cookie is used up."""
        stored = req.cookie("next")
        if not stored:
            return DASHBOARD_PATH
        self.clear_cookie(req, "next")
        target = decode_cookie(stored, self._wish_limit())
        if target and self._session_page(urllib.parse.urlsplit(target).path):
            return target
        return DASHBOARD_PATH

    def _to_signin(self, req: _Req, method: str) -> _Out:
        # a page asked for with a sign-in that has ended says so; one asked for with none just goes on
        ended = bool(req.cookie("at") or req.cookie("rt"))
        if method == "GET":
            self._remember(req)
        return self.redirect(f"/signin?expired={req.ended or ENDED_GENERAL}" if ended else "/signin")

    def _error(self, req: _Req, exc: BaseException) -> _Out:
        if isinstance(exc, _Stop):
            return exc.out
        if isinstance(exc, AuthError):
            if exc.status == http.HTTPStatus.TOO_MANY_REQUESTS:  # Supabase is rate-limiting us: wait, not an outage
                return self._busy(req, SIGNIN_BUSY, self.cfg.site.auth_window_seconds)
            return self.message(req, 502, "Sign-in is unavailable", SIGNIN_DOWN)
        if isinstance(exc, ActionError):
            if exc.unavailable:
                return self.message(req, 502, "Portfolio unavailable", UNAVAILABLE)
            if not exc.conflict:
                _LOG.error("request failed: %s", _failure(exc))
            return self.message(req, 409 if exc.conflict else 500, "Something went wrong", SERVER_ERROR)
        if isinstance(exc, ConflictError):
            return self.message(req, 409, "Try again", str(exc))
        if isinstance(exc, PortfolioError) and getattr(exc, "unavailable", False):
            return self.message(req, 502, "Portfolio unavailable", UNAVAILABLE)
        _LOG.error("request failed: %s", _failure(exc))  # the type only: the text could hold anything
        return self.message(req, 500, "Something went wrong", SERVER_ERROR)  # nothing inside is shown

    def _last_resort(self, req: _Req) -> _Out:
        """The error page could not be drawn with the visitor's own state. Try the plain signed-out page, with
        the bar and footer and no session; only when that fails too is it text. Nothing inside is shown."""
        token = use_chrome(Chrome(contact=self.cfg.site.contact_email))  # signed out: the failing request state is not read
        try:
            links = [("/", "Back to Equanta")]
            if mailto(self.cfg.site.contact_email):
                links.append((mailto(self.cfg.site.contact_email), "Contact"))
            page = notice_page(nonce=req.nonce, title="Something went wrong", text=SERVER_ERROR, links=links)
            return _Out(500, page.encode("utf-8"), _HTML)
        except Exception:  # drawing itself is broken
            return _Out(500, SERVER_ERROR.encode(), "text/plain; charset=utf-8")
        finally:
            reset_chrome(token)

    def __call__(self, environ, start_response):
        req = _Req(self, environ)
        token = use_chrome(_Shell(self, req))
        try:
            try:
                out = self.handle(req)
            except Exception as exc:  # includes _Stop
                out = self._error(req, exc)
        except Exception:  # even the error page failed
            out = self._last_resort(req)
        finally:
            reset_chrome(token)
        if out.ctype == _HTML:  # the browser-bar colour comes from the settings, never from a page
            out.body = seo.theme(out.body.decode("utf-8"), self.cfg.site.theme_color).encode("utf-8")
        if out.status >= http.HTTPStatus.INTERNAL_SERVER_ERROR:
            self.counters.add("error_5xx")
        if out.retry and out.status in _RETRY_STATUSES and not any(k == "Retry-After" for k, _ in out.headers):
            out.headers.append(("Retry-After", str(self.cfg.site.retry_after_seconds)))  # a short outage: try again
        if req.path in _QUERY_SECRET_PATHS and req.environ.get("QUERY_STRING") and not out.referrer:
            # A later page must not learn ?port=..&state=.. or ?code=.. from the referrer (document.referrer).
            # (The approve reply is a POST: its address has no query, so it keeps the site's own policy.)
            # "origin" gives only the site's address. "no-referrer" would be stricter but makes Chrome send
            # Origin: null on a same-origin form post, and the forms on these pages (sign-in retry, Approve) would
            # be refused.
            out.referrer = "origin"
        self._count_page_view(req, out)
        body = b"" if req.method == "HEAD" else out.body
        headers = [
            ("Content-Type", out.ctype),
            ("Content-Length", str(len(out.body))),
            ("Cache-Control", out.cache or "no-store"),
            ("Content-Security-Policy", self.csp(req.nonce, out.form_to)),
            ("X-Frame-Options", "DENY"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", out.referrer or "same-origin"),
            ("Strict-Transport-Security", f"max-age={self.cfg.site.hsts_max_age_seconds}; includeSubDomains"),
            ("Permissions-Policy", ", ".join(f"{f}=()" for f in self.cfg.site.permissions_denied)),
            ("Cross-Origin-Opener-Policy", "same-origin"),
            *out.headers,
            *[("Set-Cookie", c) for c in req.set_cookies],
        ]
        status = http.HTTPStatus(out.status)
        start_response(f"{status.value} {status.phrase}", headers)
        return [body]

    # --- reading the portfolio ---

    def _actions(self, req: _Req) -> Actions:
        return Actions(self.stores(req.user[0]), self.cfg, today=self.today)

    def _snapshot(self, req: _Req) -> tuple[list, list[tuple[int, str, str]]]:
        """(ranked results, removed listings as (id, name, date))."""
        results, removed, _ = self._snapshot_queue(req)
        return results, removed

    def _snapshot_queue(self, req: _Req) -> tuple[list, list[tuple[int, str, str]], list[dict]]:
        """_snapshot plus the queue summaries (no page text), from the same single read."""
        store = self.stores(req.user[0])
        try:
            data = store.read()
        except PortfolioError as e:
            raise ActionError(str(e), unavailable=getattr(e, "unavailable", False)) from None
        except OSError as e:
            raise ActionError(f"can't read the portfolio: {e.strerror}") from None
        results = score_all(to_listings(data, self.cfg.sanity, self.today(), self.cfg.outside), self.cfg)
        removed = [(e["id"], (e["fields"].get("name") or "").strip() or "(unnamed)", e.get("removed", ""))
                   for e in data.get("archived", [])]
        return results, removed, portfolio.queue_summaries(data)

    # --- pages ---

    def root(self, req: _Req) -> _Out:
        """The public front page, the same for everyone: a signed-in visitor sees it too and reaches the dashboard
        through "Sign in" (/signin sends a signed-in visitor on). Only an ended sign-in goes to the sign-in page.
        The reply is still never stored, as the cookies decide whether the sign-in ended."""
        try:
            if req.cookie("at") or req.cookie("rt"):
                self.session(req)  # only to notice an ended sign-in (sets req.ended); the page does not use it
        except (AuthError, _Stop):  # never refused: sign-in down, the limit, or an account no longer allowed
            pass  # (for a removed account the cookies are already cleared, so the public page shows)
        if req.ended:  # a sign-in that just ended says so on the sign-in page, not on the front page
            out = self._to_signin(req, "GET")
        else:
            # drawn with the signed-out shell, so a signed-in visitor gets the same markup (the "Sign in" link, no menu)
            token = use_chrome(Chrome(contact=self.cfg.site.contact_email))
            try:
                out = self._marketing(req, state="done" if req.query().get("requested") == "1" else "")
            finally:
                reset_chrome(token)
        out.headers.append(("Vary", "Cookie"))
        out.cache = "private, no-store"
        return out

    def _marketing(self, req: _Req, state: str = "", error: str = "", status: int = 200, where: str = "") -> _Out:
        # only fixed words reach the page; nothing the visitor typed does
        extra = {"where": where} if where == "close" else {}  # "hero" is the page's own default
        page = self.views.marketing.render(csrf=req.csrf, nonce=req.nonce, state=state, error=error, cfg=self.cfg,
                                           **self._analytics(), **self._screening(), **extra)
        return self.html(seo.decorate(page, self.cfg.site.base_url, "/"), status)

    def _access_page(self, req: _Req, *, error: str, status: int, where: str, choice: str = "") -> _Out:
        """A refused sign-up, shown on the page whose form was used: the front page, or /pricing."""
        if where in PLAN_FORMS:
            return self._pricing(req, error=error, status=status, where=where, choice=choice)
        return self._marketing(req, error=error, status=status, where=where)

    def _pricing(self, req: _Req, state: str = "", error: str = "", status: int = 200, where: str = "",
                 choice: str = "") -> _Out:
        # only fixed words reach the page; nothing the visitor typed does
        page = self.views.pricing.render(csrf=req.csrf, nonce=req.nonce, state=state, error=error, where=where,
                                         choice=choice, cfg=self.cfg, contact=self.cfg.site.contact_email,
                                         **self._analytics())
        return self.html(seo.decorate(page, self.cfg.site.base_url, "/pricing"), status)

    def pricing_page(self, req: _Req) -> _Out:
        """Public, but a signed-in visitor sees the signed-in bar. The reply depends on the cookies."""
        try:
            if req.cookie("at") or req.cookie("rt"):
                self.session(req)
        except (AuthError, _Stop, _Busy):  # never refused: sign-in down, or an account no longer allowed
            pass
        query = req.query()
        done = query.get("requested", "") == "1"  # only the fixed word shows the thank-you
        plan = query.get("plan", "")  # a card's button opens the form on that plan
        out = self._pricing(req, state="done" if done else "", where=PLAN_FORMS[0] if done else "",
                            choice=plan if plan in PLAN_CHOICES else "")
        out.headers.append(("Vary", "Cookie"))
        return out

    def about_page(self, req: _Req) -> _Out:
        """The public front page at its own address. Same words as /, but drawn with the visitor's own shell
        (a signed-in visitor sees the account menu, and / is the same for everyone). The reply depends on the cookies."""
        try:
            if req.cookie("at") or req.cookie("rt"):
                self.session(req)
        except (AuthError, _Stop, _Busy):  # never refused: sign-in down, or an account no longer allowed
            pass
        out = self._marketing(req)
        out.headers.append(("Vary", "Cookie"))
        return out

    def privacy_page(self, req: _Req) -> _Out:
        """Public, but a signed-in visitor sees the signed-in bar. The reply depends on the cookies."""
        try:
            if req.cookie("at") or req.cookie("rt"):
                self.session(req)
        except (AuthError, _Stop):  # the policy page is never refused: sign-in down, or an account no longer allowed
            pass  # (the refusal page is dropped; the stale cookies are already cleared)
        page = self.views.privacy.render(nonce=req.nonce, contact=self.cfg.site.contact_email,
                                         limits=self._limits_words(), csrf_lasts=_span(self.lifetime(False)),
                                         **self._analytics())
        out = self.html(seo.decorate(page, self.cfg.site.base_url, "/privacy"))
        out.headers.append(("Vary", "Cookie"))
        return out

    def sample_page(self, req: _Req) -> _Out:
        """The made-up sample memo: public, no sign-in. A signed-in visitor sees the signed-in bar, so the reply
        depends on the cookies."""
        try:
            if req.cookie("at") or req.cookie("rt"):
                self.session(req)
        except (AuthError, _Stop):  # never refused: sign-in down, or an account no longer allowed
            pass
        page = self.views.sample.render(nonce=req.nonce, cfg=self.cfg, contact=self.cfg.site.contact_email,
                                        **self._analytics())
        out = self.html(seo.decorate(page, self.cfg.site.base_url, "/sample"))
        out.headers.append(("Vary", "Cookie"))
        return out

    def home(self, req: _Req) -> _Out:
        results, _, queue = self._snapshot_queue(req)
        extra = {"queue": queue} if queue else {}  # given only when something waits, so a custom page is unaffected
        return self.html(self.views.home.render(results, self.cfg, self.today(), **self.shown(req), **extra,
                                                **self._screening()))

    def portfolio_page(self, req: _Req) -> _Out:
        results, removed = self._snapshot(req)
        return self.html(self._portfolio_html(req, results, removed, undo_id=req.query().get("undo", "")))

    def portfolio_csv(self, req: _Req) -> _Out:
        """The signed-in user's own ranked portfolio as a spreadsheet file, in the page's order."""
        results, _ = self._snapshot(req)
        name = f"equanta-portfolio-{self.today()}.csv"
        return _Out(200, (BOM + ranked_csv(results, self.cfg)).encode("utf-8"), "text/csv; charset=utf-8",
                    headers=[("Content-Disposition", f'attachment; filename="{name}"')])

    def _wishes(self, req: _Req) -> tuple[float | None, Criteria | None, bool]:
        """(the cash the buyer can put in, what they are looking for, whether it could be read) from one read.
        Both are optional, so a portfolio that can't be read here gives (None, None, False): the page draws
        without them and says so where it would show what they are looking for."""
        data = self._read_quietly(req)
        if data is None:
            return None, None, False
        return portfolio.get_cash(data, self.cfg.afford.max_cash), portfolio.get_criteria(data, self.cfg), True

    def _read_quietly(self, req: _Req) -> dict | None:
        """The buyer's saved portfolio, or None when it can't be read. A new user has an empty portfolio, not None."""
        if req.user is None:  # these pages are signed-in only; with no user there is nothing to read
            return None
        try:
            return self.stores(req.user[0]).read()
        except (PortfolioError, OSError):
            return None

    def _fits(self, req: _Req, results) -> dict[int, Fit] | None:
        """How each listing fits what the buyer is looking for, by listing ID; None when nothing is saved."""
        cash, criteria, _ = self._wishes(req)
        if criteria is None:
            return None
        return {r.listing.row: evaluate(r.listing, criteria, cash, self.cfg) for r in results}

    def _portfolio_html(self, req: _Req, results, removed, undo_id: str = "", notice: str = "") -> str:
        extra = {}
        if undo_id.isdecimal() and len(undo_id) <= 18:
            hit = next((r for r in removed if r[0] == int(undo_id)), None)
            if hit:
                extra["undo"] = (hit[0], hit[1])  # only passed when set
        fits = self._fits(req, results) if results else None
        if fits:  # only passed when criteria are saved, so a custom page function is unaffected otherwise
            query = req.query()
            hide = query.get("fit") == "1"
            # the Undo toast is a one-time message, so the filter links do not bring it back
            rest = {k: v for k, v in query.items() if k not in ("fit", "undo")}
            href = lambda q: "/portfolio" + (f"?{urllib.parse.urlencode(q)}" if q else "")  # noqa: E731
            extra.update(fits=fits, hide_misses=hide, fit_hrefs=(href({**rest, "fit": "1"}), href(rest)))
        page = self.views.portfolio.render(results, removed, self.cfg, self.today(), **self.shown(req), **extra,
                                            **self._screening())
        if notice:  # the page has no notice slot, so the message goes at the top of the page
            banner = f'<div class="wrap"><p class="lead" role="alert">{escape(notice)}</p></div>'
            page = page.replace('<main id="top">', '<main id="top">' + banner, 1)
        return page

    def _listing_out(self, req: _Req, listing_id: int, notice: str = "", status: int = 200,
                     form_rows=None, form_error: str = "", stage_form=None, stage_error: str = "") -> _Out:
        results, _ = self._snapshot(req)
        for rank, r in enumerate(results, 1):
            if r.listing.row == listing_id:
                cash, criteria, readable = self._wishes(req)  # both are optional; the page draws without them
                fit = evaluate(r.listing, criteria, cash, self.cfg) if criteria is not None else None
                # given to the page only when set, so a custom page function is unaffected otherwise
                extra = {k: v for k, v in (("cash", cash), ("fit", fit), ("fit_unreadable", not readable),
                                           ("cash_unreadable", not readable),
                                           ("form_rows", form_rows),
                                           ("form_error", form_error), ("stage_form", stage_form),
                                           ("stage_error", stage_error)) if v}
                page = self.views.listing.render(rank, len(results), r, self.cfg, self.today(), notice=notice,
                                                 **extra, **self.shown(req))
                return self.html(page, status)
        return self.not_found(req)

    def listing_page(self, req: _Req, listing_id: str) -> _Out:
        # only a fixed flag from our own redirect is read; the query text is never shown
        notice = SAVED if req.query().get("saved") == "1" else ""
        return self._listing_out(req, int(listing_id), notice)

    def _settings_out(self, req: _Req, new_key_text: str | None = None, notice: str = "", status: int = 200,
                      extra_key: tuple[str, str, str] | None = None, cash_error: str = "",
                      cash_text: str | None = None, weekly_error: str = "", criteria_error: str = "",
                      criteria_form: dict | None = None) -> _Out:
        notes = self._settings_notes()
        keys = self.keys.list(req.user[0]) + ([extra_key] if extra_key else [])
        data = self._read_quietly(req)  # one read for the cash, what they are looking for and the industries
        cash = portfolio.get_cash(data, self.cfg.afford.max_cash) if data is not None else None
        criteria = portfolio.get_criteria(data, self.cfg) if data is not None else None
        industries = [e["fields"].get("industry", "") for e in (data or {}).get("listings", [])
                      if isinstance(e.get("fields"), dict)]
        extra = {k: v for k, v in (("cash", cash), ("cash_error", cash_error), ("cash_text", cash_text),
                                   ("criteria", criteria), ("criteria_error", criteria_error),
                                   ("criteria_form", criteria_form), ("portfolio_industries", industries),
                                   ("criteria_unreadable", data is None),
                                   ("cash_unreadable", data is None)) if v}
        try:
            if self.digest_store.is_on(req.user[0]):  # off is the page's default, so it is not passed
                extra["weekly"] = True
        except Exception as exc:  # the page still opens; the switch says it can't be read
            _LOG.warning("weekly email switch unreadable: %s", _failure(exc))
            extra["weekly"] = None
        if weekly_error:
            extra["weekly_error"] = weekly_error
        page = self.views.settings.render(self.cfg, keys, new_key_text, **extra,
                                          notes=notes, notice=notice, owner=self.is_owner(*req.user), **self.shown(req),
                                          **self._screening())
        return self.html(page, status)

    def _settings_notes(self):
        if self._notes is None and self.config_text:
            try:
                self._notes = self.views.assumptions.notes_from_toml(self.config_text)
            except (ModuleNotFoundError, AttributeError):  # that page module is not there yet
                self._notes = None
        return self._notes

    def settings_page(self, req: _Req) -> _Out:
        return self._settings_out(req, notice=SETTINGS_DONE.get(req.query().get("done", ""), ""))

    # --- form actions ---

    @staticmethod
    def _action_status(e: ActionError) -> int:
        return 502 if e.unavailable else 409 if e.conflict else 400

    def status(self, req: _Req, listing_id: str) -> _Out:
        lid, form = int(listing_id), req.form()
        clear = "clear_next" in form  # the Clear next step button: whatever was typed there is dropped
        try:
            self._actions(req).set_status(
                lid, form.get("status", ""), form["note"] if "note" in form else None,
                form["next_action"] if "next_action" in form and not clear else None,
                form["next_action_due"] if "next_action_due" in form and not clear else None, clear)
        except ActionError as e:
            # the refusal shows at the form, with what was typed
            typed = {k: form[k] for k in ("status", "note", "next_action", "next_action_due") if k in form}
            # one announcement: the alert in the form, not the top banner as well
            return self._listing_out(req, lid, "", self._action_status(e), stage_form=typed, stage_error=str(e))
        return self.redirect(f"/listing/{lid}?saved=1")

    def addbacks(self, req: _Req, listing_id: str) -> _Out:
        """Save the add-backs typed on the listing page. Rows are named by their place on the form."""
        lid, form = int(listing_id), req.form()
        most = self.cfg.addbacks.max_rows
        if any(_ROW_FIELD.fullmatch(k) and not 1 <= int(_ROW_FIELD.fullmatch(k).group(1)) <= most for k in form):
            msg = f"That form has more rows than allowed (the most is {most}). Nothing was saved."
            return self._listing_out(req, lid, msg, 400, form_error=msg)
        posted = [(form.get(f"label_{i}", ""), form.get(f"amount_{i}", ""), form.get(f"category_{i}", ""))
                  for i in range(1, self.cfg.addbacks.max_rows + 1)]
        while posted and posted[-1] == ("", "", ""):
            posted.pop()  # the empty rows at the bottom of the form
        kept = [i for i, (label, amount, _) in enumerate(posted, 1) if label.strip() or amount.strip()]
        rows = [dict(zip(ADDBACK_ROW_FIELDS, posted[i - 1])) for i in kept]
        try:
            self._actions(req).save_addbacks(lid, rows, form.get("as_of", ""))
        except ActionError as e:
            # the store counts the rows it was given; name them as the form does
            msg = re.sub(r"\brow (\d+)\b", lambda m: f"row {kept[int(m.group(1)) - 1]}"
                         if 0 < int(m.group(1)) <= len(kept) else m.group(0), str(e))
            return self._listing_out(req, lid, msg, self._action_status(e), form_rows=posted or None, form_error=msg)
        return self.redirect(f"/listing/{lid}?saved=1#afford")

    def addbacks_clear(self, req: _Req, listing_id: str) -> _Out:
        lid = int(listing_id)
        try:
            self._actions(req).clear_addbacks(lid)
        except ActionError as e:
            return self._listing_out(req, lid, str(e), self._action_status(e))
        return self.redirect(f"/listing/{lid}?saved=1#afford")

    def cash(self, req: _Req) -> _Out:
        """Save or remove the cash the buyer can put in (Settings). It stays in their own account."""
        form = req.form()
        text = form.get("cash", "")
        clearing = "clear" in form
        amount = None if clearing else portfolio.plain_amount(text)
        if not clearing and amount is None:
            return self._settings_out(req, status=400, cash_text=text, cash_error=CASH_BAD)
        try:
            self._actions(req).set_buyer_cash(amount)
        except ActionError as e:
            return self._settings_out(req, status=self._action_status(e), cash_error=str(e), cash_text=text)
        return self.redirect("/settings?done=cleared" if clearing else "/settings?done=cash")

    def criteria(self, req: _Req) -> _Out:
        """Save or remove what the buyer is looking for (Settings). Display only; it stays in their account."""
        form = req.form()
        if "clear" in form:
            try:
                self._actions(req).set_criteria(None)
            except ActionError as e:
                return self._settings_out(req, status=self._action_status(e), criteria_error=str(e))
            return self.redirect("/settings?done=criteria_cleared")
        typed: dict = {k: form.get(k, "") for k in CRITERIA_AMOUNTS}
        typed["industries"] = req.form_values("industries")
        raw: dict = {}
        for key, words in CRITERIA_AMOUNTS.items():
            text = typed[key].strip()
            if not text:
                continue
            amount = portfolio.plain_amount(text)
            if amount is None:  # the same plain-number rule as the cash form
                bad = f"The {words} must be a plain number above 0, like 150000 or 150,000 (no $, k, minus sign or letters)."
                return self._settings_out(req, status=400, criteria_error=bad, criteria_form=typed)
            raw[key] = amount
        if typed["industries"]:
            raw["industries"] = typed["industries"]
        try:
            wanted = parse_criteria(raw, self.cfg)
        except ValueError as e:
            return self._settings_out(req, status=400, criteria_error=str(e), criteria_form=typed)
        if wanted.empty():
            return self._settings_out(req, status=400, criteria_error=CRITERIA_EMPTY, criteria_form=typed)
        try:
            self._actions(req).set_criteria(wanted)
        except ActionError as e:
            return self._settings_out(req, status=self._action_status(e), criteria_error=str(e), criteria_form=typed)
        return self.redirect("/settings?done=criteria")

    def weekly_email(self, req: _Req) -> _Out:
        """Turn the weekly email on or off for this account. Off until turned on; stored on the server."""
        choice = req.form().get("weekly", "")
        if choice not in ("on", "off"):
            return self._settings_out(req, status=400, weekly_error=WEEKLY_BAD)
        try:
            self.digest_store.set_on(req.user[0], choice == "on")
        except Exception as exc:  # the log line has the type, status and code only
            _LOG.warning("weekly email switch not saved: %s", _failure(exc))
            return self._settings_out(req, status=502, weekly_error=WEEKLY_DOWN)
        return self.redirect(f"/settings?done=weekly_{choice}#weekly")

    def remove(self, req: _Req, listing_id: str) -> _Out:
        lid = int(listing_id)
        try:
            self._actions(req).remove(lid)
        except ActionError as e:
            return self._listing_out(req, lid, str(e), self._action_status(e))
        return self.redirect(f"/portfolio?undo={lid}")

    def restore(self, req: _Req, listing_id: str) -> _Out:
        try:
            self._actions(req).restore(int(listing_id))
        except ActionError as e:
            results, removed = self._snapshot(req)
            return self.html(self._portfolio_html(req, results, removed, notice=str(e)), self._action_status(e))
        return self.redirect("/portfolio")

    def queue_remove(self, req: _Req, item_id: str) -> _Out:
        """Take one page out of the Waiting for Claude list. A page already gone is not an error."""
        self._actions(req).queue_remove(int(item_id))  # a store failure goes to the error page like any other
        return self.redirect(DASHBOARD_PATH)

    def create_key(self, req: _Req) -> _Out:
        uid = req.user[0]
        if len(self.keys.list(uid)) >= self.cfg.site.keys_max:
            return self._settings_out(req, notice=f"You have the most keys allowed ({self.cfg.site.keys_max}). "
                                                  "Revoke one you no longer use.", status=409)
        label = _clean_label(req.form().get("label", ""), self.cfg.site.key_label_max_chars) or "Key"
        raw = new_key()
        row = (key_id(hash_key(raw)), label, self.today())
        # draw the page first: a key is only stored once its page is ready to show it, and
        # a key that fails to store is never shown
        out = self._settings_out(req, new_key_text=raw, extra_key=row,
                                 notice="Your new key is shown once. Copy it now; it can't be shown again.")
        try:
            # only the hash is kept; the store checks the cap and stores in one atomic step, so parallel requests can't pass it
            self.keys.add(uid, hash_key(raw), label, limit=self.cfg.site.keys_max)
        except TooManyKeysError:
            return self._settings_out(req, notice=f"You have the most keys allowed ({self.cfg.site.keys_max}). "
                                                  "Revoke one you no longer use.", status=409)
        return out

    # --- connect this Mac ---

    @staticmethod
    def _connect_args(values: dict[str, str]) -> tuple[int, str] | None:
        """(port, state) when both are well formed, else None."""
        port, state = values.get("port", ""), values.get("state", "")
        if not _PORT.fullmatch(port) or not _PORT_FIRST <= int(port) <= _PORT_LAST or not _STATE.fullmatch(state):
            return None
        return int(port), state

    def _bad_connect(self, req: _Req) -> _Out:
        return self.message(req, 400, "Connect link not valid", BAD_CONNECT, heading=BAD_CONNECT_HEAD)

    def _mac_label(self) -> str:
        return f"Mac ({self.today()})"

    def _first_use(self, uid: str, state: str) -> bool:
        """True the first time this (user, state) pair is approved within the login wait."""
        pair = _digest("connect", uid, state).hex()
        return self.used_once.claim(pair, self.clock() + self.cfg.online.login_wait_seconds)

    def connect_page(self, req: _Req) -> _Out:
        args = self._connect_args(req.query())
        if args is None:
            return self._bad_connect(req)
        port, state = args
        return self.html(self.views.connect.ask(port=port, state=state, label=self._mac_label(),
                                                account=req.user[1], csrf=req.csrf, nonce=req.nonce,
                                                confirm_seconds=self.cfg.app.confirm_seconds))

    def connect_approve(self, req: _Req) -> _Out:
        args = self._connect_args(req.form())
        if args is None:
            return self._bad_connect(req)
        port, state = args
        uid = req.user[0]
        if len(self.keys.list(uid)) >= self.cfg.site.keys_max:
            return self._too_many_keys(req)
        try:
            first = self._first_use(uid, state)
        except Exception as exc:  # no key is made when the list can't be checked; the log line has the type, status and code only
            _LOG.warning("connect approval store failed: %s", _failure(exc))
            return self.message(req, 502, "Connecting is unavailable", CONNECT_DOWN, ("/settings", "Settings"))
        if not first:  # one approval per login: a repeat makes no key
            return self.message(req, 409, "Already approved", ALREADY_APPROVED)
        raw = new_key()
        # as in create_key: the key is stored only once its page is ready, and a key that fails to store is never shown
        page = self.views.connect.handoff(port=port, state=state, key=raw, label=self._mac_label(),
                                          csrf=req.csrf, nonce=req.nonce)
        try:
            # the cap is checked inside the store, in the same atomic step as the insert: two approvals at the
            # same moment can't both pass it
            self.keys.add(uid, hash_key(raw), self._mac_label(), limit=self.cfg.site.keys_max)
        except TooManyKeysError:
            return self._too_many_keys(req)
        return _Out(200, page.encode("utf-8"), form_to=f"{_LOOPBACK}:{port}")

    def _too_many_keys(self, req: _Req) -> _Out:
        return self.message(req, 409, "Too many keys",
                            f"You have the most keys allowed ({self.cfg.site.keys_max}). "
                            "Revoke one you no longer use, then run `equanta login` again.",
                            ("/settings", "Settings"))

    def revoke_key(self, req: _Req, key_id: str) -> _Out:
        if not is_key_id(key_id) or not self.keys.revoke_id(req.user[0], key_id):  # own keys only
            return self._settings_out(req, notice="That key was not found.", status=404)
        return self.redirect("/settings?done=revoked")

    def delete_all(self, req: _Req) -> _Out:
        if req.form().get("confirm", "") != "delete":
            return self._settings_out(req, notice='Type "delete" to confirm. Nothing was deleted.', status=400)
        try:
            with self.stores(req.user[0]).change() as data:
                next_id = data.get("next_id")  # kept, so an old ID is never given to a new listing
                data.clear()
                data.update(portfolio.empty())
                if isinstance(next_id, int) and not isinstance(next_id, bool) and next_id > data["next_id"]:
                    data["next_id"] = next_id
        except ConflictError as e:
            return self._settings_out(req, notice=str(e), status=409)
        return self.redirect("/settings?done=deleted")

    def delete_account(self, req: _Req) -> _Out:
        """Delete this user's own data and account. The sign-in user goes last, so a failure in between
        leaves an account that can still sign in and try again; every step is safe to repeat."""
        if req.form().get("confirm", "") != DELETE_ACCOUNT_PHRASE:
            return self._settings_out(req, notice=f'Type "{DELETE_ACCOUNT_PHRASE}" to confirm. Nothing was deleted.',
                                      status=400)
        if self.usage is None or self.account_remover is None:
            return self.message(req, 501, "Not available", ACCOUNT_DELETE_OFF, ("/settings", "Settings"))
        uid = req.user[0]
        try:
            self.keys.delete_user(uid)  # first, so no key can add data back
            self.stores(uid).delete()
            self.usage.delete_user(uid)
            try:
                self.digest_store.delete_user(uid)  # the weekly email's switch and sent weeks
            except Exception as exc:  # never stops the account from going; the sweep below tries again
                _LOG.warning("account deletion: weekly email rows not removed: %s", _failure(exc))
            self.account_remover.delete_user(uid)
        except Exception as exc:  # the log line has the type, status and code only: never an email or a key
            _LOG.warning("account deletion failed: %s", _failure(exc))
            return self.message(req, 502, "Please try again", ACCOUNT_DELETE_DOWN, ("/settings", "Settings"))
        # A key or portfolio saved in the moment before the user was removed would be left behind, so sweep once
        # more. The account is already gone, so a failure here is only logged.
        try:
            self.keys.delete_user(uid)
            self.stores(uid).delete()
            self.usage.delete_user(uid)
        except Exception as exc:
            _LOG.warning("account deletion sweep failed: %s", _failure(exc))
        try:
            self.digest_store.delete_user(uid)
        except Exception as exc:
            _LOG.warning("account deletion sweep: weekly email rows not removed: %s", _failure(exc))
        self.counters.add("account_deleted")
        self._clear_session(req)
        return self.redirect("/account-deleted")

    def account_deleted(self, req: _Req) -> _Out:
        # no cookie, no cache, no referrer: the page is the same for anyone
        return self._public_notice(req, 200, ACCOUNT_GONE_TITLE, ACCOUNT_GONE, [("/", "Back to Equanta")],
                                   heading=ACCOUNT_GONE_HEAD, more=(ACCOUNT_GONE_MAC_TITLE, ACCOUNT_GONE_MAC),
                                   after=ACCOUNT_GONE_LIST)

    def export(self, req: _Req) -> _Out:
        try:
            data = self.stores(req.user[0]).read()
        except OSError as e:
            raise ActionError(f"can't read the portfolio: {e.strerror}") from None
        body = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        name = f"equanta-portfolio-{self.today()}.json"
        return _Out(200, body, "application/json; charset=utf-8",
                    headers=[("Content-Disposition", f'attachment; filename="{name}"')])

    # --- early access ---

    def _valid_email(self, text: str) -> str:
        """The email, trimmed and lower-cased, or "" when it is not a plain address."""
        email = text.strip()
        # plain ASCII is checked before lower-casing, which turns some other letters (the Kelvin sign) into ASCII
        if (not email or len(email) > self.cfg.site.early_access_email_max_chars
                or not all(c.isprintable() and c.isascii() and not c.isspace() for c in email)):
            return ""
        email = email.lower()
        local = email.partition("@")[0]
        if (".." in email or not _EMAIL.fullmatch(email) or local.endswith(".")
                or len(local) > self.cfg.site.early_access_local_max_chars):
            return ""
        return email

    def request_access(self, req: _Req) -> _Out:
        form = req.form()
        # which of the page's two forms was used; only a fixed word is ever used, so the redirect lands on its confirmation
        where = form.get("where", "") if form.get("where", "") in ACCESS_FORMS else ACCESS_FORMS[0]
        done = f"/pricing?requested=1#access-{where}" if where in PLAN_FORMS else f"/?requested=1#access-{where}"
        choice = form.get("plan", "") if form.get("plan", "") in PLAN_CHOICES else ""  # a fixed word, or nothing
        if form.get("company", "").strip():  # only a script fills the hidden field: look like success, keep nothing
            return self.redirect(done)
        email = self._valid_email(form.get("email", ""))
        if not email:
            spaced = any(c.isspace() for c in form.get("email", "").strip())  # same test as the page script (/\s/)
            return self._access_page(req, error=EMAIL_SPACES if spaced else BAD_EMAIL, status=400, where=where,
                                     choice=choice)
        site = self.cfg.site
        keys = [_digest("early-address", self._client_address(req)), _digest("early-email", email), _digest("early-all")]
        limits = [site.early_access_max_per_window, site.early_access_max_per_window, site.early_access_max_per_window_total]
        wait, stamp = self.early_limiter.attempt(list(zip(keys, limits)))
        if wait:
            out = self._access_page(req, error=EMAIL_BUSY, status=429, where=where, choice=choice)
            out.headers.append(("Retry-After", str(wait)))
            return out
        key = self.unsub_key(email)
        try:
            stored = self._keep_sign_up(email, key)
        except EarlyAccessFull:  # at the size cap: nothing is stored
            _LOG.warning("early access list is full")
            self.early_limiter.refund(keys, stamp)
            out = self._access_page(req, error=EARLY_DOWN, status=503, where=where, choice=choice)
            out.retry = False  # the list stays full: no wait would help
            return out
        except Exception as exc:  # shown to nobody; the log line has the type, status and code only
            _LOG.warning("early access store failed: %s", _failure(exc))
            self.early_limiter.refund(keys, stamp)
            return self._access_page(req, error=EARLY_DOWN, status=502, where=where, choice=choice)
        if stored:  # a repeat address or an unsubscribed one is not a new sign-up
            self.counters.add("early_access_signup")
        return self.redirect(done)

    def _keep_sign_up(self, email: str, key: str) -> bool:
        """Store the sign-up unless this key is on do_not_email. The visitor sees the same page either way.
        Returns True only when a new row was stored and kept (not a repeat, not an unsubscribed address).

        A listed address keeps nothing, but it does real store work of the same kinds as a new one (on
        Supabase, three reads and a write each), so the reply time does not say who unsubscribed: look
        for a stray row and remove it, write the key again (a repeat is ignored, the first date stays),
        and check the size cap, because at the cap a new address is refused and a listed one must be too.

        A sign-up can race an unsubscribe: it finds the key not listed, the unsubscribe lists the key and
        deletes the row, and then the sign-up adds the row again. So after adding, the list is read again
        and a row whose key is now listed is removed."""
        when = _stamp(self.clock())
        if self.do_not_email.has(key):
            stray = self.early_access.has_key(key)
            self.do_not_email.add(key, when)
            if stray:
                self.early_access.remove_key(key)
            if self.early_access.full():
                raise EarlyAccessFull()
            return False
        added = self.early_access.add(email, when, key)  # a repeat is quietly a success
        if self.do_not_email.has(key):
            self.early_access.remove_key(key)
            return False
        return bool(added)

    def unsub_key(self, email: str) -> str:
        return unsubscribe_key(self.secret, email)

    # --- unsubscribe (no sign-in; the key in the link is the authority) ---

    def _unsub_out(self, req: _Req, status: int, title: str, text: str, buttons: str = "") -> _Out:
        """A small page with no cookie, no cache and no referrer (the unsubscribe routes, the account-deleted page)."""
        body = f"""<main id="top" class="signin ground-blue on-blue">
  <div class="wrap">
    {BACK}
    <a class="brand" href="/" aria-label="Equanta">{MARK}Equanta</a>
    <h1>{escape(title)}</h1>
    <p class="lead">{escape(text)}</p>
    {buttons}
    <div class="signin__legal">
      <p class="big">{STATEMENT}</p>
      <p class="small">{escape(DISCLAIMER)}</p>
    </div>
  </div>
</main>"""
        out = self.html(bare(title, body, nonce=req.nonce, csrf=""), status)
        out.referrer = "no-referrer"
        return out

    def _public_notice(self, req: _Req, status: int, title: str, text: str, links: list[tuple[str, str]], *,
                       heading: str = "", more: tuple[str, str] | None = None, after: str = "") -> _Out:
        """The styled public page (bar, footer) for the pages that must read no sign-in: it is drawn signed out,
        sets no cookie, is not cached and sends no referrer (the unsubscribe 404, the account-deleted page)."""
        token = use_chrome(Chrome(contact=self.cfg.site.contact_email))
        try:
            page = notice_page(nonce=req.nonce, title=title, text=text, links=links, heading=heading,
                               more=more, after=after)
        finally:
            reset_chrome(token)
        out = self.html(page, status)
        out.referrer = "no-referrer"
        return out

    def _unsub_busy(self, req: _Req) -> _Out | None:
        """Count this page view against the visitor's address. A 429 page when over the limit, else None.
        Only page views are counted: an opt-out (the POST) is never refused, because mail providers send
        one-click POSTs for many people from a few shared addresses and every opt-out must be honoured."""
        key = _digest("unsubscribe-address", self._client_address(req))
        wait, _ = self.unsub_limiter.attempt([(key, self.cfg.site.unsubscribe_max_per_window)])
        if not wait:
            return None
        out = self._unsub_out(req, 429, "Too many requests", UNSUB_BUSY)
        out.headers.append(("Retry-After", str(wait)))
        return out

    def _bad_link(self, req: _Req) -> _Out:
        """The page for a link whose tag does not belong to its key. Whether a tag is real depends only on
        the secret, so saying so leaks nothing about who is listed. No store is read, and the log line holds
        no key, tag or address."""
        _LOG.warning("unsubscribe tag mismatch")
        return self._unsub_invalid(req, 400)

    def _unsub_invalid(self, req: _Req, status: int) -> _Out:
        """The styled "this unsubscribe link isn't valid" page (a wrong tag is 400, a link of the wrong shape 404).
        Only the drawing is here: it reads no store and no session."""
        contact = self.cfg.site.contact_email
        write = UNSUB_MISSING_WRITE.format(contact=contact.strip()) if mailto(contact) else ""
        links = [("/", "Back to Equanta")] + ([(mailto(contact), "Contact")] if mailto(contact) else [])
        title = "Page not found" if status == http.HTTPStatus.NOT_FOUND else "Link not valid"
        return self._public_notice(req, status, title, f"{UNSUB_MISSING} {write}".strip(),
                                   links, heading=UNSUB_MISSING_HEAD)

    def unsubscribe_page(self, req: _Req, key: str, tag: str) -> _Out:
        """The link in an email: asks once, removes nothing (mail scanners and previews fetch GET links).
        The page never reads a store. A link with a wrong tag was not made by us and gets the plain 400 page."""
        busy = self._unsub_busy(req)
        if busy:
            return busy
        if not tag_ok(self.secret, key, tag):
            return self._bad_link(req)
        buttons = (f'<div class="btn-row"><form method="post" action="/unsubscribe/{key}/{tag}">'
                   f'<button class="btn" type="submit">Yes, unsubscribe</button></form>'
                   f'<a class="btn" href="/">Keep me on the list</a></div>')
        return self._unsub_out(req, 200, "Are you sure?", UNSUB_ASK, buttons)

    def unsubscribe_now(self, req: _Req, key: str, tag: str) -> _Out:
        """Removes the row at once. Same page whether the key was on the list, used already, or never there.
        Never rate-limited (see _unsub_busy).

        A link whose tag does not belong to its key was not made by us: it gets a plain 400 page and no store
        call, so forged POSTs (which are never limited) cost no lookups. The check is constant-time.

        Order matters. The key goes on do_not_email first and the row is deleted second: a failure in
        between leaves the person on both lists, so they are never mailed, and we say "try again" (a retry
        is safe). Deleting first could lose the key and let anyone add them back. A valid tag proves we made
        this key, so it is listed even when no row holds it now (a row removed by hand, say). Forged keys
        cannot fill the list: without the secret nobody can make a valid tag."""
        if not tag_ok(self.secret, key, tag):
            return self._bad_link(req)
        try:
            self.do_not_email.add(key, _stamp(self.clock()))
            self.early_access.remove_key(key)
        except Exception as exc:  # the log line has the type, status and code only: never the key or an address
            _LOG.warning("early access removal failed: %s", _failure(exc))
            return self._unsub_out(req, 502, "Please try again", UNSUB_DOWN)
        return self._unsub_out(req, 200, "You're unsubscribed.", UNSUB_DONE)

    def early_access_csv(self, req: _Req) -> _Out:
        if not self.is_owner(*req.user):  # the same page as an address that does not exist
            return self.not_found(req)
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["email", "requested_at"])
        for row in self.early_access.all():
            writer.writerow(["'" + c if c.startswith(_FORMULA_START) else c for c in row])
        name = f"equanta-early-access-{self.today()}.csv"
        return _Out(200, out.getvalue().encode("utf-8"), "text/csv; charset=utf-8",
                    headers=[("Content-Disposition", f'attachment; filename="{name}"')])

    def usage_page(self, req: _Req) -> _Out:
        if not self.is_owner(*req.user):  # the same page as an address that does not exist
            return self.not_found(req)
        today, recent = self.counters.today(), self.cfg.usage.recent_days
        try:
            summary = summarize(self.counters.rows(since_day(today, recent).isoformat()), today, recent)
        except Exception as exc:  # the page says the counts can't be read; the log line has type, status and code only
            _LOG.warning("usage counts unreadable: %s", _failure(exc))
            summary, status = None, 502
        else:
            status = 200
        page = self.views.usage.render(summary, self.cfg, nonce=req.nonce, csrf=req.csrf, account=req.user[1], tag=self.tag)
        return self.html(page, status)

    # --- sign-in ---

    def _signin_out(self, req: _Req, error: str = "", status: int = 200, email: str = "", retry_in: int = 0) -> _Out:
        # `email` is what was typed in the email field (never the password); the page escapes it.
        # `retry_in` is the whole seconds left of a lockout; only then does the page get it (a page that
        # knows nothing of lockouts is never handed the word).
        extra = {"retry_in": retry_in} if retry_in > 0 else {}
        page = self.views.signin.render(error=error, google=self.auth.google_enabled, email=email,
                                        csrf=req.csrf, nonce=req.nonce, **extra)
        return self.html(page, status)

    def signin_page(self, req: _Req) -> _Out:
        try:
            if (req.cookie("at") or req.cookie("rt")) and self.session(req) is not None:
                return self.redirect(self._landing(req))
        except (AuthError, _Busy):  # the form still shows; submitting it reports the outage
            pass
        # fixed words only: the flag picks a message, nothing from the address reaches the page
        flag = req.ended or req.query().get("expired", "")
        return self._signin_out(req, self.ended_text(flag) if flag in _ENDED_FLAGS else "")

    def _finish_signin(self, req: _Req, s: Session | None, error: str, keep: bool, email: str = "") -> _Out:
        # Counted as sign_in_failed: a wrong password or a Google code that did not work (401), and an account
        # that may not use the site (403). Not counted: a lockout (429), bad input (400: an over-long email, a
        # callback with no code or no verifier cookie) and a CSRF refusal (403 before this runs). Those are not
        # a person failing to sign in, and counting a lockout would let one script fill the number.
        if s is None:
            self.counters.add("sign_in_failed")
            return self._signin_out(req, error, 401, email)
        if not self.is_allowed(s.user_id, s.email):
            self.counters.add("sign_in_failed")
            self.auth.sign_out(s.access_token)
            return self._signin_out(req, NOT_ALLOWED, 403, email)
        self.counters.add("sign_in_ok")
        self._set_session(req, s, login=True, keep=keep)
        return self.redirect(self._landing(req))

    def _client_address(self, req: _Req) -> str:
        return self._address(req.environ)

    def _address(self, environ) -> str:
        direct = environ.get("REMOTE_ADDR", "") or ""
        site = self.cfg.site
        hops = site.trusted_proxy_hops_vercel if os.environ.get("VERCEL") == "1" else site.trusted_proxy_hops
        if hops:  # each trusted proxy appends the address it saw; earlier entries can be faked
            entries = [e.strip() for e in environ.get("HTTP_X_FORWARDED_FOR", "").split(",")]
            if len(entries) >= hops and _ADDRESS.fullmatch(entries[-hops]):
                direct = entries[-hops]
        return self._visitor(direct)

    def _visitor(self, text: str) -> str:
        """One visitor's key: an IPv4 address as is, an IPv4-mapped IPv6 address as its IPv4 address, and
        any other IPv6 address as its leading network (a single connection owns a whole /64)."""
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            return text
        if addr.version == 6:
            if addr.ipv4_mapped is not None:
                return str(addr.ipv4_mapped)
            return str(ipaddress.IPv6Network((int(addr), self.cfg.site.ipv6_prefix_bits), strict=False))
        return str(addr)

    def signin(self, req: _Req) -> _Out:
        form = req.form()
        email = form.get("email", "")
        if len(email) > self.cfg.site.signin_email_max_chars:  # not counted, not sent on
            return self._signin_out(req, EMAIL_TOO_LONG, 400)
        name = " ".join(email.casefold().split())
        address = self._client_address(req)
        site = self.cfg.site
        pair, by_address, by_email = (_digest(kind, *parts) for kind, parts in
                                      (("pair", (name, address)), ("address", (address,)), ("email", (name,))))
        limits = [(pair, site.signin_max_failures), (by_address, site.signin_max_failures),
                  (by_email, site.signin_max_failures_per_email)]
        wait, stamp = self.limiter.attempt(limits)
        if wait:  # locked: the password is not even checked
            minutes = max(1, math.ceil(wait / SECONDS_PER_MINUTE))
            return self._signin_out(req, f"Too many tries. Wait {plural(minutes, 'minute')} and try again.", 429, email,
                                    retry_in=wait)
        try:
            s = self.auth.password(email, form.get("password", ""))
        except BaseException:  # an outage is not a wrong password
            self.limiter.refund([pair, by_address, by_email], stamp)
            raise
        if s is not None:  # right: the try does not count, and the owner's own typos are forgiven
            self.limiter.refund([pair, by_address, by_email], stamp)
            self.limiter.cleared(pair)
        return self._finish_signin(req, s, BAD_SIGNIN, req.keep_choice(), email)

    def google_start(self, req: _Req) -> _Out:
        try:
            url, verifier = self.auth.google_start(f"{self.own_origin(req)}/auth/callback")
        except ValueError:
            return self._signin_out(req, GOOGLE_OFF, 400)
        if urllib.parse.urlsplit(url).scheme not in ("http", "https") or not _TOKEN.fullmatch(verifier):
            raise AuthError(None, reason="odd google start")
        # the verifier waits in a short-lived cookie until Google sends the browser back
        self.add_cookie(req, "pkce", verifier, self.cfg.site.google_verifier_seconds)
        # the sign-in choice waits beside it, as short-lived, and is read back in the callback
        # only the choice is read from the form: any password sent along is ignored, never checked or counted
        keep = "1" if req.keep_choice() else "0"
        self.add_cookie(req, "pkeep", keep, self.cfg.site.google_verifier_seconds)
        return self.redirect(url)

    def google_callback(self, req: _Req) -> _Out:
        query, verifier = req.query(), req.cookie("pkce")
        # The choice comes only from our own cookie, never from the address. If it is missing (it lives as long
        # as the verifier, so that is odd), the shorter, browser-session lifetime is used.
        keep = req.cookie("pkeep") == "1"
        self.clear_cookie(req, "pkce")  # a verifier works once
        self.clear_cookie(req, "pkeep")
        if query.get("error_code") == "signup_disabled":  # a Google account the site has no user for
            return self._signin_out(req, NOT_ALLOWED, 403)
        if query.get("error") == "access_denied" and not query.get("error_code"):  # the person backed out
            return self._signin_out(req, GOOGLE_CANCELLED, 400)
        code = query.get("code", "")
        if not verifier or not _CODE.fullmatch(code):
            return self._signin_out(req, GOOGLE_STALE, 400)
        return self._finish_signin(req, self.auth.google_finish(code, verifier), GOOGLE_STALE, keep)

    def signout(self, req: _Req) -> _Out:
        self._end_on_server(req.cookie("at"), req.cookie("rt"))  # the login ends at the service, not just here
        self._clear_session(req)
        return self.redirect("/")  # the front page

    # --- static files ---

    def static(self, req: _Req, name: str) -> _Out:
        ctype = _STATIC.get(name)
        if ctype is None:
            found = _MK_FILE.fullmatch(name)
            ctype = _MK_TYPES[found.group(1)] if found else None
        if ctype is None:
            return self.not_found(req)
        try:
            data = _static_bytes(name)
        except OSError:  # no such file (or not a file)
            return self.not_found(req)
        # The address that carries this file's own version never changes meaning, so it is kept a year. A missing
        # or old version still gets the file (an open page or a bookmark keeps working), kept only briefly.
        # The version is read from the bytes being sent, not from the kept hash, so a file edited while the
        # server runs (the local preview) is never sent under its old version with the long header.
        if req.query().get("v") == assets.digest(data):
            return _Out(200, data, ctype, cache=f"public, max-age={self.cfg.site.static_immutable_seconds}, immutable")
        return _Out(200, data, ctype, cache=f"public, max-age={self.cfg.site.static_cache_seconds}")

    # --- robots, sitemap, manifest, icons: found at the root, public, cached ---

    def _discovery(self, body: str | bytes, ctype: str) -> _Out:
        data = body.encode("utf-8") if isinstance(body, str) else body
        return _Out(200, data, ctype, cache=f"public, max-age={self.cfg.site.discovery_cache_seconds}")

    def robots(self, req: _Req) -> _Out:
        return self._discovery(seo.robots(self.cfg.site.base_url), seo.ROBOTS_TYPE)

    def security_txt(self, req: _Req) -> _Out:
        """RFC 9116: where to report a security problem. Expires is worked out now, so the file never goes stale."""
        today = datetime.date.fromisoformat(self.today())
        expires = today + datetime.timedelta(days=self.cfg.site.security_txt_days)
        body = (f"Contact: mailto:{urllib.parse.quote(self.cfg.site.contact_email.strip(), safe='@.+-_')}\n"
                f"Expires: {expires.isoformat()}T00:00:00Z\n"
                "Preferred-Languages: en\n")
        return self._discovery(body, seo.ROBOTS_TYPE)

    def sitemap(self, req: _Req) -> _Out:
        return self._discovery(seo.sitemap(self.cfg.site.base_url, self.cfg.site.sitemap_paths), seo.SITEMAP_TYPE)

    def manifest(self, req: _Req) -> _Out:
        s = self.cfg.site
        return self._discovery(seo.manifest(s.theme_color, s.background_color), seo.MANIFEST_TYPE)

    def icon(self, req: _Req) -> _Out:
        name, ctype = seo.ICON_FILES[req.path]
        try:
            data = _static_bytes(f"icons/{name}")
        except OSError:
            return self.not_found(req)
        return self._discovery(data, ctype)


def _static_bytes(name: str) -> bytes:
    return assets.read(name)


def make_site(cfg: Config, stores: Callable[[str], Store], auth: Auth, keys: KeyStore, *,
              secret: bytes, secure_cookies: bool = True, allowed_users=None, tag: str = "",
              config_text: str = "", today: Callable[[], str] = _today, views=None,
              public_origin: str = "", clock: Callable[[], float] = time.time,
              early_access: EarlyAccess | None = None, used_once: UsedOnce | None = None,
              owners=None, do_not_email: DoNotEmail | None = None, screening: bool = True,
              usage: Usage | None = None, account_remover=None, counters: SiteCounters | None = None,
              digest_store: DigestStore | None = None):
    """The WSGI app for the pages. stores(user_id) gives that user's own store.

    `views` has home, portfolio, listing, settings, signin, connect, marketing and
    privacy, each with a render function (the real modules by default). `public_origin`, when set
    (for example "https://equanta.example"), is the site's own address for the
    Google return link and the Origin check; otherwise the Host header is used.
    `clock` gives the time in seconds, for the sign-in lockout and the early-access
    limit. `early_access` keeps the emails from the public page; it is in memory by
    default, and a live site (secure_cookies) must pass one. `used_once` remembers
    approved connect links so each makes one key; same rule. `owners` are the
    emails (or user IDs) that may see the early-access list; a live site must pass
    them, and without any nobody can. `do_not_email` keeps the keys of people who unsubscribed (never
    an address); in memory by default, and a live site must pass one. `screening` says whether the site
    has a field reader; when false the pages say screening on the site is off (make_server_app sets it).
    `usage` and `account_remover`
    (an object with delete_user(user_id); the auth object itself when it has one) let a signed-in user delete their
    account; without them that route refuses and deletes nothing. `counters` keeps the site-wide daily counts
    (numbers only, shown on the owner's Usage page); in memory when not given. `digest_store` keeps each
    account's weekly-email switch (off by default); in memory when not given.
    """
    return _Site(cfg, stores, auth, keys, secret=secret, secure_cookies=secure_cookies,
                 allowed_users=allowed_users, tag=tag, config_text=config_text, today=today,
                 views=views, public_origin=public_origin, clock=clock,
                 early_access=early_access, used_once=used_once, owners=owners, do_not_email=do_not_email,
                 screening=screening, usage=usage, account_remover=account_remover, counters=counters,
                 digest_store=digest_store)
