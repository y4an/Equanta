"""The real site, put together from environment settings (the live twin of preview.py).

Settings, all read from the environment and never from a file:
  SUPABASE_URL               the project address, https://<ref>.supabase.co (no path)
  SUPABASE_ANON_KEY          the public (anon) key, used for sign-in
  SUPABASE_SERVICE_ROLE_KEY  the service key the server uses for the database
  ANTHROPIC_API_KEY          OPTIONAL: the key for the field reader. Left out (or empty), screening on the
                             site is off and the site says so; screening then runs on the owner's Mac with
                             Claude Code. A value that is present but malformed is an error, not a switch-off
  EQUANTA_SECRET             the signing secret, written as hex (for example from
                             `python -c "import secrets; print(secrets.token_hex(32))"`);
                             at least [site].secret_min_bytes bytes once decoded.
                             NEVER ROTATE IT without a migration: it also makes every email's
                             unsubscribe key, so a new secret changes every key and the
                             do_not_email list (keys of people who unsubscribed) stops matching
  EQUANTA_PUBLIC_ORIGIN      the site's own address: https://host[:port], ASCII only (punycode for
                             other letters), no path or query, and no :443
  EQUANTA_ALLOWED_USERS      emails that may sign in, comma separated
  EQUANTA_OWNER_EMAILS       emails that may download the early-access list (other people's
                             emails), comma separated; each must also be in EQUANTA_ALLOWED_USERS
  RESEND_API_KEY             OPTIONAL: the mail provider's key for the weekly email. Left out (or empty), the
                             weekly email's run says "not configured" and sends nothing
  CRON_SECRET                OPTIONAL: what the host's scheduler sends to start the weekly email run
                             (as `Authorization: Bearer <secret>`). Left out, the run answers 401 to everyone
  EQUANTA_CONFIG             optional: another config.toml than the repo's own

`app` is the module-level WSGI entry a host imports. It builds on the first
request. Standard library plus the optional anthropic package only (the site starts without it,
but a build with a key set then fails with a clear message).
"""

import http.client
import os
import re
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path

try:
    import anthropic
except ImportError:  # only the `web` extra has it; the site must still start, and say so when a key needs it
    anthropic = None

from ..config import Config, ConfigError, is_https_origin, load_config
from ..store import Store
from .auth import _TOKEN, SupabaseAdmin, SupabaseAuth
from .counters import SiteCounters
from .keys import KeyStore
from .mail import ResendMailer
from .server import make_server_app
from .supabase import (Rest, SupabaseCounters, SupabaseDigest, SupabaseDoNotEmail, SupabaseEarlyAccess, SupabaseKeys,
                       SupabaseStore, SupabaseUsage, SupabaseUsedOnce)

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config.toml"
FIXED_REPLY = "The site is not set up yet."  # the only thing a visitor sees when the build fails
PACKAGE_MISSING = "The anthropic package is not installed (install the web extra)."
_EMAIL = re.compile(r"[^@\s,]+@[^@\s,]+")


class LiveConfigError(ValueError):
    """Settings are missing or bad. Holds the variable names only, never a value."""

    def __init__(self, names: list[str]):
        self.names = list(names)
        super().__init__("Missing or invalid settings: " + ", ".join(self.names) + ".")


class MissingPackageError(Exception):
    """The anthropic package is not installed (it comes with the `web` extra). Holds no value."""

    def __init__(self):
        super().__init__(PACKAGE_MISSING)


def _text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    return value.strip() if isinstance(value, str) else ""


def _secret(text: str, min_bytes: int) -> bytes | None:
    # hex only, so there is one way to write it down
    if not re.fullmatch(r"[0-9A-Fa-f]+", text) or len(text) % 2:
        return None
    raw = bytes.fromhex(text)
    return raw if len(raw) >= min_bytes else None


def _origin(text: str) -> str | None:
    """https://host[:port], ASCII only, and no explicit default port (browsers leave it out of the Origin header)."""
    if not text.isascii() or not is_https_origin(text):
        return None
    return None if urllib.parse.urlsplit(text).port == http.client.HTTPS_PORT else text


def _users(text: str) -> list[str] | None:
    names = [u.strip() for u in text.split(",") if u.strip()]
    return names if names and all(_EMAIL.fullmatch(u) for u in names) else None


def _settings(env: Mapping[str, str], cfg: Config) -> dict:
    """The checked settings, or a LiveConfigError naming every bad variable."""
    bad: list[str] = []
    got: dict = {}

    def need(name: str, check=lambda v: v):
        value = _text(env, name)
        checked = check(value) if value else None
        if checked is None or checked == "":
            bad.append(name)
        else:
            got[name] = checked

    base = lambda v: v.rstrip("/") if is_https_origin(v.rstrip("/")) else None  # a pasted trailing slash is fine
    token = lambda v: v if _TOKEN.fullmatch(v) else None  # the characters a header may carry
    need("SUPABASE_URL", base)
    need("SUPABASE_ANON_KEY", token)
    need("SUPABASE_SERVICE_ROLE_KEY", token)
    need("EQUANTA_SECRET", lambda v: _secret(v, cfg.site.secret_min_bytes))
    need("EQUANTA_PUBLIC_ORIGIN", _origin)
    need("EQUANTA_ALLOWED_USERS", _users)
    need("EQUANTA_OWNER_EMAILS", _users)
    if _text(env, "ANTHROPIC_API_KEY"):  # optional: absent or empty means no reader; a malformed one is a mistake
        need("ANTHROPIC_API_KEY", token)
    for name in ("RESEND_API_KEY", "CRON_SECRET"):  # optional too: absent or empty means off, malformed is a mistake
        if _text(env, name):
            need(name, token)
    allowed = {u.casefold() for u in got.get("EQUANTA_ALLOWED_USERS", [])}
    if "EQUANTA_OWNER_EMAILS" in got:
        got["EQUANTA_OWNER_EMAILS"] = [u.casefold() for u in got["EQUANTA_OWNER_EMAILS"]]
        if "EQUANTA_ALLOWED_USERS" in got and not set(got["EQUANTA_OWNER_EMAILS"]) <= allowed:
            bad.append("EQUANTA_OWNER_EMAILS")  # an owner who cannot sign in is a mistake
    if bad:
        raise LiveConfigError(sorted(bad))
    return got


def build_live_app(env: Mapping[str, str], cfg: Config, config_text: str):
    """The WSGI app for the real site. Nothing here calls the network."""
    s = _settings(env, cfg)
    try:
        rest = Rest(s["SUPABASE_URL"], s["SUPABASE_SERVICE_ROLE_KEY"], cfg.online.db_timeout_seconds)
        auth = SupabaseAuth(s["SUPABASE_URL"], s["SUPABASE_ANON_KEY"], timeout=cfg.online.auth_timeout_seconds,
                            max_response_bytes=cfg.online.auth_max_response_bytes)
        admin = SupabaseAdmin(s["SUPABASE_URL"], s["SUPABASE_SERVICE_ROLE_KEY"], timeout=cfg.online.auth_timeout_seconds,
                              max_response_bytes=cfg.online.auth_max_response_bytes)
    except ValueError:  # the messages never hold a value; the checks above make this unlikely
        raise LiveConfigError(["SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY"]) from None
    reader = None  # no key: no reader, and /api/screen says screening on the site is off
    if s.get("ANTHROPIC_API_KEY"):
        if anthropic is None:  # the package is only needed once a key is set
            raise MissingPackageError()
        reader = anthropic.Anthropic(api_key=s["ANTHROPIC_API_KEY"], timeout=cfg.online.reader_timeout_seconds,
                                     max_retries=cfg.online.reader_max_retries,
                                     # like the other clients: no proxy settings from the environment
                                     http_client=anthropic.DefaultHttpxClient(trust_env=False))

    def stores(user_id: str) -> Store:
        return SupabaseStore(rest, user_id, cfg)

    keys: KeyStore = SupabaseKeys(rest)
    try:
        mailer = ResendMailer(s.get("RESEND_API_KEY"), cfg.digest.api_url, cfg.digest.send_timeout_seconds,
                              cfg.digest.idempotency_max_chars)
    except ValueError:  # the key was checked above; this is the configured address, which holds no secret
        raise LiveConfigError(["EQUANTA_CONFIG"]) from None
    return make_server_app(
        cfg, stores, auth, keys, SupabaseUsage(rest), reader,
        secret=s["EQUANTA_SECRET"], secure_cookies=True, public_origin=s["EQUANTA_PUBLIC_ORIGIN"],
        allowed_users=s["EQUANTA_ALLOWED_USERS"], owners=s["EQUANTA_OWNER_EMAILS"], config_text=config_text,
        early_access=SupabaseEarlyAccess(rest, cfg.site.early_access_page_rows, cfg.site.early_access_max_rows),
        used_once=SupabaseUsedOnce(rest),
        account_remover=admin,  # deletes the sign-in user last, with the service key
        do_not_email=SupabaseDoNotEmail(rest),  # keys of people who unsubscribed; see the secret note above
        digest_store=SupabaseDigest(rest, cfg.site.early_access_page_rows),  # the weekly email's switch and sent weeks
        mailer=mailer, cron_secret=s.get("CRON_SECRET", ""),
        # daily numbers for the Usage page, over their own short-timeout connection
        counters=SiteCounters(SupabaseCounters(Rest(s["SUPABASE_URL"], s["SUPABASE_SERVICE_ROLE_KEY"],
                                                    cfg.usage.timeout_seconds)), cfg.usage.keep_months),
    )


def _load(env: Mapping[str, str], config_path: Path | None) -> tuple[Config, str]:
    path = config_path or Path(_text(env, "EQUANTA_CONFIG") or REPO_CONFIG)
    try:
        return load_config(path), path.read_text(encoding="utf-8")
    except (OSError, ConfigError, ValueError):
        raise LiveConfigError(["EQUANTA_CONFIG"]) from None  # the path and the file's text stay out of the log


class _Cooling(Exception):
    """A build failed a moment ago, so there is no new try yet."""


class LiveApp:
    """The WSGI app a host imports. It builds on the first request. After a failed build it answers
    the fixed 500 until [site].live_retry_seconds have passed, then tries again."""

    def __init__(self, env: Mapping[str, str] | None = None, config_path: Path | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self._env = env  # None means os.environ, read when the build runs
        self._config_path = config_path
        self._clock = clock
        self._app = None
        self._cfg: Config | None = None  # kept once it loads, for the retry wait
        self._text = ""
        self._failed_at: float | None = None
        self._config_failed = False  # the last try failed on the config file itself
        self._lock = threading.Lock()  # one build at a time; a request that waited finds the app ready

    def _build(self):
        with self._lock:
            if self._app is not None:
                return self._app
            now = self._clock()
            if self._cfg is not None and self._failed_at is not None and \
                    now - self._failed_at < self._cfg.site.live_retry_seconds:
                raise _Cooling()
            env = os.environ if self._env is None else self._env
            try:
                if self._cfg is None:
                    try:
                        self._cfg, self._text = _load(env, self._config_path)
                    except LiveConfigError:
                        # no retry wait is known without the config; the file read is cheap, so try again
                        # next time, but say it only once
                        if not self._config_failed:
                            self._config_failed = True
                            raise
                        raise _Cooling() from None
                    self._config_failed = False
                self._app = build_live_app(env, self._cfg, self._text)
            except _Cooling:
                raise
            except BaseException:
                self._failed_at = now  # the next try waits; only this first failure is logged
                raise
            return self._app

    def __call__(self, environ, start_response):
        app = self._app
        if app is None:
            try:
                app = self._build()
            except _Cooling:
                return self._not_ready(start_response)
            except LiveConfigError as e:
                print(f"equanta: site not set up. {e}", file=sys.stderr, flush=True)
                return self._not_ready(start_response)
            except MissingPackageError as e:
                print(f"equanta: site not set up. {e}", file=sys.stderr, flush=True)
                return self._not_ready(start_response)
            except Exception as e:  # the type only: the text could hold a value
                print(f"equanta: site build failed ({type(e).__name__}).", file=sys.stderr, flush=True)
                return self._not_ready(start_response)
        return app(environ, start_response)

    @staticmethod
    def _not_ready(start_response):
        body = FIXED_REPLY.encode("utf-8")
        start_response("500 Internal Server Error", [("Content-Type", "text/plain; charset=utf-8"),
                                                     ("Content-Length", str(len(body))),
                                                     ("Cache-Control", "no-store")])
        return [body]


app = LiveApp()
