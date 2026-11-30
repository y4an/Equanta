"""The page a visitor wanted before sign-in sent them away, kept safe.

`safe_next` is the only way such a path is accepted, whether it came from
a link, a cookie or anywhere else. It allows a same-site relative path and
nothing more, because anything else is an open redirect: after sign-in the
site would send the visitor to an address an attacker chose.

Sign-in code can call `safe_next(raw, limit)` (a path or "") and, when it has
the cookie text, `decode_cookie(text, limit)`. The site stores the wish in a
cookie as `encode_cookie(path, limit)`.
"""

import base64
import binascii
import re
import urllib.parse

_MAX_DECODES = 5  # percent-decoding passes tried; a path that keeps changing is refused
# one leading slash, then plain path characters; an optional plain query and fragment
_SHAPE = re.compile(r"/[A-Za-z0-9._~/-]*(\?[A-Za-z0-9._~=&%+,/-]*)?(#[A-Za-z0-9._~-]*)?")


def _clean(text: str) -> bool:
    """True when this form of the text holds nothing a browser could read as another address."""
    path = re.split(r"[?#]", text, maxsplit=1)[0]
    return (
        text.startswith("/") and "//" not in text and "\\" not in text
        and all(c.isprintable() and not c.isspace() for c in text)
        and ".." not in path.split("/") and ":" not in path
    )


def safe_next(raw, limit: int) -> str:
    """The path if it is a same-site relative path of at most `limit` characters, else ""."""
    if not isinstance(raw, str) or not raw or len(raw) > limit or not _SHAPE.fullmatch(raw):
        return ""
    seen = raw
    for _ in range(_MAX_DECODES):
        if not _clean(seen):
            return ""
        decoded = urllib.parse.unquote(seen)
        if decoded == seen:
            return raw
        seen = decoded
    return ""


def encode_cookie(path: str, limit: int) -> str:
    """The cookie text for a path, or "" when the path is not safe."""
    safe = safe_next(path, limit)
    return base64.urlsafe_b64encode(safe.encode()).decode().rstrip("=") if safe else ""


def decode_cookie(text: str, limit: int) -> str:
    """The safe path stored in a cookie, or "" when it is missing, damaged or unsafe."""
    if not isinstance(text, str) or not text or len(text) > limit * 2:
        return ""
    padded = text + "=" * (-len(text) % 4)
    try:
        raw = base64.b64decode(padded, altchars=b"-_", validate=True).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return ""
    return safe_next(raw, limit)
