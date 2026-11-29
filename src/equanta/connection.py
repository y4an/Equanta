"""Mac online mode: which site this Mac uses, and where its key lives.

The site address is kept in connection.json inside the portfolio folder.
The personal key is kept only in the macOS Keychain, never in a file,
a command-line argument, a log line or an error message.
"""
import json
import re
import subprocess
import urllib.parse
from pathlib import Path

from .portfolio import PortfolioError, save

CONNECTION_FILE = "connection.json"
KEYCHAIN_SERVICE = "equanta"
KEYCHAIN_NOT_FOUND = 44  # the `security` tool's own exit code for "item not found"

# protocol constant. Only https: the local preview (http) always keeps its port,
# so a checked address is always accepted again.
DEFAULT_PORTS = {"https": 443}

_SITE_MESSAGE = "The site address must be a plain https address, like https://equanta.co."
# https://host[:port], or the local preview http://127.0.0.1:port / http://localhost:port
_SHAPE = re.compile(
    r"https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]+)?/?"
    r"|http://(?:127\.0\.0\.1|localhost):[0-9]+/?"
)
_KEY_CHARS = re.compile(r"[A-Za-z0-9_-]+")  # what a personal key is made of


class ConnectionError_(PortfolioError):
    """A problem with the site address, the connection file or the Keychain."""


def checked_site(url: str) -> str:
    """Return the site's origin without a trailing slash, or refuse."""
    if not isinstance(url, str) or not _SHAPE.fullmatch(url):
        raise ConnectionError_(_SITE_MESSAGE)
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port  # raises if it is out of range
    except ValueError:
        raise ConnectionError_(_SITE_MESSAGE) from None
    if port == 0:
        raise ConnectionError_(_SITE_MESSAGE)
    host = parts.hostname or ""
    if port == DEFAULT_PORTS.get(parts.scheme):
        port = None  # the same site always gives the same string
    return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")


def load_connection(folder: Path) -> str | None:
    """The saved site, or None (file mode). A corrupt file is refused, not ignored."""
    path = Path(folder) / CONNECTION_FILE
    if not path.exists():
        return None
    bad = ConnectionError_(
        f"{CONNECTION_FILE} is not valid. Run `equanta logout`, then `equanta login` again."
    )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise bad from None
    if not isinstance(data, dict) or set(data) != {"site"}:
        raise bad
    try:
        return checked_site(data["site"])
    except ConnectionError_:
        raise bad from None


def save_connection(folder: Path, site: str) -> None:
    """Write the site address to a private file."""
    save(Path(folder) / CONNECTION_FILE, {"site": checked_site(site)})


def delete_connection(folder: Path) -> bool:
    """Remove the connection file. True if there was one."""
    path = Path(folder) / CONNECTION_FILE
    if not path.exists():
        return False
    path.unlink()
    return True


def keychain_account(site: str, folder: Path) -> str:
    """The Keychain account name: the site, a bar, then the resolved portfolio folder.

    One entry per site and folder, so a scratch folder never shares the real Mac's key.
    """
    where = str(Path(folder).expanduser().resolve())
    if any(c in where for c in "\r\n\x00"):
        raise ConnectionError_("That portfolio folder name has characters the Keychain can't take.")
    return f"{checked_site(site)}|{where}"


def _quoted(text: str) -> str:
    # `security -i` reads double quotes and backslash escapes
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Keychain:
    """The macOS Keychain, through the `security` tool. One entry per site and folder."""

    def __init__(self, run=subprocess.run):
        self.run = run  # injected in tests; they never touch the real Keychain

    def _call(self, args: list[str], stdin: str | None = None):
        try:
            return self.run(args, input=stdin, capture_output=True, text=True, check=False)
        except OSError:
            raise ConnectionError_("The macOS Keychain is not available on this computer.") from None

    def get(self, site: str, folder: Path) -> str | None:
        name = keychain_account(site, folder)
        done = self._call(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", name, "-w"]
        )
        if done.returncode == KEYCHAIN_NOT_FOUND:
            return None
        if done.returncode != 0:
            raise ConnectionError_("Could not read your key from the macOS Keychain.")
        return (done.stdout or "").strip() or None

    def put(self, site: str, folder: Path, key: str) -> None:
        name = keychain_account(site, folder)
        if not isinstance(key, str) or not _KEY_CHARS.fullmatch(key):
            raise ConnectionError_("That key has characters a personal key never has.")
        # The key goes on stdin, so it never shows in the process list. Known trade-off:
        # an item made through `security` can be read without a prompt by any process
        # running as the same user.
        command = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {_quoted(name)} -w {key}\n"
        done = self._call(["security", "-i"], stdin=command)
        if done.returncode != 0:
            raise ConnectionError_("Could not save your key in the macOS Keychain.")
        # read it back: the tool can say ok and still not have stored what we sent
        if self.get(site, folder) != key:
            raise ConnectionError_("The macOS Keychain did not save your key correctly.")

    def delete(self, site: str, folder: Path) -> bool:
        name = keychain_account(site, folder)
        done = self._call(["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", name])
        if done.returncode == KEYCHAIN_NOT_FOUND:
            return False
        if done.returncode != 0:
            raise ConnectionError_("Could not remove your key from the macOS Keychain.")
        return True
