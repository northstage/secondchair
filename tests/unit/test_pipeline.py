"""Pipeline with scripted speech-to-text, a file source of synthesized tone and silence, the real
knowledge base and question gate, and a stub answer provider. No network, no model files."""
import asyncio
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from secondchair.answer.kbindex import KnowledgeBase
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import Pipeline
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent

PREPARED_Q = "What is Helm and what problem does it solve?"    # verbatim question of kb entry k8s-helm-basics
LIVE_Q = "How would you tune the swappiness of a Lustre client on a Mars rover?"
FAIL_Q = "Could you describe the weather on Europa's ice shell today?"
RAISE_Q = "What would you name a gecko that lives on the moon?"


def tone(ms: int, amp: int = 8000, freq: int = 300) -> bytes:
    out = bytearray()
    for i in range(16 * ms):                       # 16 samples per millisecond at 16 kHz
        out += int(amp * math.sin(2 * math.pi * freq * i / 16000)).to_bytes(2, "little", signed=True)
    return bytes(out)


def silence(ms: int) -> bytes:
    return bytes(32 * ms)                          # 2 bytes per sample


def speech_track(count: int) -> bytes:
    pcm = silence(300)
    for _ in range(count):
        pcm += tone(1200) + silence(1500)          # a pause longer than the 700 ms endpoint rule
    return pcm


class StubProvider:
    def __init__(self, delay: float = 0.0, fail_on=(), raise_on=()):
        self.delay = delay
        self.fail_on = set(fail_on)
        self.raise_on = set(raise_on)
        self.calls: list[str] = []
        self.closed = 0

    async def stream(self, question, language, candidates):
        self.calls.append(question)
        try:
            if question in self.raise_on:
                raise RuntimeError("provider blew up")
            if question in self.fail_on:
                yield AnswerEvent("error", "provider refused the request")
                return
            await asyncio.sleep(self.delay)
            yield AnswerEvent("headline", "Use a pod, the smallest deployable unit.")
            await asyncio.sleep(self.delay)
            yield AnswerEvent("bullet", ["**Pod:** smallest deployable unit", "**Container:** runs in the pod"])
            yield AnswerEvent("approach", ["Clarify the scope", "Name the trade-off"])
            yield AnswerEvent("detail", "A pod groups containers that share network and storage.")
            yield AnswerEvent("commands", ["kubectl get pods"])
            yield AnswerEvent("followups", ["How do pods restart?"])
            yield AnswerEvent("done", {"usage": {"input_tokens": 10, "output_tokens": 20},
                                       "model": "stub", "ms": 1.0, "first_token_ms": 1.0})
        finally:
            self.closed += 1


def make_pipeline(texts, provider, *, pcm=None, realtime=False, delay_ms=0):
    hub = Hub(history=1000)
    source_pcm = pcm if pcm is not None else speech_track(len(texts))
    pipeline = Pipeline(
        source=FileSource(source_pcm, realtime=realtime),
        endpointer=Endpointer(silence_ms=700, max_ms=12000),
        stt=ScriptedSTT(list(texts), delay_ms=delay_ms),
        gate=QuestionGate(),
        kb=KnowledgeBase(),
        provider=provider,
        language="en",
        hub=hub,
    )
    return pipeline, hub


def events_of(hub, kind, **match):
    return [e for e in hub.snapshot() if e["type"] == kind and all(e.get(k) == v for k, v in match.items())]


async def test_live_answer_headline_first_and_listening_brackets_the_run():
    provider = StubProvider()
    pipeline, hub = make_pipeline([LIVE_Q], provider)

    await pipeline.run()

    types = [(e["type"], e.get("part")) for e in hub.snapshot()]
    assert types[0] == ("listening", None) and hub.snapshot()[0]["on"] is True
    assert hub.snapshot()[-1] == {"type": "listening", "on": False}
    transcript = events_of(hub, "transcript")
    assert len(transcript) == 1 and transcript[0]["stt_ms"] >= 0
    assert {k: v for k, v in transcript[0].items() if k != "stt_ms"} == {
        "type": "transcript", "text": LIVE_Q, "language": "en", "final": True}
    question = events_of(hub, "question")[0]
    assert question["id"] == 1 and question["text"] == LIVE_Q and question["kind"] == "new_question"

    parts = [e["part"] for e in events_of(hub, "answer", id=1)]
    assert parts[0] == "headline"
    assert parts.index("headline") < parts.index("bullet") < parts.index("followups")
    bullets = events_of(hub, "answer", id=1, part="bullet")
    assert [b["index"] for b in bullets] == [0, 1]
    assert provider.calls == [LIVE_Q]


async def test_prepared_hit_is_answered_from_the_knowledge_base_without_the_provider():
    provider = StubProvider()
    pipeline, hub = make_pipeline([PREPARED_Q], provider)

    await pipeline.run()

    assert provider.calls == []
    done = events_of(hub, "done")
    assert len(done) == 1
    assert done[0]["source"] == "prepared"
    assert done[0]["entry_id"] == "k8s-helm-basics"
    assert events_of(hub, "answer", id=1, part="headline")


async def test_timings_are_per_question_and_monotonic():
    pipeline, hub = make_pipeline([LIVE_Q], StubProvider())

    await pipeline.run()

    done = events_of(hub, "done")[0]["timings"]
    order = ["stt_done", "gate_done", "lookup_done", "first_token", "headline_shown", "answer_done"]
    values = [done[name] for name in order]
    assert all(v >= 0 for v in values)
    assert values == sorted(values)
    timing_event = events_of(hub, "timings", id=1)[0]
    assert timing_event["answer_done"] == done["answer_done"]


async def test_newer_question_cancels_the_older_answer_mid_stream():
    provider = StubProvider(delay=0.2)
    pipeline, hub = make_pipeline([], provider)
    first, second = LIVE_Q, FAIL_Q.replace("Europa", "Titan")      # off-topic, so both go to the provider

    first_id = await pipeline.ask(first)
    await asyncio.sleep(0.05)                      # the first answer is waiting for its first token
    second_id = await pipeline.ask(second)
    await pipeline.idle()

    assert [e["id"] for e in events_of(hub, "done")] == [second_id]
    assert events_of(hub, "answer", id=first_id) == []
    assert provider.calls == [first, second]
    assert provider.closed == 2                    # the cancelled stream was closed, not left open
    assert first_id != second_id


async def test_an_error_in_one_question_does_not_stop_the_loop():
    provider = StubProvider(fail_on=[FAIL_Q], raise_on=[RAISE_Q])
    pipeline, hub = make_pipeline([FAIL_Q, RAISE_Q, LIVE_Q], provider, delay_ms=50)  # each answer ends before the next question

    await pipeline.run()

    errors = events_of(hub, "error")
    assert [e["id"] for e in errors] == [1, 2]
    assert "refused" in errors[0]["message"]
    assert "blew up" in errors[1]["message"]
    assert [e["id"] for e in events_of(hub, "done")] == [3]
    assert hub.snapshot()[-1] == {"type": "listening", "on": False}


async def test_provider_failure_then_next_question_works_on_the_same_pipeline():
    provider = StubProvider(fail_on=[FAIL_Q])
    pipeline, hub = make_pipeline([], provider)

    failing = await pipeline.ask(FAIL_Q)
    await pipeline.idle()
    working = await pipeline.ask(LIVE_Q)
    await pipeline.idle()

    assert [e["id"] for e in events_of(hub, "error")] == [failing]
    assert [e["id"] for e in events_of(hub, "done")] == [working]


async def test_typed_question_must_not_be_empty():
    pipeline, _ = make_pipeline([], StubProvider())
    with pytest.raises(ValueError):
        await pipeline.ask("   ")


async def test_stop_ends_a_running_listen_and_reports_listening_off():
    pipeline, hub = make_pipeline([], StubProvider(), pcm=silence(4000), realtime=True)

    task = asyncio.create_task(pipeline.run())
    await asyncio.sleep(0.2)
    assert pipeline.listening is True

    pipeline.stop()
    await asyncio.wait_for(task, timeout=5)

    assert pipeline.listening is False
    listening = [e["on"] for e in hub.snapshot() if e["type"] == "listening"]
    assert listening == [True, False]


async def test_transcribe_mode_saves_lines_and_never_answers(tmp_path):
    provider = StubProvider()
    pipeline, hub = make_pipeline([LIVE_Q, "Das ist nur ein Satz."], provider)
    pipeline.transcript_path = tmp_path / "t.jsonl"

    await pipeline.run()

    assert provider.calls == []
    assert events_of(hub, "question") == [] and events_of(hub, "done") == []
    assert [e["text"] for e in events_of(hub, "transcript")] == [LIVE_Q, "Das ist nur ein Satz."]
    lines = [json.loads(line) for line in pipeline.transcript_path.read_text(encoding="utf-8").splitlines()]
    assert [line["text"] for line in lines] == [LIVE_Q, "Das ist nur ein Satz."]
    assert {"at", "start_ms", "end_ms", "language"} <= set(lines[0])


async def test_interview_log_records_answers_and_ratings(tmp_path):
    pipeline, hub = make_pipeline([LIVE_Q], StubProvider())
    pipeline.log_path = tmp_path / "log.jsonl"

    await pipeline.run()
    pipeline.rate(1, score=4)
    pipeline.rate(1, tag="too long")

    lines = [json.loads(line) for line in pipeline.log_path.read_text(encoding="utf-8").splitlines()]
    answer, score, tag = lines
    assert answer["type"] == "answer" and answer["question"] == LIVE_Q and answer["source"] == "live"
    assert answer["answer"]["headline"].startswith("Use a pod")
    assert {"first_token", "headline_shown", "answer_done"} <= set(answer["timings"])
    assert (score["type"], score["id"], score["score"]) == ("rating", 1, 4)
    assert tag["tag"] == "too long"


async def test_rating_is_validated():
    pipeline, _ = make_pipeline([], StubProvider())
    await pipeline.ask(LIVE_Q)
    await pipeline.idle()
    for kwargs in ({"score": 0}, {"score": 6}, {"tag": "nonsense"}, {}):
        with pytest.raises(ValueError):
            pipeline.rate(1, **kwargs)
    with pytest.raises(ValueError):
        pipeline.rate(99, score=3)


async def test_interview_log_records_what_the_gate_ignored(tmp_path):
    pipeline, hub = make_pipeline(["Okay, thanks, that is all for today."], StubProvider())
    pipeline.log_path = tmp_path / "log.jsonl"

    await pipeline.run()

    lines = [json.loads(line) for line in pipeline.log_path.read_text(encoding="utf-8").splitlines()]
    assert [(r["type"], r["reason"]) for r in lines] == [("ignored", "gate")]
    assert lines[0]["text"].startswith("Okay")
