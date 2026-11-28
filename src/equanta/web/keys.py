"""Personal keys for the hosted version. Only hashes are ever stored."""

import hashlib
import secrets
from typing import Protocol

PREFIX = "eq_"


def new_key() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class KeyStore(Protocol):
    def user_for(self, key_hash: str) -> str | None:
        """The key's owner, or None if unknown or revoked."""

    def add(self, user_id: str, key_hash: str, label: str) -> None: ...

    def revoke(self, user_id: str, key_hash: str) -> bool:
        """Revoke one of this user's own keys. False if there is no such key."""


class MemoryKeyStore:
    def __init__(self) -> None:
        # key_hash -> (user_id, label)
        self._keys: dict[str, tuple[str, str]] = {}

    def user_for(self, key_hash: str) -> str | None:
        entry = self._keys.get(key_hash)
        return entry[0] if entry else None

    def add(self, user_id: str, key_hash: str, label: str) -> None:
        self._keys[key_hash] = (user_id, label)

    def revoke(self, user_id: str, key_hash: str) -> bool:
        entry = self._keys.get(key_hash)
        if entry is None or entry[0] != user_id:
            return False
        del self._keys[key_hash]
        return True


def authenticate(header: str | None, keys: KeyStore) -> str | None:
    """Return the user for an 'Authorization: Bearer eq_...' header, else None."""
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme != "Bearer" or not token.startswith(PREFIX):
        return None
    return keys.user_for(hash_key(token))
