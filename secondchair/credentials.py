"""Where the Anthropic API key comes from. Every user brings their own; none is stored in the repo.

Order: SECONDCHAIR_API_KEY, ANTHROPIC_API_KEY, then a key file (SECONDCHAIR_API_KEY_FILE, default
~/.config/secondchair/api_key). The key is never taken from argv, never logged, and never sent to the
dashboard: only whether one is set, and which source it came from.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

ENV_NAMES = ("SECONDCHAIR_API_KEY", "ANTHROPIC_API_KEY")
FILE_ENV = "SECONDCHAIR_API_KEY_FILE"
DEFAULT_FILE = Path.home() / ".config" / "secondchair" / "api_key"


@dataclass(frozen=True)
class ApiKey:
    value: str | None
    source: str          # "env:NAME", "file:PATH" or "none"

    def __repr__(self) -> str:      # keeps the value out of logs and tracebacks
        return f"ApiKey(set={self.value is not None}, source={self.source!r})"


def resolve_api_key(env: dict[str, str] | None = None, default_file: Path | None = None) -> ApiKey:
    env = os.environ if env is None else env
    for name in ENV_NAMES:
        value = (env.get(name) or "").strip()
        if value:
            return ApiKey(value, f"env:{name}")
    path = Path(env.get(FILE_ENV) or (default_file or DEFAULT_FILE))
    if path.is_file():
        if os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise RuntimeError(f"{path} is readable by other users; run: chmod 600 {path}")
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return ApiKey(value, f"file:{path}")
    return ApiKey(None, "none")
