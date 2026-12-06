"""The whole call is kept, not only the questions: every heard line is saved in interview mode, long speech is cut at a
dip and not in a word, the call's names reach the speech model, and a failed answer leaves a trace."""
import asyncio
import json
import sys
import types
import wave
from types import SimpleNamespace

from secondchair.audio.vad import Endpointer
from secondchair.hub import Hub
from secondchair.pipeline import build_pipeline
from secondchair.stt.base import INITIAL_PROMPT, MlxWhisperSTT
from secondchair.types import FRAME_BYTES
from tests.unit.test_pipeline import FAIL_Q, LIVE_Q, StubProvider, make_pipeline
from tests.unit.test_vad import feed_all, silence, tone


def test_a_long_monologue_is_cut_at_a_dip_and_no_audio_is_lost():
    pcm = tone(10_000) + silence(120) + tone(6_000)             # a breath after 10 s, no 700 ms pause
    endpointer = Endpointer(max_ms=12_000)
    utts = feed_all(endpointer, pcm)
    tail = endpointer.flush(16_000)
    utts += [tail] if tail is not None else []
    assert len(utts) == 2
    assert 10_000 <= utts[0].end_ms <= 10_200                    # at the breath, not at the 12 s cap
    assert utts[1].start_ms == utts[0].start_ms + len(utts[0].pcm) // FRAME_BYTES * 20
    assert sum(len(u.pcm) for u in utts) == len(pcm)             # every frame is in exactly one utterance


def test_speech_without_a_dip_is_still_cut_at_the_cap():
    utts = feed_all(Endpointer(max_ms=12_000), tone(30_000))
    assert [u.end_ms for u in utts] == [12_000, 24_000]


async def test_every_heard_line_is_saved_not_only_the_questions(tmp_path):
    pipeline, hub = make_pipeline(["Schön, dass es geklappt hat.", LIVE_Q, "Wir wachsen gerade stark."], StubProvider())
    pipeline.capture_path = tmp_path / "call.jsonl"
    await pipeline.run()
    lines = [json.loads(line) for line in pipeline.capture_path.read_text(encoding="utf-8").splitlines()]
    assert [line["text"] for line in lines] == ["Schön, dass es geklappt hat.", LIVE_Q, "Wir wachsen gerade stark."]
    assert all({"at", "start_ms", "end_ms", "language"} <= set(line) for line in lines)
    assert [e["text"] for e in hub.snapshot() if e["type"] == "question"] == [LIVE_Q]    # only one was answered


async def test_a_failed_answer_is_logged_with_its_reason(tmp_path):
    pipeline, _ = make_pipeline([FAIL_Q], StubProvider(fail_on={FAIL_Q}))
    pipeline.log_path = tmp_path / "log.jsonl"
    await pipeline.run()
    records = [r for r in map(json.loads, pipeline.log_path.read_text(encoding="utf-8").splitlines()) if r["type"] != "heard"]
    assert [r["type"] for r in records] == ["error"]
    assert records[0]["question"] == FAIL_Q and "refused" in records[0]["message"]


def test_whisper_does_not_carry_its_own_mistakes_into_the_next_segment(monkeypatch):
    seen = []
    fake = types.SimpleNamespace(transcribe=lambda audio, path_or_hf_repo, **kw: seen.append(kw) or {"text": "ok"})
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    MlxWhisperSTT(prompt="Ann-Sophie")._run(b"\0\0" * 160, "de")
    assert seen[0]["condition_on_previous_text"] is False and seen[0]["initial_prompt"] == "Ann-Sophie"
    assert "no_speech_threshold" not in seen[0]                  # the stricter filters stay a meeting-mode choice


def test_interview_mode_keeps_the_call_beside_the_log_and_hints_the_names(tmp_path):
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
        handle.writeframes(silence(200))
    config = SimpleNamespace(source="file", audio_path=str(wav), replay_realtime=False, mode="interview", stt="mlx",
                             stt_model=None, language="de", model="claude-sonnet-5-5", kb_path=None, vocab="Mary-Ann Muster, Thomas",
                             interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"))
    pipeline = build_pipeline(config, Hub(), api_key="x")
    assert pipeline.capture_path == tmp_path / "t" / pipeline.log_path.name
    assert pipeline.stt._prompt == f"Mary-Ann Muster, Thomas, {INITIAL_PROMPT}"
    assert pipeline.stt._by_language["de"].endswith("large-v3-turbo")
    config.interview_log_dir = None                               # no log: nothing is kept
    assert build_pipeline(config, Hub(), api_key="x").capture_path is None


def test_training_logs_go_to_their_own_folder(tmp_path):
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
        handle.writeframes(silence(200))
    config = SimpleNamespace(source="file", audio_path=str(wav), replay_realtime=False, mode="interview", stt="mlx", purpose="training",
                             stt_model=None, language="en", model="claude-sonnet-5-5", kb_path=None, vocab=None,
                             interview_log_dir=str(tmp_path / "i"), transcript_dir=str(tmp_path / "t"))
    pipeline = build_pipeline(config, Hub(), api_key="x")
    assert pipeline.log_path.parent == tmp_path / "i" / "training"
    assert pipeline.capture_path.parent == tmp_path / "t" / "training"
    config.purpose = "live"
    assert build_pipeline(config, Hub(), api_key="x").log_path.parent == tmp_path / "i"


async def test_the_speech_model_is_loaded_when_listening_starts_not_at_the_first_line():
    loaded = []

    class Warmable:
        async def warm(self, language):
            loaded.append(language)

        async def transcribe(self, utt, language):
            raise AssertionError("no audio in this test")

    pipeline, _ = make_pipeline([], StubProvider())
    pipeline.stt = Warmable()
    await pipeline.run()
    await asyncio.sleep(0)
    assert loaded == ["en"]

    class Broken:
        async def warm(self, language):
            raise RuntimeError("no model")

    pipeline.stt = Broken()
    await pipeline.warm_stt()                                  # a failed warm-up is logged, never raised


async def test_warm_up_and_transcription_run_on_the_same_thread(monkeypatch):
    """mlx streams are thread-local: a model loaded on one worker thread failed on another ("no Stream(cpu, 3)")."""
    import threading

    threads = []
    fake = types.SimpleNamespace(transcribe=lambda audio, path_or_hf_repo, **kw: threads.append(threading.get_ident()) or {"text": "ok"})
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    stt = MlxWhisperSTT()
    await stt.warm("en")
    for _ in range(3):
        await stt.transcribe(SimpleNamespace(pcm=b"\0\0" * 160, start_ms=0, end_ms=10), "en")
    assert len(threads) == 4 and len(set(threads)) == 1
