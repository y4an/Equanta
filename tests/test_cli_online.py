"""equanta login, logout, upload and online mode in the CLI.

No real Keychain, browser, network or ~/Equanta: the Keychain and browser are
fakes, the HTTP opener calls the real API app in-process, and the portfolio
folder is a temp folder. The listener tests use a real socket on 127.0.0.1.
"""

import http.client
import json
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import replace

import pytest

from conftest import DEFAULT, ROOT
from equanta.cli import (
    BACK_ON_FILE,
    NOT_CONNECTED,
    ONLINE_NOT_HERE,
    TIMED_OUT,
    main,
)
from equanta.connection import (
    CONNECTION_FILE,
    ConnectionError_,
    keychain_account,
    load_connection,
    save_connection,
)
from equanta.login import DONE_PATH, MAX_BODY_BYTES, Listener, Services
from equanta.portfolio import load
from equanta.remote import OFFLINE, SIGN_IN_AGAIN
from equanta.web.keys import new_key
from test_remote import FIELDS, QUOTES, SITE, URL, World

CONFIG = str(ROOT / "config.toml")
FORM = "application/x-www-form-urlencoded"


class FakeKeychain:
    """Entries are named like the real Keychain names them: site plus resolved folder."""

    def __init__(self, error=None):
        self.keys, self.error, self.deleted, self.puts = {}, error, [], []

    def get(self, site, folder):
        return self.keys.get(keychain_account(site, folder))

    def put(self, site, folder, key):
        if self.error:
            raise self.error
        self.puts.append(keychain_account(site, folder))
        self.keys[keychain_account(site, folder)] = key

    def delete(self, site, folder):
        self.deleted.append(keychain_account(site, folder))
        return self.keys.pop(keychain_account(site, folder), None) is not None


def mine(tmp_path, key=None, site=SITE):
    """The Keychain contents for the Mac folder: its one entry, or nothing if no key."""
    return {} if key is None else {keychain_account(site, tmp_path / "mac"): key}


class Clock:
    """Time that moves 100 seconds each time it is read."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 100
        return self.now


def post_full(port, body, headers=None, path="/callback"):
    """One real POST to the listener (a redirect is not followed). Returns (status, body, headers)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", path, body=body, headers={"Content-Type": FORM, **(headers or {})})
        r = conn.getresponse()
        return r.status, r.read(), dict(r.getheaders())
    finally:
        conn.close()


def post(port, body, headers=None, path="/callback"):
    status, text, _ = post_full(port, body, headers, path)
    return status, text


def form(key, state, **more):
    return urllib.parse.urlencode({"key": key, "state": state, **more})


class Browser:
    """Stands in for webbrowser.open. Runs the given posts against the listener, in a thread
    (the listener only answers once the CLI is waiting)."""

    def __init__(self, world, *steps):
        self.world, self.steps, self.statuses, self.url, self.thread = world, steps, [], None, None

    def __call__(self, url):
        self.url = url
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        port, state = int(q["port"][0]), q["state"][0]

        def run():
            for step in self.steps:
                self.statuses.append(step(port, state))

        self.thread = threading.Thread(target=run)
        self.thread.start()
        return True

    def join(self):
        if self.thread:
            self.thread.join(10)


def good(world):
    return lambda port, state: post(port, form(world.key, state))[0]


def run(tmp_path, *argv, services=None):
    return main([*argv, "--config", CONFIG, "--dir", str(tmp_path / "mac")], services)


def login(tmp_path, world, *steps, site=SITE, keychain=None, run_out=False):
    """run_out: time runs out once the browser has sent all its posts."""
    keychain = keychain or FakeKeychain()
    browser = Browser(world, *steps)
    clock = time.monotonic
    if run_out:
        reads = []

        def clock():
            reads.append(1)
            first = len(reads) == 1  # the first read sets the deadline
            return 0.0 if first or browser.thread is None or browser.thread.is_alive() else 10_000.0
    services = Services(keychain=keychain, opener=world.opener, open_browser=browser, clock=clock)
    code = run(tmp_path, "login", "--site", site, services=services)
    browser.join()
    return code, keychain, browser


def connected(tmp_path, cfg=DEFAULT):
    """A Mac that is logged in to a fake site with a real API app behind it."""
    world = World(tmp_path / "world", cfg)
    keychain = FakeKeychain()
    keychain.keys.update(mine(tmp_path, world.key))
    save_connection(tmp_path / "mac", SITE)
    browser = Browser(world)
    services = Services(keychain=keychain, opener=world.opener, open_browser=browser)
    return world, keychain, services, browser


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "world", DEFAULT)


# --- login ---

def test_login_stores_key_and_connection(tmp_path, world, capsys):
    code, keychain, browser = login(tmp_path, world, good(world))
    out = capsys.readouterr()
    assert code == 0
    assert keychain.keys == mine(tmp_path, world.key)
    assert load_connection(tmp_path / "mac") == SITE
    assert f"Connected to {SITE}. This Mac now uses your online portfolio." in out.out
    # the key was checked against the site
    assert [(c.method, c.path) for c in world.opener.calls] == [("GET", "/api/listings")]
    # the link is printed, with the sign-in-first line; it holds only port and state
    q = urllib.parse.urlsplit(browser.url)
    assert f"If the browser asks you to sign in first, sign in, then open this link again: {browser.url}" in out.out
    assert browser.url.startswith(f"{SITE}/connect/mac?port=") and set(urllib.parse.parse_qs(q.query)) == {"port", "state"}
    assert browser.statuses == [303]
    assert world.key not in out.out + out.err + browser.url


def test_login_ignores_wrong_state_then_accepts_right_one(tmp_path, world):
    wrong = lambda port, state: post(port, form(world.key, "x" * 43))[0]
    code, keychain, browser = login(tmp_path, world, wrong, good(world))
    assert code == 0
    assert browser.statuses == [400, 303]
    assert keychain.keys == mine(tmp_path, world.key)


def test_login_refuses_non_eq_key(tmp_path, world, capsys):
    steps = [
        lambda port, state: post(port, form("abc123", state))[0],
        lambda port, state: post(port, form("eq_has space", state))[0],
        lambda port, state: post(port, form("eq_", state))[0],
        lambda port, state: post(port, form("eq_ünï", state))[0],
    ]
    code, keychain, browser = login(tmp_path, world, *steps, run_out=True)
    assert code == 2
    assert browser.statuses == [400, 400, 400, 400]
    assert keychain.keys == {} and not (tmp_path / "mac" / CONNECTION_FILE).exists()
    assert world.opener.calls == []
    assert TIMED_OUT in capsys.readouterr().err


def test_login_refuses_a_page_on_another_site_then_accepts_the_real_one(tmp_path, world):
    def other_site(port, state):
        return post(port, form(world.key, state), {"Origin": "https://evil.example"})[0]

    def real_site(port, state):  # the site's page: Chrome sends "null" under its referrer policy
        return post(port, form(world.key, state), {"Origin": "null"})[0]

    code, keychain, browser = login(tmp_path, world, other_site, real_site)
    assert (code, browser.statuses) == (0, [400, 303])
    assert keychain.keys == mine(tmp_path, world.key)


def test_login_second_callback_is_not_accepted(tmp_path, world):
    seen = {}

    def first(port, state):
        seen["port"] = port
        return post(port, form(world.key, state))[0]

    code, keychain, browser = login(tmp_path, world, first)
    assert code == 0
    with pytest.raises(OSError):  # the listener is closed once the key arrived
        post(seen["port"], form(new_key(), "y" * 43))
    assert keychain.keys == mine(tmp_path, world.key)


def test_login_times_out_cleanly(tmp_path, world, capsys):
    code, keychain, browser = login(tmp_path, world, run_out=True)
    out = capsys.readouterr()
    assert code == 2
    assert TIMED_OUT in out.err
    assert keychain.keys == {} and not (tmp_path / "mac" / CONNECTION_FILE).exists()
    assert world.opener.calls == []


def test_login_refuses_a_bad_site_without_opening_a_browser(tmp_path, world, capsys):
    for site in ("http://equanta.example", "https://equanta.example/path", "ftp://x.example", "equanta.co"):
        code, keychain, browser = login(tmp_path, world, good(world), site=site)
        assert code == 2 and browser.url is None
        assert "plain https address" in capsys.readouterr().err
    assert keychain.keys == {} and not (tmp_path / "mac" / CONNECTION_FILE).exists()


def test_login_with_a_key_the_site_does_not_know_keeps_nothing(tmp_path, world, capsys):
    stranger = new_key()
    keychain = FakeKeychain()
    code, keychain, browser = login(
        tmp_path, world, lambda port, state: post(port, form(stranger, state))[0], keychain=keychain)
    err = capsys.readouterr().err
    assert code == 2 and SIGN_IN_AGAIN in err and UNCHANGED in err
    # the key was only ever held in memory: the Keychain was never written or deleted
    assert keychain.keys == {} and keychain.puts == [] and keychain.deleted == []
    assert not (tmp_path / "mac" / CONNECTION_FILE).exists()
    assert stranger not in err


UNCHANGED = "previous connection is unchanged"


def stranger_step(key=None):
    key = key or new_key()
    return lambda port, state: post(port, form(key, state))[0]


def file_bytes(tmp_path):
    return (tmp_path / "mac" / CONNECTION_FILE).read_bytes()


def test_relogin_with_a_key_the_site_rejects_keeps_the_old_key_and_connection(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)
    stranger = new_key()
    code, keychain, browser = login(tmp_path, world, stranger_step(stranger), keychain=keychain)
    err = capsys.readouterr().err
    assert code == 2 and UNCHANGED in err and "Settings" in err
    assert keychain.keys == mine(tmp_path, world.key)  # the old key is still there
    assert keychain.puts == [] and keychain.deleted == []
    assert file_bytes(tmp_path) == before and load_connection(tmp_path / "mac") == SITE
    assert stranger not in err
    # the Mac still works online with the old key
    assert run(tmp_path, "list", services=Services(keychain=keychain, opener=world.opener)) == 0


def test_relogin_when_the_site_is_unreachable_keeps_the_old_key_and_connection(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)

    class Down:
        def open(self, req, timeout=None):
            raise OSError("boom")

    world.opener = Down()
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    err = capsys.readouterr().err
    assert code == 2 and OFFLINE in err and UNCHANGED in err
    assert keychain.keys == mine(tmp_path, world.key) and keychain.puts == []
    assert file_bytes(tmp_path) == before


def test_relogin_that_times_out_keeps_the_old_key_and_connection(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)
    code, keychain, browser = login(tmp_path, world, keychain=keychain, run_out=True)
    err = capsys.readouterr().err
    assert code == 2 and TIMED_OUT in err and UNCHANGED in err
    assert keychain.keys == mine(tmp_path, world.key) and keychain.puts == [] and keychain.deleted == []
    assert file_bytes(tmp_path) == before
    assert world.opener.calls == []


def test_relogin_cancelled_keeps_the_old_key_and_connection(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)

    def cancelled():
        raise KeyboardInterrupt

    services = Services(keychain=keychain, opener=world.opener, open_browser=lambda url: True, clock=cancelled)
    code = run(tmp_path, "login", "--site", SITE, services=services)
    err = capsys.readouterr().err
    assert code == 2 and "cancelled" in err and UNCHANGED in err
    assert keychain.keys == mine(tmp_path, world.key) and keychain.puts == [] and keychain.deleted == []
    assert file_bytes(tmp_path) == before


def test_relogin_that_works_replaces_the_key_and_connection(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    keychain.keys.update(mine(tmp_path, "eq_oldkeyfromlastweek"))  # an older key is stored
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    assert code == 0
    assert keychain.keys == mine(tmp_path, world.key)
    assert load_connection(tmp_path / "mac") == SITE
    assert "Connected to" in capsys.readouterr().out


def test_the_key_is_checked_before_anything_is_written(tmp_path, world):
    keychain = FakeKeychain()
    seen = []

    class Spy:
        def open(self, req, timeout=None):
            seen.append((len(keychain.puts), (tmp_path / "mac" / CONNECTION_FILE).exists()))
            return world.opener.open(req, timeout=timeout)

    browser = Browser(world, good(world))
    services = Services(keychain=keychain, opener=Spy(), open_browser=browser)
    assert run(tmp_path, "login", "--site", SITE, services=services) == 0
    browser.join()
    assert seen == [(0, False)]  # at the check: no key stored, no connection file yet


def test_relogin_put_that_fails_halfway_restores_the_old_key(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)

    class HalfWay(FakeKeychain):
        def put(self, site, folder, key):
            super().put(site, folder, key)  # stored, then the read-back fails
            raise ConnectionError_("The macOS Keychain did not save your key correctly.")

    half = HalfWay()
    half.keys.update(keychain.keys)
    code, half, browser = login(tmp_path, world, good(world), keychain=half)
    err = capsys.readouterr().err
    assert code == 2 and "did not save" in err and UNCHANGED in err
    assert half.keys == mine(tmp_path, world.key) and file_bytes(tmp_path) == before


def test_login_that_cannot_save_the_connection_file_puts_the_old_key_back(tmp_path, world, monkeypatch, capsys):
    keychain = FakeKeychain()
    keychain.keys.update(mine(tmp_path, "eq_oldkeyfromlastweek"))

    def broken(folder, site):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("equanta.cli.save_connection", broken)
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    assert code == 2 and "can't save the connection" in capsys.readouterr().err
    assert keychain.keys == mine(tmp_path, "eq_oldkeyfromlastweek")


def test_login_that_cannot_save_the_connection_file_removes_a_new_key(tmp_path, world, monkeypatch):
    def broken(folder, site):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("equanta.cli.save_connection", broken)
    code, keychain, browser = login(tmp_path, world, good(world))
    assert code == 2 and keychain.keys == {}


# --- switching sites, Ctrl+C, and an unreadable old key ---

OTHER_SITE = "https://other.example"


def on_other_site(world):
    """The fake API app answers for SITE; make it answer for OTHER_SITE too."""
    real = world.opener

    class Rewrite:
        def open(self, req, timeout=None):
            again = urllib.request.Request(req.full_url.replace(OTHER_SITE, SITE), headers=dict(req.header_items()))
            return real.open(again, timeout=timeout)

    world.opener = Rewrite()


def test_login_to_a_different_site_removes_the_old_sites_key(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)  # connected to SITE
    on_other_site(world)
    code, keychain, browser = login(tmp_path, world, good(world), site=OTHER_SITE, keychain=keychain)
    assert code == 0
    assert keychain.keys == mine(tmp_path, world.key, site=OTHER_SITE)
    assert keychain.deleted == [keychain_account(SITE, tmp_path / "mac")]
    assert load_connection(tmp_path / "mac") == OTHER_SITE


def test_login_to_a_different_site_tells_you_if_the_old_key_stays(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)

    class Stuck(FakeKeychain):
        def delete(self, site, folder):
            raise ConnectionError_("Could not remove your key from the macOS Keychain.")

    stuck = Stuck()
    stuck.keys.update(keychain.keys)
    on_other_site(world)
    code, stuck, browser = login(tmp_path, world, good(world), site=OTHER_SITE, keychain=stuck)
    err = capsys.readouterr().err
    assert code == 0 and load_connection(tmp_path / "mac") == OTHER_SITE
    assert SITE in err and "Revoke" in err


def test_relogin_to_the_same_site_does_not_delete_anything(tmp_path):
    world, keychain, _, _ = connected(tmp_path)
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    assert code == 0 and keychain.deleted == []


def test_login_with_a_damaged_connection_file_still_works(tmp_path):
    world, keychain, _, _ = connected(tmp_path)
    (tmp_path / "mac" / CONNECTION_FILE).write_text("not json {", encoding="utf-8")
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    assert code == 0 and load_connection(tmp_path / "mac") == SITE and keychain.deleted == []


def test_ctrl_c_while_checking_the_key_writes_nothing(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)

    class Interrupted:
        def open(self, req, timeout=None):
            raise KeyboardInterrupt

    world.opener = Interrupted()
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    err = capsys.readouterr().err
    assert code == 2 and "cancelled" in err and UNCHANGED in err
    assert keychain.keys == mine(tmp_path, world.key) and keychain.puts == []
    assert file_bytes(tmp_path) == before


def test_ctrl_c_while_storing_puts_the_old_key_back(tmp_path, capsys):
    world, keychain, _, _ = connected(tmp_path)
    before = file_bytes(tmp_path)

    class Interrupted(FakeKeychain):
        def put(self, site, folder, key):
            super().put(site, folder, key)
            if len(self.puts) == 1:  # stored, then Ctrl+C (only the first time)
                raise KeyboardInterrupt

    stored = Interrupted()
    stored.keys.update(keychain.keys)
    code, stored, browser = login(tmp_path, world, good(world), keychain=stored)
    err = capsys.readouterr().err
    assert code == 2 and "cancelled" in err and UNCHANGED in err
    assert stored.keys == mine(tmp_path, world.key) and file_bytes(tmp_path) == before


def test_ctrl_c_before_the_connection_file_is_written_removes_a_new_key(tmp_path, world, monkeypatch):
    def interrupted(folder, site):
        raise KeyboardInterrupt

    monkeypatch.setattr("equanta.cli.save_connection", interrupted)
    code, keychain, browser = login(tmp_path, world, good(world))
    assert code == 2 and keychain.keys == {}
    assert not (tmp_path / "mac" / CONNECTION_FILE).exists()


def test_rollback_leaves_the_entry_alone_when_the_old_key_could_not_be_read(tmp_path, world, monkeypatch, capsys):
    class Unreadable(FakeKeychain):
        def get(self, site, folder):
            raise ConnectionError_("Could not read your key from the macOS Keychain.")

    keychain = Unreadable()
    keychain.keys.update(mine(tmp_path, "eq_oldkeyfromlastweek"))  # an entry that really exists

    def broken(folder, site):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("equanta.cli.save_connection", broken)
    code, keychain, browser = login(tmp_path, world, good(world), keychain=keychain)
    err = capsys.readouterr().err
    assert code == 2 and keychain.deleted == []  # never deleted what might have been there
    assert keychain.keys == mine(tmp_path, world.key)  # not touched again after the failed save
    assert "left as it is" in err and UNCHANGED in err


# --- two folders on one site never share a key ---

def login_in(folder, world, keychain):
    browser = Browser(world, good(world))
    services = Services(keychain=keychain, opener=world.opener, open_browser=browser)
    code = main(["login", "--site", SITE, "--config", CONFIG, "--dir", str(folder)], services)
    browser.join()
    return code


def test_login_and_logout_in_another_folder_never_touch_this_macs_key(tmp_path, world):
    keychain = FakeKeychain()
    scratch = tmp_path / "scratch"
    assert login_in(tmp_path / "mac", world, keychain) == 0
    assert login_in(scratch, world, keychain) == 0
    assert set(keychain.keys) == {keychain_account(SITE, tmp_path / "mac"), keychain_account(SITE, scratch)}
    services = Services(keychain=keychain)
    assert main(["logout", "--config", CONFIG, "--dir", str(scratch)], services) == 0
    assert keychain.keys == mine(tmp_path, world.key)  # this Mac's entry is still there
    assert load_connection(tmp_path / "mac") == SITE and load_connection(scratch) is None


def test_a_failed_login_in_another_folder_leaves_this_macs_key(tmp_path, world):
    keychain = FakeKeychain()
    assert login_in(tmp_path / "mac", world, keychain) == 0
    browser = Browser(world, stranger_step())
    services = Services(keychain=keychain, opener=world.opener, open_browser=browser)
    scratch = tmp_path / "scratch"
    assert main(["login", "--site", SITE, "--config", CONFIG, "--dir", str(scratch)], services) == 2
    browser.join()
    assert keychain.keys == mine(tmp_path, world.key) and load_connection(scratch) is None


def test_login_keychain_failure_keeps_nothing(tmp_path, world, capsys):
    bad = FakeKeychain(error=ConnectionError_("Could not save your key in the macOS Keychain."))
    code, keychain, browser = login(tmp_path, world, good(world), keychain=bad)
    assert code == 2 and "Could not save your key" in capsys.readouterr().err
    assert not (tmp_path / "mac" / CONNECTION_FILE).exists()


def test_login_browser_that_cannot_open_still_prints_the_link(tmp_path, world, capsys):
    def no_browser(url):
        raise RuntimeError("no browser")

    services = Services(keychain=FakeKeychain(), opener=world.opener, open_browser=no_browser, clock=Clock())
    code = run(tmp_path, "login", "--site", SITE, services=services)
    out = capsys.readouterr()
    assert code == 2
    assert "Open the link above yourself" in out.out and "/connect/mac?port=" in out.out


# --- the listener, on a real socket ---

def listening(state="s" * 43):
    listener = Listener(SITE, state)
    got = {}
    thread = threading.Thread(target=lambda: got.update(key=listener.wait(5)))
    thread.start()
    return listener, got, thread, state


def test_listener_binds_loopback_only():
    listener = Listener(SITE, "s" * 43)
    try:
        assert listener._server.server_address[0] == "127.0.0.1"
        assert listener.port > 1023
    finally:
        listener.close()


def test_listener_good_post_is_a_303_back_to_the_site_with_no_body():
    listener, got, thread, state = listening()
    key = new_key()
    try:
        status, body, headers = post_full(listener.port, form(key, state), {"Origin": SITE})
    finally:
        thread.join(10)
        listener.close()
    assert status == 303 and body == b""
    assert headers["Location"] == SITE + DONE_PATH == f"{SITE}/settings?done=mac"
    assert headers["Cache-Control"] == "no-store"
    assert got["key"] == key


@pytest.mark.parametrize("origin", [None, SITE, "null"])
def test_listener_accepts_an_absent_site_or_null_origin(origin):
    listener, got, thread, state = listening()
    key = new_key()
    try:
        status, _ = post(listener.port, form(key, state), {"Origin": origin} if origin else None)
    finally:
        thread.join(10)
        listener.close()
    assert status == 303 and got["key"] == key


def test_listener_refuses_everything_that_is_not_the_exact_callback():
    listener, got, thread, state = listening()
    key = new_key()
    port = listener.port
    refused = [
        post(port, form(key, state), path="/other"),
        post(port, form(key, state), {"Origin": "https://evil.example"}),
        post(port, form(key, state), {"Origin": SITE + ".evil.com"}),
        post(port, form(key, state), {"Origin": "NULL"}),
        post(port, form(key, state), path="/callback?x=1"),
        post(port, form(key, state), {"Content-Type": "text/plain"}),
        post(port, form(key, state, extra="1")),  # exactly two fields
        post(port, urllib.parse.urlencode({"key": key})),
        post(port, form(key, state) + "&key=" + key),  # a repeated field
        post(port, form(key, "z" * 43)),
        post(port, form("sk-" + key, state)),
        post(port, "key=" + "eq_" + "a" * MAX_BODY_BYTES + "&state=" + state),  # over the size limit
        post(port, ""),
        post(port, b"\xff\xfe=1"),
    ]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/callback")
    refused.append((conn.getresponse().status, b""))
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("PUT", "/callback", body=form(key, state), headers={"Content-Type": FORM})
    refused.append((conn.getresponse().status, b""))
    conn.close()
    assert [s for s, _ in refused] == [400] * len(refused)
    assert thread.is_alive()  # still waiting
    status, _ = post(port, form(key, state))  # the good one still works
    thread.join(10)
    listener.close()
    assert status == 303 and got["key"] == key


def test_listener_never_logs_a_request(capsys):
    listener, got, thread, state = listening()
    key = new_key()
    post(listener.port, form(key, "bad" * 15))
    post(listener.port, form(key, state))
    thread.join(10)
    listener.close()
    out = capsys.readouterr()
    assert key not in out.out + out.err and state not in out.out + out.err
    assert out.out == "" and out.err == ""


def test_listener_stops_at_the_deadline():
    listener = Listener(SITE, "s" * 43)
    try:
        assert listener.wait(300, Clock()) is None
    finally:
        listener.close()


# --- logout ---

def test_logout_back_to_file_mode(tmp_path, world, capsys):
    world, keychain, services, _ = connected(tmp_path)
    code = run(tmp_path, "logout", services=services)
    assert code == 0
    assert BACK_ON_FILE in capsys.readouterr().out
    assert keychain.keys == {} and keychain.deleted == [keychain_account(SITE, tmp_path / 'mac')]
    assert load_connection(tmp_path / "mac") is None
    # a command now reads the local file again
    assert run(tmp_path, "list", services=services) == 0
    assert "Portfolio is empty" in capsys.readouterr().out
    assert world.opener.calls == []


def test_logout_says_the_key_stays_valid_until_revoked(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)
    assert run(tmp_path, "logout", services=services) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == BACK_ON_FILE
    assert lines[1] == "The key stays valid until you revoke it in Settings on the site."


def test_logout_works_when_the_connection_file_is_damaged(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)
    (tmp_path / "mac" / CONNECTION_FILE).write_text("not json {", encoding="utf-8")
    code = run(tmp_path, "logout", services=services)
    out = capsys.readouterr()
    assert code == 0 and BACK_ON_FILE in out.out
    assert not (tmp_path / "mac" / CONNECTION_FILE).exists()
    assert keychain.deleted == []  # the site is unknown, so no Keychain entry is named
    assert "Revoke it in Settings" in out.err


def test_logout_when_not_connected_says_so(tmp_path, capsys):
    services = Services(keychain=FakeKeychain())
    assert run(tmp_path, "logout", services=services) == 0
    assert "was not connected" in capsys.readouterr().out


def test_logout_still_ends_online_mode_if_the_keychain_fails(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)

    def broken(site, folder):
        raise ConnectionError_("Could not remove your key from the macOS Keychain.")

    keychain.delete = broken
    code = run(tmp_path, "logout", services=services)
    err = capsys.readouterr().err
    assert code == 2 and "Revoke it in Settings" in err
    assert load_connection(tmp_path / "mac") is None


# --- upload ---

def add_local(tmp_path, name="Harbor"):
    args = ["add", "--name", name, "--asking-price", "$600k", "--revenue", "1.5M", "--sde", "200k",
            "--industry", "pest control", "--years", "10", "--reason", "Retiring"]
    assert run(tmp_path, *args) == 0


def test_upload_moves_portfolio_and_keeps_local_file(tmp_path, capsys):
    add_local(tmp_path, "Harbor")
    add_local(tmp_path, "Other Co")
    local = tmp_path / "mac" / "portfolio.json"
    before = local.read_bytes()
    world, keychain, services, _ = connected(tmp_path)
    capsys.readouterr()
    assert run(tmp_path, "upload", services=services) == 0
    out = capsys.readouterr().out
    assert "Uploaded 2 listings (0 archived)." in out
    assert local.read_bytes() == before  # the local file is the backup
    assert world.store.doc == load(local)
    assert [(c.method, c.path) for c in world.opener.calls] == [("POST", "/api/import")]


def test_upload_reads_the_local_file_with_the_active_config(tmp_path, capsys):
    # a dossier saved under a looser config ("Revenue" is a law word there) uploads under that config
    from equanta.actions import Actions
    from equanta.config import load_config
    from equanta.store import FileStore
    text = (ROOT / "config.toml").read_text(encoding="utf-8").replace('"Regulation", "Reg"', '"Revenue", "Regulation", "Reg"')
    loose_file = tmp_path / "loose.toml"
    loose_file.write_text(text, encoding="utf-8")
    loose = load_config(loose_file)
    assert "Revenue" in loose.dossier.law_words and "Revenue" not in DEFAULT.dossier.law_words
    mac = tmp_path / "mac"
    a = Actions(FileStore(mac, loose), loose, today=lambda: "2026-12-01")
    lid = a.add_listing(FIELDS, QUOTES, URL).listing_id
    sec = {"key": "questions", "title": "", "buyer_meaning": ["Ask."], "points": [{"text": "Is it Revenue 500?"}]}
    a.save_dossier(lid, {"researchers": 1, "verdict": {"answer": "buy", "summary": "s", "price_note": "p",
                                                       "deciders": ["a"]}, "sections": [sec]})
    world, keychain, services, _ = connected(tmp_path, loose)
    capsys.readouterr()
    assert main(["upload", "--config", str(loose_file), "--dir", str(mac)], services) == 0
    assert "Uploaded 1 listing" in capsys.readouterr().out
    assert world.store.doc["listings"][0]["dossier"]
    # the shipped config would refuse that local file
    assert main(["upload", "--config", CONFIG, "--dir", str(mac)], services) == 2


def test_upload_leaves_filed_uk_figures_out_and_says_so(tmp_path, capsys):
    from equanta.actions import Actions
    from equanta.config import load_config
    from equanta.outside import clean_saved, is_filed_figure
    from equanta.store import FileStore
    from test_companies_house_save import accounts, figures
    add_local(tmp_path, "Harbor")
    folder = tmp_path / "mac"
    cfg = load_config(CONFIG)
    actions = Actions(FileStore(folder), cfg)
    (filed,) = figures(accounts(start="2023-01-01", end="2023-12-31"), made_up="2023-12-31")
    actions.save_filed_figures(1, [filed])
    actions.save_outside_figures(1, [{"field": "sde", "value": "$210,000", "kind": "reported",
                                      "quote": "SDE $210,000", "source_url": "https://example.com/annual",
                                      "source_title": "Annual report", "as_of": "2025"}])
    local = folder / "portfolio.json"
    before = local.read_bytes()
    saved_figures = load(local)["listings"][0]["outside"]
    assert [is_filed_figure(f, cfg) for f in saved_figures] == [True, False]
    with pytest.raises(Exception, match="in pounds"):  # the site's own check still refuses a filed figure
        clean_saved([saved_figures[0]], cfg, "2026-12-03")
    world, keychain, services, _ = connected(tmp_path)
    capsys.readouterr()
    assert run(tmp_path, "upload", services=services) == 0
    out = capsys.readouterr().out
    assert "Uploaded 1 listings (0 archived)." in out or "Uploaded 1 listing" in out
    assert ("1 UK filed-accounts figure stays on this Mac; online copies don't take filed figures yet." in out)
    online = world.store.doc["listings"][0]["outside"]
    assert [f["field"] for f in online] == ["sde"]  # the typed figure went up; the filed one did not
    assert local.read_bytes() == before  # the local file is unchanged


def test_upload_with_only_filed_figures_still_uploads_the_listing(tmp_path, capsys):
    from equanta.actions import Actions
    from equanta.config import load_config
    from equanta.store import FileStore
    from test_companies_house_save import accounts, figures
    add_local(tmp_path, "Harbor")
    Actions(FileStore(tmp_path / "mac"), load_config(CONFIG)).save_filed_figures(
        1, figures(accounts(start="2023-01-01", end="2023-12-31"), made_up="2023-12-31"))
    world, keychain, services, _ = connected(tmp_path)
    capsys.readouterr()
    assert run(tmp_path, "upload", services=services) == 0
    assert len(world.store.doc["listings"]) == 1 and "outside" not in world.store.doc["listings"][0]
    assert "stays on this Mac" in capsys.readouterr().out


def test_upload_refused_when_online_not_empty(tmp_path, capsys):
    add_local(tmp_path)
    local = tmp_path / "mac" / "portfolio.json"
    before = local.read_bytes()
    world, keychain, services, _ = connected(tmp_path)
    world.add()
    online = json.dumps(world.store.doc, sort_keys=True)
    capsys.readouterr()
    assert run(tmp_path, "upload", services=services) == 2
    assert "already has listings" in capsys.readouterr().err
    assert json.dumps(world.store.doc, sort_keys=True) == online  # online data untouched
    assert local.read_bytes() == before


def test_upload_refuses_a_hand_edited_file(tmp_path, capsys):
    add_local(tmp_path)
    local = tmp_path / "mac" / "portfolio.json"
    doc = json.loads(local.read_text())
    doc["listings"][0]["fields"]["asking_price"] = 600000  # not text
    local.write_text(json.dumps(doc), encoding="utf-8")
    world, keychain, services, _ = connected(tmp_path)
    capsys.readouterr()
    assert run(tmp_path, "upload", services=services) == 2
    assert capsys.readouterr().err.startswith("equanta:")
    assert world.store.doc["listings"] == []


def test_upload_needs_online_mode(tmp_path, capsys):
    add_local(tmp_path)
    services = Services(keychain=FakeKeychain())
    capsys.readouterr()
    assert run(tmp_path, "upload", services=services) == 2
    assert NOT_CONNECTED in capsys.readouterr().err


def test_upload_of_an_empty_local_portfolio_sends_nothing(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)
    assert run(tmp_path, "upload", services=services) == 1
    assert "Nothing to upload" in capsys.readouterr().err
    assert world.opener.calls == []


# --- online mode ---

def test_online_list_matches_file_list_text(tmp_path, capsys):
    add_local(tmp_path, "Harbor")
    add_local(tmp_path, "Other Co")
    capsys.readouterr()
    assert run(tmp_path, "list") == 0  # file mode, before connecting
    file_text = capsys.readouterr().out
    world, keychain, services, _ = connected(tmp_path)
    assert run(tmp_path, "upload", services=services) == 0
    capsys.readouterr()
    assert run(tmp_path, "list", services=services) == 0
    online_text = capsys.readouterr().out
    path = str(tmp_path / "mac" / "portfolio.json")
    assert online_text.replace(f"online ({SITE})", "X") == file_text.replace(path, "X")
    assert (tmp_path / "mac" / "online-backup.json").exists()


def test_online_list_when_empty(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)
    assert run(tmp_path, "list", services=services) == 0
    assert "online portfolio is empty" in capsys.readouterr().out


def test_online_commands_change_the_site_not_the_local_file(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)
    world.remote.add_listing(FIELDS, QUOTES, URL)
    capsys.readouterr()

    def go(*argv):
        code = run(tmp_path, *argv, services=services)
        return code, capsys.readouterr()

    code, out = go("status", "#1", "contacted", "--note", "called the broker")
    assert code == 0 and "ID 1 Harbor Pest Control" in out.out
    assert world.store.doc["listings"][0]["status"] == "contacted"
    assert go("gone", "1")[0] == 0 and world.store.doc["listings"][0]["gone"]
    assert go("gone", "1", "--undo")[0] == 0 and not world.store.doc["listings"][0].get("gone")
    code, out = go("clear", "1", "reason_for_sale")
    assert code == 0 and world.store.doc["listings"][0]["fields"]["reason_for_sale"] == ""
    code, out = go("remove", "1")
    assert code == 0 and world.store.doc["listings"] == [] and len(world.store.doc["archived"]) == 1
    code, out = go("restore", "1")
    assert code == 0 and len(world.store.doc["listings"]) == 1
    assert go("remove", "abc")[0] == 2
    assert not (tmp_path / "mac" / "portfolio.json").exists()
    assert not (tmp_path / "mac" / ".lock").exists()


def test_online_open_goes_to_the_site_portfolio(tmp_path, capsys):
    world, keychain, services, browser = connected(tmp_path)
    opened = []
    services.open_browser = opened.append
    assert run(tmp_path, "open", services=services) == 0
    assert opened == [f"{SITE}/portfolio"]
    assert world.opener.calls == []  # nothing local is served


def test_online_add_import_report_refused_exit_2_no_local_write(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)
    csv = ROOT / "fixtures" / "sample_listings.csv"
    for argv in (["add", "--name", "X", "--asking-price", "1"], ["import", str(csv)], ["report"]):
        capsys.readouterr()
        assert run(tmp_path, *argv, services=services) == 2
        assert ONLINE_NOT_HERE in capsys.readouterr().err
    assert sorted(p.name for p in (tmp_path / "mac").iterdir()) == [CONNECTION_FILE]
    assert world.opener.calls == []


def test_online_without_a_key_says_sign_in_again_and_never_uses_the_file(tmp_path, capsys):
    add_local(tmp_path)
    world, keychain, services, _ = connected(tmp_path)
    keychain.keys.clear()
    capsys.readouterr()
    for argv in (["list"], ["status", "1", "contacted"], ["upload"]):
        assert run(tmp_path, *argv, services=services) == 2
        err = capsys.readouterr().err
        assert SIGN_IN_AGAIN in err and "Traceback" not in err
    assert world.opener.calls == []


def test_online_server_down_is_a_plain_message(tmp_path, capsys):
    class Down:
        def open(self, req, timeout=None):
            raise OSError("boom")

    add_local(tmp_path)
    before = (tmp_path / "mac" / "portfolio.json").read_bytes()
    world, keychain, services, _ = connected(tmp_path)
    services.opener = Down()
    capsys.readouterr()
    for argv in (["list"], ["remove", "1"], ["upload"]):
        assert run(tmp_path, *argv, services=services) == 2
        err = capsys.readouterr().err
        assert "not reachable" in err and "Traceback" not in err
    assert (tmp_path / "mac" / "portfolio.json").read_bytes() == before


def test_online_corrupt_connection_file_is_refused_not_ignored(tmp_path, capsys):
    add_local(tmp_path)
    (tmp_path / "mac" / CONNECTION_FILE).write_text("{", encoding="utf-8")
    capsys.readouterr()
    assert run(tmp_path, "list", services=Services(keychain=FakeKeychain())) == 2
    assert "equanta logout" in capsys.readouterr().err


def test_online_text_from_the_site_has_no_control_characters(tmp_path, capsys):
    world, keychain, services, _ = connected(tmp_path)

    class Evil:
        def open(self, req, timeout=None):
            from test_remote import Reply
            return Reply(200, json.dumps({"message": "ok\x1b]0;pwned\x07 done\nsecond line"}).encode())

    services.opener = Evil()
    assert run(tmp_path, "remove", "1", services=services) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "second line" in out


def test_no_key_in_output(tmp_path, world, capsys):
    code, keychain, browser = login(tmp_path, world, good(world))
    assert code == 0
    world.remote.add_listing(FIELDS, QUOTES, URL)
    services = Services(keychain=keychain, opener=world.opener, open_browser=lambda url: True)
    seen = capsys.readouterr()
    text = seen.out + seen.err
    for argv in (["list"], ["status", "1", "contacted"], ["remove", "9"], ["upload"], ["add", "--name", "x"],
                 ["logout"]):
        run(tmp_path, *argv, services=services)
        seen = capsys.readouterr()
        text += seen.out + seen.err
    assert world.key not in text


def test_file_mode_is_unchanged_without_a_connection(tmp_path, capsys):
    add_local(tmp_path)
    capsys.readouterr()
    services = Services(keychain=FakeKeychain(error=ConnectionError_("never called")))
    assert run(tmp_path, "list", services=services) == 0
    assert "Harbor" in capsys.readouterr().out
    assert run(tmp_path, "report", services=services) == 0


def test_help_texts_mention_the_new_commands(capsys):
    with pytest.raises(SystemExit):
        main(["login", "-h"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--site" in text and "macOS Keychain" in text
    for name, words in (("logout", "Keychain"), ("upload", "backup")):
        with pytest.raises(SystemExit):
            main([name, "-h"])
        assert words in " ".join(capsys.readouterr().out.split())
