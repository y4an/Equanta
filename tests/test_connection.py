"""Mac online mode: the site address check, connection.json and the Keychain."""
import json
import os
import stat
from types import SimpleNamespace

import pytest

from conftest import DEFAULT, SPEC
from equanta import connection
from equanta.connection import (
    CONNECTION_FILE,
    KEYCHAIN_SERVICE,
    ConnectionError_,
    Keychain,
    checked_site,
    delete_connection,
    load_connection,
    save_connection,
)
from equanta.portfolio import PortfolioError

PLAIN = "The site address must be a plain https address, like https://equanta.co."


def test_constants_and_error_type():
    assert CONNECTION_FILE == "connection.json"
    assert KEYCHAIN_SERVICE == "equanta"
    assert issubclass(ConnectionError_, PortfolioError)


@pytest.mark.parametrize("url, site", [
    ("https://equanta.co", "https://equanta.co"),
    ("https://equanta.co/", "https://equanta.co"),
    ("https://app.equanta.co:8443", "https://app.equanta.co:8443"),
    ("http://127.0.0.1:8765", "http://127.0.0.1:8765"),
    ("http://127.0.0.1:8765/", "http://127.0.0.1:8765"),
    ("http://localhost:8765", "http://localhost:8765"),
    ("https://Equanta.CO", "https://equanta.co"),
])
def test_checked_site_accepts_https_and_local_preview(url, site):
    assert checked_site(url) == site


@pytest.mark.parametrize("url", [
    "https://equanta.co/portfolio",
    "https://equanta.co/?a=1",
    "https://equanta.co/#top",
    "https://equanta.co?",
    "https://equanta.co#",
    "https://user@equanta.co",
    "https://user:pw@equanta.co",
    "http://equanta.co",
    "http://127.0.0.1",          # the preview needs a port
    "http://127.0.0.1:8765/x",
    "http://localhost",
    "http://127.0.0.1.evil.com:80",
    "ftp://equanta.co",
    "javascript:alert(1)",
    "equanta.co",
    "https://",
    "",
    "https://equanta.co:notaport",
    "https://equanta.co:99999",
    "https://equa nta.co",
    "https://equanta.co\n",
    'https://equanta.co"',
    None,
    5,
])
def test_checked_site_refuses_path_query_userinfo_http(url):
    with pytest.raises(ConnectionError_) as e:
        checked_site(url)
    assert str(e.value) == PLAIN


def test_connection_round_trip_and_delete(tmp_path):
    assert load_connection(tmp_path) is None
    assert delete_connection(tmp_path) is False
    save_connection(tmp_path, "https://equanta.co/")
    assert load_connection(tmp_path) == "https://equanta.co"
    assert json.loads((tmp_path / CONNECTION_FILE).read_text()) == {"site": "https://equanta.co"}
    assert delete_connection(tmp_path) is True
    assert load_connection(tmp_path) is None
    assert not (tmp_path / CONNECTION_FILE).exists()


def test_save_connection_refuses_bad_site(tmp_path):
    with pytest.raises(ConnectionError_):
        save_connection(tmp_path, "https://equanta.co/x")
    assert not (tmp_path / CONNECTION_FILE).exists()


def test_connection_file_is_private(tmp_path):
    folder = tmp_path / "new"
    save_connection(folder, "https://equanta.co")
    assert stat.S_IMODE(os.stat(folder / CONNECTION_FILE).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700


@pytest.mark.parametrize("text", [
    "", "not json", "[]", "{}", '{"site": 5}', '{"site": "https://equanta.co/x"}',
    '{"site": "http://equanta.co"}', '{"site": "https://equanta.co", "key": "eq_x"}',
])
def test_corrupt_connection_file_is_refused(tmp_path, text):
    (tmp_path / CONNECTION_FILE).write_text(text)
    with pytest.raises(ConnectionError_) as e:
        load_connection(tmp_path)
    assert "eq_" not in str(e.value)
    assert (tmp_path / CONNECTION_FILE).exists()  # left for the user to look at


def test_unreadable_connection_file_is_refused(tmp_path):
    (tmp_path / CONNECTION_FILE).write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConnectionError_):
        load_connection(tmp_path)


class FakeRun:
    """Stands in for subprocess.run and records every call."""

    def __init__(self, returncode=0, stdout=""):
        self.calls = []
        self.returncode, self.stdout = returncode, stdout

    def __call__(self, args, **kw):
        self.calls.append((list(args), kw))
        return SimpleNamespace(returncode=self.returncode, stdout=self.stdout, stderr="")


KEY = "eq_AbCdEf0123456789-_xyzSECRET"
SITE = "https://equanta.co"


def test_keychain_put_sends_key_on_stdin_not_argv():
    run = FakeRun()
    Keychain(run).put(SITE, KEY)
    (args, kw), = run.calls
    assert args == ["security", "-i"]
    assert not any(KEY in a for a in args)
    assert KEY in kw["input"]
    assert kw["input"].startswith("add-generic-password -U -s equanta -a ")
    assert SITE in kw["input"] and kw["input"].endswith("\n")
    assert kw["input"].count("\n") == 1  # one command only
    assert kw.get("text") is True and kw.get("capture_output") is True


@pytest.mark.parametrize("key", ["", "eq_ab cd", 'eq_a"b', "eq_a\nb", "eq_a;b", "eq_a\\b", "eq_é"])
def test_keychain_put_refuses_keys_that_could_inject_a_command(key):
    run = FakeRun()
    with pytest.raises(ConnectionError_) as e:
        Keychain(run).put(SITE, key)
    assert run.calls == []
    assert key == "" or key not in str(e.value)


def test_keychain_put_refuses_bad_site():
    run = FakeRun()
    with pytest.raises(ConnectionError_):
        Keychain(run).put("https://equanta.co/x", KEY)
    assert run.calls == []


def test_keychain_put_failure_never_shows_key():
    run = FakeRun(returncode=1)
    with pytest.raises(ConnectionError_) as e:
        Keychain(run).put(SITE, KEY)
    assert KEY not in str(e.value)


def test_keychain_get_returns_key_from_stdout_and_key_not_in_argv():
    run = FakeRun(stdout=KEY + "\n")
    assert Keychain(run).get(SITE) == KEY
    (args, kw), = run.calls
    assert args == ["security", "find-generic-password", "-s", "equanta", "-a", SITE, "-w"]
    assert kw.get("capture_output") is True


def test_keychain_get_missing_returns_none():
    assert Keychain(FakeRun(returncode=44)).get(SITE) is None


def test_keychain_get_other_failure_is_a_plain_error():
    with pytest.raises(ConnectionError_) as e:
        Keychain(FakeRun(returncode=1, stdout="whatever")).get(SITE)
    assert "whatever" not in str(e.value)


def test_keychain_get_empty_key_counts_as_missing():
    assert Keychain(FakeRun(stdout="\n")).get(SITE) is None


def test_keychain_delete():
    run = FakeRun()
    assert Keychain(run).delete(SITE) is True
    assert run.calls[0][0] == ["security", "delete-generic-password", "-s", "equanta", "-a", SITE]
    assert Keychain(FakeRun(returncode=44)).delete(SITE) is False
    with pytest.raises(ConnectionError_):
        Keychain(FakeRun(returncode=1)).delete(SITE)


def test_keychain_account_is_the_checked_origin():
    run = FakeRun(stdout=KEY)
    Keychain(run).get("https://equanta.co/")
    assert run.calls[0][0][5] == SITE


def test_keychain_missing_security_tool_is_a_plain_error():
    def run(args, **kw):
        raise FileNotFoundError("security")
    with pytest.raises(ConnectionError_):
        Keychain(run).get(SITE)


def test_default_runner_is_subprocess_run():
    import subprocess
    assert Keychain().run is subprocess.run


@pytest.mark.parametrize("cfg", [DEFAULT, SPEC])
def test_config_has_client_timeout_and_login_wait(cfg):
    assert cfg.online.client_timeout_seconds == 20
    assert cfg.online.login_wait_seconds == 300


def test_keychain_not_found_code():
    # the macOS `security` tool's own exit code for "item not found"
    assert connection.KEYCHAIN_NOT_FOUND == 44
