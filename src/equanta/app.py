"""`equanta open`: your portfolio page on this computer, with Remove and Undo.

Standard library only. It listens on 127.0.0.1 and nowhere else, serves
one page built fresh from the portfolio, and never reads files from disk.
The page needs a session cookie, which only the one-time launch link
(`?k=...`, printed by `equanta open`) can set. Every change needs this run's secret token, a matching Host and (if
sent) a matching Origin, so other web pages can't drive it.
"""

import datetime
import json
import secrets
import sys
import threading
import traceback
import webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .config import Config
from .page import render_page
from .portfolio import (FILE_NAME, DuplicateError, PortfolioError, get_cash, load, locked, remove, restore, save,
                        to_listings)
from .scoring import score_all

HOST = "127.0.0.1"
TOKEN_HEADER = "X-Equanta-Token"
COOKIE_NAME = "equanta_session"
NO_SESSION = "Open Equanta with the link `equanta open` printed."
GENERIC_ERROR = "Something went wrong in Equanta; see the terminal."


# --- the page pieces (used by page.render_page) -----------------------------

def page_parts(app: dict) -> tuple[str, str, str]:
    """(extra CSP, extra head, extra body) for the interactive page."""
    nonce, token = app["nonce"], app["token"]
    csp = f"; script-src 'nonce-{nonce}'; connect-src 'self'"
    head = f'\n<meta name="equanta-token" content="{escape(token, quote=True)}">'
    removed = "".join(
        f'<li><span class="rname">{escape(name)}</span> <small>removed {escape(date)}</small>'
        f'<button type="button" class="undo" data-id="{int(i)}">Undo</button></li>'
        for i, name, date in app["removed"]
    )
    section = (
        '<section class="group"><h2>Removed</h2>'
        '<p class="lede">Nothing is deleted. Undo puts a listing back with its notes and ratings.</p>'
        f'<ul class="removed">{removed}</ul></section>'
        if removed else ""
    )
    js = APP_JS.replace("__SECONDS__", str(int(app["confirm_seconds"])))
    body = f"""{section}
<dialog id="confirm" aria-labelledby="confirm-q">
  <p id="confirm-q"></p>
  <p class="err" id="confirm-err" role="alert"></p>
  <div class="btns"><button type="button" id="no">Cancel</button>
  <button type="button" id="yes" class="danger" disabled></button></div>
</dialog>
<style>{APP_CSS}</style>
<script nonce="{nonce}">{js}</script>"""
    return csp, head, body


APP_CSS = """
button.rm, button.undo, dialog button { font: 600 14px var(--text); padding: 6px 14px; cursor: pointer;
  color: var(--ink); background: var(--sheet); border: 1px solid var(--rule); border-radius: 6px; }
button.rm { color: var(--garnet); }
button.undo { margin-left: 14px; }
dialog { background: var(--sheet); color: var(--ink); border: 1px solid var(--rule); border-radius: 10px;
  padding: 24px 28px; max-width: min(440px, calc(100vw - 32px)); font-family: var(--text); }
dialog::backdrop { background: rgba(0, 0, 0, .45); }
dialog p { margin: 0 0 14px; font-size: 18px; }
dialog .err { color: var(--garnet); font-size: 14px; min-height: 1em; }
dialog .btns { display: flex; justify-content: flex-end; gap: 10px; }
dialog button.danger { background: var(--garnet); color: var(--sheet); border-color: var(--garnet); }
dialog button:disabled { opacity: .55; cursor: not-allowed; }
.removed { list-style: none; margin: 12px 0 0; padding: 0; }
.removed li { padding: 10px 0; border-bottom: 1px solid var(--rule); }
.removed small { color: var(--soft); }
"""

# Names go in with textContent, so listing text is never run as HTML.
APP_JS = """
(function () {
  var SECONDS = __SECONDS__;
  var token = document.querySelector('meta[name="equanta-token"]').content;
  var dlg = document.getElementById('confirm');
  var q = document.getElementById('confirm-q');
  var err = document.getElementById('confirm-err');
  var yes = document.getElementById('yes');
  var timer = null, pending = null;
  function post(path, id) {
    return fetch(path, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Equanta-Token': token},
      body: JSON.stringify({id: id})
    }).then(function (r) { return r.json(); });
  }
  function stop() { if (timer) { clearInterval(timer); timer = null; } }
  function open(id, name) {
    pending = id; err.textContent = '';
    q.textContent = 'Remove ' + name + '? You can undo this.';
    var left = SECONDS;
    yes.disabled = true;
    yes.textContent = 'Yes, remove (' + left + ')';
    stop();
    timer = setInterval(function () {
      left -= 1;
      if (left > 0) { yes.textContent = 'Yes, remove (' + left + ')'; return; }
      stop(); yes.disabled = false; yes.textContent = 'Yes, remove';
    }, 1000);
    dlg.showModal();
  }
  document.querySelectorAll('button.rm').forEach(function (b) {
    b.addEventListener('click', function () { open(Number(b.dataset.id), b.dataset.name); });
  });
  document.querySelectorAll('button.undo').forEach(function (b) {
    b.addEventListener('click', function () {
      b.disabled = true;
      post('/api/restore', Number(b.dataset.id)).then(function (j) {
        if (j.ok) { location.reload(); } else { b.disabled = false; b.textContent = j.message; }
      }, function () { b.disabled = false; });
    });
  });
  document.getElementById('no').addEventListener('click', function () { dlg.close(); });
  dlg.addEventListener('close', stop);
  yes.addEventListener('click', function () {
    if (yes.disabled) { return; }
    yes.disabled = true;
    post('/api/remove', pending).then(function (j) {
      if (j.ok) { location.reload(); } else { err.textContent = j.message; }
    }, function () { err.textContent = 'Could not reach Equanta.'; });
  });
})();
"""


# --- the server ----------------------------------------------------------------

def _listing_name(entry: dict) -> str:
    return entry["fields"].get("name", "").strip() or "(unnamed)"


class Handler(BaseHTTPRequestHandler):
    server_version = "Equanta"
    sys_version = ""

    def setup(self):
        # a client that stalls is dropped, so it can't hold a thread forever
        self.timeout = self.server.cfg.app.request_timeout_seconds
        super().setup()

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, ok: bool, message: str) -> None:
        self._send(code, json.dumps({"ok": ok, "message": message}).encode(), "application/json")

    def _text(self, code: int, message: str) -> None:
        self._send(code, message.encode(), "text/plain; charset=utf-8")

    def _host_ok(self) -> bool:
        # blocks DNS rebinding: the Host must be exactly our own address
        return self.headers.get("Host") == f"{HOST}:{self.server.port}"

    def _session_ok(self) -> bool:
        # split by hand: another local server's malformed cookie must not hide ours
        for header in self.headers.get_all("Cookie") or []:
            for pair in header.split(";"):
                name, sep, value = pair.strip().partition("=")
                if sep and name.strip() == self.server.cookie_name:
                    if self.server.session_ok(value.strip()):
                        return True
        return False

    def do_GET(self):
        try:
            self._get()
        except Exception:  # last resort: no details to the browser
            traceback.print_exc()
            self._text(500, GENERIC_ERROR)

    def _get(self):
        if not self._host_ok():
            return self._text(403, "Wrong host.")
        url = urlsplit(self.path)
        if url.path != "/":
            return self._text(404, "Not found.")
        if url.query:
            if self._session_ok():  # e.g. the launch link reopened from history
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            code = (parse_qs(url.query).get("k") or [""])[0]
            session = self.server.use_launch_code(code)
            if session is None:
                return self._text(403, NO_SESSION)
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"{self.server.cookie_name}={session}; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            return
        if not self._session_ok():
            return self._text(403, NO_SESSION)
        try:
            html = self.server.render()
        except (PortfolioError, OSError) as e:
            return self._text(500, f"Can't read the portfolio: {e}")
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        try:
            self._post()
        except Exception:
            traceback.print_exc()
            self._json(500, False, GENERIC_ERROR)

    def _post(self):
        if not self._host_ok():
            return self._json(403, False, "Wrong host.")
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{HOST}:{self.server.port}":
            return self._json(403, False, "Wrong origin.")
        if not self._session_ok():
            return self._json(403, False, NO_SESSION)
        sent = self.headers.get(TOKEN_HEADER) or ""
        if not secrets.compare_digest(sent.encode(), self.server.token.encode()):
            return self._json(403, False, "Missing or wrong token. Reload the page.")
        action = {"/api/remove": remove, "/api/restore": restore}.get(self.path)
        if action is None:
            return self._json(404, False, "Not found.")
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._json(411, False, "Content-Length is required.")
        if size < 0 or size > self.server.cfg.app.max_body_bytes:
            return self._json(413, False, "Request too large.")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._json(415, False, "Send JSON.")
        try:
            listing_id = json.loads(self.rfile.read(size))["id"]
        except (ValueError, KeyError, TypeError):
            return self._json(400, False, 'Send JSON like {"id": 3}.')
        if not isinstance(listing_id, int) or isinstance(listing_id, bool) or listing_id < 1:
            return self._json(400, False, "The ID must be a whole number like 3.")
        code, ok, message = self.server.change(action, listing_id)
        self._json(code, ok, message)


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, folder: Path, cfg: Config):
        super().__init__((HOST, 0), Handler)  # port 0: any free port
        self.folder, self.cfg = Path(folder), cfg
        self.token = secrets.token_urlsafe(32)
        self.launch_code: str | None = secrets.token_urlsafe(32)  # works once
        self.session: str | None = None
        self._lock = threading.Lock()
        self.port = self.server_address[1]
        # the port is in the name so two servers' cookies don't overwrite each other
        self.cookie_name = f"{COOKIE_NAME}_{self.port}"

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/"

    @property
    def launch_url(self) -> str:
        return f"{self.url}?k={self.launch_code}"

    def use_launch_code(self, sent: str) -> str | None:
        """Burn the code and start the session; None if wrong or already used."""
        with self._lock:
            if self.launch_code is None or not secrets.compare_digest(sent.encode(), self.launch_code.encode()):
                return None
            self.launch_code = None
            self.session = secrets.token_urlsafe(32)
            return self.session

    def session_ok(self, sent: str) -> bool:
        with self._lock:
            session = self.session
        return session is not None and secrets.compare_digest(sent.encode(), session.encode())

    def render(self) -> str:
        data = load(self.folder / FILE_NAME, self.cfg)
        results = score_all(to_listings(data, self.cfg.sanity, datetime.date.today().isoformat(), self.cfg.outside), self.cfg)
        app = {
            "nonce": secrets.token_urlsafe(16),  # new for every page load
            "token": self.token,
            "confirm_seconds": self.cfg.app.confirm_seconds,
            "removed": [(e["id"], _listing_name(e), e.get("removed", "")) for e in data.get("archived", [])],
        }
        return render_page(results, self.cfg, ids=[r.listing.row for r in results],
                           today=datetime.date.today().isoformat(), app=app, cash=get_cash(data, self.cfg.afford.max_cash))

    def change(self, action, listing_id: int) -> tuple[int, bool, str]:
        """Archive or restore one listing. Returns (status, ok, message)."""
        path = self.folder / FILE_NAME
        try:
            with locked(self.folder):  # same lock as the command line
                data = load(path, self.cfg)
                if action is remove:
                    pool, verb = data["listings"], "Removed"
                else:
                    pool, verb = data.get("archived", []), "Restored"
                if not any(e["id"] == listing_id for e in pool):
                    return 404, False, f"No listing #{listing_id} to change. Reload the page."
                if action is remove:
                    entry = remove(data, listing_id, datetime.date.today().isoformat())
                else:
                    entry = restore(data, listing_id)
                save(path, data)
        except DuplicateError as e:
            return 409, False, str(e)
        except PortfolioError as e:
            return 500, False, str(e)
        except OSError as e:
            return 500, False, f"Can't write the portfolio ({e.strerror})."
        return 200, True, f"{verb} #{listing_id} {_listing_name(entry)}."


def serve(folder: Path, cfg: Config, open_browser: bool = True) -> int:
    server = AppServer(folder, cfg)
    print(f"Equanta is open at {server.launch_url}  (Ctrl+C to stop; the link works once)", flush=True)
    if open_browser:
        webbrowser.open(server.launch_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
    finally:
        server.server_close()
    return 0
