"""Which secondchair is running: the version, and the commit it was built from.

The version is `__version__` (kept equal to pyproject.toml by a test). The commit comes from `secondchair/build.json`,
written by `scripts/sync-mac.sh` when a Mac is updated (the copies on the Macs have no .git), else from git, else "unknown".
Every answer in the log carries the label, so a measurement can always be tied to the code that produced it.
"""
from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from secondchair import __version__

PACKAGE_DIR = Path(__file__).resolve().parent


def _from_file() -> dict[str, Any]:
    try:
        return json.loads((PACKAGE_DIR / "build.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _from_git() -> dict[str, Any]:
    try:
        out = subprocess.run(["git", "-C", str(PACKAGE_DIR), "log", "-1", "--format=%h %cI"], capture_output=True,
                             text=True, timeout=3, check=True).stdout.split()
        return {"commit": out[0], "built": out[1]} if len(out) == 2 else {}
    except (OSError, subprocess.SubprocessError):
        return {}


@lru_cache(maxsize=1)
def build_info() -> dict[str, str]:
    """{version, commit, built, label}; commit and built are "unknown" when neither build.json nor git knows them."""
    found = _from_file() or _from_git()
    commit = str(found.get("commit") or "unknown")
    return {"version": __version__, "commit": commit, "built": str(found.get("built") or "unknown"),
            "label": f"{__version__}+{commit}"}
