"""Audio sources: framing, zero padding, WAV conversion, realtime pacing. No network, no devices."""
from __future__ import annotations

import array
import importlib.util
import math
import struct
import types
import wave
from pathlib import Path

import pytest

import secondchair.audio.source as source_module
from secondchair.audio.source import FileSource, pcm_from_wav
from secondchair.types import FRAME_BYTES, SAMPLE_RATE

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def tone_values(n: int, rate: int = SAMPLE_RATE, amp: int = 8000, freq: float = 440.0) -> list[int]:
    return [int(amp * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)]


def pack(values) -> bytes:
    values = list(values)
    return struct.pack(f"<{len(values)}h", *values)


def write_wav(path: Path, values, rate: int = SAMPLE_RATE, channels: int = 1) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pack(values))


async def collect(source) -> list[bytes]:
    return [frame async for frame in source.frames()]


async def test_frames_are_fixed_size_and_last_one_is_zero_padded():
    values = list(range(1000))                      # 2000 bytes: three full frames and 80 bytes
    pcm = pack(values)
    frames = await collect(FileSource(pcm))
    assert len(frames) == 4
    assert all(len(frame) == FRAME_BYTES for frame in frames)
    assert b"".join(frames)[:len(pcm)] == pcm
    assert frames[-1][80:] == bytes(FRAME_BYTES - 80)


async def test_empty_pcm_yields_no_frames():
    assert await collect(FileSource(b"")) == []


def test_odd_length_raw_pcm_is_rejected():
    with pytest.raises(ValueError):
        FileSource(b"\x00" * 3)


async def test_wav_at_16k_mono_roundtrips(tmp_path):
    values = tone_values(SAMPLE_RATE)               # one second, 50 frames
    path = tmp_path / "tone.wav"
    write_wav(path, values)
    assert pcm_from_wav(path) == pack(values)
    frames = await collect(FileSource(path))
    assert len(frames) == 50
    assert b"".join(frames) == pack(values)


def test_wav_at_22050_is_resampled_to_16k(tmp_path):
    path = tmp_path / "tone22k.wav"
    write_wav(path, tone_values(22050, rate=22050), rate=22050)
    pcm = pcm_from_wav(path)
    assert len(pcm) == 16000 * 2
    peak = max(abs(v) for v in array.array("h", pcm))
    assert 7000 < peak <= 8000


def test_stereo_wav_is_downmixed_to_mono(tmp_path):
    mono = tone_values(16000)
    stereo = [v for v in mono for _ in range(2)]
    path = tmp_path / "stereo.wav"
    write_wav(path, stereo, channels=2)
    assert pcm_from_wav(path) == pack(mono)


def test_8bit_wav_is_rejected(tmp_path):
    path = tmp_path / "eight.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(1)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(bytes(100))
    with pytest.raises(ValueError, match="16-bit"):
        pcm_from_wav(path)


async def test_realtime_sleeps_one_frame_per_frame(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(source_module, "asyncio", types.SimpleNamespace(sleep=fake_sleep))
    await collect(FileSource(pack([0] * 960), realtime=True))   # 1920 bytes: three frames
    assert sleeps == [0.02, 0.02, 0.02]


async def test_faster_than_realtime_does_not_sleep(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(source_module, "asyncio", types.SimpleNamespace(sleep=fake_sleep))
    await collect(FileSource(pack([0] * 960)))
    assert sleeps == []


def test_make_speech_reports_missing_espeak(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("make_speech", FIXTURES / "make_speech.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="espeak-ng"):
        module.generate(tmp_path / "speech")
