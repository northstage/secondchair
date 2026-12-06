"""calibrate: the decision rule on fake timings, WER, the benchmark loop with a fake runner and clock,
and the config file merge. No model, no network, no Mac."""
from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest

from secondchair import calibrate as cal
from secondchair.calibrate import (
    DEFAULT_ANSWER_MODEL,
    Clip,
    SttCandidate,
    SttResult,
    benchmark_stt,
    choose_answer,
    choose_stt,
    load_clips,
    word_error_rate,
    write_config,
)
from secondchair.types import SAMPLE_RATE

SMALL = SttCandidate("mlx", "small")
MEDIUM = SttCandidate("mlx", "medium")
LARGE = SttCandidate("mlx", "large-v3-turbo")


def result(candidate: SttCandidate, latencies: list[float], wer: float | None = None,
           error: str | None = None) -> SttResult:
    return SttResult(candidate=candidate, latency_ms=latencies, wer=wer, error=error, rtf=0.1)


# ---------------------------------------------------------------- decision rule

def test_lowest_wer_within_budget_wins():
    results = [
        result(SMALL, [300, 320], wer=0.20),
        result(MEDIUM, [900, 950], wer=0.10),
        result(LARGE, [1600, 1700], wer=0.08),     # most accurate, but over the 1.5 s budget
    ]
    choice = choose_stt(results)
    assert choice.value == "medium"
    assert "0.100" in choice.reason


def test_ties_on_wer_go_to_the_faster_candidate():
    results = [result(MEDIUM, [1000], wer=0.10), result(SMALL, [400], wer=0.10)]
    assert choose_stt(results).value == "small"


def test_budget_is_on_the_median_not_the_worst_clip():
    # median 800 ms is within budget even though one clip took 2 s
    results = [result(MEDIUM, [700, 800, 2000], wer=0.10), result(SMALL, [300, 300, 300], wer=0.30)]
    assert choose_stt(results).value == "medium"


def test_nothing_within_budget_falls_back_to_the_fastest():
    results = [result(MEDIUM, [2000], wer=0.10), result(LARGE, [3000], wer=0.05)]
    choice = choose_stt(results)
    assert choice.value == "medium"
    assert "fallback" in choice.reason


def test_without_references_the_largest_model_within_budget_is_chosen():
    results = [result(SMALL, [300]), result(MEDIUM, [900]), result(LARGE, [1600])]
    assert choose_stt(results).value == "medium"


def test_errored_candidates_are_ignored_and_all_errored_gives_no_choice():
    results = [result(LARGE, [], error="model not found"), result(SMALL, [400], wer=0.2)]
    assert choose_stt(results).value == "small"
    none = choose_stt([result(LARGE, [], error="model not found")])
    assert none.value == "" and "model not found" in none.reason


# ---------------------------------------------------------------- answer models

def test_answer_default_without_ratings():
    assert choose_answer({"claude-opus-5-5": [300]}, None).value == DEFAULT_ANSWER_MODEL


def test_answer_faster_model_only_if_it_meets_the_bar():
    ttfts = {"claude-sonnet-5-5": [800], "claude-opus-5-5": [300]}
    # opus is faster but rated below the bar, so sonnet is chosen
    assert choose_answer(ttfts, {"claude-sonnet-5-5": 4.5, "claude-opus-5-5": 3.0}).value == "claude-sonnet-5-5"
    # both meet the bar, so the faster one wins
    assert choose_answer(ttfts, {"claude-sonnet-5-5": 4.5, "claude-opus-5-5": 4.5}).value == "claude-opus-5-5"


def test_answer_default_when_no_measured_model_qualifies():
    choice = choose_answer({"claude-opus-5-5": [300]}, {"claude-opus-5-5": 2.0})
    assert choice.value == DEFAULT_ANSWER_MODEL


# ---------------------------------------------------------------- WER and benchmark loop

def test_word_error_rate_counts_word_edits():
    assert word_error_rate("Kubectl get pods.", "kubectl get pods") == 0.0
    assert word_error_rate("how do you run etcd backups", "how do you run each backups") == pytest.approx(1 / 6)
    assert word_error_rate("", "") == 0.0
    assert word_error_rate("", "extra") == 1.0


class FakeClock:
    """Each runner call advances the clock by the delay configured for its model (seconds)."""

    def __init__(self, delays: dict[str, float]):
        self.now = 0.0
        self.delays = delays

    def __call__(self) -> float:
        return self.now

    def runner(self, model: str, pcm: bytes, language: str) -> str:
        self.now += self.delays[model]
        return "how would you design etcd"


def test_benchmark_uses_median_latency_rtf_and_wer_with_fake_timings():
    clock = FakeClock({"small": 0.4})
    clip = Clip(name="en-01", language="en", pcm=bytes(32_000), reference="how would you design etcd")  # 1 s
    res = benchmark_stt(SttCandidate("mlx", "small"), [clip, clip], clock.runner, clock=clock)
    assert res.error is None
    assert res.latency_ms == pytest.approx([400.0, 400.0])
    assert res.rtf == pytest.approx(0.4)
    assert res.wer == 0.0
    assert res.term_accuracy == 1.0
    assert res.load_ms == pytest.approx(0.0)      # warm-up took as long as a normal call here


def test_benchmark_records_a_failing_candidate_instead_of_raising():
    def broken(model: str, pcm: bytes, language: str) -> str:
        raise RuntimeError("model download failed")

    clip = Clip(name="x", language="en", pcm=bytes(32_000))
    res = benchmark_stt(SMALL, [clip], broken, clock=lambda: 0.0)
    assert res.error is not None and "model download failed" in res.error


# ---------------------------------------------------------------- clips and config file

def write_wav(path: Path, frames: int = 1600) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(bytes(frames * 2))


def test_load_clips_reads_sidecar_references_and_language(tmp_path):
    write_wav(tmp_path / "de-01.wav")
    (tmp_path / "de-01.txt").write_text("wie funktioniert etcd\n", encoding="utf-8")
    write_wav(tmp_path / "custom.wav")
    clips = {c.name: c for c in load_clips(tmp_path)}
    assert clips["de-01"].language == "de" and clips["de-01"].reference == "wie funktioniert etcd"
    assert clips["custom"].language == "en" and clips["custom"].reference is None
    assert clips["custom"].seconds == pytest.approx(0.1)


def test_write_config_merges_and_keeps_other_keys(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"keep": True, "stt": {"model": "old"}}), encoding="utf-8")
    write_config(path, {"stt": {"backend": "mlx", "model": "new"}, "answer_model": "claude-sonnet-5-5"})
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["keep"] is True
    assert data["stt"] == {"backend": "mlx", "model": "new"}
    assert data["answer_model"] == "claude-sonnet-5-5"
    assert not path.with_suffix(".json.tmp").exists()


def test_write_config_refuses_a_corrupt_file_without_overwriting_it(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        write_config(path, {"stt": {}})
    assert path.read_text(encoding="utf-8") == "{not json"


def test_candidates_are_the_three_mlx_models():
    assert [c.model for c in cal.MLX_CANDIDATES] == [
        "mlx-community/whisper-small-mlx",
        "mlx-community/whisper-medium-mlx",
        "mlx-community/whisper-large-v3-turbo",
    ]
