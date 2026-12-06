"""Screenshots attached to a typed question: validated, capped with the session's pictures, sent as image blocks, kept
for the follow-ups of that question, and never prepared (a stored answer cannot know what the picture shows)."""
import base64

import pytest

from secondchair.answer.provider import PICTURE_PROMPT, build_prompt
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import ASK_IMAGES_MAX, SCREEN_IMAGE_CAP, Pipeline
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent

from tests.unit.test_followup import ROOT_Q, SameEntryKB, questions

JPEG = base64.b64encode(b"\xff\xd8\xff\xe0" + bytes(64)).decode()


class PictureProvider:
    def __init__(self):
        self.calls = []

    async def stream(self, question, language, candidates, context=None, images=None):
        self.calls.append((question, images))
        yield AnswerEvent("headline", "It is an error from the load balancer.")
        yield AnswerEvent("done", {"usage": {}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


def build():
    hub, provider = Hub(history=1000), PictureProvider()
    pipe = Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                    kb=SameEntryKB(), provider=provider, language="en", hub=hub)
    return pipe, hub, provider


def test_picture_prompt_only_with_a_picture_and_no_screen():
    assert len(build_prompt("q", "en", [])[0]) == 1
    system, _ = build_prompt("q", "en", [], picture=True)
    assert len(system) == 2 and system[1]["text"] == PICTURE_PROMPT


async def test_a_picture_goes_with_the_question_and_skips_the_prepared_answer():
    pipe, hub, provider = build()
    await pipe.ask(ROOT_Q, images=[JPEG])           # the KB has a prepared entry for this question
    await pipe.idle()
    assert provider.calls[0][1] == [JPEG]
    assert questions(hub)[0]["images"] == 1


async def test_a_follow_up_reuses_the_picture_of_its_question():
    pipe, _, provider = build()
    await pipe.ask(ROOT_Q, images=[JPEG])
    await pipe.idle()
    await pipe.ask("what if the logs are empty?", "follow_up")
    await pipe.idle()
    assert provider.calls[-1][1] == [JPEG]


async def test_bad_pictures_and_the_cap_are_refused_and_not_counted():
    pipe, _, _ = build()
    with pytest.raises(ValueError, match="JPEG"):
        await pipe.ask(ROOT_Q, images=[base64.b64encode(b"nope").decode()])
    with pytest.raises(ValueError, match="at most"):
        await pipe.ask(ROOT_Q, images=[JPEG] * (ASK_IMAGES_MAX + 1))
    assert pipe.pictures_left == SCREEN_IMAGE_CAP
    await pipe.ask(ROOT_Q, images=[JPEG] * ASK_IMAGES_MAX)
    with pytest.raises(ValueError, match="limit"):
        await pipe.ask(ROOT_Q, images=[JPEG] * 3)
    await pipe.ask("a question as plain text still works")


def test_ask_endpoint_takes_pictures_and_limits_their_number():
    from starlette.testclient import TestClient

    from secondchair import server as server_module

    app = server_module.create_app(server_module.Config(), pipeline_factory=lambda hub: build()[0].__class__(
        source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
        kb=SameEntryKB(), provider=PictureProvider(), language="en", hub=hub))
    with TestClient(app) as client:
        client.post("/api/consent", json={"accepted": True})
        assert client.post("/api/ask", json={"text": "x", "images": [JPEG] * 4}).status_code == 422
        assert client.post("/api/ask", json={"text": "x", "images": ["bm9wZQ=="]}).status_code == 400
        assert client.post("/api/ask", json={"text": "What is on this?", "images": [JPEG]}).status_code == 200
