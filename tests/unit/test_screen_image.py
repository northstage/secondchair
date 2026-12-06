"""Picture mode: an opt-in, capped picture of the shared window for diagrams that text cannot describe."""
import asyncio
import base64

import pytest

from secondchair.answer.provider import user_content
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import SCREEN_IMAGE_CAP, Pipeline
from secondchair.screenreader import ScreenReader
from secondchair.stt.base import ScriptedSTT
from secondchair.types import AnswerEvent

from tests.unit.test_screen import PROBLEM, PreparedKB

JPEG = base64.b64encode(b"\xff\xd8\xff\xe0" + bytes(64)).decode()


class ImageProvider:
    def __init__(self):
        self.calls = []

    async def stream(self, question, language, candidates, context=None, images=None):
        self.calls.append((question, context, images))
        yield AnswerEvent("headline", "It shows one database behind two services.")
        yield AnswerEvent("done", {"usage": {}, "model": "stub", "ms": 1.0, "first_token_ms": 1.0})


def build():
    provider = ImageProvider()
    pipe = Pipeline(source=FileSource(bytes(3200)), endpointer=Endpointer(), stt=ScriptedSTT([]), gate=QuestionGate(),
                    kb=PreparedKB(), provider=provider, language="en", hub=Hub(history=1000))
    return pipe, provider


def test_pictures_become_image_blocks_before_the_text():
    assert user_content("question", None) == "question"
    blocks = user_content("question", [JPEG])
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg"
    assert blocks[-1] == {"type": "text", "text": "question"}


async def test_a_picture_is_answered_even_when_the_text_did_not_change():
    pipe, provider = build()
    await pipe.read_screen(text=PROBLEM)
    await pipe.idle()
    result = await pipe.read_screen(text=PROBLEM, image=JPEG)
    await pipe.idle()
    assert result["changed"] == ["image"]
    question, context, images = provider.calls[-1]
    assert "picture of the shared window" in question and "picture of the window is attached" in context
    assert images == [JPEG]


async def test_pictures_are_capped_per_session_and_text_keeps_working():
    pipe, _ = build()
    for _ in range(SCREEN_IMAGE_CAP):
        await pipe.read_screen(image=JPEG)
    await pipe.idle()
    assert pipe.pictures_left == 0
    with pytest.raises(ValueError, match="picture limit"):
        await pipe.read_screen(image=JPEG)
    assert (await pipe.read_screen(text=PROBLEM))["changed"] == ["problem"]


async def test_a_picture_that_is_not_a_jpeg_is_refused():
    pipe, _ = build()
    with pytest.raises(ValueError, match="JPEG"):
        await pipe.read_screen(image=base64.b64encode(b"not an image").decode())
    assert pipe.pictures_left == SCREEN_IMAGE_CAP


async def test_clearing_the_screen_drops_the_picture_but_not_the_count():
    pipe, _ = build()
    await pipe.read_screen(image=JPEG)
    pipe.clear_screen()
    assert pipe.screen.image == "" and pipe.pictures_left == SCREEN_IMAGE_CAP - 1


async def test_read_now_sends_the_image_command(tmp_path):
    log = tmp_path / "stdin.txt"
    script = tmp_path / "helper.sh"
    script.write_text(f"#!/bin/sh\nwhile read line; do echo \"$line\" >> {log}; done\n")
    script.chmod(0o755)
    reader = ScreenReader(command=[str(script)])
    gen = reader.reads()
    task = asyncio.ensure_future(gen.__anext__())
    for _ in range(50):
        if reader._proc is not None:
            break
        await asyncio.sleep(0.02)
    await reader.read_now()
    await reader.read_now(image=True)
    for _ in range(50):
        if log.exists() and len(log.read_text().split()) >= 2:
            break
        await asyncio.sleep(0.02)
    assert log.read_text().split() == ["read", "image"]
    await reader.stop()
    task.cancel()
