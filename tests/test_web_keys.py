import pytest

from equanta.web.keys import MemoryKeyStore, TooManyKeysError, authenticate, hash_key, new_key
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


# --- listing a user's keys (for Settings) ---

def test_list_shows_only_own_keys_with_id_label_and_date():
    store = MemoryKeyStore(today=lambda: "2026-11-27")
    a, b = new_key(), new_key()
    store.add("alice", hash_key(a), "laptop")
    store.add("bob", hash_key(b), "phone")
    assert store.list("alice") == [(hash_key(a)[:16], "laptop", "2026-11-27")]
    assert store.list("bob") == [(hash_key(b)[:16], "phone", "2026-11-27")]
    assert store.list("carol") == []


def test_list_never_holds_a_key_or_a_full_hash():
    store = MemoryKeyStore()
    key = new_key()
    store.add("alice", hash_key(key), "laptop")
    out = repr(store.list("alice"))
    assert key not in out and hash_key(key) not in out


def test_revoke_by_id_only_own_keys():
    store = MemoryKeyStore()
    key = new_key()
    store.add("alice", hash_key(key), "laptop")
    key_id = hash_key(key)[:16]
    assert store.revoke_id("bob", key_id) is False
    assert authenticate(f"Bearer {key}", store) == "alice"
    assert store.revoke_id("alice", key_id) is True
    assert authenticate(f"Bearer {key}", store) is None
    assert store.list("alice") == []
    assert store.revoke_id("alice", key_id) is False


@pytest.mark.parametrize("bad", ["", "abc", "g" * 16, "A" * 16, "0" * 17, "../" * 5, "*"])
def test_revoke_by_id_refuses_odd_ids(bad):
    store = MemoryKeyStore()
    store.add("alice", hash_key("eq_x"), "laptop")
    assert store.revoke_id("alice", bad) is False
    assert len(store.list("alice")) == 1


# --- the per-user cap is checked when the key is stored, not before ---

def test_add_with_a_limit_refuses_the_key_over_it():
    store = MemoryKeyStore()
    for i in range(3):
        store.add("alice", hash_key(f"eq_k{i}"), f"k{i}", limit=3)
    with pytest.raises(TooManyKeysError):
        store.add("alice", hash_key("eq_over"), "over", limit=3)
    assert len(store.list("alice")) == 3
    store.add("bob", hash_key("eq_bob"), "bob", limit=3)  # another user has their own room


def test_a_revoked_key_makes_room_under_the_limit():
    store = MemoryKeyStore()
    store.add("alice", hash_key("eq_a"), "a", limit=1)
    assert store.revoke_id("alice", hash_key("eq_a")[:16])
    store.add("alice", hash_key("eq_b"), "b", limit=1)


def test_parallel_adds_cannot_pass_the_limit():
    import threading
    limit = 5
    store = MemoryKeyStore()
    gate = threading.Barrier(40)
    refused = []

    def one(i):
        gate.wait()
        try:
            store.add("alice", hash_key(f"eq_p{i}"), "p", limit=limit)
        except TooManyKeysError:
            refused.append(i)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(store.list("alice")) == limit and len(refused) == 40 - limit


def test_every_memory_store_change_takes_the_lock():
    # revoke, revoke_id and delete_user change the dict, so each must hold the same lock as add
    import threading

    class Spy:
        def __init__(self):
            self.entered = 0

        def __enter__(self):
            self.entered += 1

        def __exit__(self, *a):
            return False

    for call in (lambda s: s.revoke("alice", hash_key("eq_x")),
                 lambda s: s.revoke_id("alice", hash_key("eq_x")[:16]),
                 lambda s: s.delete_user("alice"),
                 lambda s: s.revoke_all("alice")):
        store = MemoryKeyStore()
        store.add("alice", hash_key("eq_x"), "x")
        store._lock = Spy()
        call(store)
        assert store._lock.entered == 1
    assert isinstance(MemoryKeyStore()._lock, type(threading.Lock()))
