"""Vercel entry: the live site as a WSGI `app`. See README, "Deploy on Vercel"."""

import sys
from pathlib import Path

# src/ goes first, so this repo's package is used whether or not the host installed it
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from equanta.web.live import app  # noqa: E402,F401
