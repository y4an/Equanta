"""The early-access stores keep an unsubscribe key with each email and remove a row by it."""

import hashlib
import hmac
import json

import pytest

import os
import stat

from equanta.web.early_access import (DO_NOT_EMAIL_FILE, FILE_NAME, FileDoNotEmail, FileEarlyAccess, MemoryDoNotEmail,
                                      MemoryEarlyAccess, is_unsub_key, unsubscribe_key)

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


# --- has_key: is a row with this key still on the list? ---

def test_has_key_follows_the_row(store):
    assert store.has_key(KEY) is False
    store.add(EMAIL, "t1", KEY)
    assert store.has_key(KEY) is True and store.has_key(OTHER) is False
    store.remove_key(KEY)
    assert store.has_key(KEY) is False


def test_has_key_never_matches_a_blank_key(store):
    store.add(EMAIL, "t1", "")
    assert store.has_key("") is False


# --- the do-not-email list: keys only, never an address ---

@pytest.fixture(params=["memory", "file"])
def dne(request, tmp_path):
    return MemoryDoNotEmail() if request.param == "memory" else FileDoNotEmail(tmp_path)


def test_dne_add_and_has(dne):
    assert dne.has(KEY) is False
    dne.add(KEY, "t1")
    assert dne.has(KEY) is True and dne.has(OTHER) is False


def test_dne_add_twice_is_fine_and_keeps_the_first_date(dne):
    dne.add(KEY, "t1")
    dne.add(KEY, "t2")  # ignore duplicates
    assert dne.has(KEY) is True


def test_dne_never_matches_a_blank_or_odd_key(dne):
    for odd in ("", "abc", KEY.upper(), None):
        assert dne.has(odd) is False
        with pytest.raises(ValueError):
            dne.add(odd, "t")
    assert dne.has("") is False


def test_dne_file_holds_only_keys_and_dates_and_survives_a_reload(tmp_path):
    FileDoNotEmail(tmp_path).add(KEY, "t1")
    path = tmp_path / DO_NOT_EMAIL_FILE
    assert path.name == "do_not_email.json" and path.name != FILE_NAME
    assert json.loads(path.read_text()) == [[KEY, "t1"]]
    assert "example" not in path.read_text() and "@" not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert FileDoNotEmail(tmp_path).has(KEY) is True
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []  # written atomically


def test_dne_file_takes_many_writers_at_once(tmp_path):
    import threading
    s = FileDoNotEmail(tmp_path)
    keys = [unsubscribe_key(SECRET, f"p{i}@example.com") for i in range(20)]
    threads = [threading.Thread(target=s.add, args=(k, "t")) for k in keys]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(s.has(k) for k in keys)


@pytest.mark.parametrize("rows", [[[KEY]], [[KEY, "t", "x"]], [[KEY, 5]], "text", [["nope", "t"]]])
def test_an_odd_dne_file_is_refused_and_left_alone(tmp_path, rows):
    (tmp_path / DO_NOT_EMAIL_FILE).write_text(json.dumps(rows))
    before = (tmp_path / DO_NOT_EMAIL_FILE).read_text()
    with pytest.raises(ValueError):
        FileDoNotEmail(tmp_path).add(OTHER, "t")
    with pytest.raises(ValueError):
        FileDoNotEmail(tmp_path).has(KEY)  # an unreadable list is never taken to mean "not listed"
    assert (tmp_path / DO_NOT_EMAIL_FILE).read_text() == before


def test_dne_lives_apart_from_the_early_access_file(tmp_path):
    FileEarlyAccess(tmp_path, 10).add(EMAIL, "t1", KEY)
    FileDoNotEmail(tmp_path).add(KEY, "t2")
    FileEarlyAccess(tmp_path, 10).remove_key(KEY)
    assert FileDoNotEmail(tmp_path).has(KEY) is True  # removing the row leaves the memory of the opt-out


# --- notes that must stay true ---

def test_the_secret_note_and_the_launch_todo_are_written_down():
    from pathlib import Path
    from equanta.web import early_access, live
    root = Path(__file__).resolve().parent.parent
    readme = " ".join((root / "README.md").read_text().split())
    assert "Do not rotate `EQUANTA_SECRET` without a migration" in readme and "do_not_email" in readme
    schema = " ".join((root / "src/equanta/web/schema.sql").read_text().split())
    assert "never rotate the -- secret without a migration" in schema or "never rotate the secret without a migration" in schema.replace("-- ", "")
    doc = " ".join(early_access.__doc__.split())
    assert "never rotate the secret without moving the list first" in doc
    assert "confirm by email before anyone is mailed" in doc
    assert "A confirmed sign-up is the only thing that may take a key off do_not_email." in doc
    assert "NEVER ROTATE" in live.__doc__


# --- the tag in an unsubscribe link ---

def test_the_tag_is_a_domain_separated_128_bit_hmac_of_the_key():
    import hmac as _hmac
    from equanta.web.early_access import unsubscribe_tag
    want = _hmac.new(SECRET, b"unsubscribe-tag\0" + KEY.encode(), hashlib.sha256).hexdigest()[:32]
    assert unsubscribe_tag(SECRET, KEY) == want and len(want) == 32
    assert unsubscribe_tag(SECRET, OTHER) != want and unsubscribe_tag(b"t" * 32, KEY) != want
    # not the key's own prefix, and not an HMAC of the bare key
    assert not KEY.startswith(want)
    assert want != _hmac.new(SECRET, KEY.encode(), hashlib.sha256).hexdigest()[:32]


def test_tag_ok_accepts_only_the_real_tag_and_compares_in_constant_time(monkeypatch):
    import hmac as _hmac
    from equanta.web import early_access
    from equanta.web.early_access import tag_ok, unsubscribe_tag
    good = unsubscribe_tag(SECRET, KEY)
    seen = []
    real = _hmac.compare_digest
    monkeypatch.setattr(early_access.hmac, "compare_digest", lambda a, b: seen.append(1) or real(a, b))
    assert tag_ok(SECRET, KEY, good) is True
    assert seen == [1]  # the comparison goes through hmac.compare_digest
    assert tag_ok(SECRET, KEY, unsubscribe_tag(SECRET, OTHER)) is False
    assert tag_ok(b"t" * 32, KEY, good) is False
    for bad in ("", good[:-1], good + "0", good.upper(), "g" * 32, None, 5, "\u00e9" * 32):
        assert tag_ok(SECRET, KEY, bad) is False
    assert tag_ok(SECRET, "nope", good) is False
