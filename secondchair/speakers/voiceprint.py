"""The user's own voice, enrolled once in Settings: an embedding (a list of numbers), never audio.

Voice profiles are biometric data. Only the user's own voice is enrolled, it is opt-in, the file is mode 600 under
~/.config/secondchair/, and one call deletes it. Other people's voices are never stored: their clusters live only for
the pass at Stop.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

MIN_DIM = 64
MAX_DIM = 1024


def default_path() -> Path:
    return Path.home() / ".config" / "secondchair" / "voiceprint.json"


def _valid(vector: Any) -> bool:
    return (isinstance(vector, list) and MIN_DIM <= len(vector) <= MAX_DIM
            and all(isinstance(x, (int, float)) and math.isfinite(x) for x in vector))


def save(path: Path, vector: list[float], model: str, seconds: float) -> dict[str, Any]:
    """Store the embedding with the model that made it (an embedding from another model cannot be compared)."""
    if not _valid(vector):
        raise ValueError("not a voice embedding")
    record = {"model": model, "dim": len(vector), "seconds": round(seconds, 1),
              "enrolled": datetime.now().isoformat(timespec="seconds"), "vector": [round(float(x), 6) for x in vector]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")
    path.chmod(0o600)
    return public(record)


def load(path: Path, model: str | None = None) -> list[float] | None:
    """The enrolled embedding, or None when there is none, it is damaged, or it came from another model."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or not _valid(record.get("vector")):
        return None
    if model is not None and record.get("model") != model:
        return None
    return [float(x) for x in record["vector"]]


def status(path: Path) -> dict[str, Any]:
    """What the Settings page shows: whether a voice is enrolled, when and with which model. Never the numbers."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"enrolled": False}
    if not isinstance(record, dict) or not _valid(record.get("vector")):
        return {"enrolled": False}
    return public(record)


def public(record: dict[str, Any]) -> dict[str, Any]:
    return {"enrolled": True, "model": record.get("model"), "seconds": record.get("seconds"), "at": record.get("enrolled")}


def delete(path: Path) -> bool:
    """Remove the voice profile. True when there was one."""
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
