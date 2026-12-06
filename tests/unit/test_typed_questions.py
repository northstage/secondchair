"""Typed questions: follow-up or new thread, correcting a misheard question, and waiting spoken questions while typing."""
import time

import pytest

from secondchair.gate import QuestionGate
from secondchair.types import Timings

from tests.unit.test_followup import ROOT_Q, build, hear, questions
from tests.unit.test_hold_backlog import OTHER_Q


def test_gate_attach_and_would_follow():
    gate = QuestionGate()
    assert gate.would_follow("what if the logs are empty", "en") is False        # nothing to follow yet
    with pytest.raises(ValueError):
        gate.attach("what if the logs are empty", 0)
    gate.decide(ROOT_Q, "en", 0)
    assert gate.would_follow("what if the logs are empty", "en") is True
    assert gate.would_follow("Explain how BGP picks a route", "en") is False
    assert gate.would_follow("How would you debug a pod that restarts in a second cluster?", "en") is False   # shared words only
    decision = gate.attach("and in a StatefulSet?", 5_000)
    assert decision.kind == "follow_up" and decision.text.startswith(ROOT_Q) and decision.own == "and in a StatefulSet?"


async def test_typed_follow_up_lands_next_to_the_question_it_refines():
    pipe, hub, _ = build()
    root = hear(pipe, ROOT_Q, 0)
    await pipe.idle()
    qid = await pipe.ask("and in a StatefulSet?", "follow_up")
    await pipe.idle()
    assert questions(hub)[-1]["parent"] == root and qid == root + 1


async def test_auto_mode_follows_by_the_words_and_new_starts_a_thread():
    pipe, hub, _ = build()
    root = hear(pipe, ROOT_Q, 0)
    await pipe.idle()
    await pipe.ask("what if the logs are empty?")
    assert questions(hub)[-1].get("parent") == root
    await pipe.ask("Explain how BGP picks a route", "auto")
    assert "parent" not in questions(hub)[-1]
    await pipe.ask("and what about timers?", "new")
    assert "parent" not in questions(hub)[-1]


async def test_follow_up_with_nothing_to_follow_is_refused():
    pipe, _, _ = build()
    with pytest.raises(ValueError):
        await pipe.ask("and in a StatefulSet?", "follow_up")


async def test_a_spoken_follow_up_attaches_to_a_typed_question():
    pipe, hub, _ = build()
    typed = await pipe.ask("Explain how BGP picks a route", "new")
    await pipe.idle()
    d = pipe.gate.decide("What if the peer flaps?", "en", 5_000)
    assert d.kind == "follow_up" and d.text.startswith("Explain how BGP picks a route")


async def test_correcting_a_misheard_question_answers_again_in_the_same_slot(tmp_path):
    pipe, hub, provider = build()
    pipe.log_path = tmp_path / "log.jsonl"
    root = hear(pipe, "How would you debug a pod that keeps restarting in Cuba Netties?", 0)
    await pipe.idle()
    assert await pipe.ask(ROOT_Q, replace=root) == root
    await pipe.idle()
    reset = [e for e in hub.snapshot() if e["type"] == "reset"][-1]
    assert reset["id"] == root and reset["text"] == ROOT_Q
    assert pipe._questions[root] == ROOT_Q
    assert '"corrected"' in pipe.log_path.read_text()
    with pytest.raises(ValueError):
        await pipe.ask("x", replace=99)


async def test_spoken_questions_wait_while_the_user_is_typing():
    pipe, hub, _ = build()
    hear(pipe, ROOT_Q, 0)
    pipe.set_composing(True)
    assert pipe._holding
    decision = pipe.gate.decide(OTHER_Q, "en", 30_000, hold=pipe._holding)
    pipe._add_pending(decision.text)
    assert [p["text"] for p in [e for e in hub.snapshot() if e["type"] == "pending"][-1]["items"]] == [OTHER_Q]
    pipe.set_composing(False)
    assert not pipe._holding


def test_ask_and_compose_endpoints():
    from starlette.testclient import TestClient

    from secondchair import server as server_module
    from tests.unit.test_screenreader import factory

    app = server_module.create_app(server_module.Config(), pipeline_factory=factory)
    with TestClient(app) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.post("/api/ask", json={"text": "and in a StatefulSet?", "mode": "follow_up"}).status_code == 400
        assert client.post("/api/ask", json={"text": "x", "mode": "sideways"}).status_code == 422
        assert client.post("/api/ask", json={"text": ROOT_Q}).status_code == 200
        assert client.post("/api/ask", json={"text": "and in a StatefulSet?", "mode": "follow_up"}).status_code == 200
        assert client.post("/api/compose", json={"on": True}).json() == {"on": True}
