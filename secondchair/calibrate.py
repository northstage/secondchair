"""`secondchair calibrate`: benchmark speech-to-text candidates (and optionally answer models) on this
machine, apply the decision rule in docs/BENCHMARK.md, and write the defaults to a config file outside
the repository (~/.config/secondchair/config.json unless --config-path is given).

The decision logic (choose_stt, choose_answer) is pure and takes measured numbers, so it is tested
with fake timings. The Whisper runner is injected, and the mlx import happens only inside mlx_runner.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from secondchair.audio.source import pcm_from_wav
from secondchair.types import SAMPLE_RATE

LATENCY_BUDGET_MS = 1500.0            # docs/BENCHMARK.md decision rule: median end-of-utterance-to-text
ANSWER_QUALITY_BAR = 4.0              # human rating out of 5 needed before a model may be chosen on speed
DEFAULT_ANSWER_MODEL = "claude-sonnet-5-5"
ANSWER_CANDIDATES = (DEFAULT_ANSWER_MODEL, "claude-opus-5-5")
INITIAL_PROMPT = "kubectl, Karpenter, etcd, Terraform, ArgoCD, EKS"   # same as secondchair.stt.base
TERMS = ("kubectl", "eks", "karpenter", "etcd", "argocd", "terraform")
LANGUAGES = ("en", "de", "it")

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CLIPS = REPO_ROOT / "tests" / "fixtures" / "speech"
DEFAULT_CONFIG = Path.home() / ".config" / "secondchair" / "config.json"


@dataclass(frozen=True)
class SttCandidate:
    backend: str
    model: str


# mlx-community repository names are not verified against the Hub; check them on the first Mac run.
MLX_CANDIDATES = (
    SttCandidate("mlx", "mlx-community/whisper-small-mlx"),
    SttCandidate("mlx", "mlx-community/whisper-medium-mlx"),
    SttCandidate("mlx", "mlx-community/whisper-large-v3-turbo"),
)


@dataclass(frozen=True)
class Clip:
    name: str
    language: str
    pcm: bytes                       # 16 kHz mono s16le
    reference: str | None = None     # hand-written reference transcript, when known

    @property
    def seconds(self) -> float:
        return len(self.pcm) / 2 / SAMPLE_RATE


@dataclass
class SttResult:
    candidate: SttCandidate
    rtf: float = 0.0                          # median processing time / audio duration
    latency_ms: list[float] = field(default_factory=list)   # per clip, model already loaded
    load_ms: float = 0.0
    wer: float | None = None                  # mean over clips with a reference
    term_accuracy: float | None = None
    error: str | None = None

    @property
    def median_latency_ms(self) -> float | None:
        return statistics.median(self.latency_ms) if self.latency_ms else None


@dataclass(frozen=True)
class Choice:
    value: str
    reason: str


# ----------------------------------------------------------------- measurement helpers

def words(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", text.lower()).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, start=1):
        current = [i]
        for j, h in enumerate(hyp, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (r != h)))
        previous = current
    return previous[-1] / len(ref)


def term_accuracy(reference: str, hypothesis: str) -> float | None:
    ref_words, hyp_words = set(words(reference)), set(words(hypothesis))
    expected = [term for term in TERMS if term in ref_words]
    if not expected:
        return None
    return sum(term in hyp_words for term in expected) / len(expected)


def load_clips(directory: Path) -> list[Clip]:
    """WAV clips in a directory. References come from <clip>.txt, from references.json in the directory,
    or from tests/fixtures/scripts.json for clips made by make_speech.py. Clips without a reference still
    count for real-time factor and latency, but not for WER."""
    scripts: dict[str, str] = {}
    for candidate in (directory / "references.json", directory.parent / "scripts.json"):
        if candidate.is_file():
            data = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                scripts.update({str(k): str(v) for k, v in data.items()})
            else:
                scripts.update({entry["id"]: entry["text"] for entry in data})
    clips: list[Clip] = []
    for wav in sorted(directory.glob("*.wav")):
        sidecar = wav.with_suffix(".txt")
        if sidecar.is_file():
            reference = sidecar.read_text(encoding="utf-8").strip()
        else:
            reference = scripts.get(wav.stem)
        prefix = wav.stem.split("-", 1)[0]
        language = prefix if prefix in LANGUAGES else "en"
        clips.append(Clip(name=wav.stem, language=language, pcm=pcm_from_wav(wav), reference=reference))
    return clips


Runner = Callable[[str, bytes, str], str]   # (model, pcm, language) -> text


def benchmark_stt(candidate: SttCandidate, clips: Sequence[Clip], runner: Runner,
                  clock: Callable[[], float] = time.perf_counter) -> SttResult:
    result = SttResult(candidate=candidate)
    if not clips:
        result.error = "no clips"
        return result
    try:
        t0 = clock()
        runner(candidate.model, clips[0].pcm, clips[0].language)       # warm-up: loads the model
        warm_ms = (clock() - t0) * 1000
        wers: list[float] = []
        terms: list[float] = []
        rtfs: list[float] = []
        for clip in clips:
            t1 = clock()
            hypothesis = runner(candidate.model, clip.pcm, clip.language)
            elapsed = (clock() - t1) * 1000
            result.latency_ms.append(elapsed)
            rtfs.append(elapsed / 1000 / clip.seconds)
            if clip.reference is not None:
                wers.append(word_error_rate(clip.reference, hypothesis))
                accuracy = term_accuracy(clip.reference, hypothesis)
                if accuracy is not None:
                    terms.append(accuracy)
        result.rtf = statistics.median(rtfs)
        result.load_ms = max(0.0, warm_ms - statistics.median(result.latency_ms))
        result.wer = statistics.mean(wers) if wers else None
        result.term_accuracy = statistics.mean(terms) if terms else None
    except Exception as exc:  # a candidate that fails (missing model, no network) is recorded, not fatal
        result.error = f"{type(exc).__name__}: {exc}"
    return result


# ----------------------------------------------------------------- decision rule (pure)

def choose_stt(results: Sequence[SttResult], budget_ms: float = LATENCY_BUDGET_MS) -> Choice:
    """docs/BENCHMARK.md: the most accurate configuration whose median end-of-utterance-to-text stays
    within the budget. Ties on accuracy go to the faster one. Without any reference transcripts, WER is
    unknown, so the largest model within budget (listed last) is chosen. If nothing meets the budget,
    the fastest working candidate is chosen and the reason says so."""
    working = [r for r in results if r.error is None and r.median_latency_ms is not None]
    if not working:
        return Choice(value="", reason="no candidate ran: " + "; ".join(
            f"{r.candidate.model}: {r.error}" for r in results if r.error))
    in_budget = [r for r in working if r.median_latency_ms <= budget_ms]
    if not in_budget:
        fastest = min(working, key=lambda r: r.median_latency_ms)
        return Choice(value=fastest.candidate.model,
                      reason=f"no candidate has a median latency within {budget_ms:.0f} ms; "
                             f"the fastest was chosen (fallback)")
    scored = [r for r in in_budget if r.wer is not None]
    if scored:
        best = min(scored, key=lambda r: (r.wer, r.median_latency_ms))
        return Choice(value=best.candidate.model,
                      reason=f"lowest WER ({best.wer:.3f}) within the {budget_ms:.0f} ms budget")
    largest = in_budget[-1]
    return Choice(value=largest.candidate.model,
                  reason="no reference transcripts, so WER is unknown; the largest model within budget")


def choose_answer(ttfts: dict[str, list[float]], ratings: dict[str, float] | None,
                  bar: float = ANSWER_QUALITY_BAR) -> Choice:
    """docs/ARCHITECTURE.md: the faster of the answer models that still meets the quality bar. Quality is
    a human rating (from --answer-ratings), so a model without a rating at or above the bar is not chosen
    on speed alone. Without ratings, the default model is kept."""
    if not ratings:
        return Choice(value=DEFAULT_ANSWER_MODEL, reason="no quality ratings given; kept the default")
    qualifying = {m: statistics.median(v) for m, v in ttfts.items()
                  if v and ratings.get(m, 0.0) >= bar}
    if not qualifying:
        return Choice(value=DEFAULT_ANSWER_MODEL,
                      reason=f"no measured model reaches the quality bar ({bar}); kept the default")
    fastest = min(qualifying, key=qualifying.get)
    return Choice(value=fastest,
                  reason=f"fastest median time to first token ({qualifying[fastest]:.0f} ms) among models rated "
                         f">= {bar}")


# ----------------------------------------------------------------- runners and machine info

def mlx_runner(model: str, pcm: bytes, language: str) -> str:
    import mlx_whisper      # imported here: Linux and the unit tests never reach this
    import numpy as np

    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    result = mlx_whisper.transcribe(audio, path_or_hf_repo=model, language=language,
                                    initial_prompt=INITIAL_PROMPT)
    return str(result.get("text", "")).strip()


async def measure_answer_models(models: Sequence[str], repeats: int = 3) -> dict[str, list[float]]:
    """Time to first streamed text for a short fixed prompt. Needs ANTHROPIC_API_KEY."""
    from anthropic import AsyncAnthropic

    client = AsyncAnthropic()
    prompt = "In one sentence, what does a Kubernetes readiness probe do?"
    out: dict[str, list[float]] = {}
    for model in models:
        out[model] = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            first: float | None = None
            async with client.messages.stream(model=model, max_tokens=64,
                                              messages=[{"role": "user", "content": prompt}]) as stream:
                async for _text in stream.text_stream:
                    if first is None:
                        first = (time.perf_counter() - t0) * 1000
            if first is not None:
                out[model].append(first)
    return out


def _sysctl(name: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5,
                              check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def machine_info() -> dict[str, Any]:
    memory = _sysctl("hw.memsize")
    return {
        "chip": _sysctl("machdep.cpu.brand_string"),
        "macos": platform.mac_ver()[0] or platform.release(),
        "arch": platform.machine(),
        "memory_bytes": int(memory) if memory.isdigit() else None,
    }


# ----------------------------------------------------------------- config file

def build_config(stt: Choice, answer: Choice, machine: dict[str, Any], results: Sequence[SttResult]) -> dict[str, Any]:
    return {
        "stt": {"backend": "mlx", "model": stt.value, "reason": stt.reason},
        "answer_model": answer.value,
        "answer_model_reason": answer.reason,
        "calibration": {
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "machine": machine,
            "latency_budget_ms": LATENCY_BUDGET_MS,
            "candidates": [
                {
                    "model": r.candidate.model,
                    "rtf": round(r.rtf, 4),
                    "median_latency_ms": None if r.median_latency_ms is None else round(r.median_latency_ms, 1),
                    "wer": None if r.wer is None else round(r.wer, 4),
                    "term_accuracy": None if r.term_accuracy is None else round(r.term_accuracy, 4),
                    "load_ms": round(r.load_ms, 1),
                    "error": r.error,
                }
                for r in results
            ],
        },
    }


def write_config(path: Path, config: dict[str, Any]) -> None:
    """Merge into an existing config (other keys are kept) and replace the file atomically."""
    existing: dict[str, Any] = {}
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))   # a corrupt file stops here, nothing is lost
        if not isinstance(existing, dict):
            raise ValueError(f"{path} does not hold a JSON object")
    existing.update(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _print_table(results: Sequence[SttResult]) -> None:
    print(f"{'model':42} {'RTF':>6} {'med ms':>8} {'WER':>7} {'terms':>7} {'load ms':>9}")
    for r in results:
        if r.error:
            print(f"{r.candidate.model:42} error: {r.error}")
            continue
        med = "-" if r.median_latency_ms is None else f"{r.median_latency_ms:.0f}"
        wer = "-" if r.wer is None else f"{r.wer:.3f}"
        terms = "-" if r.term_accuracy is None else f"{r.term_accuracy:.2f}"
        print(f"{r.candidate.model:42} {r.rtf:6.3f} {med:>8} {wer:>7} {terms:>7} {r.load_ms:9.0f}")


def run_calibrate(args: argparse.Namespace) -> int:
    clips_dir = Path(args.clips) if args.clips else DEFAULT_CLIPS
    if not clips_dir.is_dir():
        print(f"no clips at {clips_dir}; pass --clips DIR or run: python tests/fixtures/make_speech.py",
              file=sys.stderr)
        return 2
    clips = load_clips(clips_dir)
    if not clips:
        print(f"no WAV clips in {clips_dir}", file=sys.stderr)
        return 2

    results = [benchmark_stt(candidate, clips, mlx_runner) for candidate in MLX_CANDIDATES]
    _print_table(results)
    stt = choose_stt(results)

    ttfts: dict[str, list[float]] = {}
    if args.answer_models:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("--answer-models needs ANTHROPIC_API_KEY in the environment", file=sys.stderr)
            return 2
        ttfts = asyncio.run(measure_answer_models(ANSWER_CANDIDATES))
    ratings = None
    if args.answer_ratings:
        ratings = {str(k): float(v) for k, v in json.loads(Path(args.answer_ratings).read_text(encoding="utf-8")).items()}
    answer = choose_answer(ttfts, ratings)

    print(f"stt:    {stt.value or '(none)'}  -- {stt.reason}")
    print(f"answer: {answer.value}  -- {answer.reason}")
    if not stt.value:
        print("nothing was chosen, so no config is written", file=sys.stderr)
        return 1
    config = build_config(stt, answer, machine_info(), results)
    if args.dry_run:
        print("dry run: config not written")
        return 0
    path = Path(args.config_path) if args.config_path else DEFAULT_CONFIG
    write_config(path, config)
    print(f"wrote {path}")
    return 0
