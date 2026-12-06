"""Fixtures for the end-to-end tests (Linux runner, self-hosted).

- kb_index:      builds the knowledge-base index the same way CI does.
- speech:        generated clips in en/de/it (espeak-ng through tests/fixtures/make_speech.py); skipped when
                 espeak-ng is missing.
- fake_api:      starts the fake Anthropic server (tests/fakes/anthropic_server.py) in its own thread.
- live_app:      the real app under uvicorn in a thread on a free port, wired to the fake server.
- browser:       Playwright Chromium (session), with new_page(width, height, scheme) for each test.
Timings from the runs are collected and written to reports/timings.json at the end of the session.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
FIXTURES = ROOT / "tests" / "fixtures"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.fakes.anthropic_server import FakeAnthropic  # noqa: E402

RECORDS: list[dict] = []          # filled by the tests through the timings_sink fixture

SILENCE_GAP_MS = 1500             # longer than the 700 ms endpoint rule, so clips become separate utterances

DASHBOARD_ANSWER = {
    "headline": "Use a Pod, the smallest deployable unit.",
    "bullets": [
        "**Pod:** smallest deployable unit in Kubernetes",
        "**Container:** runs inside the pod",
        "**Namespace:** scopes names and quotas",
    ],
    "approach": ["Clarify the scope first", "State the hypothesis", "Name the trade-off"],
    "detail": "A pod groups one or more containers that share network and storage.",
    "commands": ["kubectl get pods -n demo"],
    "followups": ["How do pods restart?"],
}


# --------------------------------------------------------------------------- helpers

def silence(ms: int) -> bytes:
    return bytes(32 * ms)            # 16 kHz, mono, 16 bit


def wav_pcm(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        assert wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == 16000, (
            "generated clips must be 16 kHz mono 16-bit"
        )
        return wf.readframes(wf.getnframes())


def track(paths: list[Path]) -> bytes:
    pcm = silence(300)
    for path in paths:
        pcm += wav_pcm(path) + silence(SILENCE_GAP_MS)
    return pcm


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def load_scripts() -> list[dict]:
    data = json.loads((FIXTURES / "scripts.json").read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("clips") or data.get("entries") or list(data.values())
    return data


# --------------------------------------------------------------------------- session fixtures

@pytest.fixture(scope="session")
def kb_index():
    subprocess.run([sys.executable, str(ROOT / "kb" / "build_index.py")], cwd=ROOT / "kb", check=True)


@pytest.fixture(scope="session")
def speech(kb_index, tmp_path_factory):
    if shutil.which("espeak-ng") is None:
        pytest.skip("espeak-ng is not installed on this runner")
    make_speech = importlib.import_module("tests.fixtures.make_speech")
    return make_speech.generate(tmp_path_factory.mktemp("speech"))


@pytest.fixture(scope="session")
def scripts():
    return load_scripts()


@pytest.fixture(scope="session")
def timings_sink():
    return RECORDS


def pytest_sessionfinish(session, exitstatus):
    if not RECORDS:
        return
    REPORTS.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "records": RECORDS,
    }
    (REPORTS / "timings.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- fake Anthropic in a thread

class ThreadedFake:
    """FakeAnthropic served from its own event loop in a daemon thread, so a server running in another
    thread (uvicorn) can call it over HTTP."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.srv: FakeAnthropic | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        ready = threading.Event()
        self._loop = asyncio.new_event_loop()

        def run() -> None:
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._main(ready))

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        if not ready.wait(10):
            raise RuntimeError("fake Anthropic server did not start")

    async def _main(self, ready: threading.Event) -> None:
        self._stop = asyncio.Event()
        async with FakeAnthropic(**self.kwargs) as srv:
            self.srv = srv
            ready.set()
            await self._stop.wait()

    def stop(self) -> None:
        if self._loop is not None and self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join(10)


@pytest.fixture
def fake_api():
    servers: list[ThreadedFake] = []

    def start(**kwargs) -> ThreadedFake:
        server = ThreadedFake(**kwargs)
        server.start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.stop()


# --------------------------------------------------------------------------- the app under uvicorn

class RunningApp:
    def __init__(self, app, port: int) -> None:
        import uvicorn

        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self._thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("secondchair server did not start")
            time.sleep(0.05)

    def stop(self) -> None:
        self.server.should_exit = True
        self._thread.join(10)


@pytest.fixture
def live_app(fake_api, request):
    """The real app with a 30 s silent source (so Start keeps listening), answers from the fake API
    with a small delay so the answer streams in visibly. A test may pass another answer with
    `@pytest.mark.parametrize("live_app", [answer], indirect=True)`."""
    from secondchair.answer.kbindex import KnowledgeBase
    from secondchair.audio.source import FileSource
    from secondchair.audio.vad import Endpointer
    from secondchair.gate import QuestionGate
    from secondchair.pipeline import Pipeline
    from secondchair.server import Config, create_app
    from secondchair.stt.base import ScriptedSTT
    from secondchair.answer.cost import CostMeter
    from secondchair.answer.provider import AnthropicProvider

    fake = fake_api(answer=getattr(request, "param", None) or DASHBOARD_ANSWER, delay_ms=80, chunk_size=12)

    def factory(hub):
        cost = CostMeter()
        provider = AnthropicProvider(model="claude-fake-1", api_key="test-key",
                                     base_url=fake.srv.base_url, retries=0, cost=cost)
        return Pipeline(
            source=FileSource(silence(30_000), realtime=True),
            endpointer=Endpointer(),
            stt=ScriptedSTT([]),
            gate=QuestionGate(),
            kb=KnowledgeBase(),
            provider=provider,
            language="en",
            hub=hub,
            cost=cost,
        )

    port = free_port()
    app = create_app(Config(host="127.0.0.1", port=port, language="en", source="file",
                            audio_path="silence"), pipeline_factory=factory)
    server = RunningApp(app, port)
    server.start()
    yield server
    server.stop()


# --------------------------------------------------------------------------- browser

# Function scope: sync Playwright keeps an event loop running in this thread while it is open, which
# would break the async pipeline tests that run in between.
@pytest.fixture
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def new_page(browser):
    contexts = []

    def make(width: int, height: int, scheme: str = "light"):
        context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
        contexts.append(context)
        page = context.new_page()
        page.diagnostics = []
        page.on("console", lambda m: page.diagnostics.append(f"console {m.type}: {m.text}"))
        page.on("pageerror", lambda e: page.diagnostics.append(f"pageerror: {e}"))
        page.on("response", lambda r: page.diagnostics.append(f"http {r.status} {r.url}") if r.status >= 400 else None)
        return page

    yield make
    for context in contexts:
        context.close()


@pytest.fixture
def shot():
    """Save a screenshot of a page under reports/screenshots/ and return its path."""
    directory = REPORTS / "screenshots"

    def save(page, name: str) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name}.png"
        page.screenshot(path=str(path), full_page=False)
        return path

    return save
