"""Vercel Python Serverless entrypoint exporting the T&C Buster Flask app."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Ensure local `code/` package takes precedence over Python's stdlib `code.py` module.
existing_code = sys.modules.get("code")
if existing_code is None or not hasattr(existing_code, "__path__"):
    code_init = ROOT_DIR / "code" / "__init__.py"
    spec = importlib.util.spec_from_file_location(
        "code",
        code_init,
        submodule_search_locations=[str(ROOT_DIR / "code")],
    )
    if spec is not None and spec.loader is not None:
        code_pkg = importlib.util.module_from_spec(spec)
        sys.modules["code"] = code_pkg
        spec.loader.exec_module(code_pkg)

from code.app_server import app  # noqa: E402,F401
