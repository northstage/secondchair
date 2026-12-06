#!/usr/bin/env python3
"""Same audio, different speech models: which one hears the question and the technical terms best, and how fast.

  .venv/bin/python scripts/stt_compare.py run --engine whisper:mlx-community/whisper-small-mlx --name small
  .venv/bin/python scripts/stt_compare.py run --engine whisper:mlx-community/whisper-large-v3-turbo --name turbo
  ~/stt-venv/bin/python scripts/stt_compare.py run --engine parakeet:mlx-community/parakeet-tdt-0.6b-v3 --name parakeet
  .venv/bin/python scripts/stt_compare.py run --engine faster:small --name fw-small     # Linux, CPU
  .venv/bin/python scripts/stt_compare.py report

Runs on a Mac (or Linux with `faster:`; copy `~/Documents/secondchair/stt-compare/audio` from a Mac, there is no `say`). The audio is spoken once with the macOS voice of each language (`say`) and cached, so every engine hears
the identical files. `whisper:` uses the production vocabulary prompt, `whisper-np:` leaves it out. Results and audio
stay in ~/Documents/secondchair/stt-compare/; the report prints numbers per language and ids, never the question text.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from secondchair.stt.base import Heard, confidence_of  # noqa: E402
from secondchair.simtest import keyword_hits, parse_voices, percentile, wer  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = Path.home() / "Documents/secondchair/stt-compare"
PREFERRED = {"en": ["Samantha", "Daniel"], "de": ["Anna", "Markus"], "it": ["Alice", "Luca"]}
LANG_ORDER = {"en": 0, "de": 1, "it": 2}


def voice_for(lang: str) -> str:
    listing = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, check=True).stdout
    names = parse_voices(listing, PREFERRED)[lang]
    if not names:
        sys.exit(f"no macOS voice for {lang}: a question in the wrong language measures the voice, not the model")
    return names[0]


def speak(item: dict, audio_dir: Path) -> Path:
    path = audio_dir / f"{item['id']}.wav"
    if not path.exists():
        subprocess.run(["say", "-v", voice_for(item["lang"]), "-r", "180", "--file-format=WAVE", "--data-format=LEI16@16000",
                        "-o", str(path), item["text"]], check=True)
    return path


def make_engine(spec: str):
    kind, _, repo = spec.partition(":")
    if kind in ("whisper", "whisper-np"):
        import mlx_whisper
        from secondchair.stt.base import INITIAL_PROMPT
        prompt = INITIAL_PROMPT if kind == "whisper" else None

        def run_whisper(path: Path, lang: str) -> str:
            result = mlx_whisper.transcribe(str(path), path_or_hf_repo=repo, language=lang, initial_prompt=prompt,
                                            condition_on_previous_text=False)
            return Heard(str(result.get("text", "")).strip(), confidence_of(result.get("segments", [])))
        return run_whisper
    if kind == "faster":        # faster-whisper on CPU (Linux): faster:<size or repo>, int8, the production prompt
        from faster_whisper import WhisperModel
        from secondchair.stt.base import INITIAL_PROMPT
        model = WhisperModel(repo, device="cpu", compute_type="int8")

        def run_faster(path: Path, lang: str) -> str:
            segments, _info = model.transcribe(str(path), language=lang, initial_prompt=INITIAL_PROMPT,
                                               condition_on_previous_text=False)
            parts = [{"text": seg.text, "avg_logprob": seg.avg_logprob, "start": seg.start, "end": seg.end} for seg in segments]
            return Heard(" ".join(p["text"].strip() for p in parts).strip(), confidence_of(parts))
        return run_faster
    if kind == "parakeet":
        from parakeet_mlx import from_pretrained
        model = from_pretrained(repo)       # detects the language itself; there is no vocabulary prompt

        def run_parakeet(path: Path, lang: str) -> str:
            return str(model.transcribe(str(path)).text).strip()
        return run_parakeet
    sys.exit(f"unknown engine: {spec!r} (whisper:<repo>, whisper-np:<repo>, faster:<model>, parakeet:<repo>)")


def run(args: argparse.Namespace) -> int:
    items = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    if args.lang:
        items = [i for i in items if i["lang"] in args.lang.split(",")]
    random.Random(args.seed).shuffle(items)
    items.sort(key=lambda i: LANG_ORDER.get(i["lang"], 9))
    audio_dir = OUT / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    transcribe = make_engine(args.engine)
    first = items[0]
    transcribe(speak(first, audio_dir), first["lang"])          # load the model before the clock runs
    out = OUT / f"{args.name}.jsonl"
    out.write_text("", encoding="utf-8")
    for n, item in enumerate(items[: args.limit]):
        path = speak(item, audio_dir)
        started = time.monotonic()
        heard = transcribe(path, item["lang"])
        seconds = time.monotonic() - started
        record = {"id": item["id"], "lang": item["lang"], "engine": args.engine, "seconds": round(seconds, 3),
                  "heard": str(heard), "confidence": getattr(heard, "confidence", None), "wer": wer(item["text"], heard), "key_hits": keyword_hits(item["keywords"], heard, item["text"])}
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{n + 1}/{min(args.limit, len(items))} {item['lang']} {item['id']}", flush=True)
    return 0


def calibrate(_: argparse.Namespace) -> int:
    """Does the confidence tell a misheard question from a right one? Numbers only: WER by confidence band, and the
    share of wrong questions (WER over 25%) that a cut-off would have flagged."""
    rows = [json.loads(line) for path in sorted(OUT.glob("*.jsonl")) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    rows = [r for r in rows if r.get("confidence") is not None]
    print("| engine | band | n | WER median | wrong (WER>25%) |")
    print("|---|---|---|---|---|")
    for engine in sorted({r["engine"] for r in rows}):
        for low, high in ((0, 0.4), (0.4, 0.55), (0.55, 0.7), (0.7, 0.85), (0.85, 1.01)):
            part = [r for r in rows if r["engine"] == engine and low <= r["confidence"] < high]
            if part:
                wrong = sum(r["wer"] > 0.25 for r in part)
                print(f"| {engine} | {low:.2f}-{min(high, 1):.2f} | {len(part)} | {percentile(sorted(r['wer'] for r in part), 0.5):.0%} | {wrong} |")
    return 0


def report(_: argparse.Namespace) -> int:
    print("| engine | lang | n | WER median | WER p90 | key terms | seconds median | seconds p90 |")
    print("|---|---|---|---|---|---|---|---|")
    for path in sorted(OUT.glob("*.jsonl")):
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for lang in ("en", "de", "it", "all"):
            part = [r for r in rows if lang == "all" or r["lang"] == lang]
            if not part:
                continue
            wers, secs = sorted(r["wer"] for r in part), sorted(r["seconds"] for r in part)
            scored = [r["key_hits"] for r in part if r["key_hits"] is not None]
            keys = sum(scored) / len(scored) if scored else 0.0
            print(f"| {path.stem} | {lang} | {len(part)} | {percentile(wers, 0.5):.0%} | {percentile(wers, 0.9):.0%} | "
                  f"{keys:.0%} | {percentile(secs, 0.5):.2f} | {percentile(secs, 0.9):.2f} |")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--engine", required=True)
    run_p.add_argument("--name", required=True)
    run_p.add_argument("--questions", default=str(ROOT / "tests/overnight/questions.json"))
    run_p.add_argument("--limit", type=int, default=150)
    run_p.add_argument("--lang", help="only these languages, for example de,it (the items are sorted en, de, it before --limit)")
    run_p.add_argument("--seed", type=int, default=7)
    run_p.set_defaults(func=run)
    sub.add_parser("report").set_defaults(func=report)
    sub.add_parser("calibrate").set_defaults(func=calibrate)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
