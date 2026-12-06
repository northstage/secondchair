"""Audio sources: anything that yields 20 ms frames of 16 kHz mono signed 16-bit PCM."""
from __future__ import annotations

import array
import asyncio
import sys
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Protocol

from secondchair.types import FRAME_BYTES, FRAME_MS, SAMPLE_RATE

if sys.byteorder != "little":
    raise ImportError("secondchair audio code assumes a little-endian host (s16le)")


class AudioSource(Protocol):
    def frames(self) -> AsyncIterator[bytes]: ...


def samples(pcm: bytes) -> array.array:
    """Signed 16-bit samples of a PCM chunk."""
    data = array.array("h")
    data.frombytes(pcm)
    return data


def _downmix(data: array.array, channels: int) -> array.array:
    if channels == 1:
        return data
    return array.array(
        "h",
        [sum(data[i:i + channels]) // channels
         for i in range(0, len(data) - channels + 1, channels)],
    )


def _resample(data: array.array, src: int, dst: int) -> array.array:
    """Linear interpolation. Enough for speech going to the recognizer, not for hi-fi audio."""
    if src == dst:
        return data
    last = len(data) - 1
    out = array.array("h")
    for j in range(len(data) * dst // src):
        pos = j * src / dst
        i = int(pos)
        nxt = min(i + 1, last)
        out.append(int(data[i] + (data[nxt] - data[i]) * (pos - i)))
    return out


def pcm_from_wav(path: str | Path) -> bytes:
    """Read a 16-bit PCM WAV; return 16 kHz mono signed 16-bit PCM (downmixed and resampled)."""
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError(f"{path}: only 16-bit PCM WAV is supported, got {wav.getsampwidth() * 8}-bit")
        channels = wav.getnchannels()
        rate = wav.getframerate()
        data = samples(wav.readframes(wav.getnframes()))
    mono = _downmix(data, channels)
    return _resample(mono, rate, SAMPLE_RATE).tobytes()


class FileSource:
    """A WAV file or raw 16 kHz mono PCM, played as frames. realtime=True paces them at FRAME_MS."""

    def __init__(self, path_or_pcm: str | Path | bytes, realtime: bool = False):
        if isinstance(path_or_pcm, bytes):
            if len(path_or_pcm) % 2:
                raise ValueError("raw PCM must hold whole 16-bit samples (even byte count)")
            self._pcm = path_or_pcm
        else:
            self._pcm = pcm_from_wav(path_or_pcm)
        self._realtime = realtime

    async def frames(self) -> AsyncIterator[bytes]:
        for start in range(0, len(self._pcm), FRAME_BYTES):
            frame = self._pcm[start:start + FRAME_BYTES]
            yield frame + bytes(FRAME_BYTES - len(frame))
            if self._realtime:
                await asyncio.sleep(FRAME_MS / 1000)
