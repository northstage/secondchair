"""MonitorSource: the parec command line, the missing-parec error and the device choice. Framing and restarts are
TapSource's and are tested in test_mac_tap.py; no sound server is needed here."""
from __future__ import annotations

import sys

import pytest

from secondchair.audio.linux_monitor import DEFAULT_DEVICE, DEVICE_ENV, MonitorSource
from secondchair.audio.mac_tap import LIVE_SOURCES, TapSource, make_live_source
from secondchair.types import FRAME_BYTES


def test_default_command_records_the_default_monitor_as_16k_mono(monkeypatch):
    monkeypatch.delenv(DEVICE_ENV, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/parec")
    argv = MonitorSource()._argv()
    assert argv[0] == "/usr/bin/parec"
    assert argv[argv.index("-d") + 1] == DEFAULT_DEVICE
    assert {"--format=s16le", "--rate=16000", "--channels=1"} <= set(argv)


def test_device_argument_beats_the_environment(monkeypatch):
    monkeypatch.setenv(DEVICE_ENV, "from-env.monitor")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/parec")
    assert MonitorSource()._argv()[MonitorSource()._argv().index("-d") + 1] == "from-env.monitor"
    argv = MonitorSource("given.monitor")._argv()
    assert argv[argv.index("-d") + 1] == "given.monitor"


def test_missing_parec_is_a_clear_setup_error(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="parec"):
        MonitorSource()._argv()


async def test_frames_come_from_the_command_like_the_mac_tap():
    code = f"import sys; sys.stdout.buffer.write(bytes({FRAME_BYTES}) * 2)"
    source = MonitorSource(command=[sys.executable, "-c", code], max_restarts=0)
    frames = [frame async for frame in source.frames()]
    assert [len(frame) for frame in frames] == [FRAME_BYTES, FRAME_BYTES]


def test_monitor_is_a_live_source_selected_by_name():
    assert "monitor" in LIVE_SOURCES
    assert isinstance(make_live_source("monitor"), MonitorSource)
    assert isinstance(make_live_source("monitor"), TapSource)
