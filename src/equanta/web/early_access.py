"""The early-access list: emails of people who asked to hear when Equanta opens.

Three stores share one small interface. The Supabase one is in supabase.py.
Emails are personal data: nothing here logs them, and errors never hold one.
Each row also keeps an unsubscribe key, so a link can remove the row without
the email ever being in a URL.
"""

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Protocol

FILE_NAME = "early_access.json"
# an unsubscribe key is a SHA-256 HMAC in lower-case hex: 256 bits, always this shape
UNSUB_KEY = re.compile(rf"[0-9a-f]{{{hashlib.sha256().digest_size * 2}}}")


def unsubscribe_key(secret: bytes, email: str) -> str:
    """The key in this email's unsubscribe links. The "unsubscribe" prefix keeps it apart from
    every other value made with the site secret. The key never holds the email."""
    return hmac.new(secret, b"unsubscribe\0" + email.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()


def is_unsub_key(text) -> bool:
    return isinstance(text, str) and UNSUB_KEY.fullmatch(text) is not None


class EarlyAccessFull(Exception):
    """The list is at its size cap, so a new email was not kept."""


class EarlyAccess(Protocol):
    def add(self, email: str, when: str, key: str) -> bool:
        """Keep this email with its unsubscribe key. False if it was already there (the visitor
        still sees success); the stored key stays, and a row that had none gets this one.
        Raises EarlyAccessFull when a new email would pass the size cap."""

    def remove_key(self, key: str) -> bool:
        """Delete the whole row (email, time, key) that holds this key. False if none does."""

    def all(self) -> list[tuple[str, str]]:
        """Every (email, requested_at), oldest first."""

    def recipients(self) -> list[tuple[str, str]]:
        """Every (email, unsubscribe key), oldest first. The key is "" for a row that has none."""


class MemoryEarlyAccess:
    def __init__(self, max_rows: int) -> None:
        self._max = max_rows
        self._rows: dict[str, tuple[str, str]] = {}  # email -> (when, key), in the order added
        self._lock = threading.Lock()

    def add(self, email: str, when: str, key: str) -> bool:
        with self._lock:
            if email in self._rows:
                old_when, old_key = self._rows[email]
                if not old_key:  # a row with no key gets one; a key already there stays
                    self._rows[email] = (old_when, key)
                return False
            if len(self._rows) >= self._max:
                raise EarlyAccessFull()
            self._rows[email] = (when, key)
            return True

    def remove_key(self, key: str) -> bool:
        if not key:
            return False
        with self._lock:
            for email, (_, stored) in self._rows.items():
                if stored == key:
                    del self._rows[email]
                    return True
            return False

    def all(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(email, when) for email, (when, _) in self._rows.items()]

    def recipients(self) -> list[tuple[str, str]]:
        with self._lock:
            return [(email, key) for email, (_, key) in self._rows.items()]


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
        # rows are [email, when, key]; an older file has [email, when] with no key
        if not isinstance(rows, list) or not all(
                isinstance(r, list) and len(r) in (2, 3) and all(isinstance(x, str) for x in r) for r in rows):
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

    def add(self, email: str, when: str, key: str) -> bool:
        with self._locked():
            rows = self._read()
            for i, r in enumerate(rows):
                if r[0] == email:
                    if len(r) == 2 or not r[2]:  # no key yet: it gets one
                        rows[i] = [r[0], r[1], key]
                        self._write(rows)
                    return False
            if len(rows) >= self._max:
                raise EarlyAccessFull()
            self._write(rows + [[email, when, key]])
            return True

    def remove_key(self, key: str) -> bool:
        if not key:
            return False
        with self._locked():
            rows = self._read()
            kept = [r for r in rows if not (len(r) == 3 and r[2] == key)]
            if len(kept) == len(rows):
                return False
            self._write(kept)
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

    def recipients(self) -> list[tuple[str, str]]:
        # a two-element row from an old file has no key, so no link can unsubscribe it (preview data only)
        return [(r[0], r[2] if len(r) == 3 else "") for r in self._read()]
