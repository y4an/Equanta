"""The one way to write a store or network error into a log line: its type, and a database status and code.

Never the error's own text, which could hold an address, a key or a URL.
"""

import re

_CODE = re.compile(r"[A-Za-z0-9_]{1,20}")


def failure_text(exc: BaseException) -> str:
    parts = [type(exc).__name__]
    status, code = getattr(exc, "status", None), getattr(exc, "code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        parts.append(f"status {status}")
    if isinstance(code, str) and _CODE.fullmatch(code):
        parts.append(f"code {code}")
    return " ".join(parts)
