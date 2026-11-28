import pytest

from equanta.web.keys import MemoryKeyStore, authenticate, hash_key, new_key
from equanta.web.usage import MemoryUsage


def test_new_keys_differ_and_prefixed():
    a, b = new_key(), new_key()
    assert a != b
    assert a.startswith("eq_") and b.startswith("eq_")
    assert len(a) > 40


def test_hash_is_sha256_hex():
    h = hash_key("eq_abc")
    assert len(h) == 64 and int(h, 16) >= 0
    assert h == hash_key("eq_abc") != hash_key("eq_abd")


def test_only_hash_is_stored():
    store = MemoryKeyStore()
    key = new_key()
    store.add("alice", hash_key(key), "laptop")
    assert key not in repr(vars(store))
    assert hash_key(key) in repr(vars(store))


def _store_with_alice():
    store = MemoryKeyStore()
    key = new_key()
    store.add("alice", hash_key(key), "laptop")
    return store, key


def test_authenticate():
    store, key = _store_with_alice()
    assert authenticate(f"Bearer {key}", store) == "alice"
    for bad in (None, "", "Basic x", "Bearer ", "Bearer wrong", key, f"bearer {key}"):
        assert authenticate(bad, store) is None
    assert store.revoke("alice", hash_key(key)) is True
    assert authenticate(f"Bearer {key}", store) is None


def test_authenticate_needs_prefix():
    # a key that is stored but lacks the eq_ prefix is not accepted
    store = MemoryKeyStore()
    store.add("alice", hash_key("plain"), "x")
    assert authenticate("Bearer plain", store) is None


def test_revoke_other_users_key_fails():
    store, key = _store_with_alice()
    assert store.revoke("bob", hash_key(key)) is False
    assert authenticate(f"Bearer {key}", store) == "alice"


def test_revoke_unknown_key():
    assert MemoryKeyStore().revoke("alice", hash_key("nope")) is False


def test_usage_per_user_per_month():
    u = MemoryUsage()
    assert u.count("alice", "2026-11") == 0
    assert u.bump("alice", "2026-11") == 1
    assert u.bump("alice", "2026-11") == 2
    assert u.count("alice", "2026-11") == 2
    assert u.count("alice", "2026-12") == 0
    assert u.count("bob", "2026-11") == 0
