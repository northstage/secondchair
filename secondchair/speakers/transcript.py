"""Speaker labels on the stored transcript (JSONL rows: at, start_ms, end_ms, language, text, and now `speaker`).

A row gets the speaker who holds most of its speech time. When no speaker holds at least `MAJORITY` of it, or when
unclear windows (overlap, distant speech) cover a large part, the row is "unclear" rather than a guess.

Beside the transcript `<name>.jsonl` a small `<name>.speakers.json` keeps the roster typed before Start and the
embedding model used. Renaming a speaker rewrites the labels in the transcript itself, so the file stays the single
record of who said what.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from secondchair.speakers.turns import UNCLEAR, Turn
from secondchair.speakers.roster import clean_name

UNCLEAR_LABEL = "unclear"
MAJORITY = 0.6           # share of a row's labelled time one speaker needs
UNCLEAR_SHARE = 0.4      # share of unclear time that makes the whole row unclear
SAMPLE_CHARS = 200
COLOURS = 10             # the page has this many speaker colours (CSS classes spk-0 .. spk-9)


def sidecar(path: Path) -> Path:
    return path.with_name(f"{path.stem}.speakers.json")


def label_row(start_ms: int, end_ms: int, turns: list[Turn], names: list[str]) -> str:
    """The speaker of one transcript row, from the turns that overlap it."""
    time: dict[int, int] = {}
    for turn in turns:
        overlap = min(end_ms, turn.end_ms) - max(start_ms, turn.start_ms)
        if overlap > 0:
            time[turn.speaker] = time.get(turn.speaker, 0) + overlap
    total = sum(time.values())
    if total <= 0:
        return UNCLEAR_LABEL
    if time.get(UNCLEAR, 0) / total >= UNCLEAR_SHARE:
        return UNCLEAR_LABEL
    known = {k: v for k, v in time.items() if k != UNCLEAR}
    best = max(known, key=lambda k: known[k])
    return names[best] if known[best] / total >= MAJORITY else UNCLEAR_LABEL


def read_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    """Replace the transcript atomically (a crash halfway leaves the old file, never half a file)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


SHORT_RUN_MS = 600       # a speaker change shorter than this inside a row is noise, not a turn


def _speaker_at(ms: int, turns: list[Turn], names: list[str]) -> str | None:
    for turn in turns:
        if turn.start_ms <= ms < turn.end_ms:
            return UNCLEAR_LABEL if turn.speaker == UNCLEAR else names[turn.speaker]
    return None


def split_row(row: dict[str, Any], turns: list[Turn], names: list[str]) -> list[dict[str, Any]]:
    """One row per speaker turn inside the row, using the word timings the speech model gave. Without word timings
    the row stays whole and gets the majority speaker (or unclear)."""
    start, end = int(row["start_ms"]), int(row["end_ms"])
    words = [w for w in row.get("words") or [] if isinstance(w, list) and len(w) == 3]
    if not words:
        return [{**row, "speaker": label_row(start, end, turns, names)}]
    labels = [_speaker_at((int(a) + int(b)) // 2, turns, names) for a, b, _ in words]
    for i, lab in enumerate(labels):             # a word between turns takes its neighbour's speaker
        if lab is None:
            labels[i] = labels[i - 1] if i else next((x for x in labels if x), UNCLEAR_LABEL)
    runs: list[list[int]] = []
    for i, lab in enumerate(labels):
        if runs and labels[runs[-1][0]] == lab:
            runs[-1].append(i)
        else:
            runs.append([i])
    merged: list[list[int]] = []
    for run in runs:                             # fold short blips into the run before them
        span = int(words[run[-1]][1]) - int(words[run[0]][0])
        if merged and span < SHORT_RUN_MS:
            merged[-1].extend(run)
        else:
            merged.append(run)
    if len(merged) > 1 and int(words[merged[0][-1]][1]) - int(words[merged[0][0]][0]) < SHORT_RUN_MS:
        merged[1] = merged[0] + merged[1]        # a short first run goes with the next one
        merged.pop(0)
    def majority(run: list[int]) -> str:
        counts: dict[str, int] = {}
        for i in run:
            counts[labels[i]] = counts.get(labels[i], 0) + 1
        return max(counts, key=lambda k: counts[k])

    joined: list[tuple[str, list[int]]] = []
    for run in merged:                           # a folded blip can leave two runs of the same speaker side by side
        who = majority(run)
        if joined and joined[-1][0] == who:
            joined[-1][1].extend(run)
        else:
            joined.append((who, list(run)))
    out = []
    for who, run in joined:
        part = [words[i] for i in run]
        out.append({**row, "start_ms": int(part[0][0]), "end_ms": int(part[-1][1]),
                    "text": " ".join(str(w[2]) for w in part), "words": part, "speaker": who})
    return out


def apply(path: Path, turns: list[Turn], names: list[str]) -> list[dict[str, Any]]:
    """Put a `speaker` on every row of the transcript file, splitting rows at speaker turns where word timings
    exist, and return the rows."""
    out = []
    for row in read_rows(path):
        try:
            int(row["start_ms"]), int(row["end_ms"])
        except (KeyError, TypeError, ValueError):
            out.append(row)
            continue
        out.extend(split_row(row, turns, names))
    write_rows(path, out)
    return out


def save_meta(path: Path, roster: list[str], model: str | None) -> None:
    meta = sidecar(path)
    meta.write_text(json.dumps({"roster": roster, "model": model}, ensure_ascii=False, indent=2), encoding="utf-8")
    meta.chmod(0o600)


def load_meta(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(sidecar(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"roster": [], "model": None}
    roster = [n for n in data.get("roster", []) if isinstance(n, str)] if isinstance(data, dict) else []
    return {"roster": roster, "model": data.get("model") if isinstance(data, dict) else None}


def relabel(path: Path, old: str, new: str) -> int:
    """Rename speaker `old` to `new` in the stored transcript. Naming two speakers the same merges them. Returns the
    number of rows changed."""
    new = clean_name(new)
    if not new or not old:
        raise ValueError("a speaker and a new name are needed")
    rows = read_rows(path)
    changed = 0
    for row in rows:
        if row.get("speaker") == old:
            row["speaker"] = new
            changed += 1
    if not changed:
        raise ValueError("no such speaker in this transcript")
    write_rows(path, rows)
    return changed


def who(rows: list[dict[str, Any]], roster: list[str] | None = None) -> list[dict[str, Any]]:
    """Who was there: each labelled speaker with speaking seconds and a colour (in order of first speech, so the
    colours stay put when a speaker is renamed), then roster names that were not heard. Unclear is not a person."""
    seconds: dict[str, float] = {}
    for row in rows:
        name = row.get("speaker")
        if not isinstance(name, str) or name == UNCLEAR_LABEL:
            continue
        span = max(0, int(row.get("end_ms") or 0) - int(row.get("start_ms") or 0)) / 1000
        seconds[name] = seconds.get(name, 0.0) + span
    out = [{"name": n, "seconds": round(s, 1), "colour": i % COLOURS, "heard": True}
           for i, (n, s) in enumerate(seconds.items())]
    for name in roster or []:
        if name not in seconds:
            out.append({"name": name, "seconds": 0.0, "colour": None, "heard": False})
    return out


def samples(rows: list[dict[str, Any]], name: str, n: int = 3) -> list[str]:
    """Two or three of a speaker's sentences as text, the longest first, so they can be named without replaying audio."""
    texts = []
    for row in rows:
        text = " ".join(str(row.get("text") or "").split())
        if row.get("speaker") == name and text and text not in texts:
            texts.append(text)
    texts.sort(key=lambda t: -len(t.split()))
    return [t if len(t) <= SAMPLE_CHARS else t[:SAMPLE_CHARS - 1] + "…" for t in texts[:n]]


def unclear_seconds(rows: list[dict[str, Any]]) -> float:
    return round(sum(max(0, int(r.get("end_ms") or 0) - int(r.get("start_ms") or 0))
                     for r in rows if r.get("speaker") == UNCLEAR_LABEL) / 1000, 1)
