"""Energy-based endpointing: cuts the frame stream into utterances at pauses."""
from __future__ import annotations

import math
import operator
from collections import deque
from collections.abc import AsyncIterator, Callable

from secondchair.audio.source import AudioSource, samples
from secondchair.types import FRAME_MS, Utterance

PREROLL_MS = 200
SPLIT_WINDOW_MS = 3000    # at the length cap, look this far back for a dip in the level to cut at
SPLIT_DIP = 0.5           # a dip is a frame below this share of the window's mean level
MIN_THRESHOLD = 60.0      # RMS in s16 units; below this is never speech (a Mac with a low output volume taps speech at 200-800)
HANGOVER_SHARE = 0.5      # inside speech, a frame above this share of the threshold still counts as speech: no cut in a dip
NOISE_FACTOR = 3.0        # speech must be this many times louder than the noise floor
NOISE_ALPHA = 0.05        # how fast the floor follows unvoiced frames
INITIAL_NOISE = 50.0


def rms(pcm: bytes) -> float:
    values = samples(pcm)
    if not values:
        return 0.0
    return math.sqrt(sum(map(operator.mul, values, values)) / len(values))


class Endpointer:
    """Feed one frame at a time; get an Utterance back when speech ends.

    `now_ms` is the start time of the frame. An utterance starts PREROLL_MS before the first
    voiced frame, runs until `silence_ms` of silence after the last voiced frame, and is cut
    at `max_ms`. Its `end_ms` is the end of the last voiced frame; its pcm also holds the
    trailing silence. Utterances with less than `min_speech_ms` of voice are dropped.

    A long monologue has no 700 ms pause. At the cap the cut goes to the quietest frame of the last
    `SPLIT_WINDOW_MS` when that frame is a clear dip (a breath, a comma), and the rest of the frames start the next
    utterance, so words are not cut in half. Without a dip the cut is hard, as before.
    """

    def __init__(self, silence_ms: int = 700, max_ms: int = 12_000, min_speech_ms: int = 200,
                 threshold: float | None = None):
        self._silence_ms = silence_ms
        self._max_ms = max_ms
        self._min_speech_ms = min_speech_ms
        self._threshold = threshold          # fixed RMS threshold; None means adaptive
        self._noise = INITIAL_NOISE
        # The onset frame is appended before the check, so one extra slot keeps PREROLL_MS before it.
        self._preroll: deque[bytes] = deque(maxlen=PREROLL_MS // FRAME_MS + 1)
        self._reset()

    def feed(self, frame: bytes, now_ms: int) -> Utterance | None:
        level = rms(frame)
        voiced = self._voiced(level) or (self._active and level >= HANGOVER_SHARE * self._threshold_now())
        if not self._active:
            self._preroll.append(frame)
            if not voiced:
                return None
            self._active = True
            self._frames = list(self._preroll)
            self._levels = [0.0] * (len(self._frames) - 1)
            self._flags = [False] * (len(self._frames) - 1)
            self._start_ms = now_ms - (len(self._frames) - 1) * FRAME_MS
        else:
            self._frames.append(frame)
        self._levels.append(level)
        self._flags.append(voiced)
        if voiced:
            self._voiced_ms += FRAME_MS
            self._trail_ms = 0
            self._last_voiced_end = now_ms + FRAME_MS
        else:
            self._trail_ms += FRAME_MS
        if self._trail_ms >= self._silence_ms:
            return self._finish()
        if len(self._frames) * FRAME_MS >= self._max_ms:
            split, utt = self._split()
            return utt if split else self._finish()
        return None

    def flush(self, now_ms: int) -> Utterance | None:
        """End of stream: close the open utterance, if any. `now_ms` caps its end time."""
        if not self._active:
            return None
        self._last_voiced_end = min(self._last_voiced_end, now_ms)
        return self._finish()

    def _threshold_now(self) -> float:
        return self._threshold if self._threshold is not None else max(self._noise * NOISE_FACTOR, MIN_THRESHOLD)

    def _voiced(self, level: float) -> bool:
        if level >= self._threshold_now():
            return True
        if self._threshold is None and not self._active:      # the floor follows silence, never the tail of speech
            self._noise += NOISE_ALPHA * (level - self._noise)
        return False

    def _split(self) -> tuple[bool, Utterance | None]:
        """Cut at a dip near the end and keep the frames after it as the start of the next utterance.
        Returns (whether it cut, the utterance before the cut or None when that held too little speech)."""
        window = SPLIT_WINDOW_MS // FRAME_MS
        tail = self._levels[-window:]
        if len(tail) < 2:
            return False, None
        quietest = min(range(len(tail)), key=tail.__getitem__)
        if tail[quietest] > SPLIT_DIP * (sum(tail) / len(tail)):
            return False, None
        cut = len(self._levels) - len(tail) + quietest + 1          # frames before the cut belong to this utterance
        if cut >= len(self._frames):
            return False, None
        voiced_head = sum(self._flags[:cut]) * FRAME_MS
        utt = None
        if voiced_head >= self._min_speech_ms:
            utt = Utterance(pcm=b"".join(self._frames[:cut]), start_ms=self._start_ms,
                            end_ms=min(self._last_voiced_end, self._start_ms + cut * FRAME_MS))
        self._start_ms += cut * FRAME_MS
        self._frames, self._levels, self._flags = self._frames[cut:], self._levels[cut:], self._flags[cut:]
        self._voiced_ms = sum(self._flags) * FRAME_MS
        self._trail_ms = 0
        for flag in reversed(self._flags):
            if flag:
                break
            self._trail_ms += FRAME_MS
        return True, utt

    def _finish(self) -> Utterance | None:
        utt = None
        if self._voiced_ms >= self._min_speech_ms:
            utt = Utterance(pcm=b"".join(self._frames), start_ms=self._start_ms,
                            end_ms=self._last_voiced_end)
        self._reset()
        return utt

    def _reset(self) -> None:
        self._frames: list[bytes] = []
        self._levels: list[float] = []
        self._flags: list[bool] = []
        self._active = False
        self._start_ms = 0
        self._voiced_ms = 0
        self._trail_ms = 0
        self._last_voiced_end = 0
        self._preroll.clear()


LEVEL_FULL_SCALE = 8000.0     # RMS (s16 units) shown as a full meter


def meter(level: float) -> float:
    """RMS as 0..1 on a log scale, so quiet speech and loud music both move the meter."""
    return min(1.0, math.log10(1.0 + level) / math.log10(1.0 + LEVEL_FULL_SCALE))


async def utterances(source: AudioSource, endpointer: Endpointer,
                     on_frame: Callable[[float, int], None] | None = None) -> AsyncIterator[Utterance]:
    """`on_frame(rms, now_ms)` is called for every frame, for a level meter."""
    now_ms = 0
    async for frame in source.frames():
        if on_frame is not None:
            on_frame(rms(frame), now_ms)
        utt = endpointer.feed(frame, now_ms)
        now_ms += FRAME_MS
        if utt is not None:
            yield utt
    utt = endpointer.flush(now_ms)
    if utt is not None:
        yield utt


class SileroVad:
    """Placeholder for a Silero VAD endpointer. Not implemented; use Endpointer."""

    def __init__(self) -> None:
        try:
            import silero_vad  # noqa: F401  (optional dependency, imported lazily)
        except ImportError as exc:
            raise NotImplementedError("SileroVad needs the silero_vad package, which is not installed") from exc
        raise NotImplementedError("SileroVad is not implemented yet; use Endpointer")
