"""The portfolio store: a file store and an in-memory store."""

import os

import pytest

from equanta import portfolio
from equanta.store import ConflictError, FileStore, MemoryStore

FIELDS = {"name": "Cafe", "asking_price": "100000"}


def test_file_store_round_trip(tmp_path):
    store = FileStore(tmp_path / "pf")
    assert store.label == str(tmp_path / "pf" / portfolio.FILE_NAME)
    with store.change() as data:
        portfolio.add(data, FIELDS)
    assert [e["fields"]["name"] for e in store.read()["listings"]] == ["Cafe"]
    assert (store.path.stat().st_mode & 0o777) == 0o600


def test_change_without_edit_writes_nothing(tmp_path):
    store = FileStore(tmp_path)
    with store.change() as data:
        portfolio.add(data, FIELDS)
    os.utime(store.path, ns=(1_000_000_000, 1_000_000_000))
    with store.change() as data:
        data["listings"][0]  # look, don't touch
    assert store.path.stat().st_mtime_ns == 1_000_000_000

    mem = MemoryStore()
    with mem.change():
        pass
    assert mem.version == 0


def test_exception_inside_change_saves_nothing(tmp_path):
    file_store, mem = FileStore(tmp_path), MemoryStore()
    for store in (file_store, mem):
        with pytest.raises(RuntimeError):
            with store.change() as data:
                portfolio.add(data, FIELDS)
                raise RuntimeError("boom")
        assert store.read()["listings"] == []
    assert not file_store.path.exists()
    assert mem.version == 0


def test_memory_conflict():
    mem = MemoryStore()
    with pytest.raises(ConflictError, match="changed while saving"):
        with mem.change() as a:
            portfolio.add(a, {"name": "A"})
            with mem.change() as b:
                portfolio.add(b, {"name": "B"})
    assert [e["fields"]["name"] for e in mem.read()["listings"]] == ["B"]
    assert isinstance(ConflictError("x"), portfolio.PortfolioError)


def test_read_is_a_copy():
    mem = MemoryStore()
    with mem.change() as data:
        portfolio.add(data, FIELDS)
    mem.read()["listings"].clear()
    assert len(mem.read()["listings"]) == 1


def test_memory_store_keeps_a_copy_of_its_start_data():
    start = portfolio.empty()
    mem = MemoryStore(start)
    with mem.change() as data:
        portfolio.add(data, FIELDS)
    assert start["listings"] == []


def test_validate_rejects_bad_shape():
    with pytest.raises(portfolio.PortfolioError):
        portfolio.validate({"version": 1})
    good = portfolio.empty()
    assert portfolio.validate(good) is good
