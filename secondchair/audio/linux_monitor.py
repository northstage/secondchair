"""Linux capture: the speaker output (the default sink's monitor) of PipeWire or PulseAudio, read with `parec`.

MonitorSource is a TapSource whose helper is `parec`, so framing, restart with backoff and shutdown are shared with the
Mac. It hears what the speakers play (the interviewer), never the microphone, except as the room microphone
(`--source mic`, `@DEFAULT_SOURCE@` or SECONDCHAIR_MIC) for a meeting in person. `@DEFAULT_MONITOR@` is resolved by the
sound server each time the process starts, so changing the output and then Stop and Start follows the new device.
"""
from __future__ import annotations

import os
import shutil
from typing import Any

from secondchair.audio.mac_tap import TapSource
from secondchair.types import SAMPLE_RATE

DEFAULT_DEVICE = "@DEFAULT_MONITOR@"
DEVICE_ENV = "SECONDCHAIR_MONITOR"        # a specific source, for example alsa_output.pci-0000_00_1f.3.analog-stereo.monitor


class MonitorSource(TapSource):
    """AudioSource backed by `parec` on a sink monitor. Frames are 20 ms of 16 kHz mono s16le."""

    def __init__(self, device: str | None = None, **kw: Any) -> None:
        super().__init__(**kw)
        self._device = device or os.environ.get(DEVICE_ENV) or DEFAULT_DEVICE

    def _argv(self) -> list[str]:
        if self._command is not None:
            return list(self._command)
        parec = shutil.which("parec")
        if parec is None:
            raise RuntimeError("Linux capture needs parec (package pulseaudio-utils, or pipewire-pulse on PipeWire)")
        return [parec, "-d", self._device, "--format=s16le", f"--rate={SAMPLE_RATE}", "--channels=1",
                "--latency-msec=20", "--client-name=secondchair"]
