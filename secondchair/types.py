"""Shared types. Every module talks through these, so they stay small and stable."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SAMPLE_RATE = 16_000          # Hz, mono, signed 16-bit little endian
FRAME_MS = 20                 # one audio frame
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2

Language = Literal["en", "de", "it"]


@dataclass(frozen=True)
class Utterance:
    """One stretch of speech cut out by the VAD, with its audio."""
    pcm: bytes
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class Transcript:
    text: str
    language: Language
    start_ms: int
    end_ms: int
    stt_ms: float = 0.0       # time the speech-to-text step took
    confidence: float | None = None   # how sure the speech model is of its words, 0 to 1 (None: the backend does not say)
    repaired: bool = False            # the words come from a second, larger model because the first was unsure
    words: tuple[tuple[int, int, str], ...] = ()   # (start ms, end ms, word) in stream time, when the backend was asked for them


@dataclass(frozen=True)
class GateDecision:
    kind: Literal["new_question", "follow_up", "continuation", "ignore"]
    text: str                 # normalized question text (empty for ignore); for a follow-up it includes the earlier question
    reason: str = ""
    own: str = ""             # what was just said, without the earlier question (follow-ups and continuations)


@dataclass
class Answer:
    """The layered answer shown on the dashboard (see docs/ARCHITECTURE.md, readability budget)."""
    headline: str = ""
    bullets: list[str] = field(default_factory=list)
    approach: list[str] = field(default_factory=list)
    detail: str = ""
    commands: list[str] = field(default_factory=list)
    followups: list[str] = field(default_factory=list)
    source: Literal["prepared", "live", "manual"] = "live"
    entry_id: str | None = None   # knowledge-base entry when the answer is prepared


@dataclass(frozen=True)
class AnswerEvent:
    """A streamed piece of an answer. The headline arrives first."""
    kind: Literal["headline", "bullet", "approach", "detail", "commands", "followups", "done", "error"]
    value: object = None      # str for headline/detail, list[str] for the rest, dict for done (usage)


@dataclass
class Timings:
    """Per-question stage timings in milliseconds, measured from the end of the utterance."""
    vad_end: float = 0.0
    stt_done: float = 0.0
    gate_done: float = 0.0
    lookup_done: float = 0.0
    first_token: float = 0.0
    headline_shown: float = 0.0
    answer_done: float = 0.0
