"""Generate 16 kHz mono WAV clips for every entry of scripts.json, using espeak-ng.

Usage: python tests/fixtures/make_speech.py [--out DIR]

Needs espeak-ng on PATH (apt install espeak-ng, or brew install espeak-ng) and the secondchair
package importable (pip install -e .). Generated clips are not committed.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from secondchair.audio.source import pcm_from_wav
from secondchair.types import SAMPLE_RATE

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts.json"
DEFAULT_OUT = HERE / "speech"
VOICES = {"en": "en-us", "de": "de", "it": "it"}


def write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)


def generate(out_dir: str | Path) -> dict[str, Path]:
    """Write one 16 kHz mono WAV per scripts.json entry; return {entry id: path}."""
    espeak = shutil.which("espeak-ng")
    if espeak is None:
        raise RuntimeError("espeak-ng not found on PATH; install it (apt install espeak-ng, brew install espeak-ng)")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    entries = json.loads(SCRIPTS.read_text(encoding="utf-8"))
    paths: dict[str, Path] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for entry in entries:
            raw = Path(tmp) / f"{entry['id']}.wav"
            subprocess.run([espeak, "-v", VOICES[entry["language"]], "-w", str(raw), entry["text"]], check=True)
            dest = out / f"{entry['id']}.wav"
            write_wav(dest, pcm_from_wav(raw))
            paths[entry["id"]] = dest
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate speech fixtures with espeak-ng.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    args = parser.parse_args(argv)
    try:
        paths = generate(args.out)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"make_speech: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {len(paths)} clips to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
