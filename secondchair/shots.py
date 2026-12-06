"""A few screenshots of the whole screen during a call, kept beside the session log.

At most CAP per call, spread over the call: by fractions of the planned length when it is known, otherwise at fixed
minutes. A coding or whiteboard screen takes the next slot early, since that is when a picture is worth most. Opt-in per
call, only while listening, and the dashboard shows that it is on. Pictures stay on the machine (mode 600)."""
from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

CAP = 5
FRACTIONS = (0.1, 0.3, 0.5, 0.7, 0.9)
FIXED_MINUTES = (1, 5, 12, 20, 30)
MIN_BYTES = 2000                    # a failed capture leaves an empty or tiny file


def offsets(planned_s: float | None = None, cap: int = CAP) -> list[float]:
    """Seconds after Start at which the screenshots are due."""
    if planned_s and planned_s > 0:
        return [round(planned_s * f, 1) for f in FRACTIONS[:cap]]
    return [m * 60.0 for m in FIXED_MINUTES[:cap]]


async def capture_screen(path: Path) -> bool:
    """macOS `screencapture` of the main display as JPEG. Needs the Screen Recording permission of the app that started
    the server. False when it fails."""
    try:
        proc = await asyncio.create_subprocess_exec("screencapture", "-x", "-t", "jpg", str(path),
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await proc.wait()
    except OSError:
        return False
    ok = proc.returncode == 0 and path.exists() and path.stat().st_size >= MIN_BYTES
    if path.exists():
        os.chmod(path, 0o600)
        if not ok:
            path.unlink()
    return ok


class Shots:
    def __init__(self, folder: Path, planned_s: float | None = None, cap: int = CAP,
                 capture: Callable[[Path], Awaitable[bool]] = capture_screen, clock: Callable[[], float] = time.monotonic,
                 stamp: Callable[[], str] = lambda: f"{datetime.now():%H%M%S}") -> None:
        self.folder = folder
        self.cap = cap
        self._planned_s = planned_s
        self._capture = capture
        self._clock = clock
        self._stamp = stamp
        self.taken: list[Path] = []
        self.begin()

    def begin(self) -> None:
        """Start (or, after Stop and Start inside one call, restart) the schedule; pictures already taken still count."""
        self._due = offsets(self._planned_s, self.cap)[len(self.taken):]
        self._started = self._clock()

    @property
    def left(self) -> int:
        return self.cap - len(self.taken)

    def next_in(self) -> float | None:
        """Seconds until the next screenshot is due; None when all are taken."""
        return max(0.0, self._due[0] - (self._clock() - self._started)) if self._due and self.left else None

    async def snap(self, why: str = "timer") -> Path | None:
        """Take one now, if a slot is left. It uses up the earliest remaining time slot."""
        if not self.left:
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{len(self.taken) + 1:02d}-{self._stamp()}-{why}.jpg"
        if not await self._capture(path):
            return None
        if self._due:
            self._due.pop(0)
        self.taken.append(path)
        return path

    async def run(self, publish: Callable[[dict[str, Any]], None]) -> None:
        """Take the screenshots on schedule until all are taken. A failed capture is tried again at the next slot."""
        while (wait := self.next_in()) is not None:
            await asyncio.sleep(wait)
            path = await self.snap()
            if path is None and self._due:
                self._due.pop(0)                # skip this slot, the next one may work
            publish({"type": "screenshot", "n": len(self.taken), "of": self.cap, "ok": path is not None})
