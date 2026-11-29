"""A "used once" list: things that may be claimed a single time, until they expire.

The site uses it so one Connect-this-Mac approval makes one key. The memory
version is the default; the Supabase one (in supabase.py) survives restarts
and works across many server instances. It holds only fixed-size digests.
"""

import threading
import time
from collections.abc import Callable
from typing import Protocol


class UsedOnce(Protocol):
    def claim(self, pair: str, until_epoch: float) -> bool:
        """True only for the first claim of a pair that has not expired.
        The pair is remembered until until_epoch (unix seconds), then forgotten."""


class MemoryUsedOnce:
    """In memory only: a restart forgets. At most max_tracked pairs; the oldest go first."""

    def __init__(self, max_tracked: int, clock: Callable[[], float] = time.time) -> None:
        self._max = max_tracked
        self._clock = clock
        self._used: dict[str, float] = {}  # pair -> when it may be forgotten, oldest first
        self._lock = threading.Lock()

    def claim(self, pair: str, until_epoch: float) -> bool:
        now = self._clock()
        with self._lock:
            for old in [k for k, until in self._used.items() if until <= now]:
                del self._used[old]
            if pair in self._used:
                return False
            while len(self._used) >= self._max:
                del self._used[next(iter(self._used))]
            self._used[pair] = until_epoch
            return True
