"""Speech-to-text interface, a scripted fake for tests, and the two Whisper backends.

The Whisper backends import their packages lazily, so the module loads without them.
Both run the model in a worker thread and fix the language for every call.
"""
from __future__ import annotations

import asyncio
import math
import re
import time
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import replace
from typing import Callable, Protocol

from secondchair.types import Language, Transcript, Utterance

# Terms that stay in English in every interview language (docs/ARCHITECTURE.md).
INITIAL_PROMPT = ("kubectl, Karpenter, etcd, Terraform, ArgoCD, EKS, Excalidraw, Miro, CoderPad, HackerRank, CodeSignal, "
                  "nginx, systemd, tcpdump, iptables, Prometheus, Grafana")


# Whisper invents these on noise and very short clips (its training data had them as subtitle credits).
PHANTOM_PHRASES = {
    "good job", "alles gute", "tschüss", "tschuss", "danke", "vielen dank", "thank you", "thanks for watching",
    "vielen dank fürs zuschauen", "bis zum nächsten mal", "untertitel", "untertitelung", "in your time you know",
    "you", "bye", "ciao", "grazie",
}
# Cyrillic, Hebrew, Arabic, Devanagari, Thai, Hangul, kana, CJK and Whisper's own control tokens such as <|da|>: a call in
# English, German or Italian never produces them, so the line is invented.
_FOREIGN_SCRIPT = re.compile("[\u0400-\u04ff\u0590-\u06ff\u0900-\u097f\u0e00-\u0e7f\u1100-\u11ff\u3040-\u30ff\u3130-\u318f"
                             "\u4e00-\u9fff\uac00-\ud7af]|<\\|[^|>]{0,12}\\|>")
# Subtitle credits Whisper recites on noise, in any language. Only in short lines: a speaker can say "thank you for watching".
_CREDIT = re.compile(r"untertitel|terima kasih|thank(s| you) for watching|sottotitol|subtitles? by|amara\.org|bye bye|"
                     r"obrigad. por assistir|merci d.avoir regard", re.IGNORECASE)
CREDIT_MAX_WORDS = 8
SHORT_CLIP_MS = 2000


def is_phantom(text: str, duration_ms: float) -> bool:
    """True for output that is almost certainly invented: another script, or a stock phrase from a short clip."""
    if _FOREIGN_SCRIPT.search(text):
        return True
    if len(text.split()) <= CREDIT_MAX_WORDS and _CREDIT.search(text):
        return True
    plain = re.sub(r"[^\w\s]", "", text.lower()).strip()
    return duration_ms < SHORT_CLIP_MS and plain in PHANTOM_PHRASES


def echoes_prompt(text: str, prompt: str | None) -> bool:
    """True when the text is only words from the vocabulary hint: Whisper repeats its prompt on noise."""
    if not prompt or not text.strip():
        return False
    words = re.findall(r"\w+", text.lower())
    hint = set(re.findall(r"\w+", prompt.lower()))
    return bool(words) and len(words) <= 16 and all(word in hint for word in words)


class SpeechToText(Protocol):
    async def transcribe(self, utt: Utterance, language: Language) -> Transcript: ...


class ScriptedSTT:
    """Fake: returns scripted text per call. A list is used in call order; a dict maps the call index to text (missing keys give "")."""

    def __init__(self, texts: list[str] | dict[int, str], delay_ms: float = 0):
        self._texts = texts
        self._delay_ms = delay_ms
        self._calls = 0

    async def transcribe(self, utt: Utterance, language: Language) -> Transcript:
        index = self._calls
        self._calls += 1
        t0 = time.perf_counter()
        if self._delay_ms:
            await asyncio.sleep(self._delay_ms / 1000)
        if isinstance(self._texts, dict):
            text = self._texts.get(index, "")
        elif index < len(self._texts):
            text = self._texts[index]
        else:
            raise IndexError(f"ScriptedSTT has no text for utterance {index}")
        return Transcript(text=text, language=language, start_ms=utt.start_ms, end_ms=utt.end_ms,
                          stt_ms=(time.perf_counter() - t0) * 1000)


UNSURE_BELOW = 0.55      # confidence under this: the words may be misheard (to be calibrated, see docs/LEARNING-LOG.md)


Word = tuple[int, int, str]      # start ms, end ms (from the start of the utterance), the word


class Heard(str):
    """The words the speech model returned, with how sure it was and, when asked for, when each word was said.
    Behaves as the plain text everywhere else."""

    confidence: float | None = None
    words: tuple[Word, ...] = ()

    def __new__(cls, text: str, confidence: float | None = None, words: tuple[Word, ...] = ()):
        obj = super().__new__(cls, text)
        obj.confidence = confidence
        obj.words = words
        return obj


def words_of(segments: list) -> tuple[Word, ...]:
    """Word timings from Whisper segments (dicts from mlx-whisper, objects from faster-whisper), in milliseconds.
    Speaker labels use them to split a row where the speaker changes inside one utterance."""
    out: list[Word] = []
    for seg in segments:
        items = seg.get("words") if isinstance(seg, dict) else getattr(seg, "words", None)
        for w in items or []:
            text = (w.get("word") if isinstance(w, dict) else getattr(w, "word", "")) or ""
            start = w.get("start") if isinstance(w, dict) else getattr(w, "start", None)
            end = w.get("end") if isinstance(w, dict) else getattr(w, "end", None)
            if text.strip() and start is not None and end is not None:
                out.append((int(float(start) * 1000), int(float(end) * 1000), text.strip()))
    return tuple(out)


def confidence_of(segments: list[dict]) -> float | None:
    """exp of the duration-weighted mean avg_logprob of the segments: 1 is certain, below about 0.5 Whisper is guessing."""
    total = weight = 0.0
    for seg in segments:
        logprob = seg.get("avg_logprob")
        if logprob is None:
            continue
        span = max(float(seg.get("end", 0)) - float(seg.get("start", 0)), 0.1)
        total += float(logprob) * span
        weight += span
    return None if weight == 0 else round(math.exp(total / weight), 3)


QUIET_PEAK = 0.25         # peaks below this (of full scale) are lifted before the speech model
LIFT_TO = 0.5
MAX_LIFT = 20.0


def lift_quiet(audio):
    """Scale quiet audio up: a Mac on a low output volume taps speech at a tenth of full scale and Whisper drops words."""
    peak = float(abs(audio).max()) if len(audio) else 0.0
    if 0.003 < peak < QUIET_PEAK:           # under 0.003 is silence or noise: lifting it would invent speech
        audio = audio * min(LIFT_TO / peak, MAX_LIFT)
    return audio


def _float32(pcm: bytes):
    import numpy as np  # lazy: only the Whisper backends need it

    return lift_quiet(np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0)


async def _transcribe_in_thread(run: Callable[[bytes, Language], str], utt: Utterance,
                                language: Language, pool: Executor | None = None) -> Transcript:
    t0 = time.perf_counter()
    text = await asyncio.get_running_loop().run_in_executor(pool, run, utt.pcm, language)
    words = tuple((utt.start_ms + a, utt.start_ms + b, w) for a, b, w in getattr(text, "words", ()))
    return Transcript(text=str(text), language=language, start_ms=utt.start_ms, end_ms=utt.end_ms,
                      stt_ms=(time.perf_counter() - t0) * 1000, confidence=getattr(text, "confidence", None),
                      words=words)


def _silence(ms: int = 400) -> bytes:
    return bytes(ms * 32)          # 16 kHz, 16 bit, mono


class FasterWhisperSTT:
    """faster-whisper on CPU (Linux). Multilingual models only; the language is never auto-detected."""

    def __init__(self, model_size: str = "small", compute_type: str = "int8", prompt: str | None = INITIAL_PROMPT,
                 words: bool = False):
        self._prompt = prompt
        self._words = words         # word timings, for splitting rows by speaker (room meetings with speaker labels)
        self._model_size = model_size
        self._compute_type = compute_type
        self._model = None

    async def transcribe(self, utt: Utterance, language: Language) -> Transcript:
        return await _transcribe_in_thread(self._run, utt, language)

    def _run(self, pcm: bytes, language: Language) -> str:
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self._model_size, device="cpu", compute_type=self._compute_type)
        segments, _info = self._model.transcribe(_float32(pcm), language=language,
                                                 initial_prompt=self._prompt, word_timestamps=self._words)
        segments = list(segments)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        if is_phantom(text, len(pcm) / 32.0) or echoes_prompt(text, self._prompt):
            return ""
        return Heard(text, None, words_of(segments)) if self._words else text


class MlxWhisperSTT:
    """mlx-whisper on Apple Silicon. Multilingual models only; the language is never auto-detected."""

    def __init__(self, model: str = "mlx-community/whisper-small-mlx", prompt: str | None = INITIAL_PROMPT,
                 strict: bool = False, model_by_language: dict[str, str] | None = None,
                 retry_model: str | None = None, retry_below: float = UNSURE_BELOW, words: bool = False):
        self._model = model
        self._words = words         # word timings, for splitting rows by speaker (room meetings with speaker labels)
        self._retry_model = retry_model      # the larger model that listens again when the first pass is unsure
        self._retry_below = retry_below
        self._by_language = model_by_language or {}   # a larger model for the languages the small one handles badly
        self._prompt = prompt
        self._strict = strict       # meetings: drop low-confidence and invented text instead of showing it
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx-stt")   # mlx streams belong to one thread

    async def transcribe(self, utt: Utterance, language: Language) -> Transcript:
        first = await _transcribe_in_thread(self._run, utt, language, self._pool)
        repo = self._by_language.get(language, self._model)
        if (not first.text or first.confidence is None or first.confidence >= self._retry_below
                or not self._retry_model or self._retry_model == repo):
            return first
        t0 = time.perf_counter()
        second = await _transcribe_in_thread(lambda pcm, lang: self._run(pcm, lang, self._retry_model), utt, language, self._pool)
        better = second.text and (second.confidence or 0.0) > first.confidence
        chosen = second if better else first
        return replace(chosen, stt_ms=first.stt_ms + (time.perf_counter() - t0) * 1000, repaired=bool(better))

    async def warm(self, language: Language) -> None:
        """Load the model for this language now: the first real line took 12 s because it loaded the model."""
        await asyncio.get_running_loop().run_in_executor(self._pool, self._run, _silence(), language)

    def _run(self, pcm: bytes, language: Language, repo: str | None = None) -> str:
        import mlx_whisper

        options: dict = {"condition_on_previous_text": False}     # no drift: a wrong word is not carried into the next segment
        if self._words:
            options["word_timestamps"] = True
        if self._strict:
            options |= {"no_speech_threshold": 0.5, "logprob_threshold": -1.0, "compression_ratio_threshold": 2.2}
        result = mlx_whisper.transcribe(_float32(pcm), path_or_hf_repo=repo or self._by_language.get(language, self._model), language=language,
                                        initial_prompt=self._prompt, **options)
        if self._strict:
            kept = [seg for seg in result.get("segments", [])
                    if not (seg.get("no_speech_prob", 0) > 0.5 and seg.get("avg_logprob", 0) < -0.8)]
            text = " ".join(str(seg.get("text", "")).strip() for seg in kept).strip()
            return "" if is_phantom(text, len(pcm) / 32.0) or echoes_prompt(text, self._prompt) else Heard(text, confidence_of(kept), words_of(kept))
        text = str(result.get("text", "")).strip()
        segments = result.get("segments", [])
        return "" if is_phantom(text, len(pcm) / 32.0) or echoes_prompt(text, self._prompt) else Heard(text, confidence_of(segments), words_of(segments))


def make_stt(name: str, **kw) -> SpeechToText:
    if name == "scripted":
        return ScriptedSTT(**kw)
    if name == "faster-whisper":
        return FasterWhisperSTT(**kw)
    if name == "mlx":
        return MlxWhisperSTT(**kw)
    raise ValueError(f"unknown speech-to-text backend: {name!r}")
