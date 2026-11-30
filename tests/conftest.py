from dataclasses import replace
from pathlib import Path

from equanta.config import load_config

ROOT = Path(__file__).resolve().parents[1]
SPEC = load_config(Path(__file__).parent / "spec_config.toml")  # original spec
_SHIPPED = load_config(ROOT / "config.toml")
# shipped defaults, except that visitor statistics (switched on for the live site) stay off in tests
DEFAULT = replace(_SHIPPED, site=replace(_SHIPPED.site, analytics_enabled=False))
