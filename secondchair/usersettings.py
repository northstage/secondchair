"""Per-user settings file (~/.config/secondchair/settings.json, mode 600): calendar feeds, the default language,
whether a finished call's transcript is uploaded to the pipeline system (off by default), where live answers come
from when `serve` is started without --provider ("claude-cli", the default, or "api"), and whether room meetings get
speaker labels (off by default) with the name the user's own voice is shown as.

A calendar feed URL is a secret: it is stored here only, shown masked, and never logged.
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from secondchair.icalfeed import normalize_url

DEFAULT = {"calendars": [], "default_language": "en", "upload_transcripts": False, "company_logos": False, "company_domains": {},
           "provider": "claude-cli", "prepared_only": False, "speaker_labels": False, "my_name": ""}
PROVIDERS = ("api", "claude-cli")


def default_path() -> Path:
    return Path.home() / ".config" / "secondchair" / "settings.json"


def load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {**DEFAULT, **{k: v for k, v in data.items() if k in DEFAULT}}


def provider(path: Path) -> str:
    """The provider `serve` uses when none is given; an unknown value falls back to the CLI (no spend)."""
    chosen = load(path)["provider"]
    return chosen if chosen in PROVIDERS else DEFAULT["provider"]


def save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    path.chmod(0o600)


def masked(url: str) -> str:
    """host plus the last 6 characters: enough to tell feeds apart, not enough to use."""
    return f"{urlparse(url).netloc} …{url[-6:]}"


def public(data: dict[str, Any]) -> dict[str, Any]:
    return {"default_language": data["default_language"], "upload_transcripts": bool(data["upload_transcripts"]),
            "company_logos": bool(data["company_logos"]), "company_domains": dict(data["company_domains"]),
            "prepared_only": bool(data["prepared_only"]), "speaker_labels": bool(data["speaker_labels"]), "my_name": str(data["my_name"] or ""),
            "calendars": [{"id": c["id"], "name": c["name"], "masked": masked(c["url"])} for c in data["calendars"]]}


def add_calendar(data: dict[str, Any], url: str, name: str | None) -> dict[str, Any]:
    url = normalize_url(url)
    if any(c["url"] == url for c in data["calendars"]):
        raise ValueError("this calendar is already added")
    entry = {"id": secrets.token_hex(3), "name": (name or urlparse(url).netloc)[:60], "url": url}
    return {**data, "calendars": [*data["calendars"], entry]}


def remove_calendar(data: dict[str, Any], calendar_id: str) -> dict[str, Any]:
    return {**data, "calendars": [c for c in data["calendars"] if c["id"] != calendar_id]}
