"""Pipeline end to end: generated speech -> real VAD -> scripted speech-to-text (keyed by utterance order)
-> real question gate and knowledge base -> fake Anthropic API. No WER: transcripts are scripted, so the
checks are on segmentation, gating, routing, ordering, cancellation and error isolation.

The slow test loads faster-whisper and checks key terms on the English clips (SECONDCHAIR_SLOW=1).
"""
import asyncio
import os
import re
import wave
from pathlib import Path

import pytest

from secondchair.answer.kbindex import KnowledgeBase
from secondchair.answer.provider import AnthropicProvider
from secondchair.audio.source import FileSource
from secondchair.audio.vad import Endpointer
from secondchair.gate import QuestionGate
from secondchair.hub import Hub
from secondchair.pipeline import Pipeline
from secondchair.stt.base import FasterWhisperSTT, ScriptedSTT
from secondchair.types import Utterance
from tests.fakes.anthropic_server import FakeAnthropic

pytestmark = [pytest.mark.e2e]

LANGUAGES = ["en", "de", "it"]
SILENCE_GAP_MS = 1500
PREPARED_Q = "What is Helm and what problem does it solve?"   # verbatim question of kb entry k8s-helm-basics
OFF_TOPIC_Q = "What would you name a gecko that lives on the moon?"
FAIL_Q = "Could you describe the weather on Europa's ice shell today?"
LIVE_Q = OFF_TOPIC_Q


def silence(ms: int) -> bytes:
    return bytes(32 * ms)


def wav_pcm(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        assert wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == 16000
        return wf.readframes(wf.getnframes())


def track(paths) -> bytes:
    pcm = silence(300)
    for path in paths:
        pcm += wav_pcm(path) + silence(SILENCE_GAP_MS)
    return pcm


def clips_for(scripts, language):
    return [clip for clip in scripts if clip["language"] == language]


def expects_answer(value) -> bool:
    if isinstance(value, bool):
        return value
    return value not in (None, "", "ignore")


def provider_for(base_url: str) -> AnthropicProvider:
    return AnthropicProvider(model="claude-fake-1", api_key="test-key", base_url=base_url, retries=0)


def pipeline_for(language, hub, *, provider, stt=None, pcm=None) -> Pipeline:
    return Pipeline(
        source=FileSource(pcm if pcm is not None else silence(100)),
        endpointer=Endpointer(silence_ms=700, max_ms=12000),
        stt=stt if stt is not None else ScriptedSTT([]),
        gate=QuestionGate(),
        kb=KnowledgeBase(),
        provider=provider,
        language=language,
        hub=hub,
    )


def events(hub, kind, **match):
    return [e for e in hub.snapshot() if e["type"] == kind and all(e.get(k) == v for k, v in match.items())]


def record(sink, scenario, language, hub):
    for done in events(hub, "done"):
        sink.append({
            "scenario": scenario,
            "language": language,
            "question_id": done["id"],
            "source": done["source"],
            "timings": done["timings"],
            "usage": done["usage"],
        })


@pytest.mark.parametrize("language", LANGUAGES)
async def test_real_speech_is_segmented_and_gated_per_clip(language, speech, scripts, timings_sink):
    clips = clips_for(scripts, language)
    assert clips, f"scripts.json has no {language} clips"
    hub = Hub(history=2000)
    async with FakeAnthropic() as srv:
        pipeline = pipeline_for(language, hub, provider=provider_for(srv.base_url),
                                stt=ScriptedSTT([c["text"] for c in clips]),
                                pcm=track([speech[c["id"]] for c in clips]))
        await pipeline.run()

    transcripts = events(hub, "transcript")
    assert [t["text"] for t in transcripts] == [c["text"] for c in clips], "VAD must split one utterance per clip"
    expected = [c for c in clips if expects_answer(c["expect_gate"])]
    assert len(events(hub, "question")) == len(expected)
    assert all(t["language"] == language for t in transcripts)
    record(timings_sink, "real-speech", language, hub)


async def test_prepared_question_is_answered_from_the_knowledge_base(speech, scripts, timings_sink):
    # The audio is a real clip; the transcript is scripted to the verbatim question of kb entry k8s-helm-basics,
    # so the lookup must find a prepared entry.
    clip = next(c for c in clips_for(scripts, "en") if expects_answer(c["expect_gate"]))
    hub = Hub(history=500)
    async with FakeAnthropic() as srv:
        pipeline = pipeline_for("en", hub, provider=provider_for(srv.base_url),
                                stt=ScriptedSTT([PREPARED_Q]), pcm=track([speech[clip["id"]]]))
        await pipeline.run()
        assert srv.requests == [], "a prepared hit must not reach the API"

    done = events(hub, "done")
    assert len(done) == 1
    assert done[0]["source"] == "prepared"
    assert done[0]["entry_id"] == "k8s-helm-basics"
    assert events(hub, "answer", part="headline")
    record(timings_sink, "prepared", "en", hub)


async def test_unknown_question_goes_to_the_api_with_the_headline_first(speech, scripts, timings_sink):
    # The transcript is scripted to an off-topic question, so the knowledge base has no prepared entry.
    clip = next(c for c in clips_for(scripts, "en") if expects_answer(c["expect_gate"]))
    hub = Hub(history=500)
    async with FakeAnthropic() as srv:
        pipeline = pipeline_for("en", hub, provider=provider_for(srv.base_url),
                                stt=ScriptedSTT([OFF_TOPIC_Q]), pcm=track([speech[clip["id"]]]))
        await pipeline.run()
        assert len(srv.requests) == 1

    parts = [e["part"] for e in events(hub, "answer")]
    assert parts and parts[0] == "headline"
    done = events(hub, "done")
    assert len(done) == 1 and done[0]["source"] == "live"
    assert done[0]["usage"]["input_tokens"] > 0
    record(timings_sink, "unknown-live", "en", hub)


async def test_superseded_question_is_cancelled_and_only_the_newer_one_finishes(timings_sink):
    hub = Hub(history=500)
    async with FakeAnthropic(initial_delay_ms=600) as srv:
        pipeline = pipeline_for("en", hub, provider=provider_for(srv.base_url))
        older = await pipeline.ask(FAIL_Q)
        await asyncio.sleep(0.2)                   # the older answer is still waiting for the API
        newer = await pipeline.ask(LIVE_Q)
        await pipeline.idle()

    assert [e["id"] for e in events(hub, "done")] == [newer]
    assert not [e for e in hub.snapshot() if e["type"] in ("answer", "done") and e.get("id") == older]
    record(timings_sink, "superseded", "en", hub)


async def test_provider_failure_shows_an_error_and_the_next_question_works(timings_sink):
    hub = Hub(history=500)
    async with FakeAnthropic(failure="500") as broken, FakeAnthropic() as healthy:
        pipeline = pipeline_for("en", hub, provider=provider_for(broken.base_url))
        failing = await pipeline.ask(FAIL_Q)
        await pipeline.idle()

        pipeline.provider = provider_for(healthy.base_url)
        working = await pipeline.ask(LIVE_Q)
        await pipeline.idle()

    assert [e["id"] for e in events(hub, "error")] == [failing]
    assert [e["id"] for e in events(hub, "done")] == [working]
    record(timings_sink, "after-error", "en", hub)


@pytest.mark.slow
@pytest.mark.skipif(os.environ.get("SECONDCHAIR_SLOW") != "1",
                    reason="loads the faster-whisper model; set SECONDCHAIR_SLOW=1")
async def test_faster_whisper_tiny_recovers_key_terms_in_english(speech, scripts, timings_sink):
    stt = FasterWhisperSTT("tiny")
    clips = clips_for(scripts, "en")
    assert clips
    for clip in clips:
        pcm = wav_pcm(speech[clip["id"]])
        utterance = Utterance(pcm=pcm, start_ms=0, end_ms=len(pcm) // 32)
        transcript = await stt.transcribe(utterance, "en")
        terms = {w for w in re.findall(r"[a-z]+", clip["text"].lower()) if len(w) >= 6}
        heard = set(re.findall(r"[a-z]+", transcript.text.lower()))
        hit = len(terms & heard) / max(1, len(terms))
        timings_sink.append({"scenario": "stt-key-terms", "language": "en", "question_id": clip["id"],
                             "term_hit": round(hit, 3), "stt_ms": round(transcript.stt_ms, 1)})
        assert hit >= 0.6, f"{clip['id']}: heard {transcript.text!r}"
