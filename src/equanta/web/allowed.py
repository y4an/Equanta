"""Is this user still on the allow-list? Used for personal keys, which carry only a user id.

The list holds emails and user ids. A key knows only the id, so the email is asked from the
sign-in service (with the service key) and the answer is kept for a short time.
"""

import threading
from collections.abc import Callable


class AllowedUsers:
    def __init__(self, allowed: set[str] | None, email_for: Callable[[str], str | None] | None,
                 keep_seconds: float, max_tracked: int, clock: Callable[[], float]):
        # `allowed` is read live (not copied), so the owner's list and this check never disagree
        self.allowed, self.email_for = allowed, email_for
        self.keep, self.max_tracked, self.clock = keep_seconds, max_tracked, clock
        self._seen: dict[str, tuple[float, bool]] = {}  # user id -> (when asked, answer), oldest first
        self._lock = threading.Lock()

    def allows(self, user_id: str) -> bool:
        """True if the user may use the site. Raises AuthError when sign-in cannot say (nothing is kept then)."""
        if self.allowed is None or user_id.casefold() in self.allowed:
            return True
        now = self.clock()
        with self._lock:
            seen = self._seen.get(user_id)
        if seen is not None and now - seen[0] < self.keep:
            return seen[1]
        email = self.email_for(user_id) if self.email_for else None  # no way to ask: fail closed
        ok = email is not None and email.strip().casefold() in self.allowed
        with self._lock:
            self._seen.pop(user_id, None)
            while len(self._seen) >= self.max_tracked:  # full: drop the oldest
                del self._seen[next(iter(self._seen))]
            self._seen[user_id] = (now, ok)
        return ok
