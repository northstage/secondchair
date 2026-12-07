"""The live loop: audio -> utterances -> speech-to-text -> question gate -> knowledge-base lookup ->
answer -> events on the hub.

Utterances are handled one at a time (transcript, gate, then the answer starts as its own task), so
the next utterance is heard while the previous answer streams. A newer question cancels the older
answer task. An error in one question is published as an `error` event and the loop carries on.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import time
from datetime import datetime
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any

from secondchair.buildinfo import build_info
from secondchair.answer.budget import limits, truncate_words
from secondchair.answer.cost import CostMeter
from secondchair.answer.kbindex import KnowledgeBase
from secondchair.answer.clicli import ClaudeCliProvider
from secondchair.answer.provider import AnthropicProvider, NoModelProvider, PreparedProvider
from secondchair.audio.source import FileSource
from secondchair.audio.mac_tap import LIVE_SOURCES, make_live_source
from secondchair.audio.vad import Endpointer, meter, utterances
from secondchair.credentials import resolve_api_key
from secondchair.gate import QuestionGate, join_rest
from secondchair.hub import Hub
from secondchair.screen import ScreenContext, detect_tool, split_text
from secondchair.shots import Shots
from secondchair import speakers as speaker_labels
from secondchair.speakers import roster as speaker_roster
from secondchair.speakers import voiceprint
from secondchair.stt.base import INITIAL_PROMPT, UNSURE_BELOW, make_stt
from secondchair.topics import clean_topic, suggest
from secondchair.types import Timings, Utterance

if TYPE_CHECKING:
    from secondchair.speakers.speakerpass import SpeakerPass

log = logging.getLogger(__name__)

# Provider parts whose value may be a single string or a list; each item is published on its own.
BACKLOG_MAX = 4              # utterances waiting for transcription before a live call skips the oldest
PENDING_MAX = 8              # questions heard while an answer is held
ASK_IMAGES_MAX = 3            # pictures attached to one typed question
SCREEN_IMAGE_CAP = 5          # pictures of the window sent to the model per session (each costs more than text)
IMAGE_MAX_CHARS = 3_000_000   # base64 length
SCREEN_READ_CAP = 60
LEVEL_EVERY_MS = 100      # readings of the shared screen per session (each can cost one model call)
LIST_PARTS = ("bullet", "approach", "commands", "followups")
COST_CAP_ENV = "SECONDCHAIR_COST_CAP_USD"
MEETING_MODEL = "mlx-community/whisper-large-v3-turbo"
MEETING_SEGMENT_MS = 30_000     # a meeting prefers whole sentences
INTERVIEW_SEGMENT_MS = 20_000   # a spoken interview question can run long; cut later than the 12 s default


def _is_jpeg(data: str) -> bool:
    try:
        return base64.b64decode(data, validate=True)[:2] == b"\xff\xd8"
    except (binascii.Error, ValueError):
        return False


def _ms(t0: float) -> float:
    return round((time.monotonic() - t0) * 1000.0, 1)


def _items(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    return [str(item) for item in value]  # type: ignore[attr-defined]


def _entry_id(entry: Any) -> str | None:
    value = entry.get("id") if isinstance(entry, dict) else getattr(entry, "id", None)
    return None if value is None else str(value)


def _timings_dict(timings: Timings) -> dict[str, float]:
    return {
        "vad_end": timings.vad_end,
        "stt_done": timings.stt_done,
        "gate_done": timings.gate_done,
        "lookup_done": timings.lookup_done,
        "first_token": timings.first_token,
        "headline_shown": timings.headline_shown,
        "answer_done": timings.answer_done,
    }


class Pipeline:
    def __init__(
        self,
        source: Any,
        endpointer: Endpointer,
        stt: Any,
        gate: QuestionGate,
        kb: KnowledgeBase,
        provider: Any,
        language: str,
        hub: Hub,
        cost: CostMeter | None = None,
        transcript_path: Path | None = None,
        log_path: Path | None = None,
        capture_path: Path | None = None,
        shots: Shots | None = None,
        speakers: SpeakerPass | None = None,
    ) -> None:
        self.source = source
        self.endpointer = endpointer
        self._peak, self._level_at = 0.0, 0
        self.stt = stt
        self.gate = gate
        self.kb = kb
        self.provider = provider
        self.language = language
        self.hub = hub
        self.cost = cost          # the same meter the provider writes to; read here for the dashboard
        self.transcript_path = transcript_path   # set: transcript-only mode, lines are appended here, no answers
        self.log_path = log_path                 # interview mode: one JSON line per answer and per rating
        self.capture_path = capture_path         # interview mode: every heard line, so the whole call is kept, not only questions
        self.shots = shots                       # a few screenshots of the whole screen during the call (opt-in per call)
        self._shot_tasks: set[asyncio.Task[Any]] = set()
        self.speakers = speakers                 # room meetings: who said what, labelled in one pass at Stop
        self._speaker_task: asyncio.Task[None] | None = None
        self._qid = 0
        self._questions: dict[int, str] = {}
        self._parent: dict[int, int] = {}        # follow-up id -> the question it refines
        self._own: dict[int, str] = {}           # follow-up id -> what was said, without the earlier question
        self._headlines: dict[int, str] = {}
        self._entry_ids: dict[int, str | None] = {}
        self._last_qid: int | None = None        # the question a follow-up would attach to
        self._images: dict[int, list[str]] = {}  # pictures attached to a typed question (kept for its follow-ups)
        self._focus: dict[int, str] = {}         # screen-driven question id -> what to do with the screen
        self._now_ms = 0                         # stream time of the last utterance, for the follow-up window
        self._pictures = 0                       # pictures sent this session, capped by SCREEN_IMAGE_CAP
        self.screen = ScreenContext()            # the shared coding window or whiteboard, when one is read
        self._answer_task: asyncio.Task[None] | None = None
        self._audio_now = 0                  # audio length of the utterance being handled
        self._audio: dict[int, int] = {}     # question id -> audio length, for the answer log
        self._heard_sure: list[tuple[float | None, bool]] = [(None, False)]    # (confidence, repaired) of the utterance being handled
        self._confidence: dict[int, tuple[float | None, bool]] = {}           # question id -> the same, for the answer log
        self._heard: dict[int, tuple[float, float, float]] = {}    # question id -> (vad_end, stt_done, gate_done) as heard
        self._run_task: asyncio.Task[Any] | None = None
        self._listening = False
        self._stopping = False
        # Capture and transcription are separate stages joined by this backlog, so audio keeps being cut into
        # utterances while the speech model is busy. A file is played losslessly (the capture waits); a live call
        # skips the oldest waiting utterance when it falls too far behind, and says so.
        self._backlog: deque[Utterance] = deque()
        self._wake = asyncio.Event()
        self._room = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self._busy = False
        self._lossless = isinstance(source, FileSource)
        self.skipped = 0
        self._composing = False                  # the user is typing a question: new spoken ones wait like under Hold
        self._held: int | None = None            # the question whose answer stays on screen
        self._pending: list[dict[str, Any]] = []   # questions heard while holding, answered on request
        self._pid = 0

    # ------------------------------------------------------------------ state

    @property
    def listening(self) -> bool:
        return self._listening

    def cost_summary(self) -> dict[str, Any]:
        if self.cost is None:
            return {}
        return {
            "usd": round(self.cost.total_usd, 6),
            "calls": self.cost.calls,
            "input_tokens": self.cost.input_tokens,
            "output_tokens": self.cost.output_tokens,
            "cap_usd": self.cost.cap_usd,
            "over_cap": self.cost.over_cap,
        }

    # --------------------------------------------------------------- lifecycle

    async def run(self) -> None:
        """Listen to the source until it ends or stop() is called."""
        self._run_task = asyncio.current_task()
        self._stopping = False
        self._set_listening(True)
        asyncio.create_task(self.warm_stt())
        worker = asyncio.create_task(self._worker())
        snapper = None
        if self.shots is not None:
            self.shots.begin()
            snapper = asyncio.create_task(self.shots.run(lambda event: self.hub.publish(event, record=False)))
        try:
            async for utt in utterances(self.source, self.endpointer, self._on_frame):
                if self._stopping:
                    break
                await self._enqueue(utt)
            await self._drained.wait()
            await self.idle()
        except asyncio.CancelledError:
            if not self._stopping:
                raise
        finally:
            worker.cancel()
            if snapper is not None:
                snapper.cancel()
            self._backlog.clear()
            self._drained.set()
            self._publish_backlog()
            self._run_task = None
            self._set_listening(False)
            if self.speakers is not None and self.transcript_path is not None and self.speakers.seconds > 0:
                self._speaker_task = asyncio.create_task(self._label_speakers(self.transcript_path))

    async def _enqueue(self, utt: Utterance) -> None:
        """Hand an utterance to the transcription worker without ever stalling the capture of a live call."""
        while len(self._backlog) >= BACKLOG_MAX:
            if not self._lossless:
                lost = self._backlog.popleft()
                self.skipped += 1
                seconds = round((lost.end_ms - lost.start_ms) / 1000, 1)
                self._log({"type": "skipped", "start_ms": lost.start_ms, "seconds": seconds})
                self._publish({"type": "skipped", "count": self.skipped, "seconds": seconds})
                break
            self._room.clear()
            await self._room.wait()
        self._backlog.append(utt)
        self._drained.clear()
        self._wake.set()
        self._publish_backlog()

    async def _worker(self) -> None:
        while True:
            while not self._backlog:
                self._wake.clear()
                await self._wake.wait()
            utt = self._backlog.popleft()
            self._room.set()
            self._busy = True
            self._publish_backlog()
            try:
                await self._on_utterance(utt)
            finally:
                self._busy = False
                if not self._backlog:
                    self._drained.set()
                self._publish_backlog()

    async def warm_stt(self) -> None:
        """Have the speech model for the current language loaded before the first real line (a failure is not fatal)."""
        warm = getattr(self.stt, "warm", None)
        if warm is None:
            return
        try:
            await warm(self.language)
        except Exception:  # noqa: BLE001 - the first line then loads the model itself, as before
            log.exception("speech model warm-up failed")

    def _publish_backlog(self) -> None:
        self.hub.publish({"type": "backlog", "waiting": len(self._backlog), "busy": self._busy}, record=False)

    def _on_frame(self, level: float, now_ms: int) -> None:
        """Publish the loudest frame of every LEVEL_EVERY_MS as a meter reading (not kept in the history)."""
        self._peak = max(self._peak, level)
        if now_ms - self._level_at >= LEVEL_EVERY_MS:
            self._level_at = now_ms
            self.hub.publish({"type": "level", "level": round(meter(self._peak), 3)}, record=False)
            self._peak = 0.0

    def stop(self) -> None:
        """Stop listening and cancel the answer in progress. Typed questions still work afterwards."""
        self._stopping = True
        if self._run_task is not None and not self._run_task.done():
            self._run_task.cancel()
        self._cancel_answer()

    async def idle(self) -> None:
        """Wait until no answer is in progress. A superseded answer counts as finished."""
        while (task := self._answer_task) is not None and not task.done():
            await asyncio.wait({task})

    async def ask(self, text: str, mode: str = "auto", replace: int | None = None,
                  images: list[str] | None = None) -> int:
        """Start an answer to a typed question. Returns the question id without waiting for the answer.
        `mode`: "follow_up" refines the current question, "new" starts a fresh thread, "auto" decides by the words.
        `replace`: a heard question that was misheard; the typed text takes its place and is answered again."""
        text = text.strip()
        if not text:
            raise ValueError("question is empty")
        if replace is not None:
            return self.correct(replace, text)
        images = self._take_pictures(images or [])
        if mode == "new":
            self.new_topic()
        if mode == "follow_up" or (mode == "auto" and self.gate.would_follow(text, self.language)):
            decision = self.gate.attach(text, self._now_ms)
            return self._start_question(decision.text, "follow_up", time.monotonic(), Timings(), own=decision.own,
                                        images=images)
        self.gate.adopt(text, self._now_ms)     # a spoken follow-up now attaches to what was typed
        return self._start_question(text, "manual", time.monotonic(), Timings(), images=images)

    def _take_pictures(self, images: list[str]) -> list[str]:
        """Check pictures that come with a typed question and count them against the session cap."""
        if len(images) > ASK_IMAGES_MAX:
            raise ValueError(f"at most {ASK_IMAGES_MAX} pictures per question")
        for image in images:
            if len(image) > IMAGE_MAX_CHARS or not _is_jpeg(image):
                raise ValueError("a picture is not a usable JPEG")
        if len(images) > self.pictures_left:
            raise ValueError(f"picture limit reached ({SCREEN_IMAGE_CAP} per session); the question works as text")
        self._pictures += len(images)
        return images

    def set_composing(self, on: bool) -> None:
        """The user started or stopped typing a question: while typing, new spoken questions wait as chips."""
        self._composing = on

    @property
    def _holding(self) -> bool:
        return self._held is not None or self._composing

    def correct(self, qid: int, text: str) -> int:
        """A heard question was wrong: take `text` in its place and answer it again in the same slot."""
        old = self._questions.get(qid)
        if old is None:
            raise ValueError("unknown question")
        parent = self._parent.get(qid)
        full = text
        if parent is not None:
            self._own[qid] = text
            full = f"{self._questions[parent]} Follow-up: {text}"
        self._questions[qid] = full
        self._log({"type": "corrected", "id": qid, "was": old, "now": full})
        if qid == self._last_qid:
            self.gate.adopt(full, self._now_ms)
        self._cancel_answer()
        self._publish({"type": "reset", "id": qid, "topic": None, "text": text})
        self._answer_task = asyncio.create_task(self._answer(qid, full, time.monotonic(), Timings()))
        return qid

    def _continue(self, qid: int, words: str, t0: float, timings: Timings) -> None:
        """The interviewer paused mid-question and went on: the rest completes the question in its own slot and the
        answer to the half question is replaced."""
        shown = self._own.get(qid, self._questions[qid])
        text = join_rest(shown, words)
        parent = self._parent.get(qid)
        if parent is not None:
            self._own[qid] = text
        full = f"{self._questions[parent]} Follow-up: {text}" if parent is not None else text
        self._questions[qid] = full
        self._audio[qid] = self._audio.get(qid, 0) + self._audio_now
        self._log({"type": "continued", "id": qid, "added": words, "now": full})
        self._cancel_answer()
        self._publish({"type": "reset", "id": qid, "topic": None, "text": text})
        self._answer_task = asyncio.create_task(self._answer(qid, full, t0, timings))

    # --------------------------------------------------------------- internals

    def _publish(self, event: dict[str, Any]) -> None:
        self.hub.publish(event)

    def _set_listening(self, on: bool) -> None:
        self._listening = on
        self._publish({"type": "listening", "on": on})

    def _cancel_answer(self) -> None:
        task = self._answer_task
        if task is not None and not task.done():
            task.cancel()

    async def _on_utterance(self, utt: Utterance) -> None:
        t0 = time.monotonic()
        timings = Timings(vad_end=0.0)
        try:
            transcript = await self.stt.transcribe(utt, self.language)
            timings.stt_done = _ms(t0)
            text = transcript.text.strip()
            if not text:
                self._log({"type": "ignored", "reason": "empty", "stt_ms": timings.stt_done})
                return
            unsure = transcript.confidence is not None and transcript.confidence < UNSURE_BELOW
            self._heard_sure[0] = (transcript.confidence, transcript.repaired)
            heard: dict[str, Any] = {"type": "transcript", "text": text, "language": self.language, "final": True,
                                     "stt_ms": timings.stt_done}
            self._audio_now = utt.end_ms - utt.start_ms       # logged with the question: speech cut short shows here
            if transcript.confidence is not None:       # only backends that score their words
                heard.update(confidence=transcript.confidence, unsure=unsure, repaired=transcript.repaired)
            self._publish(heard)
            if self.transcript_path is not None:
                self._save_line(utt, text, self.transcript_path, transcript.words if self.speakers else ())
                if self.speakers is not None:
                    self.speakers.add(utt)
                return
            if self.capture_path is not None:
                self._save_line(utt, text, self.capture_path)    # before the gate: small talk and statements count too
            self._now_ms = utt.end_ms
            decision = self.gate.decide(text, self.language, utt.end_ms, hold=self._holding, start_ms=utt.start_ms)
            timings.gate_done = _ms(t0)
            if decision.kind == "continuation" and self._last_qid is not None:
                self._continue(self._last_qid, decision.own, t0, timings)
                return
            if decision.kind == "ignore" or not decision.text:
                self._log({"type": "ignored", "reason": "gate", "text": text, "stt_ms": timings.stt_done,
                           "confidence": transcript.confidence, "repaired": transcript.repaired,
                           "audio_ms": self._audio_now})
                return
            if self._holding and decision.kind == "new_question":
                self._add_pending(decision.text)
                return
            self._start_question(decision.text, decision.kind, t0, timings, own=decision.own)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # one bad utterance must not stop listening
            log.exception("utterance failed")
            self._publish({"type": "error", "id": None, "message": f"{type(exc).__name__}: {exc}"})

    def _log(self, record: dict[str, Any]) -> None:
        if self.log_path is None:
            return
        record = {"at": datetime.now().isoformat(timespec="seconds"), "build": build_info()["label"], **record}
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    RATING_TAGS = ("wrong", "too long", "too slow", "missed the question", "vague")

    def rate(self, qid: int, score: int | None = None, tag: str | None = None) -> None:
        """Record the operator's rating of one answer (1 to 5) or a problem tag. Only stored when logging is on."""
        if score is not None and not 1 <= score <= 5:
            raise ValueError("score must be 1 to 5")
        if tag is not None and tag not in self.RATING_TAGS:
            raise ValueError(f"unknown tag: {tag!r}")
        if score is None and tag is None:
            raise ValueError("a score or a tag is needed")
        if not 1 <= qid <= self._qid:
            raise ValueError("unknown question")
        self._log({"type": "rating", "id": qid, "score": score, "tag": tag})

    def _save_line(self, utt: Utterance, text: str, path: Path, words: tuple = ()) -> None:
        line: dict[str, Any] = {"at": datetime.now().isoformat(timespec="seconds"), "start_ms": utt.start_ms,
                                "end_ms": utt.end_ms, "language": self.language, "text": text}
        if words:
            line["words"] = [list(w) for w in words]
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")

    async def _label_speakers(self, path: Path) -> None:
        """The pass at Stop: the speech model is idle now, so the speaker model runs alone, in a thread."""
        self.hub.publish({"type": "speakers", "state": "working", "name": path.stem})
        try:
            result = await asyncio.to_thread(self.speakers.run, path)    # type: ignore[union-attr]
        except Exception as exc:       # labels are a nicety: the transcript is already saved without them
            log.warning("speaker labels failed: %s", type(exc).__name__)
            self.hub.publish({"type": "speakers", "state": "failed", "name": path.stem, "detail": type(exc).__name__})
            return
        self.hub.publish({"type": "speakers", "state": "done", "name": path.stem, **result})

    async def speakers_done(self) -> None:
        """Wait for the pass at Stop, if one runs (tests, and a clean shutdown)."""
        if self._speaker_task is not None:
            await asyncio.wait({self._speaker_task})

    def steer(self, qid: int, topic: str) -> None:
        """Answer question `qid` again with a confirmed topic. The old answer is cleared and replaced in place."""
        topic = clean_topic(topic)
        text = self._questions.get(qid)
        if text is None:
            raise ValueError("unknown question")
        self._log({"type": "steer", "id": qid, "topic": topic})
        self._cancel_answer()
        self._publish({"type": "reset", "id": qid, "topic": topic})
        self._answer_task = asyncio.create_task(self._answer(qid, text, time.monotonic(), Timings(), topic))

    async def read_screen(self, *, text: str | None = None, problem: str | None = None, code: str | None = None,
                          output: str | None = None, window_title: str = "", source: str = "paste",
                          image: str | None = None) -> dict[str, Any]:
        """Take a reading of the shared screen (pasted text, or the text the Mac helper read from a window) and answer
        what is new on it: a new problem, changed code, or a new output. Nothing new: no answer and no model call."""
        if self.screen.reads >= SCREEN_READ_CAP:
            raise ValueError("screen read limit reached for this session; clear the screen to start again")
        if image:
            if self._pictures >= SCREEN_IMAGE_CAP:
                raise ValueError(f"picture limit reached ({SCREEN_IMAGE_CAP} per session); text reading still works")
            if len(image) > IMAGE_MAX_CHARS or not _is_jpeg(image):
                raise ValueError("the picture of the window is not a usable JPEG")
        if text and text.strip():
            parts = split_text(text)
            problem, code, output = problem or parts["problem"], code or parts["code"], output or parts["output"]
        changed = self.screen.update(problem=problem, code=code, output=output,
                                     tool=detect_tool(window_title) if window_title else None, source=source)
        if image:
            self._pictures += 1
            self.screen.image = image
            changed = ["image"]
        self._publish({"type": "screen", **self.screen.summary()})
        if self.shots is not None and self.listening and source == "window" and detect_tool(window_title):
            task = asyncio.create_task(self.shots.snap("screen"))      # a coding or whiteboard screen is worth a picture
            self._shot_tasks.add(task)
            task.add_done_callback(self._shot_tasks.discard)
        if not changed:
            return {"changed": [], "id": None}
        if "image" in changed:
            label = "Picture of the window"
            focus = ("The candidate asked you to look at the picture of the shared window (a diagram or whiteboard). "
                     "Say what it shows in one sentence, then the most useful improvement or question to raise.")
        elif "problem" in changed:
            sentence = re.split(r"(?<=[.?!])\s", self.screen.problem.strip(), maxsplit=1)[0]
            label = "Problem: " + (sentence if len(sentence) <= 110 else sentence[:107].rstrip() + "...")
            focus = ("The problem has just appeared on the screen. Give the approach, the complexity, the edge cases "
                     "and the first step to type.")
        elif "code" in changed:
            label = "Review of the code on screen"
            focus = ("The candidate has changed the code. Review it: the most important thing that is wrong or missing, "
                     "and the next step. Do not rewrite it all.")
        else:
            first = self.screen.output.strip().splitlines()[-1] if self.screen.output.strip() else ""
            label = "Output: " + first[:100]
            focus = "The code was just run and printed this output. Give the likely cause and the fix."
        qid = self._start_question(label, "screen", time.monotonic(), Timings(), focus=focus)
        self.gate.adopt(label, self._now_ms)   # the interviewer's clarifications attach to this problem
        return {"changed": changed, "id": qid}

    @property
    def pictures_left(self) -> int:
        return max(0, SCREEN_IMAGE_CAP - self._pictures)

    def clear_screen(self) -> None:
        self.screen.clear()
        self._publish({"type": "screen", **self.screen.summary()})

    def _pictures_for(self, qid: int | None) -> list[str]:
        """Pictures attached to the question, or to the one it refines."""
        while qid is not None:
            if qid in self._images:
                return self._images[qid]
            qid = self._parent.get(qid)
        return []

    def _on_screen(self, qid: int) -> bool:
        """True when the question, or the question it refines, came from the shared screen."""
        while qid is not None:
            if qid in self._focus:
                return True
            qid = self._parent.get(qid)
        return False

    # ------------------------------------------------------------ hold and pending

    def hold(self, on: bool) -> None:
        """Keep the current answer on screen: a new spoken question waits as a pending chip instead of replacing it.
        Follow-ups of the held question, typed questions and screen readings still work."""
        if on:
            if self._last_qid is None:
                raise ValueError("there is no question to hold yet")
            self._held = self._last_qid
        else:
            self._held = None
        self._publish_hold()

    def _publish_hold(self) -> None:
        self._publish({"type": "hold", "on": self._held is not None, "id": self._held})

    def _add_pending(self, text: str) -> None:
        self._pid += 1
        self._pending.append({"pid": self._pid, "text": text})
        del self._pending[:-PENDING_MAX]
        self._log({"type": "pending", "pid": self._pid, "text": text})
        self._publish_pending()

    def _publish_pending(self) -> None:
        self._publish({"type": "pending", "items": [dict(item) for item in self._pending]})

    def answer_pending(self, pid: int) -> int:
        """Answer one waiting question now. It becomes the thread follow-ups attach to (and the held one, when holding)."""
        item = next((p for p in self._pending if p["pid"] == pid), None)
        if item is None:
            raise ValueError("that question is no longer waiting")
        self._pending.remove(item)
        self._publish_pending()
        self.gate.adopt(item["text"], self._now_ms)
        return self._start_question(item["text"], "new_question", time.monotonic(), Timings())

    def dismiss_pending(self, pid: int | None = None) -> None:
        self._pending = [] if pid is None else [p for p in self._pending if p["pid"] != pid]
        self._publish_pending()

    def new_topic(self) -> None:
        """The next question is not a follow-up of the current one."""
        self.gate.new_topic()
        self._last_qid = None

    def detach(self, qid: int) -> None:
        """A follow-up was really a new question: answer what was said on its own, as a question of its own."""
        text = self._own.pop(qid, None)
        if text is None or qid not in self._parent:
            raise ValueError("not a follow-up")
        del self._parent[qid]
        self._questions[qid] = text
        self.gate.adopt(text, self._now_ms)
        self._last_qid = qid
        self._log({"type": "detach", "id": qid})
        self._cancel_answer()
        self._publish({"type": "detach", "id": qid, "text": text})
        vad_end, stt_done, gate_done = self._heard.get(qid, (0.0, 0.0, 0.0))     # the question was heard once: keep its speech time
        self._answer_task = asyncio.create_task(
            self._answer(qid, text, time.monotonic(), Timings(vad_end=vad_end, stt_done=stt_done, gate_done=gate_done)))

    def _start_question(self, text: str, kind: str, t0: float, timings: Timings, own: str = "", focus: str = "",
                        images: list[str] | None = None) -> int:
        self._qid += 1
        qid = self._qid
        self._questions[qid] = text
        if images:
            self._images[qid] = images
        if focus:
            self._focus[qid] = focus
        event: dict[str, Any] = {"type": "question", "id": qid, "text": text, "kind": kind}
        if kind in ("question", "new_question", "follow_up"):       # spoken: say how sure the speech model was
            confidence, repaired = self._heard_sure[0]
            self._confidence[qid] = (confidence, repaired)
            self._audio[qid] = self._audio_now
            event.update(confidence=confidence, repaired=repaired,
                         unsure=confidence is not None and confidence < UNSURE_BELOW)
        self._heard_sure[0] = (None, False)
        if images:
            event["images"] = len(images)
        if kind == "follow_up" and own and self._last_qid is not None:
            # A follow-up stays on the question it refines: its own words are shown, the earlier answer is kept.
            self._parent[qid] = self._last_qid
            self._own[qid] = own
            event.update(text=own, parent=self._last_qid)
        self._last_qid = qid
        self._heard[qid] = (timings.vad_end, timings.stt_done, timings.gate_done)
        self._publish(event)
        if self._held is not None and kind in ("manual", "screen", "new_question") and qid not in self._parent:
            self._held = qid           # asked on purpose while holding: the hold moves to it
            self._publish_hold()
        self._cancel_answer()  # supersede: the older answer stops where it is (a follow-up keeps it on screen)
        self._answer_task = asyncio.create_task(self._answer(qid, text, t0, timings))
        return qid

    async def _answer(self, qid: int, text: str, t0: float, timings: Timings, topic: str | None = None) -> None:
        stream: Any = None
        try:
            lookup = self.kb.lookup(f"{topic} {text}" if topic else text, self.language)
            timings.lookup_done = _ms(t0)
            parent = self._parent.get(qid)

            on_screen = self._on_screen(qid) and self.screen.active
            if topic is None and parent is None and qid not in self._focus and lookup.kind != "prepared":
                topics = suggest(lookup.candidates)
                if topics:
                    self._publish({"type": "topics", "id": qid, "topics": topics})

            prepared = lookup.kind == "prepared" and lookup.entry is not None
            if prepared and parent is not None and _entry_id(lookup.entry) == self._entry_ids.get(parent):
                prepared = False   # the same entry again would just repeat the earlier answer
            pictures = self._pictures_for(qid)
            if on_screen or pictures:
                prepared = False   # the answer depends on what is on the screen, which a stored entry cannot know
            if prepared:
                source = "prepared"
                entry_id = _entry_id(lookup.entry)
                stream = PreparedProvider(lookup.entry).stream(text, self.language, list(lookup.candidates))
            else:
                source = "live"
                entry_id = None
                asked = f"{text}\n(The interviewer is asking about {topic}.)" if topic else text
                before = self._headlines.get(parent) if parent is not None else None
                if before:
                    asked += (f'\n(The last words are a follow-up that clarifies or refines the earlier question. Your earlier '
                              f'answer began: "{before}". Answer only what the follow-up adds, do not repeat the earlier answer.)')
                if qid in self._focus:
                    asked += f"\n({self._focus[qid]})"
                extra = {"context": self.screen.render()} if on_screen else {}
                shown = ([self.screen.image] if on_screen and self.screen.image else []) + pictures
                if shown:
                    extra["images"] = shown
                stream = self.provider.stream(asked, self.language, list(lookup.candidates), **extra)
            self._entry_ids[qid] = entry_id

            lim = limits(self.language)
            counts: dict[str, int] = {}
            usage: dict[str, Any] = {}
            parts: dict[str, Any] = {}
            first = True

            async for event in stream:
                if first:
                    timings.first_token = _ms(t0)
                    first = False
                if event.kind == "error":
                    self._publish({"type": "error", "id": qid, "message": str(event.value)})
                    self._log({"type": "error", "id": qid, "question": text, "message": str(event.value)[:300]})
                    return
                if event.kind == "done":
                    value = event.value if isinstance(event.value, dict) else {}
                    usage = dict(value.get("usage") or {})
                    break
                parts[event.kind] = event.value
                if event.kind == "headline":
                    self._headlines[qid] = str(event.value or "")
                self._publish_part(qid, event.kind, event.value, counts, lim, timings, t0)

            timings.answer_done = _ms(t0)
            self._publish({
                "type": "done",
                "id": qid,
                "source": source,
                "entry_id": entry_id,
                "timings": _timings_dict(timings),
                "usage": usage,
            })
            self._publish({"type": "timings", "id": qid, **_timings_dict(timings)})
            self._log({"type": "answer", "id": qid, "question": text, "source": source, "entry_id": entry_id,
                       "language": self.language, "images": len(self._pictures_for(qid)),
                       "confidence": self._confidence.get(qid, (None, False))[0],
                       "repaired": self._confidence.get(qid, (None, False))[1], "audio_ms": self._audio.get(qid),
                       "model": getattr(self.provider, "model", None) if source == "live" else None,
                       "answer": parts, "timings": _timings_dict(timings), "usage": usage})
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # error isolation: report it and let the next question run
            log.exception("answer %s failed", qid)
            self._publish({"type": "error", "id": qid, "message": f"{type(exc).__name__}: {exc}"})
            self._log({"type": "error", "id": qid, "question": text, "message": f"{type(exc).__name__}: {exc}"[:300]})
        finally:
            aclose = getattr(stream, "aclose", None)
            if aclose is not None:
                await aclose()

    def _publish_part(
        self,
        qid: int,
        kind: str,
        value: object,
        counts: dict[str, int],
        lim: dict[str, int],
        timings: Timings,
        t0: float,
    ) -> None:
        """Publish one provider part. Text is cut to the readability budget before it reaches the screen."""
        if kind == "headline":
            headline = truncate_words(str(value or ""), lim["headline"])
            timings.headline_shown = _ms(t0)
            self._publish({"type": "answer", "id": qid, "part": "headline", "value": headline})
        elif kind == "detail":
            detail = truncate_words(str(value or ""), lim["detail"])
            self._publish({"type": "answer", "id": qid, "part": "detail", "value": detail})
        elif kind in LIST_PARTS:
            for item in _items(value):
                index = counts.get(kind, 0)
                if kind == "bullet" and index >= lim["bullets"]:
                    break
                if kind == "approach" and index >= lim["approach"]:
                    break
                counts[kind] = index + 1
                if kind == "bullet":
                    item = truncate_words(item, lim["bullet"])
                elif kind == "approach":
                    item = truncate_words(item, lim["approach_step"])
                self._publish({"type": "answer", "id": qid, "part": kind, "index": index, "value": item})


def _shots_for(config: Any, log_path: Path | None) -> Shots | None:
    """Screenshots go beside the answer log of a real call; practice runs and transcript-only runs take none."""
    if not getattr(config, "screenshots", False) or log_path is None or getattr(config, "purpose", "live") == "training":
        return None
    minutes = getattr(config, "planned_minutes", None)
    return Shots(log_path.parent / f"{log_path.stem}-shots", planned_s=minutes * 60 if minutes else None)


def _speakers_for(config: Any) -> SpeakerPass | None:
    """Speaker labels run for a room meeting in transcribe mode when the user turned them on in Settings and the
    optional `speakers` extra is installed. The roster is the user plus the names typed before Start."""
    if not getattr(config, "speaker_labels", False) or config.source != "mic" or speaker_labels.available():
        return None
    from secondchair.speakers.diarize import OnnxEmbedder          # numpy and sherpa-onnx: only with the extra
    from secondchair.speakers.speakerpass import SpeakerPass
    people = speaker_roster.build(list(getattr(config, "roster", None) or []), getattr(config, "self_name", None))
    voice = getattr(config, "voice_path", None)
    return SpeakerPass(people, OnnxEmbedder, Path(voice) if voice else voiceprint.default_path())


def build_pipeline(config: Any, hub: Hub, *, api_key: str | None = None, base_url: str | None = None) -> Pipeline:
    """Build the production pipeline from a server Config. Raises ValueError or RuntimeError when the
    configured source or backend is not usable."""
    if config.source in LIVE_SOURCES:
        source = make_live_source(config.source)
    elif config.source != "file":
        raise RuntimeError("device capture is not available in this build; use --source file, tap or blackhole")
    else:
        if not config.audio_path:
            raise ValueError("source 'file' needs an audio path")
        source = FileSource(config.audio_path, realtime=config.replay_realtime)

    transcribe_only = getattr(config, "mode", "interview") == "transcribe"
    transcript_path = None
    speakers = None
    if transcribe_only:
        folder = Path(getattr(config, "transcript_dir", None) or Path.home() / "Documents" / "secondchair" / "transcripts")
        folder.mkdir(parents=True, exist_ok=True)
        transcript_path = folder / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.jsonl"
        vocab = getattr(config, "vocab", None)
        speakers = _speakers_for(config)
        if speakers is not None:
            vocab = speaker_roster.vocabulary(speakers.roster, vocab)      # the names present help Whisper spell them
        stt_kwargs = {"prompt": vocab or None} if config.stt in ("mlx", "faster-whisper") else {}   # the interview hint is not used here
        if speakers is not None and config.stt in ("mlx", "faster-whisper"):
            stt_kwargs["words"] = True        # word timings, to split a row where the speaker changes
        if config.stt == "mlx":
            stt_kwargs["strict"] = True
            stt_kwargs["model"] = getattr(config, "stt_model", None) or MEETING_MODEL
    else:
        # The names of the call go first, then the tool names; both help Whisper spell what it hears.
        hint = ", ".join(x for x in (getattr(config, "vocab", None), INITIAL_PROMPT) if x)
        stt_kwargs = {"prompt": hint} if config.stt in ("mlx", "faster-whisper") else {}
        if config.stt == "mlx":     # German and Italian are weak on the small model; English stays fast
            explicit = getattr(config, "stt_model", None)
            stt_kwargs.update({"model": explicit} if explicit else {"model_by_language": {"de": MEETING_MODEL, "it": MEETING_MODEL}})
            stt_kwargs["retry_model"] = MEETING_MODEL     # an unsure first pass is heard again by the larger model
    log_path = None
    if not transcribe_only and getattr(config, "interview_log_dir", None):
        log_folder = Path(config.interview_log_dir)
        if getattr(config, "purpose", "live") == "training":
            log_folder = log_folder / "training"      # practice runs stay apart from real calls
        log_folder.mkdir(parents=True, exist_ok=True)
        log_path = log_folder / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.jsonl"
    capture_path = None
    if log_path is not None:      # the answer log is on: keep the whole call beside it, in the folder of the transcripts
        folder = Path(getattr(config, "transcript_dir", None) or Path.home() / "Documents" / "secondchair" / "transcripts")
        folder.mkdir(parents=True, exist_ok=True)
        if getattr(config, "purpose", "live") == "training":
            folder = folder / "training"
            folder.mkdir(parents=True, exist_ok=True)
        capture_path = folder / log_path.name
    cap_text = os.environ.get(COST_CAP_ENV)
    cost = CostMeter(cap_usd=float(cap_text) if cap_text else None)
    provider = None
    if not transcribe_only and getattr(config, "prepared_only", False):
        provider = NoModelProvider()           # no question text ever leaves the machine
    elif not transcribe_only and getattr(config, "provider", "api") == "claude-cli":
        provider = ClaudeCliProvider(model=config.model)   # the subscription login, no key and no API spend
    elif not transcribe_only:                  # transcript-only needs no API key and makes no model call
        if api_key is None:
            api_key = resolve_api_key().value     # RuntimeError (key file too open) is reported by the server as 503
        provider = AnthropicProvider(
            model=config.model,
            api_key=api_key,
            base_url=base_url,
            cost=cost,
        )
    return Pipeline(
        source=source,
        endpointer=Endpointer(max_ms=MEETING_SEGMENT_MS) if transcribe_only else Endpointer(max_ms=INTERVIEW_SEGMENT_MS),
        stt=make_stt(config.stt, **stt_kwargs),
        gate=QuestionGate(),
        kb=KnowledgeBase(Path(config.kb_path) if config.kb_path else None),
        provider=provider,
        language=config.language,
        hub=hub,
        cost=cost,
        transcript_path=transcript_path,
        log_path=log_path,
        capture_path=capture_path,
        shots=_shots_for(config, log_path),
        speakers=speakers,
    )
