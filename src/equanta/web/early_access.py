"""The early-access list: emails of people who asked to hear when Equanta opens.

Three stores share one small interface. The Supabase one is in supabase.py.
Emails are personal data: nothing here logs them, and errors never hold one.
Each row also keeps an unsubscribe key, so a link can remove the row without
the email ever being in a URL.

When someone unsubscribes their row is deleted, and only their key goes on the
do-not-email list (a key and a date, never an address). A key is an HMAC of the
address made with the site secret, so it cannot be turned back into the address
without that secret, and a later sign-up with the same address matches it and is
not kept. Changing the secret changes every key, so that list would stop matching:
never rotate the secret without moving the list first.

TODO at public launch: confirm by email before anyone is mailed. A confirmed sign-up
is the only thing that may take a key off do_not_email.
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
DO_NOT_EMAIL_FILE = "do_not_email.json"
# an unsubscribe key is a SHA-256 HMAC in lower-case hex: 256 bits, always this shape
UNSUB_KEY = re.compile(rf"[0-9a-f]{{{hashlib.sha256().digest_size * 2}}}")


def unsubscribe_key(secret: bytes, email: str) -> str:
    """The key in this email's unsubscribe links. The "unsubscribe" prefix keeps it apart from
    every other value made with the site secret. The key never holds the email."""
    return hmac.new(secret, b"unsubscribe\0" + email.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()


# The tag in a link is the first 16 bytes (128 bits) of an HMAC-SHA256, in lower-case hex. Forging one
# online needs about 2**128 guesses, far beyond any rate a server can take, and the link stays short.
# Not a tunable: changing it breaks every link already mailed.
UNSUB_TAG_BYTES = 16
UNSUB_TAG = re.compile(rf"[0-9a-f]{{{UNSUB_TAG_BYTES * 2}}}")


def unsubscribe_tag(secret: bytes, key: str) -> str:
    """The self-check in an unsubscribe link, made from the key. Its own prefix keeps it apart from
    the key itself and from every other value made with the site secret. The server can tell a forged
    link from a real one without asking a store."""
    mac = hmac.new(secret, b"unsubscribe-tag\0" + key.encode("ascii", "replace"), hashlib.sha256)
    return mac.digest()[:UNSUB_TAG_BYTES].hex()


def tag_ok(secret: bytes, key: str, tag: str) -> bool:
    """Does this tag belong to this key? Constant-time, and False for anything but a well-formed tag."""
    if not (is_unsub_key(key) and isinstance(tag, str) and UNSUB_TAG.fullmatch(tag)):
        return False
    return hmac.compare_digest(unsubscribe_tag(secret, key).encode("ascii"), tag.encode("ascii"))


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

    def has_key(self, key: str) -> bool:
        """Is there a row that holds this key?"""

    def full(self) -> bool:
        """Is the list at its size cap, so that a new email would be refused?"""

    def all(self) -> list[tuple[str, str]]:
        """Every (email, requested_at), oldest first."""

    def recipients(self) -> list[tuple[str, str]]:
        """Every (email, unsubscribe key), oldest first. The key is "" for a row that has none."""


class DoNotEmail(Protocol):
    """Keys of people who unsubscribed. Only the key and the date, never an address."""

    def add(self, key: str, when: str) -> None:
        """Remember this key (a repeat is ignored). Raises ValueError for anything but a well-formed key."""

    def has(self, key: str) -> bool:
        """Is this key on the list? False for a malformed key."""


class MemoryDoNotEmail:
    def __init__(self) -> None:
        self._keys: dict[str, str] = {}  # key -> when
        self._lock = threading.Lock()

    def add(self, key: str, when: str) -> None:
        if not is_unsub_key(key):
            raise ValueError("not an unsubscribe key")
        with self._lock:
            self._keys.setdefault(key, when)

    def has(self, key: str) -> bool:
        with self._lock:
            return is_unsub_key(key) and key in self._keys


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

    def has_key(self, key: str) -> bool:
        with self._lock:
            return bool(key) and any(stored == key for _, stored in self._rows.values())

    def full(self) -> bool:
        with self._lock:
            return len(self._rows) >= self._max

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

    def has_key(self, key: str) -> bool:
        return bool(key) and any(len(r) == 3 and r[2] == key for r in self._read())

    def full(self) -> bool:
        return len(self._read()) >= self._max

    def _write(self, rows: list[list[str]]) -> None:
        _write_json(self.folder, self.path, rows, ".early-access-")

    def all(self) -> list[tuple[str, str]]:
        return [(r[0], r[1]) for r in self._read()]

    def recipients(self) -> list[tuple[str, str]]:
        # a two-element row from an old file has no key, so no link can unsubscribe it (preview data only)
        return [(r[0], r[2] if len(r) == 3 else "") for r in self._read()]


def _write_json(folder: Path, path: Path, rows: list[list[str]], prefix: str) -> None:
    # all or nothing, and readable only by you
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class FileDoNotEmail:
    """A JSON file of [key, date] rows in the preview folder, apart from the early-access file."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / DO_NOT_EMAIL_FILE

    def _read(self) -> list[list[str]]:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        if not isinstance(rows, list) or not all(
                isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r) and is_unsub_key(r[0])
                for r in rows):
            raise ValueError("the do-not-email file is not in the expected form")  # never overwrite it
        return rows

    @contextlib.contextmanager
    def _locked(self):
        fd = os.open(self.folder / ".do_not_email.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def add(self, key: str, when: str) -> None:
        if not is_unsub_key(key):
            raise ValueError("not an unsubscribe key")
        with self._locked():
            rows = self._read()
            if not any(r[0] == key for r in rows):
                _write_json(self.folder, self.path, rows + [[key, when]], ".do-not-email-")

    def has(self, key: str) -> bool:
        # an unreadable file raises: it must never be taken to mean "nobody is listed"
        return is_unsub_key(key) and any(r[0] == key for r in self._read())
