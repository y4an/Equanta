"""`equanta login`: the one-shot listener that receives the key from the site.

The site's Connect page posts a form to http://127.0.0.1:<port>/callback with
two fields, `key` and `state`. The listener binds to 127.0.0.1 only, accepts
one good callback, and ignores everything else with a plain 400. It never logs
a request, and the key is handed back to the caller, never printed. A good
callback is answered with a redirect back to the site, so the post that carried
the key does not stay in the browser's history.
"""
import hmac
import re
import socketserver
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer

from .connection import Keychain

LOOPBACK = "127.0.0.1"
CALLBACK_PATH = "/callback"
# protocol constants, not settings: the key and state are about 100 bytes together
MAX_BODY_BYTES = 4096
READ_SECONDS = 5  # a client that stops sending is dropped after this long
POLL_SECONDS = 0.25  # how often the wait loop looks at the clock
FORM_TYPE = "application/x-www-form-urlencoded"
KEY_SHAPE = re.compile(r"eq_[A-Za-z0-9_-]+")  # a personal key, as the site makes it

DONE_PATH = "/settings?done=mac"  # where the site shows "This Mac is connected."
REFUSED_PAGE = (b"<!doctype html><meta charset=utf-8><title>Equanta</title>"
                b"<p>Not accepted.</p>")


@dataclass
class Services:
    """The outside world `login` touches. Tests replace every part."""

    keychain: Keychain = field(default_factory=Keychain)
    opener: object = None  # HTTP opener for the API; None means the real one
    open_browser: Callable[[str], object] = webbrowser.open
    clock: Callable[[], float] = time.monotonic


class _Server(HTTPServer):
    """A loopback server holding what the handler needs to judge a callback."""

    timeout = POLL_SECONDS

    def __init__(self, site: str, state: str):
        super().__init__((LOOPBACK, 0), _Handler)
        self.site, self.state = site, state
        self.key: str | None = None

    def server_bind(self):
        # skip the reverse lookup HTTPServer does; the host is always 127.0.0.1
        socketserver.TCPServer.server_bind(self)
        self.server_port = self.socket.getsockname()[1]

    def handle_error(self, request, client_address):
        pass  # never print what a stranger sent us


class _Handler(BaseHTTPRequestHandler):
    timeout = READ_SECONDS
    protocol_version = "HTTP/1.0"  # one request per connection

    def log_message(self, format, *args):
        pass  # never log requests: a body can hold the key

    def version_string(self):
        return "equanta"

    def _reply(self, code: int, page: bytes = b"", location: str | None = None):
        self.close_connection = True
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        if page:
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        if page:
            self.wfile.write(page)

    def send_error(self, code, message=None, explain=None):
        # any other method, or a malformed request: a plain refusal
        self._reply(400, REFUSED_PAGE)

    def _form(self) -> dict[str, str] | None:
        """The two fields of the form, or None if the request is not exactly that."""
        if self.path != CALLBACK_PATH:
            return None
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != FORM_TYPE:
            return None
        # A page on another site is refused. The site's own page may send its origin,
        # or "null" (its referrer policy hides it). The state is the real guard.
        origin = self.headers.get("Origin")
        if origin is not None and origin not in ("null", self.server.site):
            return None
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit() or not 0 < int(length) <= MAX_BODY_BYTES:
            return None
        try:
            raw = self.rfile.read(int(length))
            fields = urllib.parse.parse_qs(raw.decode("ascii"), keep_blank_values=True,
                                           max_num_fields=3)
        except (OSError, ValueError):
            return None
        if set(fields) != {"key", "state"} or any(len(v) != 1 for v in fields.values()):
            return None
        return {k: v[0] for k, v in fields.items()}

    def do_POST(self):
        form = self._form()
        if form is None or self.server.key is not None:
            return self._reply(400, REFUSED_PAGE)
        same = hmac.compare_digest(form["state"].encode("utf-8"), self.server.state.encode("utf-8"))
        if not same or not KEY_SHAPE.fullmatch(form["key"]):
            return self._reply(400, REFUSED_PAGE)
        self.server.key = form["key"]
        self._reply(303, location=self.server.site + DONE_PATH)


class Listener:
    """Waits for the one good callback."""

    def __init__(self, site: str, state: str):
        self._server = _Server(site, state)
        self.port: int = self._server.server_port

    def wait(self, seconds: float, clock: Callable[[], float] = time.monotonic) -> str | None:
        """The key from the first good callback, or None when the time is up."""
        deadline = clock() + seconds
        while self._server.key is None and clock() < deadline:
            self._server.handle_request()  # returns after a request or POLL_SECONDS
        return self._server.key

    def close(self):
        self._server.server_close()
