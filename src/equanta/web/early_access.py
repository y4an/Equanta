"""The early-access list: emails of people who asked to hear when Equanta opens.

Three stores share one small interface. The Supabase one is in supabase.py.
Emails are personal data: nothing here logs them, and errors never hold one.
"""

import contextlib
import fcntl
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Protocol

FILE_NAME = "early_access.json"


class EarlyAccessFull(Exception):
    """The list is at its size cap, so a new email was not kept."""


class EarlyAccess(Protocol):
    def add(self, email: str, when: str) -> bool:
        """Keep this email. False if it was already there (the visitor still sees success).
        Raises EarlyAccessFull when a new email would pass the size cap."""

    def all(self) -> list[tuple[str, str]]:
        """Every (email, requested_at), oldest first."""


class MemoryEarlyAccess:
    def __init__(self, max_rows: int) -> None:
        self._max = max_rows
        self._rows: dict[str, str] = {}  # email -> when, in the order added
        self._lock = threading.Lock()

    def add(self, email: str, when: str) -> bool:
        with self._lock:
            if email in self._rows:
                return False
            if len(self._rows) >= self._max:
                raise EarlyAccessFull()
            self._rows[email] = when
            return True

    def all(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._rows.items())


class FileEarlyAccess:
    """A JSON file in the preview folder, written atomically and readable only by you."""

    def __init__(self, folder: Path, max_rows: int):
        self._max = max_rows
        self.folder = Path(folder)
        self.path = self.folder / FILE_NAME

    def _read(self) -> list[list[str]]:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        if not isinstance(rows, list) or not all(
                isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r) for r in rows):
            raise ValueError("the early-access file is not in the expected form")  # never overwrite it
        return rows

    @contextlib.contextmanager
    def _locked(self):
        # one writer at a time, across threads and processes
        fd = os.open(self.folder / ".early_access.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def add(self, email: str, when: str) -> bool:
        with self._locked():
            rows = self._read()
            if any(r[0] == email for r in rows):
                return False
            if len(rows) >= self._max:
                raise EarlyAccessFull()
            self._write(rows + [[email, when]])
            return True

    def _write(self, rows: list[list[str]]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.folder, prefix=".early-access-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False)
                f.write("\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)  # all or nothing
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def all(self) -> list[tuple[str, str]]:
        return [(r[0], r[1]) for r in self._read()]
