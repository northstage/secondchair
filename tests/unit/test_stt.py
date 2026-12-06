"""Speech-to-text: scripted fake, factory, and the Whisper backends against fake packages. No models."""
from __future__ import annotations

import sys
import types

import pytest

from secondchair.stt.base import FasterWhisperSTT, MlxWhisperSTT, ScriptedSTT, make_stt
from secondchair.types import FRAME_BYTES, Utterance


def utt(index: int = 0) -> Utterance:
    return Utterance(pcm=bytes(FRAME_BYTES), start_ms=index * 1000, end_ms=index * 1000 + 800)


async def test_scripted_list_is_returned_in_call_order():
    stt = ScriptedSTT(["first", "second"])
    a = await stt.transcribe(utt(0), "en")
    b = await stt.transcribe(utt(1), "en")
    assert [a.text, b.text] == ["first", "second"]
    assert (a.start_ms, a.end_ms, a.language) == (0, 800, "en")
    assert b.stt_ms >= 0
    with pytest.raises(IndexError):
        await stt.transcribe(utt(2), "en")


async def test_scripted_dict_is_keyed_by_utterance_index():
    stt = ScriptedSTT({1: "second"})
    assert (await stt.transcribe(utt(0), "de")).text == ""
    assert (await stt.transcribe(utt(1), "de")).text == "second"


async def test_scripted_delay_shows_up_in_stt_ms():
    transcript = await ScriptedSTT(["x"], delay_ms=50).transcribe(utt(), "it")
    assert transcript.text == "x"
    assert transcript.stt_ms >= 40


def test_make_stt_selects_backend_by_name():
    assert isinstance(make_stt("scripted", texts=["x"]), ScriptedSTT)
    assert isinstance(make_stt("faster-whisper"), FasterWhisperSTT)
    assert isinstance(make_stt("mlx"), MlxWhisperSTT)
    with pytest.raises(ValueError):
        make_stt("nope")


async def test_faster_whisper_reports_a_missing_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)     # makes the import fail
    with pytest.raises(ImportError):
        await FasterWhisperSTT().transcribe(utt(), "en")


async def test_mlx_whisper_reports_a_missing_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "mlx_whisper", None)
    with pytest.raises(ImportError):
        await MlxWhisperSTT().transcribe(utt(), "en")


async def test_faster_whisper_fixes_the_language_and_joins_segments(monkeypatch):
    pytest.importorskip("numpy")
    seen: dict = {}

    class FakeModel:
        def __init__(self, size, device, compute_type):
            seen["init"] = (size, device, compute_type)

        def transcribe(self, audio, **kwargs):
            seen["dtype"] = audio.dtype.name
            seen.update(kwargs)
            segments = [types.SimpleNamespace(text=" Run kubectl "),
                        types.SimpleNamespace(text="get pods.")]
            return iter(segments), None

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)

    transcript = await FasterWhisperSTT(model_size="tiny").transcribe(utt(), "de")
    assert transcript.text == "Run kubectl get pods."
    assert transcript.language == "de"
    assert seen["init"] == ("tiny", "cpu", "int8")
    assert seen["language"] == "de"
    assert "Karpenter" in seen["initial_prompt"]
    assert seen["dtype"] == "float32"


def test_phantoms_are_stock_phrases_on_short_clips_or_foreign_script():
    from secondchair.stt.base import is_phantom

    assert is_phantom("Good job!", 1300)
    assert is_phantom("Alles Gute!", 700)
    assert not is_phantom("Alles Gute!", 5000)                 # a real farewell in a longer clip stays
    assert is_phantom("Ab нем wird fortgeschrieben.", 4000)
    assert not is_phantom("Ja, das ist super.", 900)


def test_prompt_echo_is_detected():
    from secondchair.stt.base import INITIAL_PROMPT, echoes_prompt

    assert echoes_prompt("Karpenter, Karpenter, etcd, Terraform, ArgoCD, EKS", INITIAL_PROMPT)
    assert not echoes_prompt("How would you scale etcd across three regions?", INITIAL_PROMPT)
    assert not echoes_prompt("", INITIAL_PROMPT)
    assert not echoes_prompt("etcd", None)


def test_mlx_picks_the_model_for_the_language(monkeypatch):
    import sys
    import types

    from secondchair.stt.base import MlxWhisperSTT

    seen = []
    fake = types.SimpleNamespace(transcribe=lambda audio, path_or_hf_repo, **kw: seen.append(path_or_hf_repo) or {"text": "ok"})
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    stt = MlxWhisperSTT(model="small", model_by_language={"de": "turbo", "it": "turbo"})
    for language in ("en", "de", "it"):
        stt._run(b"\0\0" * 160, language)
    assert seen == ["small", "turbo", "turbo"]


def test_phantoms_from_a_real_call_are_dropped_in_every_mode():
    """Lines Whisper invented on the noise between sentences of a German call (found in a real session log)."""
    from secondchair.stt.base import is_phantom
    for text in ("Terima kasih telah menonton!", "Untertitelung des ZDF, 2020", "Thank you for watching!", "화장 Premiere azt Joyce",
                 "vér Clean Meter Bolt Zero Werk<|da|> Vielen Dank.", "Sonra никто faktiskt Tusk", "hơn 1000周 пять", "ขอบคุณ"):
        assert is_phantom(text, 6000), text
    for text in ("Thank you everyone for watching the video, I will schedule a bit of time so you receive the confirmation",
                 "Vielen Dank, das ist eine gute Frage zu Kubernetes und Azure", "Können wir kurz über die Untertitel im Video reden bitte jetzt noch einmal"):
        assert not is_phantom(text, 6000), text
