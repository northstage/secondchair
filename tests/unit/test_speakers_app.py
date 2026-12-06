"""Speaker labels in the running app: the pipeline's pass at Stop, the settings, the voice profile endpoints and
renaming a speaker in Past sessions. A fake embedder stands in for the speaker model, a fake recorder for the
microphone; nothing is downloaded."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import secondchair.speakers as speakers_pkg  # noqa: E402
from secondchair.answer.kbindex import KnowledgeBase  # noqa: E402
from secondchair.audio.source import FileSource  # noqa: E402
from secondchair.audio.vad import Endpointer  # noqa: E402
from secondchair.gate import QuestionGate  # noqa: E402
from secondchair.hub import Hub  # noqa: E402
from secondchair.pipeline import Pipeline, _speakers_for  # noqa: E402
from secondchair.server import Config, create_app  # noqa: E402
from secondchair.speakers import diarize, voiceprint  # noqa: E402
from secondchair.speakers.speakerpass import SpeakerPass  # noqa: E402
from secondchair.stt.base import ScriptedSTT  # noqa: E402
from tests.unit.test_speakers import FakeEmbedder, level_pcm  # noqa: E402

NAME = "2026-11-02_10-00-00"


def meeting_pcm(levels: list[int]) -> bytes:
    """Three seconds per line at the voice's level, one second of silence between lines (the endpointer cuts there)."""
    return b"".join(level_pcm(level, 3000) + bytes(16000 * 2) for level in levels)


async def test_the_pipeline_labels_the_transcript_at_stop(tmp_path):
    hub = Hub()
    levels = [1, 2, 3, 1, 2]
    voice = tmp_path / "voiceprint.json"
    from secondchair.speakers.speakerpass import enroll
    voiceprint.save(voice, [float(x) for x in enroll(level_pcm(1, 12000), FakeEmbedder())], FakeEmbedder.name, 12)
    pipe = Pipeline(source=FileSource(meeting_pcm(levels)), endpointer=Endpointer(max_ms=30_000),
                    stt=ScriptedSTT([f"Line {i}." for i in range(len(levels))]), gate=QuestionGate(), kb=KnowledgeBase(),
                    provider=None, language="en", hub=hub, transcript_path=tmp_path / f"{NAME}.jsonl",
                    speakers=SpeakerPass(["Alice Example", "Bruno Sample", "Carla Demo"], FakeEmbedder, voice))
    await pipe.run()
    await pipe.speakers_done()
    rows = [json.loads(line) for line in pipe.transcript_path.read_text(encoding="utf-8").splitlines()]
    assert [r["speaker"] for r in rows] == ["Alice Example", "Speaker 2", "Speaker 3", "Alice Example", "Speaker 2"]
    states = [e["state"] for e in hub.snapshot() if e["type"] == "speakers"]
    assert states == ["working", "done"]


async def test_a_failing_speaker_model_leaves_the_transcript_as_it_was(tmp_path):
    class Broken:
        name = "broken"

        def embed(self, batch):
            raise RuntimeError("model missing")

    hub = Hub()
    pipe = Pipeline(source=FileSource(meeting_pcm([1, 2])), endpointer=Endpointer(max_ms=30_000),
                    stt=ScriptedSTT(["One.", "Two."]), gate=QuestionGate(), kb=KnowledgeBase(), provider=None,
                    language="en", hub=hub, transcript_path=tmp_path / f"{NAME}.jsonl",
                    speakers=SpeakerPass(["Me", "Bruno Sample"], Broken, None))
    await pipe.run()
    await pipe.speakers_done()
    rows = [json.loads(line) for line in pipe.transcript_path.read_text(encoding="utf-8").splitlines()]
    assert [r["text"] for r in rows] == ["One.", "Two."] and "speaker" not in rows[0]
    assert [e.get("detail") for e in hub.snapshot() if e["type"] == "speakers"][-1] == "RuntimeError"


def test_speaker_labels_are_off_unless_chosen_for_a_room_meeting(monkeypatch):
    class C:
        speaker_labels, source, roster, self_name, voice_path = True, "mic", ["Bruno Sample"], "Alice Example", None

    monkeypatch.setattr(speakers_pkg, "available", lambda: None)
    built = _speakers_for(C)
    assert built is not None and built.roster == ["Alice Example", "Bruno Sample"]
    C.source = "tap"
    assert _speakers_for(C) is None
    C.source, C.speaker_labels = "mic", False
    assert _speakers_for(C) is None
    C.speaker_labels = True
    monkeypatch.setattr(speakers_pkg, "available", lambda: "extra missing")
    assert _speakers_for(C) is None


def make_app(tmp_path, recorder=None):
    return create_app(Config(settings_path=str(tmp_path / "settings.json"), transcript_dir=str(tmp_path / "t"),
                             calls_path=str(tmp_path / "calls.json"), voice_path=str(tmp_path / "voiceprint.json"),
                             voice_recorder=recorder))


def test_settings_turn_speaker_labels_on_and_set_the_name(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        assert client.get("/api/settings").json()["speaker_labels"] is False
        got = client.post("/api/settings", json={"speaker_labels": True, "my_name": "  Alice   Example "}).json()
        assert got["speaker_labels"] is True and got["my_name"] == "Alice Example"


def test_voice_enrolment_keeps_numbers_only_and_one_call_deletes_it(tmp_path, monkeypatch):
    async def recorder(seconds):
        return level_pcm(1, seconds * 1000)

    monkeypatch.setattr(speakers_pkg, "available", lambda: None)
    monkeypatch.setattr(diarize, "OnnxEmbedder", FakeEmbedder)
    with TestClient(make_app(tmp_path, recorder)) as client:
        assert client.get("/api/voice").json()["enrolled"] is False
        done = client.post("/api/voice/enroll", json={"seconds": 12}).json()
        assert done["enrolled"] is True and done["model"] == FakeEmbedder.name and done["seconds"] == 12.0
        shown = client.get("/api/voice").json()
        assert shown["enrolled"] is True and "vector" not in shown
        assert client.delete("/api/voice").json() == {"deleted": True, "enrolled": False}
        assert not (tmp_path / "voiceprint.json").exists()
        assert client.post("/api/voice/enroll", json={"seconds": 5}).status_code == 422


def test_voice_enrolment_says_when_the_extra_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(speakers_pkg, "available", lambda: "install the extra")
    with TestClient(make_app(tmp_path)) as client:
        assert client.get("/api/voice").json()["available"] is False
        res = client.post("/api/voice/enroll", json={"seconds": 10})
        assert res.status_code == 503 and "extra" in res.json()["detail"]


def test_past_session_lists_speakers_and_renames_them(tmp_path):
    folder = tmp_path / "t"
    folder.mkdir()
    rows = [{"at": "2026-11-02T10:00:01", "start_ms": 0, "end_ms": 4000, "language": "en", "text": "Let's start.", "speaker": "Alice Example"},
            {"at": "2026-11-02T10:00:05", "start_ms": 4000, "end_ms": 9000, "language": "en", "text": "The printers need a cable.", "speaker": "Speaker 2"},
            {"at": "2026-11-02T10:00:10", "start_ms": 9000, "end_ms": 10000, "language": "en", "text": "Mm.", "speaker": "unclear"}]
    (folder / f"{NAME}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (folder / f"{NAME}.speakers.json").write_text(json.dumps({"roster": ["Alice Example", "Bruno Sample"], "model": "m"}))
    with TestClient(make_app(tmp_path)) as client:
        info = client.get(f"/api/sessions/transcript/{NAME}/speakers").json()
        assert [(p["name"], p["heard"]) for p in info["speakers"]] == [("Alice Example", True), ("Speaker 2", True), ("Bruno Sample", False)]
        assert info["samples"]["Speaker 2"] == ["The printers need a cable."] and info["unclear_s"] == 1.0
        renamed = client.put(f"/api/sessions/transcript/{NAME}/speakers", json={"old": "Speaker 2", "new": "Bruno Sample"}).json()
        assert renamed["changed"] == 1 and [p["name"] for p in renamed["speakers"]] == ["Alice Example", "Bruno Sample"]
        lines = client.get(f"/api/sessions/transcript/{NAME}").json()["lines"]
        assert [line["speaker"] for line in lines] == ["Alice Example", "Bruno Sample", "unclear"]
        assert client.put(f"/api/sessions/transcript/{NAME}/speakers", json={"old": "Nobody", "new": "X"}).status_code == 400
        assert client.get("/api/sessions/transcript/../../etc/speakers").status_code == 404
        assert client.get("/api/sessions/transcript/2026-01-01_00-00-00/speakers").status_code == 404
        assert len(client.get("/api/sessions").json()) == 1       # the .speakers.json file is not a session


def test_start_takes_the_roster_for_a_room_meeting(tmp_path):
    app = create_app(Config(settings_path=str(tmp_path / "s.json"), assume_consent=True, transcript_dir=str(tmp_path / "t")),
                     pipeline_factory=lambda hub: Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]),
                                                           gate=QuestionGate(), kb=KnowledgeBase(), provider=None, language="en", hub=hub))
    with TestClient(app) as client:
        res = client.post("/api/start", json={"mode": "transcribe", "roster": ["Bruno Sample", " ", "Carla\x00Demo", "Dario Test"]})
        assert res.status_code == 200
        assert client.post("/api/start", json={"roster": ["x"] * 21}).status_code == 422
