"""The call plan: names and technical flag from loose text, manual calls with interviewers, the pipeline source's extra
fields and the outcome written back. Works the same with and without a pipeline system."""
import json
import time
import urllib.error
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from secondchair import callplan, pipelinesys, sessions
from secondchair.answer.kbindex import KnowledgeBase
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.pipeline import Pipeline
from secondchair.server import Config, create_app, vocab_for_now
from secondchair.stt.base import ScriptedSTT
from tests.unit.test_pipelinesys import ID, TOKEN, FakeHTTP, StubProvider, app_for, row, system


def test_names_come_out_of_a_loose_list():
    assert callplan.names_from("Mary-Ann Muster (People Manager) and Thomas") == ["Mary-Ann Muster", "Thomas"]
    assert callplan.names_from("Anna Rossi, Marco Bianchi; Eva Meier & Jan") == ["Anna Rossi", "Marco Bianchi", "Eva Meier", "Jan"]
    assert callplan.names_from("Anna und Berta") == ["Anna", "Berta"]
    assert callplan.names_from("Anna, Anna") == ["Anna"]
    assert callplan.names_from(None) == [] and callplan.names_from("  ") == []
    assert len(callplan.names_from(", ".join(f"Person{i}" for i in range(40)))) == callplan.MAX_NAMES


def test_company_term_drops_the_contact_in_brackets():
    assert callplan.company_term("Acme People (Mary-Ann Muster)") == "Acme People"
    assert callplan.company_term(None) is None and callplan.company_term("()") is None


def test_vocabulary_keeps_each_term_once_in_order():
    assert callplan.vocabulary(["Anna", "Kubernetes"], "kubernetes", None, ["Hetzner"]) == ["Anna", "Kubernetes", "Hetzner"]


@pytest.mark.parametrize("kind,prep,expected", [
    ("technical", "TECHNICAL", True),
    ("technical", "Not technical, HR only", False),
    ("video", "NOT technical. Topic: conditions", False),
    ("video", "Nicht technisch, Gehalt", False),
    ("video", "Intro with the team", None),
    (None, None, None),
])
def test_technical_flag(kind, prep, expected):
    assert callplan.technical_from(kind, prep) is expected


def test_pipeline_event_carries_interviewers_vocabulary_and_technical_flag():
    soon = datetime.now() + timedelta(days=1)
    source = {**row(soon), "interviewers": "Mary-Ann Muster (People Manager) and Thomas", "kind": "video",
              "prep": "NOT technical. Topic: options for Switzerland",
              "item": {"id": "itm_1", "title": "Acme: OpenStack Engineer", "company": "Acme People (Mary-Ann Muster)"}}
    event = pipelinesys.to_event(source)
    assert event["interviewers"] == ["Mary-Ann Muster", "Thomas"]
    assert event["vocabulary"] == ["Mary-Ann Muster", "Thomas", "Acme People"]
    assert event["technical"] is False and event["suggested_mode"] == "interview"


def test_outcome_and_next_step_are_written_and_a_decided_call_is_done():
    sys_, http = system([row(datetime.now())])
    sys_.write_assessment(ID, "ok", "", outcome="next_round", next_step=" Talk to the hiring manager ")
    assert json.loads(http.requests[-1][3]) == {"went_well": "ok", "went_wrong": "", "feedback_source": "self-assessment",
                                                "outcome": "next_round", "status": "done", "next_step": "Talk to the hiring manager"}
    sys_.write_assessment(ID, "", "", outcome="pending")
    assert "status" not in json.loads(http.requests[-1][3])             # still waiting: the call is not marked done
    with pytest.raises(ValueError):
        sys_.write_assessment(ID, "", "", outcome="hired")


def test_a_manual_call_with_interviewers_feeds_the_speech_model_without_any_pipeline(tmp_path, monkeypatch):
    monkeypatch.delenv(pipelinesys.URL_ENV, raising=False)
    monkeypatch.delenv(pipelinesys.TOKEN_ENV, raising=False)
    start = (datetime.now() + timedelta(minutes=5)).isoformat(timespec="minutes")
    with TestClient(app_for(tmp_path, tmp_path / "none")) as client:
        made = client.post("/api/calls", json={"title": "Call with Acme", "start": start, "language": "de",
                                               "interviewers": "Eva Meier (CTO) and Jan", "vocabulary": ["Hetzner"],
                                               "technical": False}).json()
        assert made["vocabulary"] == ["Hetzner", "Eva Meier", "Jan"]
        event = client.get("/api/upcoming").json()["events"][0]
        assert event["source"] == "manual" and event["interviewers"] == ["Eva Meier", "Jan"]
        assert event["technical"] is False and event["language"] == "de"
        assert event["room"] == {"names": ["Eva Meier", "Jan"], "count": 2, "source": "interviewers"}    # the roster box on the call page
        assert client.post("/api/calls", json={"title": "x", "start": start, "technical": "maybe"}).status_code == 422


def test_the_vocabulary_of_a_pipeline_call_reaches_the_speech_model(tmp_path, monkeypatch):
    soon = datetime.now() + timedelta(minutes=5)
    source = {**row(soon, id="int_aaaaaaaaaaaaaaaa"), "interviewers": "Eva Meier and Jan",
              "item": {"id": "itm_1", "title": "Acme: SRE", "company": "Acme"}}
    sys_, _ = system([source])
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    config = Config(settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"),
                    interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"))
    with TestClient(create_app(config)) as client:
        events = client.get("/api/upcoming").json()["events"]
    assert events[0]["vocabulary"] == ["Eva Meier", "Jan", "Acme"]
    assert vocab_for_now(events, datetime.now()) == "Eva Meier, Jan, Acme"


def test_a_debrief_with_an_outcome_goes_to_the_linked_interview(tmp_path, monkeypatch):
    sys_, http = system([row(datetime(2026, 10, 27, 15, 15).astimezone(), status="scheduled")])
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    name = "/api/sessions/interview/2026-10-27_15-16-06"
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        client.put(name + "/interview", json={"interview_id": ID})
        assert client.post(name + "/debrief", json={"went_well": "x", "outcome": "hired"}).status_code == 422
        saved = client.post(name + "/debrief", json={"went_well": "x", "outcome": "rejected", "next_step": "none"}).json()
        assert saved["linked"]["outcome"] == "rejected"
    sent = json.loads([r for r in http.requests if r[0] == "PATCH"][-1][3])
    assert sent["outcome"] == "rejected" and sent["status"] == "done" and sent["next_step"] == "none"
    assert TOKEN not in json.dumps(sent)


class PostingHTTP(FakeHTTP):
    """The fake pipeline that also takes the timeline entry."""

    def __call__(self, request, timeout=0):
        if request.method != "POST":
            return super().__call__(request, timeout)
        self.requests.append((request.method, request.full_url, request.headers, request.data))

        class Reply:
            def read(self):
                return b"{}"

        return Reply()


def test_a_session_started_from_a_call_adds_only_its_numbers_to_the_process(tmp_path, monkeypatch):
    http = PostingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}])
    sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http)
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    (tmp_path / "i").mkdir()
    log = tmp_path / "i" / "2026-10-28_09-58-00.jsonl"

    def factory(hub):
        return Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                        kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub, log_path=log)

    app = create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"),
                            pipeline_dir=str(tmp_path)), pipeline_factory=factory)
    with TestClient(app) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.post("/api/start", json={"interview_id": "itm_1"}).status_code == 422       # not an interview id
        assert client.post("/api/start", json={"interview_id": ID}).status_code == 200
        log.write_text("".join(json.dumps({"type": "answer", "id": i, "question": "SECRET QUESTION", "source": src,
                                           "at": f"2026-10-28T09:5{i}:00", "answer": {"headline": "SECRET ANSWER"},
                                           "timings": {"headline_shown": 1000}}) + "\n"
                               for i, src in ((1, "live"), (2, "prepared"))))
        client.post("/api/stop")
        client.post("/api/stop")                                                                  # a second stop adds nothing
    posts = [r for r in http.requests if r[0] == "POST"]
    assert len(posts) == 1 and posts[0][1].endswith("/api/v1/items/itm_c1b1b8d6525cf6b3/events")
    body = json.loads(posts[0][3])
    assert body["type"] == "interview" and "2 answers (1 live, 1 prepared)" in body["detail"]
    assert "SECRET" not in posts[0][3].decode() and TOKEN not in posts[0][3].decode()
    assert sessions.load_links(tmp_path / "session_links.json") == {"interview/2026-10-28_09-58-00": ID}


def test_a_session_without_a_pipeline_call_reports_nothing(tmp_path, monkeypatch):
    http = PostingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}])
    sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http)
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    log = tmp_path / "i" / "2026-10-28_10-58-00.jsonl"
    (tmp_path / "i").mkdir()
    log.write_text(json.dumps({"type": "answer", "id": 1, "question": "Q", "source": "live", "at": "2026-10-28T10:58:00",
                               "answer": {"headline": "H"}, "timings": {}}) + "\n")

    def factory(hub):
        return Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                        kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub, log_path=log)

    app = create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"),
                            pipeline_dir=str(tmp_path)), pipeline_factory=factory)
    with TestClient(app) as client:
        client.post("/api/consent", json={"accepted": True})
        client.post("/api/start", json={})
        client.post("/api/stop")
    assert [r for r in http.requests if r[0] == "POST"] == []


# ------------------------------------------------------------------ transcript upload (server)

class UploadingHTTP(PostingHTTP):
    """Like PostingHTTP, and a PUT answers the next status of `statuses` (200 once they run out)."""

    def __init__(self, rows, statuses=()):
        super().__init__(rows)
        self.statuses = list(statuses)

    def __call__(self, request, timeout=0):
        if request.method != "PUT":
            return super().__call__(request, timeout)
        self.requests.append((request.method, request.full_url, request.headers, request.data))
        code = self.statuses.pop(0) if self.statuses else 200
        if code != 200:
            raise urllib.error.HTTPError(request.full_url, code, "x", {}, None)

        class Reply:
            def read(self):
                return b"{}"

        return Reply()


def run_upload_session(tmp_path, monkeypatch, http, *, setting, interview=True, expect=True):
    sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http)
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    monkeypatch.setattr("secondchair.server.UPLOAD_RETRY_S", (0, 0, 0))
    (tmp_path / "i").mkdir(exist_ok=True)
    (tmp_path / "t").mkdir(exist_ok=True)
    log, whole = tmp_path / "i" / "2026-10-28_09-58-00.jsonl", tmp_path / "t" / "2026-10-28_09-58-00.jsonl"
    whole.write_text(json.dumps({"at": "2026-10-28T09:58:05", "start_ms": 0, "end_ms": 4000, "language": "en", "text": "HEARD TEXT"}) + "\n")

    def factory(hub):
        # about a second of audio at real speed: the run must outlast the Start that links it to its call, as a real call does
        return Pipeline(source=FileSource(bytes(32000), realtime=True), endpointer=Endpointer(), stt=ScriptedSTT([]),
                        gate=QuestionGate(), kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub,
                        log_path=log, capture_path=whole)

    app = create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                            interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"),
                            pipeline_dir=str(tmp_path)), pipeline_factory=factory)
    with TestClient(app) as client:
        client.post("/api/settings", json={"upload_transcripts": setting})
        client.post("/api/consent", json={"accepted": True})
        client.post("/api/start", json={"interview_id": ID} if interview else {})
        deadline = time.monotonic() + (5 if expect else 0.5)
        while time.monotonic() < deadline:
            upload = client.get("/api/state").json()["transcript_upload"]
            if upload and upload["state"] in ("sent", "failed"):
                break
            time.sleep(0.05)
        time.sleep(0.2)
        return [r for r in http.requests if r[0] == "PUT"], client.get("/api/state").json()["transcript_upload"], whole


def test_a_linked_call_uploads_its_whole_transcript_when_it_ends(tmp_path, monkeypatch):
    http = UploadingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}])
    puts, upload, whole = run_upload_session(tmp_path, monkeypatch, http, setting=True)
    assert len(puts) == 1 and puts[0][1].endswith(f"/api/v1/interviews/{ID}/transcript")
    assert json.loads(puts[0][3]) == {"text": "[0:00] HEARD TEXT", "language": "en"} and b"stt_ms" not in puts[0][3]
    assert upload == {"name": "2026-10-28_09-58-00.jsonl", "state": "sent", "detail": ""} and whole.exists()


def test_nothing_is_uploaded_with_the_setting_off_or_without_a_linked_call(tmp_path, monkeypatch):
    http = UploadingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}])
    off, no_call = tmp_path / "off", tmp_path / "nocall"
    off.mkdir()
    no_call.mkdir()
    puts, upload, _ = run_upload_session(off, monkeypatch, http, setting=False, expect=False)
    assert puts == [] and upload is None
    puts, upload, _ = run_upload_session(no_call, monkeypatch, http, setting=True, interview=False, expect=False)
    assert puts == [] and upload is None


def test_an_upload_that_fails_for_a_while_is_tried_again_and_a_refusal_is_not(tmp_path, monkeypatch):
    flaky = tmp_path / "flaky"
    flaky.mkdir()
    http = UploadingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}], statuses=[503, 503, 200])
    puts, upload, _ = run_upload_session(flaky, monkeypatch, http, setting=True)
    assert len(puts) == 3 and upload["state"] == "sent"

    refused = tmp_path / "refused"
    refused.mkdir()
    http = UploadingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}], statuses=[404])
    puts, upload, whole = run_upload_session(refused, monkeypatch, http, setting=True)
    assert len(puts) == 1 and upload["state"] == "failed" and "404" in upload["detail"] and whole.exists()


def test_a_call_stopped_and_started_again_uploads_all_its_sessions_in_one_text(tmp_path, monkeypatch):
    (tmp_path / "t").mkdir()
    earlier = tmp_path / "t" / "2026-10-28_09-00-00.jsonl"
    earlier.write_text(json.dumps({"start_ms": 1000, "language": "en", "text": "FIRST HALF"}) + "\n")
    sessions.set_link(tmp_path / "session_links.json", "transcript", earlier.stem, ID)
    http = UploadingHTTP([{**row(datetime.now()), "item_id": "itm_c1b1b8d6525cf6b3"}])
    puts, upload, _ = run_upload_session(tmp_path, monkeypatch, http, setting=True)
    text = json.loads(puts[0][3])["text"]
    assert upload["state"] == "sent" and text.index("FIRST HALF") < text.index("HEARD TEXT") and text.count("## Session") == 2


def test_the_room_comes_from_the_invite_names_without_the_user():
    event = {"attendee_names": ["Alice Example", "Bruno Sample", "alice example", "Carla Demo"], "interviewers": ["Dario Test"]}
    assert callplan.room_from(event, "Carla Demo") == {"names": ["Alice Example", "Bruno Sample"], "count": 2, "source": "calendar"}


def test_the_room_falls_back_to_the_interviewers():
    event = {"attendee_names": [], "interviewers": ["Bruno Sample", "Dario Test"]}
    assert callplan.room_from(event, None) == {"names": ["Bruno Sample", "Dario Test"], "count": 2, "source": "interviewers"}
    assert callplan.room_from({}, "Me") == {"names": [], "count": 0, "source": None}


def test_a_big_invite_fills_nothing_but_says_how_many_were_invited():
    names = [f"Person {i}" for i in range(callplan.PREFILL_MAX + 1)]
    assert callplan.room_from({"attendee_names": names}, None) == {"names": [], "count": 9, "source": "calendar"}
    assert len(callplan.room_from({"attendee_names": names[:-1]}, None)["names"]) == callplan.PREFILL_MAX
