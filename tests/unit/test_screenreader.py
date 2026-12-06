"""The screen helper wrapper (with a fake helper) and the watch endpoints."""
import json
import sys

import pytest
from fastapi.testclient import TestClient

from secondchair import server as server_module
from secondchair.screenreader import ScreenHelperError, ScreenReader, list_windows
from secondchair.answer.kbindex import KnowledgeBase
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.pipeline import Pipeline
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent

class StubProvider:
    async def stream(self, question, language, candidates, context=None):
        yield AnswerEvent("headline", "Walk the path hop by hop.")
        yield AnswerEvent("done", {"usage": {}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


def factory(hub):
    return Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                    kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub)


READ = {"type": "read", "window": {"id": 7, "app": "Safari", "title": "Excalidraw Whiteboard"}, "width": 100, "height": 100,
        "lines": [{"t": "PC1 - switch - router", "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.02, "c": 0.9}]}


def fake(*rows, code=0):
    script = "import sys,json\nfor r in %r:\n    print(json.dumps(r), flush=True)\nsys.exit(%d)" % (list(rows), code)
    return [sys.executable, "-c", script]


async def test_reads_come_through_until_the_helper_ends():
    reader = ScreenReader(command=fake({"type": "window", "id": 7, "app": "Safari", "title": "x"}, READ))
    kinds = [row["type"] async for row in reader.reads()]
    assert kinds == ["window", "read"]


async def test_error_row_ends_the_stream():
    reader = ScreenReader(command=fake({"type": "error", "code": 4, "message": "permission"}, READ))
    assert [row["type"] async for row in reader.reads()] == ["error"]


async def test_list_windows_and_errors():
    rows = [{"type": "window", "id": 1, "app": "Safari", "title": "CoderPad"}, {"type": "window", "id": 2, "app": "Code", "title": "x"}]
    assert [w["id"] for w in await list_windows(command=fake(*rows))] == [1, 2]
    with pytest.raises(ScreenHelperError):
        await list_windows(command=fake({"type": "error", "code": 4, "message": "permission"}, code=4))
    with pytest.raises(ScreenHelperError):
        await list_windows(helper="/nonexistent/secondchair-screen")


def test_watch_endpoints(monkeypatch):
    async def windows(*a, **k):
        return [{"type": "window", "id": 7, "app": "Safari", "title": "Excalidraw Whiteboard"},
                {"type": "window", "id": 8, "app": "Terminal", "title": "zsh"}]

    class OneRead(ScreenReader):
        def __init__(self, **kwargs):
            super().__init__(command=fake({"type": "window", "id": 7, "app": "Safari", "title": "Excalidraw Whiteboard"}, READ))

    monkeypatch.setattr(server_module, "list_windows", windows)
    monkeypatch.setattr(server_module, "ScreenReader", OneRead)
    app = server_module.create_app(server_module.Config(), pipeline_factory=factory)
    with TestClient(app) as client:
        assert client.post("/api/screen/watch").status_code == 409                     # no consent
        client.post("/api/consent", json={"accepted": True})
        listed = client.get("/api/screen/windows").json()
        assert [(w["id"], w["tool"]) for w in listed["windows"]] == [(7, "Excalidraw"), (8, "")]
        assert client.post("/api/screen/watch", json={"window_id": 99}).status_code == 404
        assert client.post("/api/screen/read-now").status_code == 409                  # nothing watched
        assert client.post("/api/screen/watch").json() == {"started": True, "window_id": 7}   # one tool window: picked
        assert client.post("/api/screen/watch/stop").json() == {"ok": True}
