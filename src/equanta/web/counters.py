"""Site-wide daily counters: how many screens, sign-ins and errors, never who or what.

A row is (day, kind, count). There is no listing text, name, email, address or user id here. The kinds are a
fixed list, so nothing a visitor types can become a row. A counter failure is logged and the request goes on.
"""

import datetime
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

_LOG = logging.getLogger(__name__)

KINDS = ("screen", "sign_in_ok", "sign_in_failed", "early_access_signup", "account_deleted", "error_5xx")
LABELS = {  # plain words for the Usage page
    "screen": "Screens run",
    "sign_in_ok": "Sign-ins",
    "sign_in_failed": "Failed sign-ins",
    "early_access_signup": "Early-access sign-ups",
    "account_deleted": "Accounts deleted",
    "error_5xx": "Server errors",
}
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def valid_row(day, kind, count) -> bool:
    """A row read back from a store that the page may show."""
    return (isinstance(day, str) and bool(_DAY.fullmatch(day)) and kind in KINDS
            and isinstance(count, int) and not isinstance(count, bool) and count >= 0)


class CounterStore(Protocol):
    def bump(self, day: str, kind: str, oldest: str) -> None:
        """Add one to (day, kind). Rows older than `oldest` (a day) may be deleted."""

    def rows(self, since: str) -> list[tuple[str, str, int]]:
        """Every (day, kind, count) from `since` (a day) on."""


class MemoryCounterStore:
    def __init__(self) -> None:
        self._counts: dict[tuple[str, str], int] = {}

    def bump(self, day: str, kind: str, oldest: str) -> None:
        new = (day, kind) not in self._counts
        self._counts[(day, kind)] = self._counts.get((day, kind), 0) + 1
        if new:  # same rule as the database function: a new row is the moment to tidy
            self._counts = {k: n for k, n in self._counts.items() if k[0] >= oldest}

    def rows(self, since: str) -> list[tuple[str, str, int]]:
        return [(d, k, n) for (d, k), n in sorted(self._counts.items()) if d >= since]


def oldest_day(today: datetime.date, keep_months: int) -> datetime.date:
    """The first day of the month `keep_months` months before this one: nothing earlier is kept."""
    year, month = divmod(today.year * 12 + today.month - 1 - keep_months, 12)
    return datetime.date(year, month + 1, 1)


class SiteCounters:
    """What the site calls. `add` never raises for a store failure; `rows` does, so the page can say so."""

    def __init__(self, store: CounterStore, keep_months: int, clock: Callable[[], float] = time.time):
        self.store, self.keep_months, self.clock = store, keep_months, clock

    def today(self) -> datetime.date:
        return datetime.datetime.fromtimestamp(self.clock(), datetime.timezone.utc).date()

    def add(self, kind: str) -> None:
        if kind not in KINDS:  # a code mistake, not a runtime failure: never a free-text kind
            raise ValueError(f"unknown counter kind {kind!r}")
        today = self.today()
        try:
            self.store.bump(today.isoformat(), kind, oldest_day(today, self.keep_months).isoformat())
        except Exception as exc:  # type, status and code only: never a message that could hold a value
            parts = [type(exc).__name__]
            status, code = getattr(exc, "status", None), getattr(exc, "code", None)
            if isinstance(status, int) and not isinstance(status, bool):
                parts.append(f"status {status}")
            if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_]{1,20}", code):
                parts.append(f"code {code}")
            _LOG.warning("counter failed: %s", " ".join(parts))

    def rows(self, since: str) -> list[tuple[str, str, int]]:
        return self.store.rows(since)


@dataclass(frozen=True)
class Summary:
    this_label: str
    last_label: str
    this_month: dict[str, int]
    last_month: dict[str, int]
    days: list[tuple[str, dict[str, int]]]  # newest first, each with every kind


def since_day(today: datetime.date, recent_days: int) -> datetime.date:
    """How far back the Usage page needs rows: last month's first day, or the daily table's start."""
    table_start = today - datetime.timedelta(days=recent_days - 1)
    return min(oldest_day(today, 1), table_start)


def summarize(rows: list[tuple[str, str, int]], today: datetime.date, recent_days: int) -> Summary:
    first_this = today.replace(day=1)
    first_last = oldest_day(today, 1)
    this_month = dict.fromkeys(KINDS, 0)
    last_month = dict.fromkeys(KINDS, 0)
    by_day: dict[str, dict[str, int]] = {}
    for day, kind, count in rows:
        if not valid_row(day, kind, count):
            continue
        if day >= first_this.isoformat():
            this_month[kind] += count
        elif day >= first_last.isoformat():
            last_month[kind] += count
        by_day.setdefault(day, dict.fromkeys(KINDS, 0))[kind] += count
    days = []
    for back in range(recent_days):
        day = (today - datetime.timedelta(days=back)).isoformat()
        days.append((day, by_day.get(day, dict.fromkeys(KINDS, 0))))
    return Summary(f"{first_this:%B %Y}", f"{first_last:%B %Y}", this_month, last_month, days)
