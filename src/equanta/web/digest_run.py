"""The weekly digest run: which accounts get the email, and the one URL the host's scheduler calls.

`DigestStore` keeps two things per account: whether the weekly email is on (off until the owner of the
account turns it on in Settings) and which ISO weeks were already sent. `DigestRunner.run` builds and sends
one email per account that is on and not yet sent this week, and records the week only after the mail
provider accepted the message, so a failed send is retried by the next run and a repeat run never sends
twice (the provider is also given an idempotency key, digest/<user>/<ISO week>).

The recipient is the account's own sign-in address, looked up with the service key, and nothing else:
no address is stored here, passed in a request or written to a log. The run fetches no listing pages.

`make_digest_app` is the WSGI app for GET /api/digest/run. It answers 401 unless the request carries
`Authorization: Bearer <CRON_SECRET>` (compared in constant time); with no secret set it always answers 401.
"""

import datetime
import hmac
import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ..config import Config, is_https_origin
from ..digest import build_digest
from ..report import DISCLAIMER
from ..store import Store
from .auth import AuthError
from .counters import SiteCounters
from .mail import MailError, Mailer, compose_digest

DIGEST_PATH = "/api/digest/run"
_LOG = logging.getLogger(__name__)
UNAUTHORIZED = "Not allowed."
NOT_CONFIGURED = "not configured"


def iso_week(day: datetime.date) -> str:
    """'2026-W50': the ISO year and week, so a week that crosses New Year is one week."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


class DigestStore(Protocol):
    def is_on(self, user_id: str) -> bool: ...
    def set_on(self, user_id: str, on: bool) -> None: ...
    def due(self, week: str) -> list[str]:
        """Account ids with the email on and nothing sent for this week yet."""
    def mark_sent(self, user_id: str, week: str) -> None: ...
    def delete_user(self, user_id: str) -> None: ...


class MemoryDigestStore:
    """For tests and the local preview: kept in memory, gone on restart."""

    def __init__(self) -> None:
        self._on: set[str] = set()
        self._sent: set[tuple[str, str]] = set()
        self._lock = threading.Lock()

    def is_on(self, user_id: str) -> bool:
        with self._lock:
            return user_id in self._on

    def set_on(self, user_id: str, on: bool) -> None:
        with self._lock:
            (self._on.add if on else self._on.discard)(user_id)

    def due(self, week: str) -> list[str]:
        with self._lock:
            return sorted(u for u in self._on if (u, week) not in self._sent)

    def mark_sent(self, user_id: str, week: str) -> None:
        with self._lock:
            self._sent.add((user_id, week))

    def delete_user(self, user_id: str) -> None:
        with self._lock:
            self._on.discard(user_id)
            self._sent = {p for p in self._sent if p[0] != user_id}


@dataclass
class RunResult:
    status: str  # "ok", or "not configured" when there is no mail key (nothing was sent)
    week: str = ""
    sent: int = 0
    skipped: int = 0  # not allowed any more, no address, or nothing to say this week
    failed: int = 0  # will be tried again by the next run
    more: int = 0  # accounts left over because of the per-run cap


class DigestRunner:
    def __init__(self, cfg: Config, store: DigestStore, mailer: Mailer, stores: Callable[[str], Store], *,
                 allows: Callable[[str], bool], email_for: Callable[[str], str | None] | None,
                 origin: str, today: Callable[[], str]):
        self.cfg, self.store, self.mailer, self.stores = cfg, store, mailer, stores
        self.allows, self.email_for, self.origin, self.today = allows, email_for, origin, today

    def run(self) -> RunResult:
        # no mail key, or no secure site address to put in the links: nothing is sent
        if not getattr(self.mailer, "configured", True) or not is_https_origin(self.origin):
            _LOG.warning("weekly email: not configured, nothing sent")
            return RunResult(NOT_CONFIGURED)
        day = datetime.date.fromisoformat(self.today())
        week = iso_week(day)
        due = self.store.due(week)
        result = RunResult("ok", week, more=max(0, len(due) - self.cfg.digest.max_per_run))
        for uid in due[: self.cfg.digest.max_per_run]:
            try:
                outcome = self._one(uid, day, week)
            except Exception as exc:  # one account's trouble never stops the others; the type only is logged
                _LOG.warning("weekly email: one account failed (%s)", type(exc).__name__)
                outcome = "failed"
            if outcome == "sent":
                result.sent += 1
            elif outcome == "skipped":
                result.skipped += 1
            else:
                result.failed += 1
        _LOG.info("weekly email %s: %d sent, %d skipped, %d failed, %d left", week, result.sent,
                  result.skipped, result.failed, result.more)
        return result

    def _one(self, uid: str, day: datetime.date, week: str) -> str:
        try:
            if not self.allows(uid):  # off the allow-list: no mail, and the switch stays as it is
                return "skipped"
            email = self.email_for(uid) if self.email_for else None
        except AuthError:
            return "failed"
        if not email:
            return "skipped"
        digest = build_digest(self.stores(uid).read(), day.isoformat(), self.cfg, self.origin)
        if digest is None:  # nothing to say: no email, and the week stays open
            return "skipped"
        message = compose_digest(email, digest.subject, digest.text, digest.html,
                                 from_address=self.cfg.digest.from_address)
        try:
            self.mailer.send(message, f"digest/{uid}/{week}")
        except MailError:
            return "failed"
        try:
            self.store.mark_sent(uid, week)  # only after the provider accepted it
        except Exception as exc:
            _LOG.warning("weekly email: could not record a sent week (%s)", type(exc).__name__)
            return "failed"
        return "sent"


_STATUS_TEXT = {200: "OK", 401: "Unauthorized", 405: "Method Not Allowed", 502: "Bad Gateway"}


def make_digest_app(runner: DigestRunner, cron_secret: str, counters: SiteCounters | None = None):
    """GET /api/digest/run. Only the host's scheduler knows the secret; any other caller gets 401."""
    expected = f"Bearer {cron_secret}".encode("utf-8") if cron_secret else None

    def reply(start_response, status: int, body: dict, extra=()):
        payload = json.dumps(body).encode("utf-8")
        start_response(f"{status} {_STATUS_TEXT[status]}", [
            ("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(payload))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), *extra])
        return [payload]

    def app(environ, start_response):
        if environ.get("REQUEST_METHOD") != "GET":
            return reply(start_response, 405, {"error": "That method is not allowed here."}, [("Allow", "GET")])
        got = environ.get("HTTP_AUTHORIZATION", "").encode("utf-8", "replace")
        if expected is None or not hmac.compare_digest(got, expected):
            return reply(start_response, 401, {"error": UNAUTHORIZED})
        try:
            result = runner.run()
        except Exception as exc:  # the store or the clock failed: say so, show nothing else
            _LOG.warning("weekly email run failed (%s)", type(exc).__name__)
            if counters is not None:
                counters.add("error_5xx")
            return reply(start_response, 502, {"error": "The run could not finish. Nothing was recorded as sent."})
        body = {"status": result.status, "week": result.week, "sent": result.sent, "skipped": result.skipped,
                "failed": result.failed, "left_for_next_run": result.more, "disclaimer": DISCLAIMER}
        if result.failed:  # visible in the host's cron log, and counted as a server error
            if counters is not None:
                counters.add("error_5xx")
            return reply(start_response, 502, body)
        return reply(start_response, 200, body)

    return app
