"""Past sessions: the interview answer logs and the call transcripts the pipeline writes as JSONL.

Names are the timestamp the pipeline gave the file (2026-10-27_11-56-30); anything else is refused, so a request
can never reach another file.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")
KINDS = ("interview", "transcript")
TITLE_MAX = 80


def _records(path: Path) -> list[dict[str, Any]]:
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def _started(name: str) -> str:
    return datetime.strptime(name, "%Y-%m-%d_%H-%M-%S").isoformat(timespec="seconds")


def _ratings(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Latest score and all tags per answer id."""
    out: dict[int, dict[str, Any]] = {}
    for row in rows:
        if row.get("type") != "rating":
            continue
        slot = out.setdefault(row["id"], {"score": None, "tags": []})
        if row.get("score") is not None:
            slot["score"] = row["score"]
        if row.get("tag") and row["tag"] not in slot["tags"]:
            slot["tags"].append(row["tag"])
    return out


def load_titles(path: Path | None) -> dict[str, str]:
    """Names given to sessions, keyed "kind/name". They live in a small file of their own (next to the settings), so
    renaming never touches the session logs."""
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


LINK_ID = re.compile(r"^int_[0-9a-f]{8,32}$")


def load_links(path: Path | None) -> dict[str, str]:
    """Which pipeline interview a session belongs to, keyed "kind/name" (a small file of its own, like the names)."""
    return load_titles(path)


def set_link(path: Path, kind: str, name: str, interview_id: str | None) -> None:
    if kind not in KINDS or not NAME.match(name):
        raise ValueError("unknown session")
    if interview_id is not None and not LINK_ID.match(interview_id):
        raise ValueError("not an interview id")
    links = load_links(path)
    if interview_id:
        links[f"{kind}/{name}"] = interview_id
    else:
        links.pop(f"{kind}/{name}", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(links, indent=2), encoding="utf-8")
    path.chmod(0o600)


def facts(detail: dict[str, Any]) -> dict[str, Any]:
    """Numbers about an interview session for the debrief (no model involved): how many answers, where they came from,
    how many were clarifications or slow. The user writes the assessment; these only help."""
    answers = detail.get("answers") or []
    stamps = [a["at"] for a in answers if a.get("at")]
    unclear = re.compile(r"which (one|two|thing|system|packet)|not sure what|don't recognize|i'd like to (clarify|confirm)|"
                         r"let me (clarify|confirm)|garbled|what do you mean|clarify what", re.IGNORECASE)
    headlines = [str((a.get("answer") or {}).get("headline") or "") for a in answers]
    slow = [a for a in answers if ((a.get("timings") or {}).get("headline_shown") or 0) > 3000]
    minutes = None
    if len(stamps) >= 2:
        minutes = round((datetime.fromisoformat(max(stamps)) - datetime.fromisoformat(min(stamps))).total_seconds() / 60)
    return {"answers": len(answers), "live": sum(a.get("source") == "live" for a in answers),
            "prepared": sum(a.get("source") == "prepared" for a in answers),
            "clarifications": sum(bool(unclear.search(h)) for h in headlines), "slow": len(slow), "minutes": minutes}


def clean_title(raw: str) -> str:
    """One line of at most 80 characters; empty means "use the default name"."""
    title = " ".join(raw.split())
    if len(title) > TITLE_MAX or any(ord(c) < 32 for c in title):
        raise ValueError(f"the name can have at most {TITLE_MAX} characters")
    return title


def set_title(path: Path, kind: str, name: str, raw: str) -> str:
    """Store (or, when empty, remove) the name of one session. Returns the stored name."""
    if kind not in KINDS or not NAME.match(name):
        raise ValueError("unknown session")
    title = clean_title(raw)
    titles = load_titles(path)
    key = f"{kind}/{name}"
    if title:
        titles[key] = title
    else:
        titles.pop(key, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(titles, indent=2, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    return title


def exists(kind: str, name: str, interview_dir: Path | None, transcript_dir: Path | None) -> bool:
    folder = interview_dir if kind == "interview" else transcript_dir if kind == "transcript" else None
    return folder is not None and bool(NAME.match(name)) and (folder / f"{name}.jsonl").is_file()


def _span(rows: list[dict[str, Any]]) -> tuple[int | None, list[str]]:
    """Minutes from the first to the last timestamped line, and the languages heard (most frequent first). Numbers only."""
    stamps = []
    for row in rows:
        try:
            stamps.append(datetime.fromisoformat(str(row["at"])))
        except (KeyError, ValueError):
            pass
    minutes = round((max(stamps) - min(stamps)).total_seconds() / 60) if len(stamps) > 1 else None
    counts: dict[str, int] = {}
    for row in rows:
        if row.get("language") in ("en", "de", "it"):
            counts[row["language"]] = counts.get(row["language"], 0) + 1
    return minutes, sorted(counts, key=lambda k: -counts[k])


def summary(kind: str, path: Path, titles: dict[str, str] | None = None) -> dict[str, Any]:
    rows = _records(path)
    minutes, languages = _span(rows)
    item: dict[str, Any] = {"kind": kind, "name": path.stem, "started": _started(path.stem),
                            "title": (titles or {}).get(f"{kind}/{path.stem}", ""), "minutes": minutes, "languages": languages}
    if kind == "interview":
        answers = [r for r in rows if r.get("type") == "answer"]
        scores = [r["score"] for r in _ratings(rows).values() if r["score"] is not None]
        item.update(count=len(answers), rated=len(scores),
                    average=round(sum(scores) / len(scores), 2) if scores else None)
    else:
        item.update(count=len(rows), rated=0, average=None)
    return item


def list_sessions(interview_dir: Path | None, transcript_dir: Path | None,
                  titles: dict[str, str] | None = None) -> list[dict[str, Any]]:
    items = []
    for kind, folder in (("interview", interview_dir), ("transcript", transcript_dir)):
        if folder is None or not folder.is_dir():
            continue
        for path in folder.glob("*.jsonl"):
            if NAME.match(path.stem):
                items.append(summary(kind, path, titles))
    return sorted(items, key=lambda i: i["started"], reverse=True)


def read_session(kind: str, name: str, interview_dir: Path | None, transcript_dir: Path | None,
                 titles: dict[str, str] | None = None) -> dict[str, Any]:
    folder = interview_dir if kind == "interview" else transcript_dir
    if kind not in KINDS or not NAME.match(name) or folder is None:
        raise ValueError("unknown session")
    path = folder / f"{name}.jsonl"
    if not path.is_file():
        raise ValueError("unknown session")
    rows = _records(path)
    detail = summary(kind, path, titles)
    if kind == "interview":
        ratings = _ratings(rows)
        final = {r["id"]: r for r in rows if r.get("type") == "answer"}   # a steered question is answered twice: keep the last
        steers = {r["id"]: r.get("topic") for r in rows if r.get("type") == "steer"}
        detail["answers"] = [{**r, "rating": ratings.get(r["id"]), "topic": steers.get(r["id"])} for r in final.values()]
    else:
        detail["lines"] = rows
    return detail


def transcript_text(paths: list[Path]) -> tuple[str, str | None]:
    """The words of whole-call transcript files (JSONL: start_ms, text, language) as plain text, one line per segment
    as "[m:ss] text". With several files (a call stopped and started again) each gets a header with its start, so
    the one transcript a pipeline keeps per call holds all of it. Returns the text and the language of the first line."""
    parts: list[str] = []
    language = None
    for path in paths:
        lines = []
        for row in _records(path):
            text = str(row.get("text") or "").strip()
            if not text:
                continue
            language = language or row.get("language")
            start = int(row.get("start_ms") or 0) // 1000
            lines.append(f"[{start // 60}:{start % 60:02d}] {text}")
        if lines:
            parts.append("\n".join(([f"## Session {_started(path.stem)}"] if len(paths) > 1 else []) + lines))
    return "\n\n".join(parts), language if language in ("en", "de", "it") else None
