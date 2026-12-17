"""Server with Starlette's TestClient: health, consent gating, WebSocket snapshot, manual ask.
The pipeline is built by a factory with scripted speech-to-text and a stub provider."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from secondchair.answer.kbindex import KnowledgeBase
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.pipeline import Pipeline
from secondchair.server import Config, create_app
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent

LIVE_Q = "How would you tune the swappiness of a Lustre client on a Mars rover?"


class StubProvider:
    async def stream(self, question, language, candidates, context=None):
        yield AnswerEvent("headline", "Lower swappiness, then measure.")
        yield AnswerEvent("bullet", ["**Swappiness:** set it low"])
        yield AnswerEvent("done", {"usage": {"input_tokens": 5, "output_tokens": 5}, "model": "stub",
                                   "ms": 1.0, "first_token_ms": 1.0})


def factory(hub):
    return Pipeline(
        source=FileSource(bytes(3200)),       # 100 ms of silence
        endpointer=Endpointer(),
        stt=ScriptedSTT([]),
        gate=QuestionGate(),
        kb=KnowledgeBase(),
        provider=StubProvider(),
        language="en",
        hub=hub,
    )


def loopback_app():
    return create_app(Config(), pipeline_factory=factory)


def test_healthz_and_static_dashboard():
    with TestClient(loopback_app()) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        assert health.json()["version"]

        page = client.get("/")
        assert page.status_code == 200
        assert 'data-testid="headline"' in page.text
        assert "default-src 'self'" in page.headers["content-security-policy"]

        assert client.get("/static/app.js").status_code == 200
        assert client.get("/static/style.css").status_code == 200


def test_consent_gates_start_and_ask_and_is_reported_in_state():
    with TestClient(loopback_app()) as client:
        state = client.get("/api/state").json()
        assert state["consent"] is False
        assert state["listening"] is False
        assert state["language"] == "en"

        assert client.post("/api/start").status_code == 409
        assert client.post("/api/ask", json={"text": LIVE_Q}).status_code == 409

        answer = client.post("/api/consent", json={"accepted": True}).json()
        assert answer["consent"] is True
        assert answer["listening"] is False
        assert "Press Start" in answer["note"]
        assert client.get("/api/state").json()["consent"] is True


def test_a_network_bind_needs_no_token():
    app = create_app(Config(host="0.0.0.0"), pipeline_factory=factory)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/state").status_code == 200
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "snapshot"


def test_websocket_sends_snapshot_then_the_manual_answer():
    with TestClient(loopback_app()) as client:
        client.post("/api/consent", json={"accepted": True})
        with client.websocket_connect("/ws") as ws:
            snapshot = ws.receive_json()
            assert snapshot["type"] == "snapshot"
            assert snapshot["events"] == []
            assert snapshot["state"]["consent"] is True

            qid = client.post("/api/ask", json={"text": LIVE_Q}).json()["id"]
            seen = []
            for _ in range(200):
                message = ws.receive_json()
                seen.append(message)
                if message["type"] == "done":
                    break

    assert qid == 1
    assert {"type": "question", "id": 1, "text": LIVE_Q, "kind": "manual"} in seen
    headline = next(i for i, m in enumerate(seen) if m.get("part") == "headline")
    bullet = next(i for i, m in enumerate(seen) if m.get("part") == "bullet")
    assert headline < bullet
    assert seen[-1]["type"] == "done" and seen[-1]["source"] == "live"


def test_late_client_gets_recent_events_in_the_snapshot():
    with TestClient(loopback_app()) as client:
        client.post("/api/consent", json={"accepted": True})
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
            client.post("/api/ask", json={"text": LIVE_Q})
            for _ in range(200):
                if ws.receive_json()["type"] == "done":
                    break
        with client.websocket_connect("/ws") as late:
            snapshot = late.receive_json()
    assert [e["type"] for e in snapshot["events"]].count("done") == 1


def test_manual_ask_rejects_blank_and_missing_text():
    with TestClient(loopback_app()) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.post("/api/ask", json={"text": ""}).status_code == 422
        assert client.post("/api/ask", json={}).status_code == 422
        assert client.post("/api/ask", json={"text": "   "}).status_code == 400


def test_websocket_reports_bad_client_messages_as_errors():
    with TestClient(loopback_app()) as client:
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_text("not json")
            assert ws.receive_json()["type"] == "error"
            ws.send_json({"type": "bogus"})
            message = ws.receive_json()
            assert message["type"] == "error" and "bogus" in message["message"]


def test_start_stop_round_trip_returns_state():
    with TestClient(loopback_app()) as client:
        client.post("/api/consent", json={"accepted": True})
        started = client.post("/api/start")
        assert started.status_code == 200
        assert isinstance(started.json()["listening"], bool)
        stopped = client.post("/api/stop")
        assert stopped.status_code == 200
        assert isinstance(stopped.json()["listening"], bool)


def test_language_can_be_switched_while_running():
    with TestClient(loopback_app()) as client:
        assert client.get("/api/state").json()["language"] == "en"
        assert client.post("/api/language", json={"language": "it"}).json()["language"] == "it"
        assert client.get("/api/state").json()["language"] == "it"
        assert client.post("/api/language", json={"language": "fr"}).status_code == 422


def calendar_app(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    from secondchair import icalfeed
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y%m%d")
    ics = (f"BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:a\nDTSTART:{tomorrow}T121500Z\nSUMMARY:Tech Screen\n"
           "DESCRIPTION:https://meet.google.com/abc-defg-hij\nEND:VEVENT\nEND:VCALENDAR\n")
    monkeypatch.setattr(icalfeed, "fetch", lambda url, timeout=15.0: ics)
    return create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                             interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t")),
                      pipeline_factory=factory)


def test_calendar_settings_and_upcoming(tmp_path, monkeypatch):
    with TestClient(calendar_app(tmp_path, monkeypatch)) as client:
        url = "https://calendar.example.com/ical/private-xyz789/basic.ics"
        added = client.post("/api/settings/calendars", json={"url": url, "name": "Work"}).json()
        assert "private-xyz789" not in str(added)
        assert client.post("/api/settings/calendars", json={"url": "ftp://x/y.ics"}).status_code == 400
        found = client.get("/api/upcoming?refresh=true").json()
        assert [e["title"] for e in found["events"]] == ["Tech Screen"] and found["errors"] == []
        assert found["events"][0]["platform"] == "Google Meet" and found["events"][0]["language"] == "en"
        cal_id = added["calendars"][0]["id"]
        assert client.delete(f"/api/settings/calendars/{cal_id}").json()["calendars"] == []


def test_manual_calls_show_up_in_upcoming(tmp_path, monkeypatch):
    with TestClient(calendar_app(tmp_path, monkeypatch)) as client:
        client.post("/api/calls", json={"title": "Customer call", "start": "2999-01-01T10:00:00", "language": "de"})
        events = client.get("/api/upcoming").json()["events"]
        assert [(e["title"], e["language"], e["source"]) for e in events] == [("Customer call", "de", "manual")]


def test_start_can_switch_mode_language_and_vocabulary(tmp_path, monkeypatch):
    with TestClient(calendar_app(tmp_path, monkeypatch)) as client:
        client.post("/api/consent", json={"accepted": True})
        state = client.post("/api/start", json={"mode": "transcribe", "language": "de", "vocabulary": ["Hetzner"]}).json()
        assert state["mode"] == "transcribe" and state["language"] == "de"


def test_start_can_switch_to_the_room_microphone_and_back(tmp_path, monkeypatch):
    app = calendar_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.get("/api/state").json()["audio"] == "system"
        state = client.post("/api/start", json={"audio": "mic"}).json()
        assert state["audio"] == "mic"
        client.post("/api/stop")
        assert client.post("/api/start", json={"audio": "system"}).json()["audio"] == "system"
        client.post("/api/stop")
        assert client.post("/api/start", json={"audio": "other"}).status_code == 422


def test_sessions_api_rejects_unknown_names(tmp_path, monkeypatch):
    with TestClient(calendar_app(tmp_path, monkeypatch)) as client:
        assert client.get("/api/sessions").json() == []
        assert client.get("/api/sessions/interview/2026-01-01_00-00-00").status_code == 404


def test_steer_endpoint_validates_input():
    with TestClient(loopback_app()) as client:
        client.post("/api/consent", json={"accepted": True})
        qid = client.post("/api/ask", json={"text": LIVE_Q}).json()["id"]
        assert client.post("/api/steer", json={"id": qid, "topic": "kubernetes"}).json() == {"ok": True}
        assert client.post("/api/steer", json={"id": 99, "topic": "kubernetes"}).status_code == 400
        assert client.post("/api/steer", json={"id": qid, "topic": "<script>"}).status_code == 400
        assert client.post("/api/steer", json={"id": qid}).status_code == 422


def test_new_topic_and_detach_endpoints_validate_input():
    with TestClient(loopback_app()) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.post("/api/new-topic").json() == {"ok": True}
        qid = client.post("/api/ask", json={"text": LIVE_Q}).json()["id"]
        assert client.post("/api/detach", json={"id": qid}).status_code == 400    # not a follow-up
        assert client.post("/api/detach", json={}).status_code == 422


def test_screen_endpoint_needs_consent_and_answers_what_is_new():
    with TestClient(loopback_app()) as client:
        body = {"text": "Given an array of integers, return the indices of two numbers that add up to target.",
                "window_title": "CoderPad"}
        assert client.post("/api/screen", json=body).status_code == 409
        client.post("/api/consent", json={"accepted": True})
        first = client.post("/api/screen", json=body).json()
        assert first["changed"] == ["problem"] and first["id"] == 1
        assert client.post("/api/screen", json=body).json() == {"changed": [], "id": None}
        assert client.post("/api/screen/clear").json() == {"ok": True}
        assert client.post("/api/screen", json={"text": "x" * 20001}).status_code == 422


def test_rename_session_through_the_api(tmp_path, monkeypatch):
    interviews = tmp_path / "i"
    interviews.mkdir()
    (interviews / "2026-10-27_11-56-30.jsonl").write_text('{"type": "answer", "id": 1, "question": "Q", "answer": {}}\n')
    app = create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                            interview_log_dir=str(interviews), transcript_dir=str(tmp_path / "t")), pipeline_factory=factory)
    url = "/api/sessions/interview/2026-10-27_11-56-30"
    with TestClient(app) as client:
        assert client.put(url + "/title", json={"title": "Marcos, networking"}).json() == {"title": "Marcos, networking"}
        assert client.get("/api/sessions").json()[0]["title"] == "Marcos, networking"
        assert client.get(url).json()["title"] == "Marcos, networking"
        assert client.put(url + "/title", json={"title": "x" * 100}).status_code == 400
        assert client.put("/api/sessions/interview/2026-01-01_00-00-00/title", json={"title": "x"}).status_code == 404
        assert client.put("/api/sessions/interview/not-a-name/title", json={"title": "x"}).status_code == 404
        assert client.put(url + "/title", json={"title": ""}).json() == {"title": ""}
        assert client.get(url).json()["title"] == ""


def test_the_page_and_its_scripts_are_never_served_from_the_browser_cache(tmp_path):
    app = create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t")), pipeline_factory=factory)
    with TestClient(app) as client:
        for url in ("/", "/static/app.js", "/static/style.css"):
            response = client.get(url)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-cache", url


def test_the_running_version_is_shown_and_matches_the_package():
    import tomllib
    from pathlib import Path

    from secondchair import __version__
    from secondchair.buildinfo import build_info

    assert tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text())["project"]["version"] == __version__
    info = build_info()
    assert info["version"] == __version__ and info["label"] == f"{__version__}+{info['commit']}"
    with TestClient(loopback_app()) as client:
        assert client.get("/healthz").json()["label"] == info["label"]
        assert client.get("/api/version").json() == info
        assert client.get("/api/state").json()["build"] == info
        assert 'data-testid="build"' in client.get("/").text


def test_purpose_defaults_to_live_and_training_needs_the_subscription(tmp_path, monkeypatch):
    with TestClient(calendar_app(tmp_path, monkeypatch)) as client:
        assert client.get("/api/state").json()["purpose"] == "live"
        refused = client.post("/api/purpose", json={"purpose": "training"})
        assert refused.status_code == 409 and "subscription" in refused.json()["detail"]
        assert client.post("/api/purpose", json={"purpose": "party"}).status_code == 422


def test_purpose_switches_with_the_subscription_provider(tmp_path):
    app = create_app(Config(provider="claude-cli", settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t")),
                     pipeline_factory=factory)
    with TestClient(app) as client:
        assert client.post("/api/purpose", json={"purpose": "training"}).json()["purpose"] == "training"
        assert client.post("/api/purpose", json={"purpose": "live"}).json()["purpose"] == "live"


def test_screenshots_are_off_by_default_and_chosen_per_call(tmp_path):
    app = create_app(Config(assume_consent=True, settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t")), pipeline_factory=factory)
    with TestClient(app) as client:
        assert client.get("/api/state").json()["screenshots"] is False
        assert client.post("/api/start", json={"screenshots": True, "planned_minutes": 30}).json()["screenshots"] is True
        client.post("/api/stop")
        assert client.post("/api/start", json={"screenshots": False}).json()["screenshots"] is False
        assert client.post("/api/start", json={"planned_minutes": 2}).status_code == 422


def test_a_session_started_from_a_pipeline_call_is_linked_at_once(tmp_path):
    from secondchair import sessions as session_store
    app = create_app(Config(assume_consent=True, settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t")), pipeline_factory=_logged_factory(tmp_path))
    links = tmp_path / "session_links.json"
    call = "int_15df3960141122fb"
    with TestClient(app) as client:
        state = client.post("/api/start", json={"interview_id": call, "interview_title": "Acme intro"}).json()
        assert state["interview"] == {"id": call, "title": "Acme intro"}
        assert session_store.load_links(links) == {"interview/2026-10-29_14-30-00": call, "transcript/2026-10-29_14-30-00": call}
        client.post("/api/stop")
        assert client.post("/api/start").json()["interview"]["id"] == call          # a bare Start stays on the same call
        assert client.post("/api/start", json={"interview_id": None}).json()["interview"] is None   # the call page names no call
        listed = {(i["kind"], i["name"]): i["interview_id"] for i in client.get("/api/sessions").json()}
        assert all(v in (call, None) for v in listed.values())


def test_starting_another_call_empties_the_live_page(tmp_path):
    app = create_app(Config(assume_consent=True, settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t")), pipeline_factory=_logged_factory(tmp_path))
    with TestClient(app) as client:
        client.post("/api/start", json={"interview_id": "int_15df3960141122fb", "interview_title": "A"})
        app.state.hub.publish({"type": "transcript", "text": "old line"})
        client.post("/api/stop")
        client.post("/api/start", json={"interview_id": "int_15df3960141122fb", "interview_title": "A"})
        assert any(e.get("text") == "old line" for e in app.state.hub.snapshot())      # the same call continues
        client.post("/api/stop")
        client.post("/api/start", json={"interview_id": "int_26e0a071252233ac", "interview_title": "B"})
        assert not any(e.get("text") == "old line" for e in app.state.hub.snapshot())  # another call starts empty


def _logged_factory(tmp_path):
    def make(hub):
        folder = tmp_path / "i"
        folder.mkdir(exist_ok=True)
        (tmp_path / "t").mkdir(exist_ok=True)
        return Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                        kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub,
                        log_path=folder / "2026-10-29_14-30-00.jsonl", capture_path=tmp_path / "t" / "2026-10-29_14-30-00.jsonl")
    return make


def test_stop_answers_with_the_state_after_the_stop():
    """The page takes `listening` from this answer; "true" here left it showing Listening for a session that had stopped."""
    from secondchair.audio.source import FileSource

    def long_run(hub):
        return Pipeline(source=FileSource(bytes(32000 * 30), realtime=True), endpointer=Endpointer(), stt=ScriptedSTT([]),
                        gate=QuestionGate(), kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub)

    app = create_app(Config(assume_consent=True), pipeline_factory=long_run)
    with TestClient(app) as client:
        assert client.post("/api/start").json()["listening"] is True
        assert client.post("/api/stop").json()["listening"] is False
        assert client.get("/api/state").json()["listening"] is False
        assert client.post("/api/start").json()["listening"] is True      # and it starts again
        assert client.post("/api/stop").json()["listening"] is False
