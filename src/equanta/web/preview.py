"""A local preview of the website, for looking at the pages before go-live.

    uv run python -m equanta.web.preview --dir FOLDER [--port 8765]

It serves a COPY of a portfolio folder on 127.0.0.1 only, with one throwaway
account (a new password every start, printed here). It never reads or writes
the real portfolio folder: it refuses to start on it. There is no field
reader. By default the site runs as it does without an Anthropic key (screening
on the site is off and says so). `--screening on` shows the pages as they look
when a reader is set up; screening a page then says plainly the preview cannot
read it. Standard library only.
"""

import argparse
import secrets
import socketserver
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from ..config import Config, ConfigError, load_config
from ..store import FileStore
from .auth import MemoryAuth
from .counters import MemoryCounterStore, SiteCounters
from .early_access import FileDoNotEmail, FileEarlyAccess
from .keys import MemoryKeyStore
from .reader import ReaderError
from .server import make_server_app
from .usage import MemoryUsage

HOST = "127.0.0.1"
EMAIL = "you@preview.local"
USER_ID = "local"
TAG = "Local preview"
DEFAULT_FOLDER = "~/Equanta"  # the real portfolio folder, which must never be used here
REPO_CONFIG = Path(__file__).resolve().parents[3] / "config.toml"
_PASSWORD_BYTES = 12  # a throwaway password: 96 random bits
_SECRET_BYTES = 32  # the signing secret for this run
NO_READER = ("The local preview cannot read pages, because it has no field reader. "
             "Screen with Claude on your Mac (the Equanta connector), or use the real site.")


@dataclass
class Preview:
    app: object
    email: str
    password: str
    keys: MemoryKeyStore


class _NoReader:
    """Stands in for the field reader client: every call says why it can't."""

    def __init__(self) -> None:
        self.messages = SimpleNamespace(create=self._create)

    @staticmethod
    def _create(**_kwargs):
        raise ReaderError(NO_READER)


def build_preview(folder: Path, cfg: Config, config_text: str, screening: bool = False) -> Preview:
    # page-view counting is for the live site only
    cfg = replace(cfg, site=replace(cfg.site, analytics_enabled=False))
    store = FileStore(folder, cfg)
    password = secrets.token_urlsafe(_PASSWORD_BYTES)
    auth = MemoryAuth(EMAIL, password, user_id=USER_ID, ttl_seconds=cfg.site.preview_session_seconds)
    keys = MemoryKeyStore()
    app = make_server_app(
        cfg, lambda user_id: store, auth, keys, MemoryUsage(), _NoReader() if screening else None,
        secret=secrets.token_bytes(_SECRET_BYTES), secure_cookies=False, tag=TAG, config_text=config_text,
        owners=[EMAIL],  # the one preview account owns the preview
        counters=SiteCounters(MemoryCounterStore(), cfg.usage.keep_months),  # in memory: a preview restart starts at zero
        early_access=FileEarlyAccess(folder, cfg.site.early_access_max_rows),  # the preview's own list, in the preview folder
        do_not_email=FileDoNotEmail(folder),  # its own file beside it; the preview secret is new each run, so keys do not carry over
    )
    return Preview(app, EMAIL, password, keys)


def folder_problem(folder: Path, cfg: Config) -> str:
    """Why this folder can't be previewed, or "" when it can."""
    real = {Path(DEFAULT_FOLDER).expanduser().resolve(), Path(cfg.portfolio_dir).expanduser().resolve()}
    if folder.resolve() in real:
        return ("That is your real portfolio folder. The preview never uses it. "
                "Make a copy of the folder and point --dir at the copy.")
    if not folder.is_dir():
        return f"The folder {folder} does not exist. Make a copy of a portfolio folder and point --dir at it."
    return ""


def local_only(app, port: int):
    """Answer only requests addressed to this machine's own preview address (blocks DNS rebinding)."""
    allowed = {f"{HOST}:{port}", f"localhost:{port}"}

    def wrapped(environ, start_response):
        if environ.get("HTTP_HOST", "") not in allowed:
            body = b"Wrong address. Open the preview at the link it printed."
            start_response("400 Bad Request", [("Content-Type", "text/plain; charset=utf-8"),
                                               ("Content-Length", str(len(body)))])
            return [body]
        return app(environ, start_response)

    return wrapped


class _Server(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # an idle keep-alive socket timing out or a browser hanging up is normal, not an error
        if isinstance(sys.exc_info()[1], (TimeoutError, ConnectionError)):
            return
        super().handle_error(request, client_address)


def make_local_server(app, port: int, cfg: Config) -> WSGIServer:
    class Handler(WSGIRequestHandler):
        timeout = cfg.app.request_timeout_seconds  # a stalled client can't hold a thread forever

        def log_message(self, *args):  # keep the terminal quiet; nothing from requests is printed
            pass

    return make_server(HOST, port, app, server_class=_Server, handler_class=Handler)


def serve(app, port: int, cfg: Config) -> int:
    try:
        server = make_local_server(local_only(app, port), port, cfg)
    except OSError as e:
        print(f"Can't start the preview on port {port}: {e.strerror}. Try --port with another number.",
              file=sys.stderr)
        return 2
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
    finally:
        server.server_close()
    return 0


def _port(text: str) -> int:
    try:
        port = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m equanta.web.preview",
                                     description="Serve a copy of a portfolio folder on 127.0.0.1 to look at the pages.")
    parser.add_argument("--dir", type=Path, required=True, help="a COPY of a portfolio folder (never the real one)")
    parser.add_argument("--port", type=_port, help="port to listen on (default: [site].preview_port in config.toml)")
    parser.add_argument("--screening", choices=("off", "on"), default="off",
                        help="off (default): no reader, like a site without an Anthropic key. "
                             "on: show the pages as with a reader (screening still says the preview cannot read pages)")
    parser.add_argument("--config", type=Path, default=REPO_CONFIG, help="config file (default: the repo's config.toml)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    config = args.config.expanduser()
    try:
        cfg = load_config(config)
        config_text = config.read_text(encoding="utf-8")
    except (OSError, ConfigError, ValueError) as e:
        print(f"Can't use the config file {config}: {e}", file=sys.stderr)
        return 2
    folder = args.dir.expanduser()
    problem = folder_problem(folder, cfg)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    port = args.port or cfg.site.preview_port
    preview = build_preview(folder, cfg, config_text, screening=args.screening == "on")
    print(f"Equanta preview of {folder}\n"
          f"  Open:     http://{HOST}:{port}/signin\n"
          f"  Email:    {preview.email}\n"
          f"  Password: {preview.password}\n"
          "  This password is new every start. Ctrl+C to stop.", flush=True)
    return serve(preview.app, port, cfg)


if __name__ == "__main__":
    sys.exit(main())
