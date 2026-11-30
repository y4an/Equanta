"""Personal keys for the hosted version. Only hashes are ever stored."""

import datetime
import hashlib
import re
import secrets
import threading
from collections.abc import Callable
from typing import Protocol

PREFIX = "eq_"
KEY_ID_CHARS = 16  # a key's public id is the first 16 hex characters of its hash
_KEY_ID = re.compile(rf"[0-9a-f]{{{KEY_ID_CHARS}}}")


def new_key() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def key_id(key_hash: str) -> str:
    """The short public id of a key. It is not enough to use the key."""
    return key_hash[:KEY_ID_CHARS]


def is_key_id(text: object) -> bool:
    return isinstance(text, str) and _KEY_ID.fullmatch(text) is not None


class TooManyKeysError(Exception):
    """The user already holds the most keys allowed."""


class KeyStore(Protocol):
    def user_for(self, key_hash: str) -> str | None:
        """The key's owner, or None if unknown or revoked."""

    def add(self, user_id: str, key_hash: str, label: str, limit: int | None = None) -> None:
        """Store a key. With a limit, the count and the insert are one atomic step, and a user
        already holding `limit` live keys gets TooManyKeysError instead."""

    def revoke(self, user_id: str, key_hash: str) -> bool:
        """Revoke one of this user's own keys. False if there is no such key."""

    def list(self, user_id: str) -> list[tuple[str, str, str]]:
        """This user's live keys as (key_id, label, created date), oldest first."""

    def revoke_id(self, user_id: str, key_id: str) -> bool:
        """Revoke one of this user's own keys by its short id. False if there is no such key."""

    def delete_user(self, user_id: str) -> None:
        """Remove every key row this user has, live and revoked. Safe to repeat."""

    def revoke_all(self, user_id: str) -> None:
        """Stop every live key this user has, keeping the rows. Safe to repeat."""


def _today() -> str:
    return datetime.date.today().isoformat()


class MemoryKeyStore:
    def __init__(self, today: Callable[[], str] = _today) -> None:
        # key_hash -> (user_id, label, created date)
        self._keys: dict[str, tuple[str, str, str]] = {}
        self._today = today
        self._lock = threading.Lock()

    def user_for(self, key_hash: str) -> str | None:
        entry = self._keys.get(key_hash)
        return entry[0] if entry else None

    def add(self, user_id: str, key_hash: str, label: str, limit: int | None = None) -> None:
        with self._lock:
            if limit is not None and sum(1 for owner, _, _ in self._keys.values() if owner == user_id) >= limit:
                raise TooManyKeysError()
            self._keys[key_hash] = (user_id, label, self._today())

    def list(self, user_id: str) -> list[tuple[str, str, str]]:
        return [(key_id(h), label, created) for h, (owner, label, created) in self._keys.items() if owner == user_id]

    def revoke_id(self, user_id: str, key_id: str) -> bool:
        if not is_key_id(key_id):
            return False
        with self._lock:
            for h, (owner, _, _) in tuple(self._keys.items()):
                if owner == user_id and h.startswith(key_id):
                    del self._keys[h]
                    return True
        return False

    def delete_user(self, user_id: str) -> None:
        with self._lock:
            for h in [h for h, (owner, _, _) in self._keys.items() if owner == user_id]:
                del self._keys[h]

    def revoke_all(self, user_id: str) -> None:
        # in memory a revoked key is simply gone
        with self._lock:
            for h in [h for h, (owner, _, _) in self._keys.items() if owner == user_id]:
                del self._keys[h]

    def revoke(self, user_id: str, key_hash: str) -> bool:
        with self._lock:
            entry = self._keys.get(key_hash)
            if entry is None or entry[0] != user_id:
                return False
            del self._keys[key_hash]
            return True


_KEY_CHARS = re.compile(r"[A-Za-z0-9_-]+")


def key_in(header: str | None, max_chars: int) -> str | None:
    """The key in an 'Authorization: Bearer eq_...' header if it could be a key at all (right shape and
    size), else None. A cheap check, so junk never costs a database call."""
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme != "Bearer" or not token.startswith(PREFIX) or len(token) > max_chars:
        return None
    return token if _KEY_CHARS.fullmatch(token[len(PREFIX):]) else None


def authenticate(header: str | None, keys: KeyStore) -> str | None:
    """Return the user for an 'Authorization: Bearer eq_...' header, else None."""
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme != "Bearer" or not token.startswith(PREFIX):
        return None
    return keys.user_for(hash_key(token))
