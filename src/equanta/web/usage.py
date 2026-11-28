"""Monthly usage counter, per user. The month is "YYYY-MM"."""

from typing import Protocol


class Usage(Protocol):
    def count(self, user_id: str, month: str) -> int: ...

    def bump(self, user_id: str, month: str) -> int:
        """Add one and return the new count."""


class MemoryUsage:
    def __init__(self) -> None:
        self._counts: dict[tuple[str, str], int] = {}

    def count(self, user_id: str, month: str) -> int:
        return self._counts.get((user_id, month), 0)

    def bump(self, user_id: str, month: str) -> int:
        n = self.count(user_id, month) + 1
        self._counts[(user_id, month)] = n
        return n
