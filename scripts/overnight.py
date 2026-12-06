#!/usr/bin/env python3
"""Spoken-question simulation run on a Mac: speak questions, read the answer log, score, grade, report.

  .venv/bin/python scripts/overnight.py run --questions tests/overnight/questions.json --limit 150
  .venv/bin/python scripts/overnight.py grade      # grades the latest run on the Max subscription (claude -p), no API key
  .venv/bin/python scripts/overnight.py report --note "what changed"   # also appends the run to the history
  .venv/bin/python scripts/overnight.py trend      # how understanding and speed develop, run by run

Runs on the Mac that runs the server, against 127.0.0.1:8765.
It starts and stops listening through the API (the owner allowed that for simulation runs; consent and the visible
"Listening" indicator stay) and always stops at the end. Questions come from the knowledge base; EN and DE go first.
Results stay on the Mac (~/Documents/secondchair/overnight/<date>/); the report holds ids and numbers, never the text.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secondchair.answer.clicli import cli_env, find_cli          # noqa: E402
from secondchair.simtest import history_line, keyword_hits, parse_voices, report, summarize, technical_only, trend, wer  # noqa: E402

BASE = "http://127.0.0.1:8765"
HOME = Path.home()
LOG_DIR = HOME / "Documents/secondchair/interviews/training"      # simulation runs are training
OUT_DIR = HOME / "Documents/secondchair/overnight"
PREFERRED = {"en": ["Samantha", "Daniel", "Karen", "Moira"], "de": ["Anna", "Markus", "Petra", "Yannick"],
             "it": ["Alice", "Luca", "Federica", "Paola"]}
RATES = (165, 185, 205)          # words per minute: slow, normal, quick
ANSWER_TIMEOUT_S = 60
LANG_ORDER = {"en": 0, "de": 1, "it": 2}
GRADE_PROMPT = """You grade an answer a candidate would say aloud in a technical interview. Reply with one JSON line only:
{{"score": 1-5, "correct": true|false, "note": "max 12 words"}}.
5 = correct, complete for the question, spoken naturally. 3 = partly right or vague. 1 = wrong or off topic.
Question: {question}
Reference points (the knowledge base answer): {reference}
Candidate answer: {answer}"""


def api(method: str, path: str, body: dict | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"{BASE}{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def voices(skip: str = "") -> dict[str, list[str]]:
    """Installed macOS voices per language, preferred ones first. Every language needs a voice of its own.
    `skip` is a regular expression for voices to leave out: on the M5 the British voices are not heard by the tap."""
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, check=True).stdout
    found = parse_voices(out, PREFERRED)
    if skip:
        found = {lang: [n for n in names if not re.search(skip, n)] for lang, names in found.items()}
    missing = [lang for lang, names in found.items() if not names]
    if missing:      # a question spoken in the wrong language measures the voice, not the listener
        sys.exit(f"no macOS voice installed for: {', '.join(missing)} (System Settings, Accessibility, Spoken Content)")
    return found


def newest_log() -> Path | None:
    logs = sorted(LOG_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    return logs[-1] if logs else None


def rows_of(path: Path | None) -> list[dict]:
    if path is None or not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ask_aloud(item: dict, voice: str, rate: int) -> tuple[dict | None, list[dict]]:
    """Speak one question; return its answer row (None when nothing was answered in time) and the rows the gate ignored."""
    base = newest_log()
    before = len(rows_of(base))
    command = ["say", "-v", voice, "-r", str(rate), item["text"]]
    subprocess.run(command, check=True)
    deadline = time.time() + ANSWER_TIMEOUT_S
    while time.time() < deadline:
        current = newest_log()
        fresh = rows_of(current)[before if current == base else 0:]      # Start opens a new log file on its first line
        for row in fresh:
            if row.get("type") == "answer":
                return row, [r for r in fresh if r.get("type") == "ignored"]
        time.sleep(1.0)
    return None, [r for r in rows_of(newest_log())[before if newest_log() == base else 0:] if r.get("type") == "ignored"]


def run(args: argparse.Namespace) -> int:
    items = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    if not args.all_kinds:
        items = technical_only(items)       # personal and logistics questions are answered by the candidate, not trained
    random.Random(args.seed).shuffle(items)
    items.sort(key=lambda i: LANG_ORDER.get(i["lang"], 9))        # EN and DE first: they matter most
    items = items[: args.limit]
    installed = voices(args.skip_voices)
    stamp = date.today().isoformat()
    out_dir = OUT_DIR / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    results = out_dir / (f"results-{args.name}.jsonl" if args.name else "results.jsonl")
    build = api("GET", "/api/version")
    state = api("GET", "/api/state")
    if state.get("listening"):
        print("already listening: refusing to take over a live session", file=sys.stderr)
        return 2
    api("POST", "/api/start", {"mode": "interview", "purpose": "training", "language": items[0]["lang"]})
    language = items[0]["lang"]
    try:
        for n, item in enumerate(items):
            if item["lang"] != language:
                api("POST", "/api/language", {"language": item["lang"]})
                language = item["lang"]
                time.sleep(8)                                       # the speech model of the new language loads
            names = installed[item["lang"]]
            voice, rate = names[n % len(names)], RATES[n % len(RATES)]
            api("POST", "/api/new-topic", {})                       # one question must not become a follow-up of the last
            row, ignored = ask_aloud(item, voice, rate)
            if row is None and not ignored and len(names) > 1:
                # Not even an empty or rejected transcript: the tap heard nothing. This Mac's tap is deaf to that voice
                # (British, Irish, Indian and the old robot voices on the M5), so it is dropped and the question repeated.
                print(f"voice {voice}: nothing reached the speech model, dropped for this run", flush=True)
                names.remove(voice)
                voice = names[n % len(names)]
                api("POST", "/api/new-topic", {})
                row, ignored = ask_aloud(item, voice, rate)
            heard = (row or {}).get("question")
            record = {"id": item["id"], "lang": item["lang"], "voice": voice, "rate": rate, "spoken": item["text"],
                      "heard": heard, "ignored": [{"reason": r.get("reason"), "text": r.get("text")} for r in ignored], "wer": wer(item["text"], heard) if heard else None,
                      "key_hits": keyword_hits(item["keywords"], heard, item["text"]) if heard else None,
                      "confidence": (row or {}).get("confidence"), "repaired": bool((row or {}).get("repaired")),
                      "source": (row or {}).get("source"), "kb_hit": bool(row and row.get("entry_id") == (item.get("kb_id") or item["id"])),
                      "expected_points": item.get("expected_points"), "interview": item.get("interview"),
                      "timings": (row or {}).get("timings", {}), "answer": (row or {}).get("answer"),
                      "build": build["label"], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            with results.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(f"{n + 1}/{len(items)} {item['lang']} {item['id']} {'heard' if heard else 'NO ANSWER'}", flush=True)
            time.sleep(2)
    finally:
        api("POST", "/api/stop", {})
    print(f"results: {results}")
    return 0


def latest_day_files() -> list[Path]:
    """The result files of the latest day: one per question set run that night (results.jsonl, results-<name>.jsonl)."""
    days = sorted(p for p in OUT_DIR.iterdir() if p.is_dir() and any(p.glob("results*.jsonl"))) if OUT_DIR.exists() else []
    if not days:
        raise SystemExit("no results yet")
    return sorted(days[-1].glob("results*.jsonl"))


def read_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def grade(args: argparse.Namespace) -> int:
    """Grade the answers with Claude on the Max login: no API key is read or sent."""
    cli = find_cli()
    if not cli:
        raise SystemExit("claude CLI not found")
    kb = {}
    for file in (Path(__file__).resolve().parents[1] / "kb/entries").glob("*.jsonl"):
        for line in file.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            kb[entry["id"]] = entry
    done = 0
    for path in latest_day_files():
        rows = read_rows(path)
        for row in rows:
            if row.get("grade") or not row.get("answer") or done >= args.max_grades:
                continue
            entry = kb.get(row["id"], {})
            reference = ("; ".join(row["expected_points"]) if row.get("expected_points")
                         else " ".join([entry.get("headline", "")] + list(entry.get("bullets", [])))) or "(none)"
            prompt = GRADE_PROMPT.format(question=row["spoken"], reference=reference,
                                         answer=json.dumps(row["answer"], ensure_ascii=False))
            out = subprocess.run([*cli, "-p", "--model", args.model, "--tools", "", "--no-session-persistence",
                                  "--setting-sources", "", prompt], capture_output=True, text=True, env=cli_env(), timeout=120)
            match = re.search(r"\{.*\}", out.stdout, re.S)
            try:
                row["grade"] = json.loads(match.group(0)) if match else None
            except ValueError:
                row["grade"] = None
            done += 1
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"graded {done} answers")
    return 0


def make_report(args: argparse.Namespace) -> int:
    """One report and one history line per question set of the latest day; compared with the same set's previous run."""
    history = OUT_DIR / "history.jsonl"
    lines = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()] if history.exists() else []
    for path in latest_day_files():
        name = path.stem.removeprefix("results").lstrip("-") or "kb"
        rows = read_rows(path)
        earlier = [p for p in sorted(OUT_DIR.glob(f"*/{path.name}")) if p.parent.name < path.parent.name]
        previous = summarize(read_rows(earlier[-1])) if earlier else None
        build = rows[0]["build"] if rows else "unknown"
        summary = summarize(rows)
        text = report(summary, rows, f"{build} [{name}]", previous)
        (path.parent / f"report-{name}.md").write_text(text, encoding="utf-8")
        print(text)
        key = f"{path.parent.name} {name}"
        lines = [h for h in lines if (h["day"], h["build"]) != (key, build)]      # a re-report replaces its line
        lines.append(history_line(summary, build, key, args.note))
    history.write_text("".join(json.dumps(h) + "\n" for h in lines), encoding="utf-8")
    return 0


def show_trend(_: argparse.Namespace) -> int:
    history = OUT_DIR / "history.jsonl"
    print(trend([json.loads(line) for line in history.read_text(encoding="utf-8").splitlines()]) if history.exists() else "no history yet")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="speak the questions and log the results")
    run_p.add_argument("--questions", default="tests/overnight/questions.json",
                       help="a JSON list of {id, lang, text, keywords}; tailored sets for real interviews stay private on the Mac")
    run_p.add_argument("--name", default="", help="names the result file: results-<name>.jsonl, so several sets can run in one night")
    run_p.add_argument("--limit", type=int, default=150, help="cap per run: it bounds the Max usage")
    run_p.add_argument("--seed", type=int, default=1)
    run_p.add_argument("--skip-voices", default="", help="regular expression: voices to leave out, for example '\\(English \\(UK\\)\\)'")
    run_p.add_argument("--all-kinds", action="store_true", help="also ask behavioural, personal and logistics questions (default: technical only)")
    grade_p = sub.add_parser("grade", help="grade the answers of the latest run with Claude on the Max login")
    grade_p.add_argument("--max-grades", type=int, default=150)
    grade_p.add_argument("--model", default="claude-sonnet-5-5")
    report_p = sub.add_parser("report", help="write and print the report of the latest run, and add it to the history")
    report_p.add_argument("--note", default="", help="what was changed since the previous run (shown in the trend)")
    sub.add_parser("trend", help="one row per run: how understanding and speed change over time")
    args = parser.parse_args(argv)
    return {"run": run, "grade": grade, "report": make_report, "trend": show_trend}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
