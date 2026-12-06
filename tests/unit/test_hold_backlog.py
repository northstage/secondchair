"""The transcription backlog (no audio lost while the speech model is busy) and Hold (an answer stays on screen while
new spoken questions wait as chips)."""
import asyncio
import time

import pytest

from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import BACKLOG_MAX, Pipeline
from secondchair.stt.base import ScriptedSTT
from secondchair.types import Timings, Utterance

from tests.unit.test_followup import ROOT_Q, SameEntryKB, StubProvider

OTHER_Q = "How does BGP choose the best path between two peers?"


class LiveSource:
    """Stands in for the Mac tap: not a file, so a backlog may skip."""

    async def frames(self):
        if False:
            yield b""


def build(source=None, stt=None):
    hub = Hub(history=1000)
    pipe = Pipeline(source=source or FileSource(bytes(3200)), endpointer=Endpointer(), stt=stt or ScriptedSTT([]),
                    gate=QuestionGate(), kb=SameEntryKB(), provider=StubProvider(), language="en", hub=hub)
    return pipe, hub


def utt(i):
    return Utterance(pcm=b"", start_ms=i * 10_000, end_ms=i * 10_000 + 3_000)


def events(hub, kind):
    return [e for e in hub.snapshot() if e["type"] == kind]


async def test_a_live_call_keeps_cutting_utterances_while_the_speech_model_is_busy():
    texts = [f"{ROOT_Q} number {i}" for i in range(3)]
    pipe, hub = build(LiveSource(), ScriptedSTT(texts, delay_ms=50))
    worker = asyncio.create_task(pipe._worker())
    for i in range(3):
        await pipe._enqueue(utt(i))          # returns at once: nothing waits for the first transcription
    assert pipe.skipped == 0
    await asyncio.wait_for(pipe._drained.wait(), 2)
    worker.cancel()
    assert [e["text"] for e in events(hub, "transcript")] == texts


async def test_a_live_call_that_falls_far_behind_skips_the_oldest_and_says_so():
    pipe, hub = build(LiveSource(), ScriptedSTT([ROOT_Q] * 20))
    for i in range(BACKLOG_MAX + 2):         # no worker running: the backlog fills up
        await pipe._enqueue(utt(i))
    assert pipe.skipped == 2 and len(pipe._backlog) == BACKLOG_MAX
    assert [u.start_ms for u in pipe._backlog][0] == 2 * 10_000       # the two oldest are gone
    assert [e["count"] for e in events(hub, "skipped")] == [1, 2]


async def test_a_file_is_played_without_loss_the_capture_waits_instead():
    pipe, hub = build(FileSource(bytes(3200)), ScriptedSTT([f"{ROOT_Q} {i}" for i in range(BACKLOG_MAX + 3)], delay_ms=5))
    worker = asyncio.create_task(pipe._worker())
    for i in range(BACKLOG_MAX + 3):
        await pipe._enqueue(utt(i))
    await asyncio.wait_for(pipe._drained.wait(), 2)
    worker.cancel()
    assert pipe.skipped == 0 and len(events(hub, "transcript")) == BACKLOG_MAX + 3


def hear(pipe, text, at_ms):
    """What the worker does with one transcribed utterance, minus the speech model."""
    decision = pipe.gate.decide(text, "en", at_ms, hold=pipe._held is not None)
    if pipe._held is not None and decision.kind == "new_question":
        pipe._add_pending(decision.text)
        return None
    return pipe._start_question(decision.text, decision.kind, time.monotonic(), Timings(), own=decision.own)


def test_hold_needs_a_question():
    pipe, _ = build()
    with pytest.raises(ValueError):
        pipe.hold(True)


async def test_held_answer_stays_and_a_new_question_waits_as_a_chip():
    pipe, hub = build()
    root = hear(pipe, ROOT_Q, 0)
    await pipe.idle()
    pipe.hold(True)
    assert (events(hub, "hold")[-1]["on"], events(hub, "hold")[-1]["id"]) == (True, root)
    assert hear(pipe, OTHER_Q, 30_000) is None
    assert len([e for e in events(hub, "question")]) == 1                # nothing replaced the held answer
    assert [p["text"] for p in events(hub, "pending")[-1]["items"]] == [OTHER_Q]


async def test_a_follow_up_still_attaches_to_the_held_question():
    pipe, hub = build()
    root = hear(pipe, ROOT_Q, 0)
    await pipe.idle()
    pipe.hold(True)
    hear(pipe, OTHER_Q, 20_000)                                           # waits
    follow = hear(pipe, "What if the logs are empty?", 25_000)
    assert events(hub, "question")[-1]["parent"] == root and follow == root + 1
    assert events(hub, "hold")[-1]["id"] == root                          # the hold stays on the root question


async def test_answering_a_pending_question_starts_it_and_moves_the_hold():
    pipe, hub = build()
    hear(pipe, ROOT_Q, 0)
    await pipe.idle()
    pipe.hold(True)
    hear(pipe, OTHER_Q, 30_000)
    pid = events(hub, "pending")[-1]["items"][0]["pid"]
    qid = pipe.answer_pending(pid)
    await pipe.idle()
    assert events(hub, "question")[-1]["text"] == OTHER_Q and events(hub, "hold")[-1]["id"] == qid
    assert events(hub, "pending")[-1]["items"] == []
    with pytest.raises(ValueError):
        pipe.answer_pending(pid)


async def test_releasing_lets_the_next_question_through_and_dismiss_clears_the_chips():
    pipe, hub = build()
    hear(pipe, ROOT_Q, 0)
    pipe.hold(True)
    hear(pipe, OTHER_Q, 30_000)
    pipe.dismiss_pending()
    assert events(hub, "pending")[-1]["items"] == []
    pipe.hold(False)
    assert events(hub, "hold")[-1]["on"] is False
    assert hear(pipe, "Why does DNS use UDP for most queries?", 60_000) is not None


def test_hold_endpoints():
    from starlette.testclient import TestClient

    from secondchair import server as server_module
    from tests.unit.test_screenreader import factory

    app = server_module.create_app(server_module.Config(), pipeline_factory=factory)
    with TestClient(app) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.post("/api/hold", json={"on": True}).status_code == 409        # nothing to hold yet
        assert client.post("/api/ask", json={"text": ROOT_Q}).status_code == 200
        assert client.post("/api/hold", json={"on": True}).json() == {"on": True}
        assert client.post("/api/pending/answer", json={"pid": 1}).status_code == 404
        assert client.post("/api/pending/answer", json={}).status_code == 400
        assert client.post("/api/pending/dismiss", json={}).json() == {"ok": True}
        assert client.post("/api/hold", json={"on": False}).json() == {"on": False}


async def test_the_rest_of_a_question_split_by_a_pause_answers_the_whole_question_in_the_same_slot():
    pipe, hub = build(stt=ScriptedSTT(["can you explain the difference",
                                       "between a Kubernetes Service and a load balancer"]))
    await pipe._on_utterance(Utterance(pcm=b"", start_ms=0, end_ms=2_500))
    await pipe._on_utterance(Utterance(pcm=b"", start_ms=3_500, end_ms=6_000))
    await asyncio.wait_for(pipe._answer_task, 2)
    assert [e["id"] for e in events(hub, "question")] == [1]
    reset = events(hub, "reset")[-1]
    assert reset["id"] == 1
    assert reset["text"] == "can you explain the difference between a Kubernetes Service and a load balancer"
    assert pipe._questions[1] == reset["text"]


async def test_a_follow_up_cut_by_a_pause_is_completed_in_its_own_slot():
    pipe, hub = build(stt=ScriptedSTT([ROOT_Q, "Can you explain that difference?",
                                       "between a Kubernetes Service and a load balancer."]))
    await pipe._on_utterance(Utterance(pcm=b"", start_ms=0, end_ms=3_000))
    await pipe._on_utterance(Utterance(pcm=b"", start_ms=10_000, end_ms=12_000))
    await pipe._on_utterance(Utterance(pcm=b"", start_ms=13_500, end_ms=16_000))
    await asyncio.wait_for(pipe._answer_task, 2)
    reset = events(hub, "reset")[-1]
    assert reset["text"] == "Can you explain that difference between a Kubernetes Service and a load balancer."
    assert pipe._questions[reset["id"]].endswith("Follow-up: " + reset["text"])
