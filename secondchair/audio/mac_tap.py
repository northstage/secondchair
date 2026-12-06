"""macOS capture: the Core Audio tap helper (native/tap) and the BlackHole fallback.

TapSource runs `secondchair-tap` as a subprocess and yields exact FRAME_BYTES frames from its stdout.
When the helper exits (crash, device change, permission revoked), it is restarted after a backoff.
BlackHoleSource reads a loopback device through sounddevice; sounddevice is imported lazily, so the
module loads on Linux and in the unit tests.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

from secondchair.types import FRAME_BYTES, SAMPLE_RATE

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HELPER = REPO_ROOT / "native" / "tap" / ".build" / "release" / "secondchair-tap"
HELPER_ENV = "SECONDCHAIR_TAP"          # override the helper path (for example a signed copy)
DEFAULT_BLACKHOLE_DEVICE = "BlackHole 2ch"
BACKOFF_SECONDS = (0.5, 1.0, 2.0, 4.0, 8.0)
HEALTHY_AFTER_SECONDS = 10.0            # a run this long resets the backoff
STOP_GRACE_SECONDS = 2.0


def helper_path() -> Path:
    override = os.environ.get(HELPER_ENV)
    return Path(override) if override else DEFAULT_HELPER


class TapSource:
    """AudioSource backed by the Core Audio tap helper. Frames are 20 ms of 16 kHz mono s16le."""

    def __init__(
        self,
        helper: str | Path | None = None,
        *,
        command: Sequence[str] | None = None,
        exclude_pids: Sequence[int] = (),
        duration: float = 0.0,
        max_restarts: int | None = None,
        backoff: Sequence[float] = BACKOFF_SECONDS,
        healthy_after: float = HEALTHY_AFTER_SECONDS,
        sleep: Callable[[float], Any] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """command replaces the helper invocation entirely (used by the tests to run a fake helper).
        max_restarts=None restarts forever; a number ends the stream after that many failed runs in a row."""
        self._helper = Path(helper) if helper is not None else helper_path()
        self._command = list(command) if command is not None else None
        self._exclude_pids = [int(pid) for pid in exclude_pids]
        self._duration = float(duration)
        self._max_restarts = max_restarts
        self._backoff = tuple(backoff) or (0.0,)
        self._healthy_after = healthy_after
        self._sleep = sleep
        self._clock = clock
        self._proc: asyncio.subprocess.Process | None = None
        self._closed = False
        self.restarts = 0                # helper runs that ended, for tests and diagnostics

    def _argv(self) -> list[str]:
        if self._command is not None:
            return list(self._command)
        argv = [str(self._helper)]
        for pid in self._exclude_pids:
            argv += ["--exclude-pid", str(pid)]
        if self._duration > 0:
            argv += ["--duration", f"{self._duration:g}"]
        return argv

    async def _spawn(self) -> asyncio.subprocess.Process:
        # A missing helper raises FileNotFoundError here: a setup error, so it is not retried.
        return await asyncio.create_subprocess_exec(
            *self._argv(),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

    async def _read(self, proc: asyncio.subprocess.Process) -> AsyncIterator[bytes]:
        assert proc.stdout is not None
        while True:
            try:
                frame = await proc.stdout.readexactly(FRAME_BYTES)
            except asyncio.IncompleteReadError:
                return                    # EOF; a partial frame at the end is dropped
            yield frame

    async def _log_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        while True:
            line = await proc.stderr.readline()
            if not line:
                return
            log.info("secondchair-tap: %s", line.decode("utf-8", "replace").rstrip())

    async def _stop(self, proc: asyncio.subprocess.Process) -> int | None:
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), STOP_GRACE_SECONDS)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        return proc.returncode

    async def frames(self) -> AsyncIterator[bytes]:
        failures = 0
        while not self._closed:
            t0 = self._clock()
            proc = await self._spawn()
            self._proc = proc
            stderr_task = asyncio.create_task(self._log_stderr(proc))
            try:
                async for frame in self._read(proc):
                    yield frame
            finally:
                code = await self._stop(proc)
                self._proc = None
                stderr_task.cancel()
                self.restarts += 1
                log.warning("secondchair-tap exited with code %s", code)
            if self._closed:
                return
            if self._clock() - t0 >= self._healthy_after:
                failures = 0
            failures += 1
            if self._max_restarts is not None and failures > self._max_restarts:
                log.error("secondchair-tap failed %d times in a row; giving up", failures - 1)
                return
            delay = self._backoff[min(failures - 1, len(self._backoff) - 1)]
            log.info("restarting secondchair-tap in %.1f s", delay)
            await self._sleep(delay)

    async def close(self) -> None:
        """Stop the helper. frames() ends after the current frame."""
        self._closed = True
        if self._proc is not None:
            await self._stop(self._proc)


class BlackHoleSource:
    """Fallback: a loopback device (BlackHole) read through sounddevice. The device must be set up as
    the call app's output, with a multi-output device for hearing it (see README)."""

    def __init__(self, device: str | None = DEFAULT_BLACKHOLE_DEVICE, channels: int = 2,
                 queue_frames: int = 200) -> None:
        self._device = device
        self._channels = channels
        self._queue_frames = queue_frames
        self.dropped = 0

    async def frames(self) -> AsyncIterator[bytes]:
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError("BlackHole capture needs sounddevice and numpy (pip install sounddevice numpy)") from exc

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=self._queue_frames)
        pending = bytearray()

        def put(pcm: bytes) -> None:
            try:
                queue.put_nowait(pcm)
            except asyncio.QueueFull:
                self.dropped += 1         # backpressure: drop the newest audio rather than grow

        def callback(indata: Any, frame_count: int, time_info: Any, status: Any) -> None:
            mono = np.asarray(indata, dtype=np.int32).mean(axis=1).astype(np.int16)
            loop.call_soon_threadsafe(put, mono.tobytes())

        stream = sd.InputStream(
            device=self._device,
            channels=self._channels,
            samplerate=SAMPLE_RATE,
            blocksize=FRAME_BYTES // 2,
            dtype="int16",
            callback=callback,
        )
        stream.start()
        try:
            while True:
                pending += await queue.get()
                while len(pending) >= FRAME_BYTES:
                    yield bytes(pending[:FRAME_BYTES])
                    del pending[:FRAME_BYTES]
        finally:
            stream.stop()
            stream.close()


LIVE_SOURCES = ("tap", "blackhole", "monitor", "mic")


def make_live_source(name: str, **kw: Any) -> TapSource | BlackHoleSource:
    """tap and blackhole are macOS; monitor is the Linux speaker monitor (imported here, linux_monitor imports this module)."""
    if name == "tap":
        return TapSource(**kw)
    if name == "blackhole":
        return BlackHoleSource(**kw)
    if name == "mic":      # a meeting in the room: the default input device (the built-in or a chosen microphone), mono
        if sys.platform.startswith("linux"):      # parec on the sound server's default input, as the monitor does for the speakers
            from secondchair.audio.linux_monitor import MonitorSource

            return MonitorSource(device=os.environ.get("SECONDCHAIR_MIC") or "@DEFAULT_SOURCE@", **kw)
        return BlackHoleSource(device=None, channels=1, **kw)
    if name == "monitor":
        from secondchair.audio.linux_monitor import MonitorSource

        return MonitorSource(**kw)
    raise ValueError(f"unknown live audio source: {name!r}")
