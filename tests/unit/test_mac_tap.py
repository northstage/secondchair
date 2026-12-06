"""TapSource: spawning, exact framing, restart with backoff, clean shutdown. A fake helper written in
Python stands in for secondchair-tap, so this runs on Linux. No Core Audio is involved."""
from __future__ import annotations

import asyncio
import sys
import textwrap
from pathlib import Path

import pytest

from secondchair.audio.mac_tap import BlackHoleSource, TapSource, make_live_source
from secondchair.types import FRAME_BYTES

# The fake helper: argv = [mode, frames, exit_code]. mode "finite" writes whole frames and exits;
# "partial" also writes an incomplete frame; "forever" keeps writing until it is terminated.
FAKE_HELPER = textwrap.dedent(
    """
    import sys, time
    mode, frames, code = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    out = sys.stdout.buffer
    frame = bytes(i % 256 for i in range(640))     # known content, 640 bytes
    for _ in range(frames):
        out.write(frame)
        out.flush()
    if mode == "partial":
        out.write(b"\\x07" * 100)
        out.flush()
    if mode == "forever":
        while True:
            out.write(frame)
            out.flush()
            time.sleep(0.005)
    sys.stderr.write("fake helper done\\n")
    sys.exit(code)
    """
)


@pytest.fixture
def fake_helper(tmp_path: Path) -> Path:
    path = tmp_path / "fake_tap.py"
    path.write_text(FAKE_HELPER, encoding="utf-8")
    return path


def fake_command(helper: Path, mode: str, frames: int, code: int = 0) -> list[str]:
    return [sys.executable, str(helper), mode, str(frames), str(code)]


async def collect(source: TapSource) -> list[bytes]:
    return [frame async for frame in source.frames()]


def no_sleep_recorder(log: list[float]):
    async def sleep(seconds: float) -> None:
        log.append(seconds)
    return sleep


async def test_frames_are_exact_and_content_is_preserved(fake_helper):
    source = TapSource(command=fake_command(fake_helper, "finite", 3), max_restarts=0)
    frames = await collect(source)
    assert len(frames) == 3
    assert all(len(frame) == FRAME_BYTES for frame in frames)
    assert frames[0] == bytes(i % 256 for i in range(640))


async def test_partial_frame_at_exit_is_dropped(fake_helper):
    source = TapSource(command=fake_command(fake_helper, "partial", 2), max_restarts=0)
    frames = await collect(source)
    assert len(frames) == 2
    assert all(len(frame) == FRAME_BYTES for frame in frames)


async def test_helper_is_restarted_with_growing_backoff_then_gives_up(fake_helper):
    sleeps: list[float] = []
    source = TapSource(command=fake_command(fake_helper, "finite", 2, code=3), max_restarts=2,
                       backoff=(0.5, 1.0, 2.0), sleep=no_sleep_recorder(sleeps))
    frames = await collect(source)
    assert len(frames) == 6                  # three runs of two frames each
    assert source.restarts == 3
    assert sleeps == [0.5, 1.0]              # no sleep after the run that gave up


async def test_backoff_resets_after_a_healthy_run(fake_helper):
    sleeps: list[float] = []
    # Two healthy runs (100 s each), then runs that end the moment they start.
    ticks = iter([0, 100, 100, 200, 200, 200, 200, 200])

    source = TapSource(command=fake_command(fake_helper, "finite", 1), max_restarts=2,
                       backoff=(0.5, 1.0, 2.0), healthy_after=10.0,
                       sleep=no_sleep_recorder(sleeps), clock=lambda: float(next(ticks)))
    await collect(source)
    assert sleeps == [0.5, 0.5, 1.0]         # healthy runs reset the failure count, then it grows again


async def test_close_stops_a_running_helper(fake_helper):
    source = TapSource(command=fake_command(fake_helper, "forever", 0))

    async def consume() -> int:
        count = 0
        async for _frame in source.frames():
            count += 1
            if count == 5:
                await source.close()
        return count

    count = await asyncio.wait_for(consume(), timeout=15)
    assert count >= 5
    assert source.restarts == 1              # the helper was stopped, not restarted


def test_argv_carries_exclusions_and_duration():
    source = TapSource(helper="/opt/secondchair-tap", exclude_pids=[123, 456], duration=2.5)
    assert source._argv() == ["/opt/secondchair-tap", "--exclude-pid", "123", "--exclude-pid", "456",
                              "--duration", "2.5"]
    assert TapSource(helper="/opt/x")._argv() == ["/opt/x"]


async def test_missing_helper_is_a_setup_error_not_retried(tmp_path):
    sleeps: list[float] = []
    source = TapSource(helper=tmp_path / "no-such-helper", sleep=no_sleep_recorder(sleeps))
    with pytest.raises(FileNotFoundError):
        await collect(source)
    assert sleeps == []


def test_make_live_source_selects_by_name():
    assert isinstance(make_live_source("tap", helper="/x"), TapSource)
    assert isinstance(make_live_source("blackhole"), BlackHoleSource)
    with pytest.raises(ValueError):
        make_live_source("nope")


def test_the_room_microphone_is_parec_on_linux_and_the_default_input_elsewhere(monkeypatch):
    from secondchair.audio.linux_monitor import MonitorSource
    monkeypatch.setattr("secondchair.audio.mac_tap.sys.platform", "darwin")
    mic = make_live_source("mic")
    assert isinstance(mic, BlackHoleSource) and mic._device is None and mic._channels == 1
    monkeypatch.setattr("secondchair.audio.mac_tap.sys.platform", "linux")
    monkeypatch.delenv("SECONDCHAIR_MIC", raising=False)
    assert isinstance(make_live_source("mic"), MonitorSource) and make_live_source("mic")._device == "@DEFAULT_SOURCE@"
    monkeypatch.setenv("SECONDCHAIR_MIC", "alsa_input.usb-test")
    assert make_live_source("mic")._device == "alsa_input.usb-test"


async def test_blackhole_reports_a_missing_sounddevice(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", None)   # makes the import fail
    with pytest.raises(RuntimeError, match="sounddevice"):
        await BlackHoleSource().frames().__anext__()
