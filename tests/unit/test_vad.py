"""Endpointing on synthetic audio: pauses, pre-roll, the 12 s cap, noise floor. No model, no network."""
from __future__ import annotations

import math
import random
import struct

import pytest

from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer, SileroVad, rms, utterances
from secondchair.types import FRAME_BYTES, SAMPLE_RATE, Utterance


def tone(ms: int, amp: int = 8000, freq: float = 440.0) -> bytes:
    n = SAMPLE_RATE * ms // 1000
    return struct.pack(f"<{n}h", *(int(amp * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n)))


def silence(ms: int) -> bytes:
    return bytes(SAMPLE_RATE * ms // 1000 * 2)


def noise(ms: int, seed: int = 1, amp: int = 100) -> bytes:
    rng = random.Random(seed)
    n = SAMPLE_RATE * ms // 1000
    return struct.pack(f"<{n}h", *(rng.randint(-amp, amp) for _ in range(n)))


def feed_all(endpointer: Endpointer, pcm: bytes) -> list[Utterance]:
    """Feed whole 20 ms frames and return what feed() emitted. flush() is up to the caller."""
    out = []
    now = 0
    for start in range(0, len(pcm), FRAME_BYTES):
        utt = endpointer.feed(pcm[start:start + FRAME_BYTES], now)
        if utt is not None:
            out.append(utt)
        now += 20
    return out


def test_speech_between_silences_is_one_utterance():
    endpointer = Endpointer()
    utts = feed_all(endpointer, silence(500) + tone(1000) + silence(1000))
    assert len(utts) == 1
    assert 300 <= utts[0].start_ms < 500          # pre-roll starts before the onset at 500 ms
    assert utts[0].end_ms == 1500                 # end of the last voiced frame
    assert endpointer.flush(3000) is None


def test_short_pause_does_not_split_speech():
    utts = feed_all(Endpointer(), tone(300) + silence(600) + tone(300) + silence(1000))
    assert len(utts) == 1
    assert utts[0].start_ms == 0
    assert utts[0].end_ms == 1200


def test_pause_of_silence_ms_splits_speech():
    utts = feed_all(Endpointer(), tone(300) + silence(800) + tone(300) + silence(1000))
    assert len(utts) == 2
    assert utts[0].start_ms == 0
    assert utts[0].end_ms == 300
    assert utts[1].start_ms == 1000               # reset after the first utterance leaves only 100 ms of pre-roll
    assert utts[1].end_ms == 1400


def test_blip_below_min_speech_is_dropped():
    assert feed_all(Endpointer(), tone(100) + silence(1000)) == []


def test_speech_above_min_speech_is_kept():
    utts = feed_all(Endpointer(), tone(400) + silence(1000))
    assert len(utts) == 1
    assert (utts[0].start_ms, utts[0].end_ms) == (0, 400)


def test_background_noise_is_not_speech_and_speech_is_still_found_after_it():
    # Noise peaks at 100, so its RMS stays under the 200 floor: no utterance for the first 5 s.
    utts = feed_all(Endpointer(), noise(5000) + tone(500) + silence(1000))
    assert len(utts) == 1
    assert utts[0].end_ms == 5500                 # tone runs from 5000 ms to 5500 ms


def test_fixed_threshold_overrides_the_adaptive_floor():
    assert feed_all(Endpointer(threshold=10_000), tone(1000) + silence(1000)) == []
    assert len(feed_all(Endpointer(threshold=1000), tone(1000) + silence(1000))) == 1


def test_flush_closes_an_open_utterance_at_the_stream_end():
    endpointer = Endpointer()
    assert feed_all(endpointer, tone(1000)) == []
    utt = endpointer.flush(1000)
    assert utt is not None
    assert (utt.start_ms, utt.end_ms) == (0, 1000)
    assert endpointer.flush(1000) is None


def test_long_speech_is_cut_at_max_ms():
    utts = feed_all(Endpointer(max_ms=12_000), tone(30_000))
    assert len(utts) == 2
    assert len(utts[0].pcm) == 600 * FRAME_BYTES  # 12 s
    assert (utts[0].start_ms, utts[0].end_ms) == (0, 12_000)
    assert (utts[1].start_ms, utts[1].end_ms) == (12_000, 24_000)
    tail = Endpointer(max_ms=12_000)
    feed_all(tail, tone(30_000))
    last = tail.flush(30_000)
    assert last is not None
    assert (last.start_ms, last.end_ms) == (24_000, 30_000)
    assert len(last.pcm) == 300 * FRAME_BYTES


def test_rms_of_silence_and_of_a_tone():
    assert rms(bytes(FRAME_BYTES)) == 0.0
    assert rms(tone(20)) == pytest.approx(8000 / math.sqrt(2), rel=0.03)


async def test_utterances_yields_each_speech_segment():
    pcm = silence(300) + tone(500) + silence(1000) + tone(400)
    utts = [u async for u in utterances(FileSource(pcm), Endpointer())]
    assert len(utts) == 2
    assert (utts[0].start_ms, utts[0].end_ms) == (100, 800)   # onset at 300 ms, 200 ms of pre-roll
    assert utts[1].end_ms == 2200                 # second tone ends at the stream end, flushed


def test_silero_adapter_is_a_stub():
    with pytest.raises(NotImplementedError):
        SileroVad()


def test_quiet_speech_with_dips_is_one_utterance():
    """A Mac on a low output volume taps speech at RMS 200-800 with dips under the old floor; it must not be cut in the
    middle of a sentence (the last words were lost and the question looked cropped)."""
    words = tone(300, amp=700) + tone(300, amp=120) + tone(300, amp=700) + tone(300, amp=120) + tone(300, amp=700)
    utts = feed_all(Endpointer(), silence(500) + words + silence(1000))
    assert len(utts) == 1 and utts[0].end_ms - utts[0].start_ms >= 1300


def test_quiet_audio_is_lifted_and_silence_is_not():
    np = pytest.importorskip("numpy")
    from secondchair.stt.base import lift_quiet

    quiet = np.full(100, 0.05, dtype=np.float32)
    assert abs(float(lift_quiet(quiet).max()) - 0.5) < 1e-6
    loud = np.full(100, 0.6, dtype=np.float32)
    assert float(lift_quiet(loud).max()) == pytest.approx(0.6)
    hiss = np.full(100, 0.001, dtype=np.float32)
    assert float(lift_quiet(hiss).max()) == pytest.approx(0.001)
