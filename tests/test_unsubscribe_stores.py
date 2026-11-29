"""The early-access stores keep an unsubscribe key with each email and remove a row by it."""

import hashlib
import hmac
import json

import pytest

from equanta.web.early_access import (FILE_NAME, FileEarlyAccess, MemoryEarlyAccess, is_unsub_key,
                                      unsubscribe_key)

SECRET = b"s" * 32
EMAIL = "a@example.com"
KEY = unsubscribe_key(SECRET, EMAIL)
OTHER = unsubscribe_key(SECRET, "b@example.com")


# --- the key ---

def test_key_is_the_domain_separated_hmac():
    want = hmac.new(SECRET, b"unsubscribe\0" + EMAIL.encode(), hashlib.sha256).hexdigest()
    assert KEY == want and len(KEY) == 64  # 256 bits


def test_key_is_stable_and_differs_per_email_and_secret():
    assert unsubscribe_key(SECRET, EMAIL) == KEY
    assert unsubscribe_key(SECRET, "b@example.com") != KEY
    assert unsubscribe_key(b"t" * 32, EMAIL) != KEY


def test_key_is_domain_separated_from_the_csrf_signature():
    csrf_style = hmac.new(SECRET, b"csrf|" + EMAIL.encode(), "sha256").hexdigest()
    assert KEY != csrf_style
    assert KEY != hmac.new(SECRET, EMAIL.encode(), "sha256").hexdigest()  # not the bare email either


def test_key_never_holds_the_email():
    assert "example" not in KEY and "@" not in KEY


@pytest.mark.parametrize("bad", ["", "abc", KEY[:-1], KEY + "0", KEY.upper(), "g" * 64, KEY[:-1] + "/", None, 5])
def test_malformed_keys_are_not_keys(bad):
    assert not is_unsub_key(bad)


def test_a_real_key_is_a_key():
    assert is_unsub_key(KEY)


# --- every store, the same way ---

@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path):
    if request.param == "memory":
        return MemoryEarlyAccess(10)
    return FileEarlyAccess(tmp_path, 10)


def test_add_keeps_the_key_with_the_row(store):
    assert store.add(EMAIL, "t1", KEY) is True
    assert store.all() == [(EMAIL, "t1")]  # the CSV view is unchanged: no key
    assert store.recipients() == [(EMAIL, KEY)]


def test_a_repeat_keeps_the_existing_key(store):
    store.add(EMAIL, "t1", KEY)
    assert store.add(EMAIL, "t2", "f" * 64) is False
    assert store.recipients() == [(EMAIL, KEY)] and store.all() == [(EMAIL, "t1")]


def test_remove_key_deletes_the_whole_row(store):
    store.add(EMAIL, "t1", KEY)
    store.add("b@example.com", "t2", OTHER)
    assert store.remove_key(KEY) is True
    assert store.all() == [("b@example.com", "t2")]
    assert store.recipients() == [("b@example.com", OTHER)]


def test_remove_key_twice_or_unknown_is_false(store):
    store.add(EMAIL, "t1", KEY)
    assert store.remove_key(OTHER) is False
    assert store.remove_key(KEY) is True
    assert store.remove_key(KEY) is False
    assert store.all() == []


def test_remove_key_never_matches_a_blank_key(store):
    store.add(EMAIL, "t1", "")  # no key
    assert store.remove_key("") is False
    assert store.all() == [(EMAIL, "t1")]


def test_a_removed_email_can_sign_up_again(store):
    store.add(EMAIL, "t1", KEY)
    store.remove_key(KEY)
    assert store.add(EMAIL, "t3", KEY) is True
    assert store.all() == [(EMAIL, "t3")]


def test_removing_frees_room_under_the_cap():
    store = MemoryEarlyAccess(1)
    store.add(EMAIL, "t1", KEY)
    store.remove_key(KEY)
    assert store.add("b@example.com", "t2", OTHER) is True


# --- the file store ---

def test_file_rows_are_email_time_key_and_survive_a_reload(tmp_path):
    FileEarlyAccess(tmp_path, 10).add(EMAIL, "t1", KEY)
    assert json.loads((tmp_path / FILE_NAME).read_text()) == [[EMAIL, "t1", KEY]]
    again = FileEarlyAccess(tmp_path, 10)
    assert again.recipients() == [(EMAIL, KEY)]
    assert again.remove_key(KEY) is True
    assert FileEarlyAccess(tmp_path, 10).all() == []  # the removal is on disk


def test_an_old_two_element_file_still_loads_with_no_key(tmp_path):
    (tmp_path / FILE_NAME).write_text(json.dumps([[EMAIL, "t1"]]))
    store = FileEarlyAccess(tmp_path, 10)
    assert store.all() == [(EMAIL, "t1")]
    assert store.recipients() == [(EMAIL, "")]  # preview data only: no link can remove it
    assert store.remove_key("") is False


def test_a_repeat_gives_an_old_keyless_row_its_key(tmp_path):
    (tmp_path / FILE_NAME).write_text(json.dumps([[EMAIL, "t1"]]))
    store = FileEarlyAccess(tmp_path, 10)
    assert store.add(EMAIL, "t2", KEY) is False
    assert store.recipients() == [(EMAIL, KEY)] and store.all() == [(EMAIL, "t1")]


def test_a_memory_repeat_gives_a_keyless_row_its_key():
    store = MemoryEarlyAccess(10)
    store.add(EMAIL, "t1", "")
    store.add(EMAIL, "t2", KEY)
    assert store.recipients() == [(EMAIL, KEY)]


@pytest.mark.parametrize("rows", [[[EMAIL]], [[EMAIL, "t", "k", "x"]], [[EMAIL, 5]], "text", [[EMAIL, "t", 5]]])
def test_an_odd_file_is_refused_and_left_alone(tmp_path, rows):
    (tmp_path / FILE_NAME).write_text(json.dumps(rows))
    before = (tmp_path / FILE_NAME).read_text()
    with pytest.raises(ValueError):
        FileEarlyAccess(tmp_path, 10).add("c@example.com", "t", KEY)
    assert (tmp_path / FILE_NAME).read_text() == before


def test_a_repeat_gives_a_keyless_row_its_key_even_when_the_list_is_full(tmp_path):
    for store in (MemoryEarlyAccess(1), FileEarlyAccess(tmp_path, 1)):
        store.add(EMAIL, "t1", "")
        assert store.add(EMAIL, "t2", KEY) is False  # a stored email is not a new row
        assert store.recipients() == [(EMAIL, KEY)]
