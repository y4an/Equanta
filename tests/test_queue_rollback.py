"""The queue is safe to roll back from: an older site ignores it, keeps it, and can still read the portfolio.

OLD_CHECK_SHAPE is the portfolio shape check as it was before the queue existed (it knows nothing about the
queue key), copied here on purpose so this test keeps proving what an older site would do."""

import copy
import json
import math

import pytest

from conftest import DEFAULT
from equanta import importcheck
from equanta.portfolio import (
    PortfolioError, _is_id, _profile_ok, _text_map, _addbacks_ok, _history_ok, _next_ok, _stage_history_ok, STATUSES,
    VERSION, add, empty, queue_add, queue_remove, set_status, validate,
)
from equanta.store import FileStore, MemoryStore

URL = "https://example.com/listing/123"
FIELDS = dict(name="Harbor Pest Control", asking_price="$1.1M", revenue="2.4 million", sde="380k",
              industry="pest control", years_in_business="14", reason_for_sale="Retiring",
              seller_financing_pct="10%")


def OLD_CHECK_SHAPE(data) -> None:
    # the shape check from before the queue: only these keys are looked at, any other top-level key is ignored
    bad = PortfolioError("portfolio file has an unexpected layout")
    if not (isinstance(data, dict) and data.get("version") == VERSION and _is_id(data.get("next_id"))
            and isinstance(data.get("listings"), list)):
        raise bad
    archived = data.get("archived", [])
    if not isinstance(archived, list):
        raise bad
    if not _profile_ok(data.get("profile", {}), math.inf):
        raise bad
    ids = []
    for e in data["listings"] + archived:
        if not (isinstance(e, dict) and _is_id(e.get("id")) and _text_map(e.get("fields"))
                and _text_map(e.get("quotes", {})) and isinstance(e.get("source_url", ""), str)
                and isinstance(e.get("added", ""), str) and e.get("status", "new") in STATUSES
                and isinstance(e.get("note", ""), str) and isinstance(e.get("status_changed", ""), str)
                and _next_ok(e) and _stage_history_ok(e.get("status_history", []))
                and isinstance(e.get("removed", ""), str) and _history_ok(e.get("history", []))
                and isinstance(e.get("gone", ""), str) and isinstance(e.get("last_checked", ""), str)
                and _addbacks_ok(e.get("addbacks", {"rows": []}))):
            raise bad
        ids.append(e["id"])
    if len(ids) != len(set(ids)):
        raise PortfolioError("portfolio file has the same listing ID twice")
    if ids and data["next_id"] <= max(ids):
        raise PortfolioError("portfolio file's next_id is not above every listing ID")


def doc_with_queue():
    data = empty()
    add(data, FIELDS, source_url=URL, today="2026-12-01")
    queue_add(data, "https://example.com/a", "A page", "page text one", "2026-12-08", DEFAULT.queue)
    queue_add(data, "https://example.com/b", "B page", "page text two", "2026-12-08", DEFAULT.queue)
    return data


def test_a_document_with_a_queue_passes_the_old_shape_check_and_the_new_one():
    data = doc_with_queue()
    OLD_CHECK_SHAPE(data)
    validate(data, DEFAULT)
    # the queue sits at the top level only
    assert set(data) == {"version", "next_id", "listings", "queue"}
    assert all("queue" not in e for e in data["listings"])


def test_an_old_style_write_keeps_the_queue_in_memory():
    store = MemoryStore(doc_with_queue())
    with store.change() as data:  # an older site changing a listing: it never looks at "queue"
        set_status(data, 1, "contacted", today="2026-12-09", max_note=1000)
    after = store.read()
    assert after["listings"][0]["status"] == "contacted"
    assert after["queue"] == doc_with_queue()["queue"]
    OLD_CHECK_SHAPE(after)


def test_an_old_style_write_keeps_the_queue_in_a_file(tmp_path):
    folder = tmp_path / "f"
    store = FileStore(folder)
    with store.change() as data:
        data.update(doc_with_queue())
    with store.change() as data:
        set_status(data, 1, "nda", today="2026-12-09", max_note=1000)
    saved = json.loads((folder / "portfolio.json").read_text())
    assert saved["queue"]["items"][1]["text"] == "page text two" and saved["listings"][0]["status"] == "nda"
    OLD_CHECK_SHAPE(saved)


def test_an_emptied_queue_keeps_its_key_and_still_passes_every_check():
    data = doc_with_queue()
    queue_remove(data, 1)
    queue_remove(data, 2)
    assert data["queue"] == {"next_id": 3, "items": []}
    OLD_CHECK_SHAPE(data)
    validate(data, DEFAULT)
    assert importcheck.check_import(data, DEFAULT) is data


# --- the upload check (check_import) ---

def test_check_import_accepts_a_valid_queue():
    data = doc_with_queue()
    assert importcheck.check_import(validate(data, DEFAULT), DEFAULT) is data


def _checked(mutate):
    data = doc_with_queue()
    mutate(data)
    return importcheck.check_import(validate(data, DEFAULT), DEFAULT)


@pytest.mark.parametrize("mutate", [
    lambda d: d["queue"].update(extra=1),                        # an unknown queue key
    lambda d: d["queue"]["items"][0].update(extra="x"),          # an unknown item key
    lambda d: d.update(queue_two={}),                            # an unknown top-level key
    lambda d: d["queue"]["items"][0].update(url="javascript:alert(1)"),
    lambda d: d["queue"]["items"][0].update(url="https://example.com/a b"),
    lambda d: d["queue"]["items"][0].update(text="bad\x00text"),
    lambda d: d["queue"]["items"][0].update(text="bad\ud800text"),
    lambda d: d["queue"]["items"][0].update(text="bell\x07"),
    lambda d: d["queue"]["items"][0].update(title="two\nlines"),
    lambda d: d["queue"]["items"][0].update(saved_at="yesterday"),
    lambda d: d["queue"]["items"][0].update(text="x" * (DEFAULT.queue.text_max_chars + 1)),
    lambda d: d["queue"]["items"][0].update(title="t" * (DEFAULT.queue.title_max_chars + 1)),
    lambda d: d["queue"]["items"][0].update(url="https://example.com/" + "a" * DEFAULT.queue.url_max_chars),
    lambda d: d["queue"]["items"].extend({"id": 100 + n, "url": f"https://example.com/z{n}", "title": "",
                                          "text": "t", "saved_at": "2026-12-08"}
                                         for n in range(DEFAULT.queue.items_max)),
    lambda d: d["queue"].update(next_id=10 ** 20),
    lambda d: d["queue"]["items"][1].update(url=d["queue"]["items"][0]["url"] + "?utm_source=x"),  # same link twice
])
def test_check_import_refuses_a_queue_that_is_not_clean(mutate):
    with pytest.raises(PortfolioError) as e:
        _checked(mutate)
    # fixed text: it never repeats the page's text or link
    assert "page text" not in str(e.value) and "javascript" not in str(e.value)


def test_check_import_message_names_nothing_from_the_document():
    data = doc_with_queue()
    data["queue"]["items"][0]["text"] = "SECRET\x00"
    with pytest.raises(PortfolioError) as e:
        importcheck.check_import(validate(data, DEFAULT), DEFAULT)
    assert "SECRET" not in str(e.value)


def test_a_clean_older_document_without_a_queue_is_unchanged_by_the_check():
    data = empty()
    add(data, FIELDS, source_url=URL, today="2026-12-01")
    before = copy.deepcopy(data)
    importcheck.check_import(validate(data, DEFAULT), DEFAULT)
    assert data == before
