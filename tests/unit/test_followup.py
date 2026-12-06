"""Follow-ups stay on the question they refine: the earlier answer is kept, the follow-up is answered with that context."""
import time

import pytest

from secondchair.answer.kbindex import Lookup
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import Pipeline
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent, Timings

ROOT_Q = "How would you debug a pod that keeps restarting in Kubernetes?"


class StubProvider:
    def __init__(self):
        self.calls = []

    async def stream(self, question, language, candidates):
        self.calls.append(question)
        yield AnswerEvent("headline", f"Answer {len(self.calls)}.")
        yield AnswerEvent("done", {"usage": {}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


class SameEntryKB:
    """Always finds the same prepared entry, as a lookup on the joined question text would."""

    def lookup(self, question, language="en"):
        entry = {"id": "k8s-restart", "question": ROOT_Q, "headline": "Prepared.", "bullets": ["One."],
                 "approach": ["Look."], "detail": "Detail."}
        return Lookup(kind="prepared", entry=entry, ms=0.1, score=20.0, candidates=[])


def build():
    hub = Hub(history=1000)
    provider = StubProvider()
    pipeline = Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                        kb=SameEntryKB(), provider=provider, language="en", hub=hub)
    return pipeline, hub, provider


def hear(pipeline, text, at_ms):
    decision = pipeline.gate.decide(text, "en", at_ms)
    return pipeline._start_question(decision.text, decision.kind, time.monotonic(), Timings(), own=decision.own)


def questions(hub):
    return [e for e in hub.snapshot() if e["type"] == "question"]


async def test_follow_up_is_attached_to_the_question_and_answered_live_with_the_earlier_headline():
    pipeline, hub, provider = build()
    root = hear(pipeline, ROOT_Q, 0)
    await pipeline.idle()
    follow = hear(pipeline, "What if the logs are empty?", 15_000)
    await pipeline.idle()

    events = questions(hub)
    assert events[1]["parent"] == root and events[1]["text"] == "What if the logs are empty?"
    assert "parent" not in events[0]
    # the same prepared entry would repeat the first answer, so the follow-up went to the model with the context
    assert len(provider.calls) == 1 and "follow-up" in provider.calls[0] and "Prepared." in provider.calls[0]
    assert follow == root + 1


async def test_new_topic_makes_the_next_question_a_new_one():
    pipeline, hub, _ = build()
    hear(pipeline, ROOT_Q, 0)
    pipeline.new_topic()
    hear(pipeline, "What if the logs are empty?", 5_000)
    assert all("parent" not in e for e in questions(hub))


async def test_detach_answers_the_follow_up_on_its_own():
    pipeline, hub, provider = build()
    hear(pipeline, ROOT_Q, 0)
    await pipeline.idle()
    follow = hear(pipeline, "What if the logs are empty?", 15_000)
    await pipeline.idle()
    pipeline.detach(follow)
    await pipeline.idle()
    detached = [e for e in hub.snapshot() if e["type"] == "detach"]
    assert detached == [{"type": "detach", "id": follow, "text": "What if the logs are empty?"}]
    assert pipeline._questions[follow] == "What if the logs are empty?"
    with pytest.raises(ValueError):
        pipeline.detach(follow)
    with pytest.raises(ValueError):
        pipeline.detach(1)


async def test_a_detached_question_keeps_the_speech_time_it_was_heard_with():
    import time

    from secondchair.types import Timings

    pipeline, hub, _ = build()
    hear(pipeline, ROOT_Q, 0)
    await pipeline.idle()
    follow = pipeline._start_question(f"{ROOT_Q} Follow-up: What if the logs are empty?", "follow_up", time.monotonic(),
                                      Timings(stt_done=956.5, gate_done=3.0), own="What if the logs are empty?")
    await pipeline.idle()
    pipeline.detach(follow)
    await pipeline.idle()
    last = [e for e in hub.snapshot() if e["type"] == "timings" and e["id"] == follow][-1]
    assert last["stt_done"] == 956.5 and last["gate_done"] == 3.0 and last["lookup_done"] < 956.5
