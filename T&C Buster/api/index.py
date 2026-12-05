"""Vercel Python Serverless entrypoint exporting the T&C Buster Flask app."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from code.app_server import app  # noqa: E402,F401
