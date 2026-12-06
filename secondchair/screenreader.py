"""Reads one window through the Mac helper (native/screen, secondchair-screen). The helper does the capture, the change
detection and the on-device text recognition; this module starts it, passes its JSON lines on and can tell it to read now.
Nothing but recognized text comes back, and nothing is stored."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HELPER = REPO_ROOT / "native" / "screen" / ".build" / "release" / "secondchair-screen"
HELPER_ENV = "SECONDCHAIR_SCREEN"
STOP_GRACE_SECONDS = 2.0


def helper_path() -> Path:
    override = os.environ.get(HELPER_ENV)
    return Path(override) if override else DEFAULT_HELPER


class ScreenHelperError(RuntimeError):
    """The helper reported a problem (permission missing, window gone, no helper built)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


async def list_windows(helper: str | Path | None = None, command: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """The windows the helper may read (video calls and secondchair itself are never listed)."""
    argv = list(command) if command is not None else [str(helper or helper_path()), "--list-windows"]
    try:
        proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError as exc:
        raise ScreenHelperError("the screen helper is not built: run swift build -c release in native/screen") from exc
    out, _ = await asyncio.wait_for(proc.communicate(), 15)
    windows: list[dict[str, Any]] = []
    for raw in out.decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if row.get("type") == "window":
            windows.append(row)
        elif row.get("type") == "error":
            raise ScreenHelperError(str(row.get("message")), row.get("code"))
    return windows


class ScreenReader:
    """One helper process watching one window. `reads()` yields the helper's JSON lines until it ends."""

    def __init__(self, *, window_id: int | None = None, match: Sequence[str] = (), helper: str | Path | None = None,
                 command: Sequence[str] | None = None, settle: float = 2.0, min_gap: float = 4.0) -> None:
        self._command = list(command) if command is not None else None
        self._helper = Path(helper) if helper is not None else helper_path()
        self._window_id = window_id
        self._match = [m for m in match if m]
        self._settle, self._min_gap = settle, min_gap
        self._proc: asyncio.subprocess.Process | None = None

    def _argv(self) -> list[str]:
        if self._command is not None:
            return list(self._command)
        argv = [str(self._helper), "--settle", f"{self._settle:g}", "--min-gap", f"{self._min_gap:g}"]
        if self._window_id is not None:
            argv += ["--window-id", str(self._window_id)]
        else:
            argv += ["--match", ",".join(self._match)]
        return argv

    async def reads(self) -> AsyncIterator[dict[str, Any]]:
        try:
            self._proc = await asyncio.create_subprocess_exec(*self._argv(), stdin=asyncio.subprocess.PIPE,
                                                              stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except FileNotFoundError as exc:
            raise ScreenHelperError("the screen helper is not built: run swift build -c release in native/screen") from exc
        assert self._proc.stdout is not None
        try:
            while True:
                raw = await self._proc.stdout.readline()
                if not raw:
                    return
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                yield row
                if row.get("type") in ("error", "gone"):
                    return
        finally:
            await self.stop()

    async def read_now(self, image: bool = False) -> None:
        """Force a read. With `image` the read also carries a picture of the window (the "image" command)."""
        proc = self._proc
        if proc is not None and proc.stdin is not None and proc.returncode is None:
            try:
                proc.stdin.write(b"image\n" if image else b"read\n")
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass

    async def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(proc.wait(), STOP_GRACE_SECONDS)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
