"""The optional pipeline system: off unless defined, token handling, shaping, and the server endpoints with a fake."""
import json
import os
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from secondchair import pipelinesys, sessions
from secondchair.answer.kbindex import KnowledgeBase
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.pipeline import Pipeline
from secondchair.server import Config, create_app
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent

TOKEN = "tok-secret-123"
ID = "int_9fbb3dfe48505886"


def iso(dt):
    return dt.astimezone().astimezone(__import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def row(start, status="scheduled", id=ID, url="https://meet.google.com/abc-defg-hij"):
    return {"id": id, "round": 2, "kind": "technical", "starts_at": iso(start), "ends_at": iso(start + timedelta(hours=1)),
            "meeting_url": url, "interviewers": "A, B", "prep": "TECHNICAL", "status": status, "outcome": "pending",
            "went_well": None, "went_wrong": None, "item": {"id": "itm_1", "title": "Acme: SRE"}}


class FakeHTTP:
    """Stands in for urlopen: records requests and answers by path."""

    def __init__(self, rows):
        self.rows, self.requests = rows, []
        self.shared: dict[str, dict] = {}       # the shared calls list, by id
        self.down = False                       # True: every request fails like an unreachable pipeline

    def __call__(self, request, timeout=0):
        self.requests.append((request.method, request.full_url, request.headers, request.data))
        if self.down:
            raise __import__("urllib.error").error.URLError("down")

        class Reply:
            def __init__(self, payload):
                self.payload = payload

            def read(self):
                return json.dumps(self.payload).encode()

        if "/calls" in request.full_url:
            call_id = request.full_url.split("/calls/")[1] if "/calls/" in request.full_url else None
            if request.method == "PUT":
                self.shared[call_id] = {"id": call_id, **json.loads(request.data)}
            elif request.method == "DELETE":
                self.shared.pop(call_id, None)
            return type("R", (), {"read": lambda _s: json.dumps({"calls": list(self.shared.values())}).encode()})()
        if request.full_url.endswith("/processes"):
            return Reply({"processes": [{"id": "itm_aaaaaaaa", "state": "call_scheduled",
                                         "step": {"no": 2, "total": 4, "label": "Hiring manager"}}]})
        if "/interviews?" in request.full_url:
            return Reply({"count": len(self.rows), "interviews": self.rows})
        found = next(r for r in self.rows if request.full_url.endswith("/" + r["id"]))
        return Reply({**found, **json.loads(request.data)} if request.method == "PATCH" else found)


def system(rows):
    http = FakeHTTP(rows)
    return pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http), http


def test_nothing_is_defined_by_default(tmp_path):
    assert pipelinesys.load(tmp_path, env={}) is None
    (tmp_path / "pipeline.json").write_text(json.dumps({"url": "https://pipeline.example.com"}))
    assert pipelinesys.load(tmp_path, env={}) is None                       # a URL without a token is not enough


def test_defined_from_files_or_environment(tmp_path):
    (tmp_path / "pipeline.json").write_text(json.dumps({"url": "https://pipeline.example.com/"}))
    token = tmp_path / "pipeline_token"
    token.write_text(TOKEN + "\n")
    token.chmod(0o644)
    assert pipelinesys.load(tmp_path, env={}) is None                       # readable by others: not used
    token.chmod(0o600)
    found = pipelinesys.load(tmp_path, env={})
    assert found is not None and found.url == "https://pipeline.example.com" and TOKEN not in repr(found)
    env = {pipelinesys.URL_ENV: "http://127.0.0.1:9000", pipelinesys.TOKEN_ENV: "x"}
    assert pipelinesys.load(tmp_path / "none", env=env).url == "http://127.0.0.1:9000"
    assert pipelinesys.load(tmp_path / "none", env={**env, pipelinesys.URL_ENV: "http://example.com"}) is None   # http only for localhost


def test_only_the_assessment_is_written_and_the_id_is_checked():
    sys_, http = system([row(datetime.now())])
    sys_.write_assessment(ID, " fine ", "hard network part")
    method, url, headers, data = http.requests[-1]
    assert method == "PATCH" and url.endswith(f"/api/v1/interviews/{ID}") and headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(data) == {"went_well": "fine", "went_wrong": "hard network part", "feedback_source": "self-assessment"}
    for bad in ("itm_1", "../x", ""):
        with pytest.raises(ValueError):
            sys_.write_assessment(bad, "", "")


def test_event_shape_and_done_interviews_are_not_upcoming():
    soon = datetime.now() + timedelta(days=1)
    event = pipelinesys.to_event(row(soon))
    assert event["source"] == "pipeline" and event["platform"] == "Google Meet" and event["suggested_mode"] == "interview"
    assert event["title"] == "Acme: SRE" and event["start"] == soon.replace(second=0, microsecond=0).isoformat(timespec="minutes")
    assert pipelinesys.to_event(row(soon, status="done")) is None


def test_candidates_for_a_session_cover_a_late_start_and_an_overrun():
    start = datetime.now().replace(microsecond=0)
    r = row(start)
    assert pipelinesys.candidates([r], start + timedelta(minutes=5))
    assert pipelinesys.candidates([r], start - timedelta(minutes=20))
    assert pipelinesys.candidates([r], start + timedelta(minutes=140))        # ran over by an hour
    assert not pipelinesys.candidates([r], start + timedelta(hours=4))


def test_session_facts_count_clarifications_and_slow_answers():
    detail = {"answers": [
        {"at": "2026-10-27T15:00:00", "source": "live", "answer": {"headline": "Before I answer, which two things are you comparing?"}, "timings": {"headline_shown": 1500}},
        {"at": "2026-10-27T15:30:00", "source": "prepared", "answer": {"headline": "DHCP hands out leases."}, "timings": {"headline_shown": 200}},
        {"at": "2026-10-27T16:00:00", "source": "live", "answer": {"headline": "ARP."}, "timings": {"headline_shown": 9000}}]}
    assert sessions.facts(detail) == {"answers": 3, "live": 2, "prepared": 1, "clarifications": 1, "slow": 1, "minutes": 60}


def test_session_links_are_validated(tmp_path):
    path = tmp_path / "links.json"
    sessions.set_link(path, "interview", "2026-10-27_15-16-06", ID)
    assert sessions.load_links(path) == {"interview/2026-10-27_15-16-06": ID}
    sessions.set_link(path, "interview", "2026-10-27_15-16-06", None)
    assert sessions.load_links(path) == {}
    for bad in (("interview", "../x", ID), ("interview", "2026-10-27_15-16-06", "itm_1"), ("other", "2026-10-27_15-16-06", ID)):
        with pytest.raises(ValueError):
            sessions.set_link(path, *bad)


# ------------------------------------------------------------------ server

class StubProvider:
    async def stream(self, question, language, candidates, context=None):
        yield AnswerEvent("headline", "x")
        yield AnswerEvent("done", {"usage": {}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


def factory(hub):
    return Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                    kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub)


def app_for(tmp_path, pipeline_dir):
    interviews = tmp_path / "i"
    interviews.mkdir(exist_ok=True)
    (interviews / "2026-10-27_15-16-06.jsonl").write_text(
        json.dumps({"type": "answer", "id": 1, "question": "Q", "source": "live", "at": "2026-10-27T15:16:26",
                    "answer": {"headline": "H"}, "timings": {"headline_shown": 1000}}) + "\n")
    return create_app(Config(settings_path=str(tmp_path / "settings.json"), calls_path=str(tmp_path / "calls.json"),
                             interview_log_dir=str(interviews), transcript_dir=str(tmp_path / "t"),
                             pipeline_dir=str(pipeline_dir)), pipeline_factory=factory)


def test_without_a_pipeline_system_nothing_is_offered_and_nothing_is_called(tmp_path, monkeypatch):
    monkeypatch.delenv(pipelinesys.URL_ENV, raising=False)
    monkeypatch.delenv(pipelinesys.TOKEN_ENV, raising=False)
    calls = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: calls.append(a))
    with TestClient(app_for(tmp_path, tmp_path / "empty")) as client:
        assert client.get("/api/pipeline").json() == {"configured": False, "url": None}
        assert client.get("/api/upcoming").json()["events"] == []
        name = "/api/sessions/interview/2026-10-27_15-16-06"
        assert client.get(name + "/interview").status_code == 404
        assert client.put(name + "/interview", json={"interview_id": ID}).status_code == 404
        assert client.post(name + "/debrief", json={"went_well": "x"}).status_code == 404
    assert calls == []


def test_with_a_pipeline_system_interviews_join_the_upcoming_list_and_sessions_link_and_debrief(tmp_path, monkeypatch):
    soon = datetime.now() + timedelta(hours=2)
    past = datetime(2026, 10, 27, 15, 15).astimezone()
    rows = [row(soon, id="int_aaaaaaaaaaaaaaaa"), row(past, status="done")]
    sys_, http = system(rows)
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        assert client.get("/api/pipeline").json() == {"configured": True, "url": "https://pipeline.example.com"}
        events = client.get("/api/upcoming").json()["events"]
        assert [e["source"] for e in events] == ["pipeline"] and events[0]["interview_id"] == "int_aaaaaaaaaaaaaaaa"
        name = "/api/sessions/interview/2026-10-27_15-16-06"
        info = client.get(name + "/interview").json()
        assert info["linked"] is None and info["facts"]["answers"] == 1
        assert [c["id"] for c in info["candidates"]] == [ID]
        assert client.put(name + "/interview", json={"interview_id": "itm_1"}).status_code == 400
        assert client.put(name + "/interview", json={"interview_id": ID}).json()["linked"]["id"] == ID
        saved = client.post(name + "/debrief", json={"went_well": "tooling", "went_wrong": "network"}).json()
        assert saved["linked"]["went_well"] == "tooling"
        patch = [r for r in http.requests if r[0] == "PATCH"][0]
        assert set(json.loads(patch[3])) == {"went_well", "went_wrong", "feedback_source"}
        assert client.put(name + "/interview", json={"interview_id": None}).json()["linked"] is None


def test_the_process_step_is_shown_with_the_call():
    soon = datetime.now() + timedelta(days=1)
    process = {"id": "itm_aaaaaaaa", "step": {"no": 2, "total": 4, "label": "Hiring manager"}}
    assert pipelinesys.to_event(row(soon), process)["process"] == "Step 2 of 4 · Hiring manager"
    assert pipelinesys.to_event(row(soon), {"id": "itm_aaaaaaaa", "step": {"label": "Offer"}})["process"] == "Offer"
    assert pipelinesys.to_event(row(soon))["process"] is None
    sys_, _ = system([])
    assert sys_.processes()["itm_aaaaaaaa"]["state"] == "call_scheduled"


def test_prep_is_read_by_section():
    prep = "## Rules\n- Do not volunteer salary\n\n## Likely questions\n- What is a pod?\n- [ ] Explain GitOps\n1. Why Terraform?\nfree line\n\n### Ask\n- Team size"
    sections = pipelinesys.prep_sections(prep)
    assert sections["likely questions"] == ["What is a pod?", "Explain GitOps", "Why Terraform?", "free line"]
    assert sections["rules"] == ["Do not volunteer salary"] and sections["ask"] == ["Team size"]
    assert pipelinesys.prep_sections(None) == {} and pipelinesys.prep_sections("TECHNICAL") == {}
    soon = datetime.now() + timedelta(days=1)
    event = pipelinesys.to_event({**row(soon), "prep": prep})
    assert event["likely_questions"][0] == "What is a pod?"


def test_the_prep_note_can_set_the_language_of_the_call():
    assert pipelinesys.language_from("## Rules\n- Likely German, he wrote in German.") == "de"
    assert pipelinesys.language_from("likely Italian") == "it" and pipelinesys.language_from("TECHNICAL") is None
    soon = datetime.now() + timedelta(days=1)
    assert pipelinesys.to_event({**row(soon), "prep": "- Likely German"})["language"] == "de"
    assert "language" not in pipelinesys.to_event(row(soon))      # the user's default stays


def test_other_wordings_and_unrelated_mentions():
    assert pipelinesys.language_from("The call is in German (Pat, 2026-10-29).") == "de"
    assert pipelinesys.language_from("The interview will be in Italian") == "it"
    assert pipelinesys.language_from("- Written statements of Italian residence stay; German required") is None


# ------------------------------------------------------------------ transcript upload (client)

class UploadHTTP:
    def __init__(self, fail=None):
        self.requests, self.fail = [], fail

    def __call__(self, request, timeout=0):
        self.requests.append((request.method, request.full_url, request.headers, request.data))
        if self.fail:
            raise __import__("urllib.error").error.HTTPError(request.full_url, self.fail, "x", {}, None)

        class Reply:
            def read(self):
                return b"{}"
        return Reply()


def test_a_transcript_is_put_as_text_under_the_interview():
    http = UploadHTTP()
    sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http)
    sys_.upload_transcript(ID, "[0:05] hello", "de")
    method, url, headers, body = http.requests[0]
    assert method == "PUT" and url == f"https://pipeline.example.com/api/v1/interviews/{ID}/transcript"
    assert headers["Content-type"] == "application/json" and json.loads(body) == {"text": "[0:05] hello", "language": "de"}
    sys_.upload_transcript(ID, "x", "fr")
    assert json.loads(http.requests[1][3]) == {"text": "x"}              # a language the pipeline may not know is left out
    assert TOKEN not in repr(sys_)


def test_a_transcript_upload_checks_its_arguments_and_size():
    http = UploadHTTP()
    sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http)
    with pytest.raises(ValueError):
        sys_.upload_transcript("itm_1", "x")
    with pytest.raises(pipelinesys.PipelineError) as too_big:
        sys_.upload_transcript(ID, "x" * (pipelinesys.TRANSCRIPT_MAX + 1))
    assert not too_big.value.retryable and http.requests == []


def test_only_a_failure_that_may_pass_is_retryable():
    for code, retryable in ((503, True), (500, True), (404, False), (413, False), (403, False), (401, False)):
        sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=UploadHTTP(fail=code))
        with pytest.raises(pipelinesys.PipelineError) as err:
            sys_.upload_transcript(ID, "x")
        assert err.value.retryable is retryable

    def unreachable(request, timeout=0):
        raise OSError("down")
    with pytest.raises(pipelinesys.PipelineError) as err:
        pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=unreachable).upload_transcript(ID, "x")
    assert err.value.retryable


def test_transcript_files_become_plain_text_and_several_sessions_one_text(tmp_path):
    one, two = tmp_path / "2026-12-02_14-30-00.jsonl", tmp_path / "2026-12-02_15-10-00.jsonl"
    one.write_text("".join(json.dumps(r) + "\n" for r in (
        {"start_ms": 5000, "text": "Hello there", "language": "en"}, {"start_ms": 65000, "text": " "}, {"start_ms": 66000, "text": "Next"})))
    two.write_text(json.dumps({"start_ms": 0, "text": "Back again", "language": "en"}) + "\n")
    assert sessions.transcript_text([one]) == ("[0:05] Hello there\n[1:06] Next", "en")
    text, language = sessions.transcript_text([one, two])
    assert text == ("## Session 2026-12-02T14:30:00\n[0:05] Hello there\n[1:06] Next\n\n## Session 2026-12-02T15:10:00\n[0:00] Back again")
    assert sessions.transcript_text([tmp_path / "missing.jsonl"]) == ("", None)


def test_the_upload_setting_is_off_by_default_and_saved(tmp_path):
    from secondchair import usersettings
    path = tmp_path / "settings.json"
    assert usersettings.public(usersettings.load(path))["upload_transcripts"] is False
    with TestClient(app_for(tmp_path, tmp_path / "empty")) as client:
        assert client.get("/api/settings").json()["upload_transcripts"] is False
        assert client.post("/api/settings", json={"upload_transcripts": True}).json()["upload_transcripts"] is True
        assert client.post("/api/settings", json={"default_language": "de"}).json()["upload_transcripts"] is True     # kept
        assert client.get("/api/settings").json()["default_language"] == "de"


# ------------------------------------------------------------------ the shared calls list

def shared_row(start, id="acme-1", **more):
    return {"id": id, "title": "Acme: sync", "start": start.isoformat(timespec="minutes"), "url": "https://meet.google.com/xyz-abcd-efg",
            "language": "de", "namespace": "acme", "source": "acme-agent", "interviewers": "Anna Muster", **more}


def test_a_call_time_without_an_offset_is_sent_as_utc_so_it_does_not_show_an_hour_late():
    """conftest pins Europe/Zurich: 09:10 local on 7 December is 08:10 UTC; a time with an offset keeps its meaning."""
    assert pipelinesys.call_body({"title": "T", "start": "2026-12-07T09:10"})["start"] == "2026-12-07T08:10:00.000Z"
    assert pipelinesys.call_body({"title": "T", "start": "2026-12-07T09:10:00+01:00"})["start"] == "2026-12-07T08:10:00.000Z"
    assert pipelinesys.call_body({"title": "T", "start": "2026-12-07T08:10:00Z"})["start"] == "2026-12-07T08:10:00.000Z"


def test_shared_calls_client_reads_with_the_reader_token_and_writes_with_the_calls_token():
    http = FakeHTTP([])
    sys_ = pipelinesys.PipelineSystem("https://pipeline.example.com", TOKEN, opener=http, calls_token="calls-tok")
    soon = datetime.now() + timedelta(hours=2)
    sys_.put_call("sc-1", pipelinesys.call_body({"title": "T", "start": soon.isoformat(), "url": "https://x.example/m", "note": "n"}))
    assert [r["id"] for r in sys_.calls(soon, soon)] == ["sc-1"]
    sys_.delete_call("sc-1")
    assert sys_.calls(soon, soon) == []
    auth = {r[0]: r[2]["Authorization"] for r in http.requests}
    assert auth["PUT"] == auth["DELETE"] == "Bearer calls-tok" and auth["GET"] == "Bearer " + TOKEN
    body = json.loads(http.requests[0][3])
    assert body["namespace"] == "manual" and body["source"] == "secondchair" and body["note"] == "n"
    with pytest.raises(ValueError):
        sys_.put_call("../x", {})
    with pytest.raises(ValueError):
        sys_.delete_call("a b")


def test_the_calls_token_is_read_from_its_own_file_and_ignored_when_others_can_read_it(tmp_path):
    (tmp_path / "pipeline.json").write_text('{"url": "https://pipeline.example.com"}')
    for name, text in (("pipeline_token", TOKEN), ("pipeline_calls_token", "calls-tok")):
        (tmp_path / name).write_text(text)
        os.chmod(tmp_path / name, 0o600)
    assert pipelinesys.load(tmp_path, env={}).calls_token == "calls-tok"
    os.chmod(tmp_path / "pipeline_calls_token", 0o644)
    assert pipelinesys.load(tmp_path, env={}).calls_token is None
    assert pipelinesys.load(tmp_path, env={pipelinesys.CALLS_TOKEN_ENV: "from-env"}).calls_token == "from-env"
    assert "calls-tok" not in repr(pipelinesys.load(tmp_path, env={pipelinesys.CALLS_TOKEN_ENV: "calls-tok"}))


def test_a_shared_call_becomes_an_upcoming_entry_and_a_bad_one_is_dropped():
    soon = datetime.now() + timedelta(days=1)
    event = pipelinesys.shared_event(shared_row(soon))
    assert event["source"] == "shared" and event["namespace"] == "acme" and event["language"] == "de"
    assert event["platform"] == "Google Meet" and event["interviewers"] == ["Anna Muster"] and "Anna Muster" in event["vocabulary"]
    assert pipelinesys.shared_event({"id": "x", "title": "", "start": soon.isoformat()}) is None
    assert pipelinesys.shared_event({"id": "x", "title": "T", "start": "not a date"}) is None
    assert "language" not in pipelinesys.shared_event(shared_row(soon, language="fr"))


def test_the_upcoming_list_shows_shared_calls_dedupes_by_link_and_keeps_a_copy_for_offline(tmp_path, monkeypatch):
    soon = datetime.now() + timedelta(hours=2)
    sys_, http = system([row(soon, id="int_aaaaaaaaaaaaaaaa", url="https://meet.google.com/same-link-aaa")])
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    http.shared = {"acme-1": shared_row(soon + timedelta(hours=1)),
                   "dup": shared_row(soon, id="dup", url="https://meet.google.com/same-link-aaa")}
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        events = client.get("/api/upcoming?refresh=true").json()["events"]
        assert sorted(e["source"] for e in events) == ["pipeline", "shared"]       # the interview wins over its mirror
        assert (tmp_path / "shared_calls.json").stat().st_mode & 0o077 == 0
        http.down = True
        again = client.get("/api/upcoming?refresh=true").json()
        shared = [e for e in again["events"] if e["source"] == "shared"]
        # offline there are no interviews to prefer, so the mirror of one shows too
        assert sorted(e["id"] for e in shared) == ["acme-1", "dup"] and all(e["stale"] is True for e in shared)
        assert any(e["calendar"] == "Shared calls" for e in again["errors"])


def test_a_pipeline_without_the_calls_list_changes_nothing(tmp_path, monkeypatch):
    soon = datetime.now() + timedelta(hours=2)
    sys_, http = system([row(soon, id="int_aaaaaaaaaaaaaaaa")])
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    original = http.__call__

    def old_pipeline(request, timeout=0):
        if "/calls" in request.full_url:
            raise pipelinesys.urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return original(request, timeout)
    sys_ = pipelinesys.PipelineSystem(sys_.url, TOKEN, opener=old_pipeline)
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        body = client.get("/api/upcoming").json()
        assert [e["source"] for e in body["events"]] == ["pipeline"] and body["errors"] == []


def test_adding_a_call_goes_to_the_shared_list_else_to_this_device_and_is_uploaded_later(tmp_path, monkeypatch):
    sys_, http = system([])
    sys_ = pipelinesys.PipelineSystem(sys_.url, TOKEN, opener=http, calls_token="calls-tok")
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    start = (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        added = client.post("/api/calls", json={"title": "Phone screen", "start": start, "interviewers": "Bea Beispiel"}).json()
        assert added["shared"] is True and added["id"] in http.shared and not (tmp_path / "calls.json").exists()
        assert http.shared[added["id"]]["namespace"] == "manual"
        events = client.get("/api/upcoming").json()["events"]
        assert [(e["source"], e["title"]) for e in events] == [("shared", "Phone screen")]
        http.down = True       # the pipeline is out of reach: the call is kept on this device
        local = client.post("/api/calls", json={"title": "Later", "start": start}).json()
        assert local["shared"] is False and (tmp_path / "calls.json").is_file()
        http.down = False      # next refresh uploads it once and keeps the old file aside
        events = client.get("/api/upcoming?refresh=true").json()["events"]
        assert sorted(e["title"] for e in events) == ["Later", "Phone screen"] and all(e["source"] == "shared" for e in events)
        assert not (tmp_path / "calls.json").exists() and (tmp_path / "calls.json.imported").is_file()
        assert client.delete("/api/calls/" + added["id"]).json() == {"deleted": True} and added["id"] not in http.shared


def test_a_reader_only_token_keeps_added_calls_on_this_device(tmp_path, monkeypatch):
    sys_, http = system([])
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    original = http.__call__

    def reader_only(request, timeout=0):
        if request.method in ("PUT", "DELETE"):
            raise pipelinesys.urllib.error.HTTPError(request.full_url, 403, "forbidden", {}, None)
        return original(request, timeout)
    sys_ = pipelinesys.PipelineSystem(sys_.url, TOKEN, opener=reader_only)
    start = (datetime.now() + timedelta(days=1)).isoformat(timespec="minutes")
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        assert client.post("/api/calls", json={"title": "Mine", "start": start}).json()["shared"] is False
        events = client.get("/api/upcoming?refresh=true").json()["events"]
        assert [(e["source"], e["title"]) for e in events] == [("manual", "Mine")]


def test_a_message_subject_that_became_an_application_title_is_replaced_by_what_the_call_says():
    soon = datetime.now() + timedelta(days=1)
    junk = row(soon, id="int_bbbbbbbbbbbbbbbb")
    junk["item"] = {"id": "itm_1", "title": "Dana Example via LinkedIn: Dana just messaged you"}
    junk["interviewers"] = "Dana Example, Sam Sample, Pat Candidate"
    event = pipelinesys.to_event(junk)
    assert event["title"] == "Interview: Round 2 · Dana Example, Sam Sample"
    assert event["detail"] == "round 2, technical · with Dana Example, Sam Sample, Pat Candidate"
    assert pipelinesys.to_event(row(soon))["title"] == "Acme: SRE"
    junk["interviewers"], junk["round"] = None, None
    assert pipelinesys.to_event(junk)["title"] == "Interview"


def test_the_company_is_the_one_in_the_title_when_the_field_holds_the_recruiter():
    people = ["Alex Recruiter"]
    item = {"company": "Alex Recruiter", "display_title": "Contractor opportunity at Globex - Sustaining team"}
    assert pipelinesys.company_of(item, people) == "Globex"
    assert pipelinesys.company_of({"company": "Initech", "display_title": "x"}, people) == "Initech"
    assert pipelinesys.company_of({"company": None, "display_title": "Senior SRE at Big Corp Switzerland (remote)"}, []) == "Big Corp Switzerland"
    assert pipelinesys.company_of({"company": "Alex Recruiter", "display_title": "Hello"}, people) is None
    assert pipelinesys.company_of({"company": None, "display_title": "Call with Alex Recruiter at"}, people) is None


def test_a_local_call_whose_link_is_already_shared_is_not_uploaded_again(tmp_path, monkeypatch):
    sys_, http = system([])
    sys_ = pipelinesys.PipelineSystem(sys_.url, TOKEN, opener=http, calls_token="calls-tok")
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    start = datetime.now() + timedelta(days=1)
    http.shared = {"acme-9": shared_row(start, id="acme-9", url="https://meet.google.com/same-link-xyz")}
    (tmp_path / "calls.json").write_text(json.dumps([
        {"id": "sc-dup", "title": "Same call, other device", "start": start.isoformat(timespec="minutes"),
         "url": "https://meet.google.com/same-link-xyz", "vocabulary": []},
        {"id": "sc-new", "title": "Only here", "start": start.isoformat(timespec="minutes"), "url": None, "vocabulary": []}]))
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        events = client.get("/api/upcoming?refresh=true").json()["events"]
    assert sorted(http.shared) == ["acme-9", "sc-new"]
    assert sorted(e["title"] for e in events) == ["Acme: sync", "Only here"]


# ------------------------------------------------------------------ the past-sessions list

def write_transcript(folder, started, rows=6, language="en"):
    folder.mkdir(exist_ok=True)
    name = started.strftime("%Y-%m-%d_%H-%M-%S")
    lines = [json.dumps({"at": (started + timedelta(minutes=i)).isoformat(timespec="seconds"), "start_ms": 0, "end_ms": 1,
                         "language": language, "text": "x"}) for i in range(rows)]
    (folder / f"{name}.jsonl").write_text("\n".join(lines) + "\n")
    return name


def test_past_sessions_show_minutes_languages_the_linked_call_and_a_suggestion(tmp_path, monkeypatch):
    now = datetime.now().replace(microsecond=0)
    sys_, http = system([row(now, id="int_aaaaaaaaaaaaaaaa")])
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    linked = write_transcript(tmp_path / "t", now - timedelta(days=3), rows=8, language="it")
    guessed = write_transcript(tmp_path / "t", now - timedelta(minutes=5), rows=6)
    far = write_transcript(tmp_path / "t", now - timedelta(days=2), rows=1)
    sessions.set_link(tmp_path / "session_links.json", "transcript", linked, "int_aaaaaaaaaaaaaaaa")
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        items = {i["name"]: i for i in client.get("/api/sessions").json()}
    assert items[linked]["minutes"] == 7 and items[linked]["languages"] == ["it"]
    assert items[linked]["call_title"] == "Acme: SRE" and items[linked]["suggested"] is False
    assert items[guessed]["call_title"] == "Acme: SRE" and items[guessed]["suggested"] is True
    assert items[guessed]["interview_id"] is None and items[guessed]["call_id"] == "int_aaaaaaaaaaaaaaaa"
    assert "call_title" not in items[far] and items[far]["minutes"] is None


def test_the_list_still_works_when_the_pipeline_cannot_be_reached(tmp_path, monkeypatch):
    sys_, http = system([])
    http.down = True
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    name = write_transcript(tmp_path / "t", datetime.now().replace(microsecond=0))
    sessions.set_link(tmp_path / "session_links.json", "transcript", name, "int_aaaaaaaaaaaaaaaa")
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        items = {i["name"]: i for i in client.get("/api/sessions").json()}
    assert "call_title" not in items[name] and items[name]["interview_id"] and name in items


def long_session_factory(made, path_for=None):
    from secondchair.audio.source import FileSource

    def make(hub):
        made.append(1)
        return Pipeline(source=FileSource(bytes(32000 * 30), realtime=True), endpointer=Endpointer(), stt=ScriptedSTT([]),
                        gate=QuestionGate(), kb=KnowledgeBase(), provider=StubProvider(), language="en", hub=hub,
                        transcript_path=path_for(len(made)) if path_for else None)
    return make


def test_a_start_after_a_long_pause_is_a_new_session_and_after_a_short_one_it_continues(tmp_path, monkeypatch):
    for gap, builds in ((600.0, 1), (0.0, 2)):
        monkeypatch.setattr("secondchair.server.SESSION_GAP_S", gap)
        made = []
        app = create_app(Config(assume_consent=True, settings_path=str(tmp_path / f"s{gap}.json"), calls_path=str(tmp_path / f"c{gap}.json"),
                                pipeline_dir=str(tmp_path / "none")), pipeline_factory=long_session_factory(made))
        with TestClient(app) as client:
            client.post("/api/start")
            client.post("/api/stop")
            client.post("/api/start")
            client.post("/api/stop")
        assert len(made) == builds, gap


def test_a_session_started_from_a_call_without_a_pipeline_interview_takes_the_name_of_the_call(tmp_path):
    folder = tmp_path / "t"
    stems = {1: folder / "2026-12-03_10-00-00.jsonl"}
    app = create_app(Config(assume_consent=True, settings_path=str(tmp_path / "s.json"), calls_path=str(tmp_path / "c.json"),
                            pipeline_dir=str(tmp_path / "none")), pipeline_factory=long_session_factory([], stems.get))
    with TestClient(app) as client:
        client.post("/api/start", json={"mode": "interview", "call_title": "Acme: Intro Pat"})
        client.post("/api/stop")
        assert json.loads((tmp_path / "session_titles.json").read_text()) == {"transcript/2026-12-03_10-00-00": "Acme: Intro Pat"}
        sessions.set_title(tmp_path / "session_titles.json", "transcript", "2026-12-03_10-00-00", "My own name")
        client.post("/api/start", json={"mode": "interview", "call_title": "Acme: Intro Pat"})
        client.post("/api/stop")
        assert json.loads((tmp_path / "session_titles.json").read_text()) == {"transcript/2026-12-03_10-00-00": "My own name"}


def test_call_body_namespace():
    assert pipelinesys.call_body({"title": "T", "start": "2026-12-07T09:10"})["namespace"] == "manual"
    assert pipelinesys.call_body({"title": "T", "start": "2026-12-07T09:10", "namespace": "liip"})["namespace"] == "liip"


def test_aware_reads_a_time_without_an_offset_in_the_given_zone_else_on_this_machine():
    """conftest pins Europe/Zurich. The same wall time means different moments in different zones: say which."""
    assert pipelinesys.aware("2026-12-09T10:30").utcoffset() == timedelta(hours=1)
    assert pipelinesys.aware("2026-07-09T10:30").utcoffset() == timedelta(hours=2)           # summer time is applied
    assert pipelinesys.aware("2026-12-09T10:30", "UTC").utcoffset() == timedelta(0)
    assert pipelinesys.aware("2026-12-09T10:30", "America/New_York").utcoffset() == timedelta(hours=-5)
    assert pipelinesys.aware("2026-12-09T10:30:00Z", "America/New_York").utcoffset() == timedelta(0)    # an offset wins
    with pytest.raises(ValueError):
        pipelinesys.aware("2026-12-09T10:30", "Nowhere/Land")
    with pytest.raises(ValueError):
        pipelinesys.aware("tomorrow at ten")


@pytest.mark.parametrize("start, zone, shown", [
    ("2026-12-09T10:30", None, "2026-12-09T10:30"),                  # this machine's clock
    ("2026-12-09T10:30:00+01:00", None, "2026-12-09T10:30"),
    ("2026-12-09T09:30:00Z", None, "2026-12-09T10:30"),              # the form the shared list stores
    ("2026-12-09T09:30", "UTC", "2026-12-09T10:30"),                 # a caller in another zone says so
    ("2026-12-09T04:30", "America/New_York", "2026-12-09T10:30"),
])
def test_a_call_shows_at_the_same_wall_time_however_its_start_was_written(tmp_path, monkeypatch, start, zone, shown):
    """The regression from 8 and 9 December: calls showed an hour late. Whatever way the start is written, the Upcoming list
    must show the moment it names, in this machine's wall clock, through the shared list and through this device alone."""
    sys_, http = system([])
    sys_ = pipelinesys.PipelineSystem(sys_.url, TOKEN, opener=http, calls_token="calls-tok")
    monkeypatch.setattr(pipelinesys, "load", lambda directory=None, env=None: sys_)
    payload = {"title": "Acme: sync", "start": start, **({"tz": zone} if zone else {})}
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        added = client.post("/api/calls", json=payload).json()
        assert added["shared"] is True and "tz" not in added
        assert client.get("/api/upcoming?refresh=true").json()["events"][0]["start"] == shown
        http.down = True
        local = client.post("/api/calls", json={**payload, "title": "Acme: local"}).json()
        assert local["shared"] is False and local["start"][:16] == shown
        assert ("assumed_zone" in added) == ("+" not in start and "Z" not in start)     # a start without an offset says what was assumed


def test_a_bad_start_or_zone_is_refused_instead_of_guessed(tmp_path):
    with TestClient(app_for(tmp_path, tmp_path)) as client:
        assert client.post("/api/calls", json={"title": "x", "start": "next tuesday ok"}).status_code == 422
        assert client.post("/api/calls", json={"title": "x", "start": "2026-12-09T10:30", "tz": "Nowhere/Land"}).status_code == 422
