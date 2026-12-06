"""Topic hints: buttons appear only when the lookup is unsure, and one click answers the question again with that topic."""
import pytest

from secondchair.answer.kbindex import Lookup
from secondchair.hub import Hub
from secondchair.pipeline import Pipeline
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.stt.base import ScriptedSTT
from secondchair.topics import clean_topic, suggest
from secondchair.types import AnswerEvent



class StubProvider:
    def __init__(self):
        self.calls = []

    async def stream(self, question, language, candidates):
        self.calls.append(question)
        yield AnswerEvent("headline", "Check the network path first.")
        yield AnswerEvent("done", {"usage": {"input_tokens": 1, "output_tokens": 1}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


def events_of(hub, kind, **match):
    return [e for e in hub.snapshot() if e["type"] == kind and all(e.get(k) == v for k, v in match.items())]


def cand(topic, score, coverage=0.8):
    return {"id": f"{topic}-x", "score": score, "coverage": coverage, "entry": {"topic": topic}}


def test_clear_single_topic_shows_no_buttons():
    assert suggest([cand("kubernetes", 10), cand("kubernetes", 9), cand("ssh", 2)]) == []


def test_two_close_topics_are_offered_best_first_without_duplicates():
    found = suggest([cand("ssh", 10), cand("kubernetes", 9), cand("ssh", 8), cand("linux", 1), cand("dns", 1)])
    assert found == ["ssh", "kubernetes", "linux", "dns"]


def test_low_coverage_offers_the_topics_even_with_one_topic():
    assert suggest([cand("ssh", 10, coverage=0.2)]) == ["ssh"]


def test_a_question_the_kb_knows_nothing_about_offers_no_topic_buttons():
    """An Italian literature question was offered "terraform": the click would have steered the answer off topic."""
    assert suggest([cand("terraform", 4, coverage=0.0), cand("kubernetes", 4, coverage=0.0)]) == []
    assert suggest([cand("terraform", 4, coverage=0.04)]) == []
    assert suggest([cand("kubernetes", 4, coverage=0.15), cand("git", 4, coverage=0.15)]) == []   # a Python GC question
    assert suggest([cand("terraform", 4, coverage=0.25)]) == ["terraform"]       # a weak but real match still asks


def test_nothing_found_offers_nothing():
    assert suggest([]) == []


def test_topic_validation():
    assert clean_topic("  Kubernetes  ") == "Kubernetes"
    assert clean_topic("C++") == "C++"
    for bad in ("", "   ", "x" * 41, "a\nb;rm", "<script>"):
        with pytest.raises(ValueError):
            clean_topic(bad)


class AmbiguousKB:
    def __init__(self):
        self.queries = []

    def lookup(self, question, language="en"):
        self.queries.append(question)
        return Lookup(kind="live", entry=None, ms=0.1, score=10.0,
                      candidates=[cand("ssh", 10), cand("kubernetes", 9)])


def build(kb, provider):
    hub = Hub(history=1000)
    pipeline = Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                        kb=kb, provider=provider, language="en", hub=hub)
    return pipeline, hub


async def test_unsure_lookup_publishes_topics_and_steering_answers_again_with_the_topic(tmp_path):
    kb, provider = AmbiguousKB(), StubProvider()
    pipeline, hub = build(kb, provider)
    pipeline.log_path = tmp_path / "log.jsonl"

    qid = await pipeline.ask("How do you debug a slow connection to the cluster?")
    await pipeline.idle()
    assert events_of(hub, "topics", id=qid)[0]["topics"] == ["ssh", "kubernetes"]

    pipeline.steer(qid, "kubernetes")
    await pipeline.idle()

    assert events_of(hub, "reset", id=qid)[0]["topic"] == "kubernetes"
    assert kb.queries[-1].startswith("kubernetes ")
    assert provider.calls[-1].endswith("(The interviewer is asking about kubernetes.)")
    assert len(events_of(hub, "topics", id=qid)) == 1          # no second round of buttons
    assert len(events_of(hub, "done", id=qid)) == 2
    kinds = [line for line in pipeline.log_path.read_text().splitlines() if '"steer"' in line]
    assert len(kinds) == 1


async def test_steer_rejects_unknown_question_and_bad_topic():
    pipeline, _ = build(AmbiguousKB(), StubProvider())
    qid = await pipeline.ask("How do you debug a slow connection to the cluster?")
    await pipeline.idle()
    with pytest.raises(ValueError):
        pipeline.steer(99, "ssh")
    with pytest.raises(ValueError):
        pipeline.steer(qid, "<script>")
