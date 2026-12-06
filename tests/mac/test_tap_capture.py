"""Real capture on a Mac: build the Swift helper, play a 440 Hz tone with afplay, capture 2 s of system
output, and check that the PCM is not silent and that its energy sits at 440 Hz. Runs only with -m mac
on an Apple Silicon runner (see .github/workflows/ci.yml)."""
from __future__ import annotations

import math
import shutil
import struct
import subprocess
import sys
import time
import wave
from pathlib import Path

import pytest

pytestmark = pytest.mark.mac

REPO = Path(__file__).resolve().parents[2]
NATIVE = REPO / "native" / "tap"
RATE = 16_000
TONE_HZ = 440.0
CAPTURE_SECONDS = 2.0


def require_mac() -> None:
    if sys.platform != "darwin":
        pytest.skip("macOS only")
    if shutil.which("swift") is None or shutil.which("afplay") is None:
        pytest.skip("needs swift and afplay")


@pytest.fixture(scope="session")
def helper() -> Path:
    require_mac()
    subprocess.run(["swift", "build", "-c", "release"], cwd=NATIVE, check=True, timeout=900)
    bin_dir = subprocess.run(["swift", "build", "-c", "release", "--show-bin-path"], cwd=NATIVE,
                             check=True, capture_output=True, text=True).stdout.strip()
    binary = Path(bin_dir) / "secondchair-tap"
    assert binary.is_file(), binary
    return binary


def write_tone(path: Path, seconds: float = 4.0, freq: float = TONE_HZ, rate: int = 44_100) -> None:
    frames = int(seconds * rate)
    data = b"".join(struct.pack("<h", int(12_000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(frames))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(data)


def goertzel_power(samples: list[float], freq: float, rate: int = RATE) -> float:
    coeff = 2 * math.cos(2 * math.pi * freq / rate)
    s1 = s2 = 0.0
    for x in samples:
        s0 = x + coeff * s1 - s2
        s2, s1 = s1, s0
    return s1 * s1 + s2 * s2 - coeff * s1 * s2


def test_tap_captures_a_played_tone_at_440_hz(helper: Path, tmp_path: Path):
    tone = tmp_path / "tone440.wav"
    write_tone(tone)

    capture = subprocess.Popen([str(helper), "--duration", str(CAPTURE_SECONDS)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(0.5)                                  # let the tap and the IO proc start
    player = subprocess.Popen(["afplay", str(tone)])
    try:
        pcm, err = capture.communicate(timeout=CAPTURE_SECONDS + 20)
    finally:
        player.kill()
        player.wait()
    assert capture.returncode == 0, err.decode(errors="replace")

    assert len(pcm) % 640 == 0, "output must be whole 640-byte frames"
    assert len(pcm) >= int(CAPTURE_SECONDS * RATE * 2 * 0.75), f"too little audio: {len(pcm)} bytes"
    samples = [s / 32768 for s in struct.unpack(f"<{len(pcm) // 2}h", pcm)]
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    assert rms > 0.01, "captured audio is silent; check the audio capture permission"

    at_tone = goertzel_power(samples, TONE_HZ)
    off_tone = goertzel_power(samples, 1_000.0)
    assert at_tone > 10 * off_tone, f"energy is not at {TONE_HZ} Hz (440: {at_tone:.3g}, 1 kHz: {off_tone:.3g})"


def test_self_test_reports_json_without_playing(helper: Path):
    result = subprocess.run([str(helper), "--self-test"], capture_output=True, text=True, timeout=60)
    assert '"plays_audio" : false' in result.stdout or '"plays_audio": false' in result.stdout
