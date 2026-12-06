"""Shared screen (coding or whiteboard interview): tool profiles, splitting recognized text, change tracking, and the
pipeline answering what is new on the screen."""
import time

import pytest

from secondchair.answer.kbindex import Lookup
from secondchair.answer.provider import CODING_PROMPT, build_prompt
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import SCREEN_READ_CAP, Pipeline
from secondchair.screen import ScreenContext, detect_language, detect_tool, split_text
from secondchair.stt.base import INITIAL_PROMPT, ScriptedSTT
from secondchair.types import AnswerEvent, Timings

PROBLEM = ("Given an array of integers nums and a target, return the indices of two numbers that add up to target.\n"
           "Example: nums = [2,7,11,15], target = 9 -> [0,1]")
CODE = "def two_sum(nums, target):\n    seen = {}\n    for i, n in enumerate(nums):\n        if target - n in seen:\n            return [seen[target - n], i]\n        seen[n] = i"
ERROR = "Traceback (most recent call last):\nIndexError: list index out of range"


def test_tools_are_found_by_window_title():
    assert detect_tool("Excalidraw Whiteboard - Safari").name == "Excalidraw"
    assert detect_tool("Two Sum | HackerRank CodePair").name == "HackerRank"
    assert detect_tool("coderpad.io/ABC123 - Google Chrome").kind == "code"
    assert detect_tool("Meet - her-tpev-hdy") is None


def test_the_speech_hint_knows_the_tool_names():
    for name in ("Excalidraw", "CoderPad", "HackerRank"):
        assert name in INITIAL_PROMPT


def test_pasted_text_is_split_into_problem_code_and_output():
    parts = split_text(f"{PROBLEM}\n\n{CODE}\n\n{ERROR}")
    assert parts["problem"] == PROBLEM
    assert parts["code"] == CODE
    assert parts["output"] == ERROR


def test_prose_alone_is_a_problem_and_code_alone_is_code():
    assert split_text(PROBLEM) == {"problem": PROBLEM, "code": "", "output": ""}
    only_code = split_text(CODE)
    assert only_code["problem"] == "" and only_code["code"] == CODE


def test_language_guess_needs_two_hints():
    assert detect_language(CODE) == "python"
    assert detect_language("resource \"aws_s3_bucket\" \"b\" {}\nvariable \"x\" {}") == "terraform"
    assert detect_language("x") is None


def test_update_reports_only_what_is_new():
    screen = ScreenContext()
    assert screen.update(problem=PROBLEM) == ["problem"]
    assert screen.update(problem=PROBLEM + "  ") == []                  # same text, different spacing
    assert screen.update(code=CODE) == ["code"]
    assert screen.update(code=CODE, output=ERROR) == ["output"]
    assert screen.reads == 3


def test_a_new_problem_drops_the_old_code_and_output():
    screen = ScreenContext()
    screen.update(problem=PROBLEM, code=CODE, output=ERROR)
    assert screen.update(problem="Design a rate limiter that allows at most N requests per user per minute.") == ["problem"]
    assert screen.code == "" and screen.output == ""


def test_render_names_the_tool_language_and_parts():
    screen = ScreenContext()
    screen.update(problem=PROBLEM, code=CODE, output=ERROR, tool=detect_tool("CoderPad"))
    text = screen.render()
    assert text.startswith("Shared screen (CoderPad):")
    assert "PROBLEM:" in text and "CODE (python):" in text and "LAST OUTPUT:" in text
    assert screen.summary()["language"] == "python" and "code" in screen.summary()


def test_prompt_gets_the_coding_instructions_only_with_a_screen():
    system, user = build_prompt("What is the complexity?", "en", [])
    assert len(system) == 1 and "Shared screen" not in user
    system, user = build_prompt("What is the complexity?", "en", [], "Shared screen (CoderPad):\nPROBLEM:\nx")
    assert len(system) == 2 and system[1]["text"] == CODING_PROMPT and "Shared screen (CoderPad)" in user


class StubProvider:
    def __init__(self):
        self.calls = []

    async def stream(self, question, language, candidates, context=None):
        self.calls.append((question, context))
        yield AnswerEvent("headline", "Use a hash map.")
        yield AnswerEvent("done", {"usage": {}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


class PreparedKB:
    def lookup(self, question, language="en"):
        entry = {"id": "x", "question": "q", "headline": "Prepared.", "bullets": ["a"], "approach": ["b"], "detail": "c"}
        return Lookup(kind="prepared", entry=entry, ms=0.1, score=20.0, candidates=[])


def build():
    hub = Hub(history=1000)
    provider = StubProvider()
    pipe = Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                    kb=PreparedKB(), provider=provider, language="en", hub=hub)
    return pipe, hub, provider


async def test_a_new_problem_is_answered_live_with_the_screen_even_if_the_kb_has_an_entry():
    pipe, hub, provider = build()
    result = await pipe.read_screen(text=PROBLEM, window_title="CoderPad")
    await pipe.idle()
    assert result["changed"] == ["problem"]
    question, context = provider.calls[0]
    assert "has just appeared" in question and context.startswith("Shared screen (CoderPad):")
    events = [e for e in hub.snapshot() if e["type"] == "question"]
    assert events[0]["kind"] == "screen" and events[0]["text"].startswith("Problem: Given an array")
    assert [e for e in hub.snapshot() if e["type"] == "screen"][-1]["problem"] is True


async def test_unchanged_screen_makes_no_model_call():
    pipe, _, provider = build()
    await pipe.read_screen(text=PROBLEM)
    await pipe.idle()
    assert (await pipe.read_screen(text=PROBLEM))["id"] is None
    assert len(provider.calls) == 1


async def test_changed_code_asks_for_a_review_and_an_error_for_the_cause():
    pipe, _, provider = build()
    await pipe.read_screen(text=PROBLEM)
    await pipe.read_screen(code=CODE)
    await pipe.idle()
    await pipe.read_screen(output=ERROR)
    await pipe.idle()
    assert any("Review it" in call[0] for call in provider.calls)
    assert "printed this output" in provider.calls[-1][0]
    assert "IndexError" in provider.calls[-1][1] and "def two_sum" in provider.calls[-1][1]


async def test_a_spoken_clarification_attaches_to_the_problem_and_sees_the_screen():
    pipe, hub, provider = build()
    problem_id = (await pipe.read_screen(text=PROBLEM))["id"]
    await pipe.idle()
    d = pipe.gate.decide("What if the array is empty?", "en", 5_000)
    assert d.kind == "follow_up"
    pipe._start_question(d.text, d.kind, time.monotonic(), Timings(), own=d.own)
    await pipe.idle()
    follow = [e for e in hub.snapshot() if e["type"] == "question"][-1]
    assert follow["parent"] == problem_id
    assert provider.calls[-1][1] is not None and "PROBLEM:" in provider.calls[-1][1]


async def test_a_spoken_question_unrelated_to_the_screen_gets_no_screen_context():
    pipe, _, provider = build()
    await pipe.ask("How does DNS resolution work?")
    await pipe.idle()
    assert provider.calls == [] or provider.calls[0][1] is None


async def test_read_limit_and_clear():
    pipe, _, _ = build()
    pipe.screen.reads = SCREEN_READ_CAP
    with pytest.raises(ValueError):
        await pipe.read_screen(text=PROBLEM)
    pipe.clear_screen()
    assert not pipe.screen.active
    await pipe.read_screen(text=PROBLEM)
