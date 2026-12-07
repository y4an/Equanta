"""Versioned addresses for the app's own static files.

asset_url("style.css") gives "/static/style.css?v=<10 hex>", where the hex is the start of the SHA-256 of the
file's bytes. The server sends a long cache time only for the address whose v matches the file, so a changed
file gets a new address and a repeat visit loads nothing. Each hash is worked out once and kept.
"""

import hashlib
import importlib.resources
import threading

HASH_CHARS = 10  # hex characters kept: plenty to tell two versions of one file apart (not a security check)

_HASHES: dict[str, str] = {}
_LOCK = threading.Lock()


def read(name: str) -> bytes:
    """The bytes of a file in web/static/ (a name may hold one folder, like icons/x.png)."""
    return importlib.resources.files("equanta.web").joinpath("static", *name.split("/")).read_bytes()


def digest(data: bytes) -> str:
    """The version of some bytes."""
    return hashlib.sha256(data).hexdigest()[:HASH_CHARS]


def file_hash(name: str) -> str:
    """The version of a static file. Raises OSError when there is no such file."""
    with _LOCK:
        found = _HASHES.get(name)
    if found is None:
        found = digest(read(name))
        with _LOCK:
            _HASHES[name] = found
    return found


def asset_url(name: str) -> str:
    """The address a page uses for a static file."""
    return f"/static/{name}?v={file_hash(name)}"


def forget() -> None:
    """Drop the kept hashes (for tests that swap files)."""
    with _LOCK:
        _HASHES.clear()


def plain_url(name: str) -> str:
    """The address of a file a script imports by its bare name (no version): a preload must use the same one."""
    return f"/static/{name}"
