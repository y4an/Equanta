"""Mac online mode: the site address check, connection.json and the Keychain."""
import json
import os
import shlex
import stat
from pathlib import Path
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


VALID_SITES = [
    ("https://equanta.co", "https://equanta.co"),
    ("https://equanta.co/", "https://equanta.co"),
    ("https://app.equanta.co:8443", "https://app.equanta.co:8443"),
    ("http://127.0.0.1:8765", "http://127.0.0.1:8765"),
    ("http://127.0.0.1:8765/", "http://127.0.0.1:8765"),
    ("http://localhost:8765", "http://localhost:8765"),
    ("https://Equanta.CO", "https://equanta.co"),
    ("https://equanta.co:443", "https://equanta.co"),
    ("https://equanta.co:443/", "https://equanta.co"),
    ("https://equanta.co:0443", "https://equanta.co"),
    ("http://127.0.0.1:80", "http://127.0.0.1:80"),  # the preview always keeps its port
    ("http://localhost:80", "http://localhost:80"),
    ("https://equanta.co:80", "https://equanta.co:80"),  # 80 is only the default for http
]


@pytest.mark.parametrize("url, site", VALID_SITES)
def test_checked_site_accepts_https_and_local_preview(url, site):
    assert checked_site(url) == site


@pytest.mark.parametrize("url, site", VALID_SITES)
def test_checked_site_is_idempotent(url, site):
    # a checked address is always accepted again, and comes back the same
    assert checked_site(checked_site(url)) == checked_site(url)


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


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "mac"


def account(folder, site=SITE):
    return f"{site}|{folder.resolve()}"


class StoreRun:
    """A fake Keychain behind `security`: add, find and delete work on a dict."""

    def __init__(self):
        self.items, self.calls = {}, []

    def __call__(self, args, input=None, **kw):
        self.calls.append((list(args), input))
        if args[:1] == ["security"] and args[1] == "-i":
            parts = shlex.split(input)
            self.items[parts[parts.index("-a") + 1]] = parts[parts.index("-w") + 1]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        name = args[args.index("-a") + 1]
        if name not in self.items:
            return SimpleNamespace(returncode=44, stdout="", stderr="")
        if args[1] == "delete-generic-password":
            del self.items[name]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout=self.items[name] + "\n", stderr="")


def test_keychain_account_names_the_site_and_the_resolved_folder(tmp_path):
    (tmp_path / "real").mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    assert connection.keychain_account(SITE, tmp_path / "real") == f"{SITE}|{(tmp_path / 'real').resolve()}"
    # a symlink and a ".." path name the same folder
    assert connection.keychain_account(SITE, link) == connection.keychain_account(SITE, tmp_path / "real")
    assert connection.keychain_account(SITE, tmp_path / "x" / ".." / "real") == connection.keychain_account(
        SITE, tmp_path / "real")
    assert connection.keychain_account("https://equanta.co/", tmp_path) == f"{SITE}|{tmp_path.resolve()}"


def test_keychain_account_refuses_a_folder_with_a_line_break(tmp_path):
    with pytest.raises(ConnectionError_):
        connection.keychain_account(SITE, tmp_path / "a\nb")


def test_keychain_put_sends_key_on_stdin_not_argv(folder):
    run = StoreRun()
    Keychain(run).put(SITE, folder, KEY)
    (args, stdin) = run.calls[0]
    assert args == ["security", "-i"]
    assert not any(KEY in a for a in args)
    assert KEY in stdin
    assert stdin.startswith("add-generic-password -U -s equanta -a ")
    assert SITE in stdin and stdin.endswith("\n")
    assert stdin.count("\n") == 1  # one command only
    # every other call is the read-back, and the key is never in its arguments
    assert all(KEY not in " ".join(a) for a, _ in run.calls[1:])


def test_keychain_put_quotes_a_folder_with_spaces_and_quotes(tmp_path):
    odd = tmp_path / 'my "mac" folder\\x'
    run = StoreRun()
    keychain = Keychain(run)
    keychain.put(SITE, odd, KEY)
    assert keychain.get(SITE, odd) == KEY
    assert list(run.items) == [account(odd)]


@pytest.mark.parametrize("key", ["", "eq_ab cd", 'eq_a"b', "eq_a\nb", "eq_a;b", "eq_a\\b", "eq_\u00e9"])
def test_keychain_put_refuses_keys_that_could_inject_a_command(key, folder):
    run = FakeRun()
    with pytest.raises(ConnectionError_) as e:
        Keychain(run).put(SITE, folder, key)
    assert run.calls == []
    assert key == "" or key not in str(e.value)


def test_keychain_put_refuses_bad_site(folder):
    run = FakeRun()
    with pytest.raises(ConnectionError_):
        Keychain(run).put("https://equanta.co/x", folder, KEY)
    assert run.calls == []


def test_keychain_put_failure_never_shows_key(folder):
    run = FakeRun(returncode=1)
    with pytest.raises(ConnectionError_) as e:
        Keychain(run).put(SITE, folder, KEY)
    assert KEY not in str(e.value)


def test_keychain_put_reads_the_key_back_and_fails_if_it_differs(folder):
    # `security` says ok, but what is stored is not the key we sent
    run = FakeRun(stdout="eq_SomethingElse\n")
    with pytest.raises(ConnectionError_) as e:
        Keychain(run).put(SITE, folder, KEY)
    assert "did not save" in str(e.value)
    assert KEY not in str(e.value) and "SomethingElse" not in str(e.value)
    assert [a[0] for a, _ in run.calls] == ["security", "security"]
    assert run.calls[1][0][1] == "find-generic-password"


def test_keychain_put_fails_if_nothing_reads_back(folder):
    with pytest.raises(ConnectionError_):
        Keychain(FakeRun(stdout="")).put(SITE, folder, KEY)


def test_keychain_get_returns_key_from_stdout_and_key_not_in_argv(folder):
    run = FakeRun(stdout=KEY + "\n")
    assert Keychain(run).get(SITE, folder) == KEY
    (args, kw), = run.calls
    assert args == ["security", "find-generic-password", "-s", "equanta", "-a", account(folder), "-w"]
    assert kw.get("capture_output") is True


def test_keychain_get_missing_returns_none(folder):
    assert Keychain(FakeRun(returncode=44)).get(SITE, folder) is None


def test_keychain_get_other_failure_is_a_plain_error(folder):
    with pytest.raises(ConnectionError_) as e:
        Keychain(FakeRun(returncode=1, stdout="whatever")).get(SITE, folder)
    assert "whatever" not in str(e.value)


def test_keychain_get_empty_key_counts_as_missing(folder):
    assert Keychain(FakeRun(stdout="\n")).get(SITE, folder) is None


def test_keychain_delete(folder):
    run = FakeRun()
    assert Keychain(run).delete(SITE, folder) is True
    assert run.calls[0][0] == ["security", "delete-generic-password", "-s", "equanta", "-a", account(folder)]
    assert Keychain(FakeRun(returncode=44)).delete(SITE, folder) is False
    with pytest.raises(ConnectionError_):
        Keychain(FakeRun(returncode=1)).delete(SITE, folder)


def test_keychain_account_uses_the_checked_origin(folder):
    run = FakeRun(stdout=KEY)
    Keychain(run).get("https://equanta.co/", folder)
    assert run.calls[0][0][5] == account(folder)


def test_two_folders_on_one_site_never_share_a_keychain_entry(tmp_path):
    real, scratch = tmp_path / "real", tmp_path / "scratch"
    run = StoreRun()
    keychain = Keychain(run)
    keychain.put(SITE, real, KEY)
    keychain.put(SITE, scratch, "eq_other")
    assert keychain.get(SITE, real) == KEY and keychain.get(SITE, scratch) == "eq_other"
    # logging out of one folder leaves the other's key alone
    assert keychain.delete(SITE, scratch) is True
    assert keychain.get(SITE, scratch) is None
    assert keychain.get(SITE, real) == KEY
    assert keychain.delete(SITE, scratch) is False
    assert list(run.items) == [account(real)]


def test_keychain_missing_security_tool_is_a_plain_error():
    def run(args, **kw):
        raise FileNotFoundError("security")
    with pytest.raises(ConnectionError_):
        Keychain(run).get(SITE, Path("."))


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
