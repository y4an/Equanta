from pathlib import Path

from screenr.config import load_config

ROOT = Path(__file__).resolve().parents[1]
SPEC = load_config(Path(__file__).parent / "spec_config.toml")  # original spec
DEFAULT = load_config(ROOT / "config.toml")  # shipped defaults
