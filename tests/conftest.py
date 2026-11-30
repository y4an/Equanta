import re
from dataclasses import replace
from pathlib import Path

from equanta.config import load_config

ROOT = Path(__file__).resolve().parents[1]
SPEC = load_config(Path(__file__).parent / "spec_config.toml")  # original spec
_SHIPPED = load_config(ROOT / "config.toml")
# shipped defaults, except that visitor statistics (switched on for the live site) stay off in tests
DEFAULT = replace(_SHIPPED, site=replace(_SHIPPED.site, analytics_enabled=False))


# A real API key is "eq_" plus 43 random characters. Page nonces are random base64 text too and
# can hold "eq_" by chance (roughly 1 page in 10,000), so tests look for the whole key shape,
# which a 22-character nonce can never hold.
KEY_SHAPE = re.compile(r"eq_[A-Za-z0-9_-]{30,}")


def leaks_key(text: str) -> bool:
    return KEY_SHAPE.search(text) is not None
