"""Answer providers and the incremental parser for the streamed answer JSON.

Every provider yields AnswerEvents in schema order: headline, bullet, approach, detail, commands,
followups, then done (value: usage, model, ms) or error (value: message). An error is yielded, never raised.
See docs/ARCHITECTURE.md (AI providers, Near-realtime budget, Readability budget, Reasoning first).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any, Protocol

import anthropic

from secondchair.answer.budget import enforce, limits, truncate_words
from secondchair.answer.cost import CostMeter
from secondchair.answer.kbindex import entry_to_answer
from secondchair.types import Answer, AnswerEvent, Language

log = logging.getLogger(__name__)

KEYS = ("headline", "bullets", "approach", "detail", "commands", "followups")
LIST_KEYS = frozenset({"bullets", "approach", "commands", "followups"})
EVENT_KIND = {"headline": "headline", "bullets": "bullet", "approach": "approach",
              "detail": "detail", "commands": "commands", "followups": "followups"}

LANGUAGE_NAMES = {"en": "English", "de": "German", "it": "Italian"}

SYSTEM_PROMPT = """You are a second chair for a live technical interview. The candidate hears the interviewer's question and needs an answer they can say out loud, in their own words, within seconds.

Sound like an experienced engineer talking in an interview: natural, confident, direct, first person ("I'd start by...", "In practice I'd..."). Complete spoken sentences only. Never fragments, never labels like "Check:" or "Term:", never documentation style, no markdown.

Reply with one JSON object and nothing around it, with exactly these keys in this order: headline, bullets, approach, detail, commands, followups.

- headline: the first sentence the candidate would say, at most {headline} words, that states the answer or the call they would make.
- bullets: an array of 1 to {bullets} strings, each one a complete spoken sentence of at most {bullet} words: what to say next, in the order of speaking.
- approach: an array of 2 to {approach} strings, each a short complete sentence of at most {approach_step} words: the order of reasoning (clarify the scope, state a hypothesis, what to check first and why, the trade-off, the decision). For an open or ambiguous question, the first step is a clarifying question to ask aloud.
- detail: a string of at most {detail} words, a short spoken paragraph in first person: trade-offs and the next step.
- commands: an array of at most 3 shell, kubectl, PromQL or code lines, each on one line. May be empty.
- followups: an array of at most 2 likely next questions, each at most 12 words. May be empty.

Every sentence must be complete and inside its word limit. If it would run over, rephrase it shorter; never let a sentence trail off. Keep the whole object under 250 words. Nothing but the JSON object.

Interviewers mostly judge how the candidate thinks, so show the reasoning. If a claim is uncertain, say so in the text ("probably", "I'd verify this first") so the candidate can say it openly.

Write all text in {language_name}. Keep technical terms in English (kubectl, Pod, Karpenter, Terraform), also inside {language_name} sentences."""

CODING_PROMPT = """A shared screen is part of this interview: a coding problem, the candidate's code, a console, or a whiteboard. Its recognized text is in the user message and may contain recognition mistakes; say so rather than guess when something is unreadable.

Answer for what is on the screen, with the same JSON keys and limits, used like this:
- headline: for a new problem, the approach in one sentence; for the candidate's code, the most important finding; for an error, its likely cause.
- bullets: time and space complexity, the edge cases that matter, and the next step to type, one sentence each.
- approach: the steps in order, as the candidate would explain them aloud.
- commands: a short code sketch in the language shown on screen (or the one the problem asks for), at most 12 lines, one array item per line, plain code without fences. For a review, only the lines that change. Never write out a whole long solution before the candidate has started.
- For a whiteboard or network diagram, name the boxes and labels you can see and explain the flow through them in order.
- If the interviewer's spoken words are a follow-up, answer that follow-up in the context of the problem and the code on screen.
- A picture of the window may be attached (a diagram or whiteboard). Describe only what you can see and say what is unreadable. For an architecture diagram name the weakest or missing part first, then what you would add."""


class ParseError(ValueError):
    """The streamed text is not the answer object we asked for."""


class IncrementalAnswerParser:
    """Reads the answer JSON as it streams and returns each top-level value as soon as it is complete.

    Feed it text in any chunking; the events are the same for every split. String literals are collected
    raw and decoded with the json module once closed, so escape sequences and multi-byte characters that
    straddle a chunk boundary are handled. Unknown keys are skipped. Values are fitted to the readability
    budget for the language as they are emitted.
    """

    def __init__(self, language: Language = "en") -> None:
        self._limits = limits(language)
        self._state = "start"
        self._target = ""          # what the open string belongs to: key, value or item
        self._raw: list[str] = []  # characters of the open string literal, without the quotes
        self._escape = False
        self._key = ""
        self._items: list[str] = []
        self._depth = 0            # nesting inside a skipped value
        self._in_string = False    # inside a string within a skipped value
        self._skip_escape = False
        self._seen: set[str] = set()

    @property
    def done(self) -> bool:
        return self._state == "done"

    def feed(self, text: str) -> list[AnswerEvent]:
        events: list[AnswerEvent] = []
        for ch in text:
            if self._state == "done":
                break
            self._step(ch, events)
        return events

    def finish(self) -> None:
        """Call when the stream has ended. Raises ParseError if the object was not closed."""
        if self._state != "done":
            raise ParseError(f"answer ended before its closing brace (parser state: {self._state})")

    def _step(self, ch: str, events: list[AnswerEvent]) -> None:
        state = self._state
        if state == "start":
            if ch == "{":
                self._state = "key_or_end"
            # anything before the object (a code fence, whitespace) is ignored
        elif state == "key_or_end":
            if ch == '"':
                self._open_string("key")
            elif ch == "}":
                self._state = "done"
            elif ch != "," and not ch.isspace():
                raise ParseError(f"expected a key, got {ch!r}")
        elif state == "colon":
            if ch == ":":
                self._state = "value"
            elif not ch.isspace():
                raise ParseError(f"expected ':', got {ch!r}")
        elif state == "value":
            if ch.isspace():
                return
            if ch == '"':
                self._open_string("value")
            elif ch == "[" and self._key in LIST_KEYS:
                self._items = []
                self._state = "array"
            else:
                self._state = "skip"
                self._depth = 0
                self._in_string = False
                self._step(ch, events)
        elif state == "skip":
            self._skip(ch, events)
        elif state == "str":
            if self._escape:
                self._escape = False
                self._raw.append(ch)
            elif ch == "\\":
                self._escape = True
                self._raw.append(ch)
            elif ch == '"':
                self._close_string(events)
            else:
                self._raw.append(ch)
        elif state == "array":
            if ch == '"':
                self._open_string("item")
            elif ch == "]":
                self._complete(self._key, self._items, events)
                self._state = "after_value"
            elif ch != "," and not ch.isspace():
                raise ParseError(f"array items must be strings, got {ch!r} under {self._key!r}")
        elif state == "after_value":
            if ch == ",":
                self._state = "key_or_end"
            elif ch == "}":
                self._state = "done"
            elif not ch.isspace():
                raise ParseError(f"expected ',' or '}}', got {ch!r}")

    def _skip(self, ch: str, events: list[AnswerEvent]) -> None:
        """Pass over a value we do not use (an unknown key, or an object or number)."""
        if self._in_string:
            if self._skip_escape:
                self._skip_escape = False
            elif ch == "\\":
                self._skip_escape = True
            elif ch == '"':
                self._in_string = False
            return
        if ch == '"':
            self._in_string = True
        elif ch in "{[":
            self._depth += 1
        elif ch in "}]":
            if self._depth == 0:
                # the value was a bare scalar that ends at the enclosing object's closing brace
                self._state = "after_value"
                self._step(ch, events)
                return
            self._depth -= 1
            if self._depth == 0:
                self._state = "after_value"
        elif self._depth == 0 and (ch == "," or ch.isspace()):
            self._state = "after_value"
            self._step(ch, events)

    @property
    def has_headline(self) -> bool:
        return "headline" in self._seen

    def _open_string(self, target: str) -> None:
        self._target = target
        self._raw = []
        self._escape = False
        self._state = "str"

    def _close_string(self, events: list[AnswerEvent]) -> None:
        literal = '"' + "".join(self._raw) + '"'
        try:
            value = json.loads(literal, strict=False)
        except ValueError as exc:
            raise ParseError(f"bad string literal {literal[:60]!r}") from exc
        if self._target == "key":
            self._key = value
            self._state = "colon"
        elif self._target == "item":
            self._items.append(value)
            self._state = "array"
        else:
            if self._key in LIST_KEYS:
                raise ParseError(f"expected an array for {self._key!r}")
            self._complete(self._key, value, events)
            self._state = "after_value"

    def _complete(self, key: str, value: Any, events: list[AnswerEvent]) -> None:
        if key not in KEYS or key in self._seen:
            return
        self._seen.add(key)
        events.append(AnswerEvent(EVENT_KIND[key], self._fit(key, value)))

    def _fit(self, key: str, value: Any) -> Any:
        lim = self._limits
        if key == "headline":
            return truncate_words(value, lim["headline"])
        if key == "detail":
            return truncate_words(value, lim["detail"])
        if key == "bullets":
            return [truncate_words(b, lim["bullet"]) for b in value[: lim["bullets"]]]
        if key == "approach":
            return [truncate_words(s, lim["approach_step"]) for s in value[: lim["approach"]]]
        return list(value)  # commands, followups


PICTURE_PROMPT = """The candidate attached a picture: a screenshot of a question, a chat message, an error, a diagram or a document. Read what matters in it and answer the question that the picture and the typed words ask, with the same JSON keys and limits. Say what is unreadable instead of guessing, and never repeat names or private details from the picture."""


def build_prompt(question: str, language: Language, candidates: list[dict[str, Any]],
                 context: str | None = None, picture: bool = False) -> tuple[list[dict], str]:
    """System blocks (stable per language, cached) and the user message (question plus candidate entries).
    `context` is the recognized text of the shared screen; it switches on the coding instructions."""
    lim = limits(language)
    text = SYSTEM_PROMPT.format(
        language_name=LANGUAGE_NAMES[language],
        headline=lim["headline"], bullets=lim["bullets"], bullet=lim["bullet"],
        approach=lim["approach"], approach_step=lim["approach_step"], detail=lim["detail"],
    )
    system = [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]
    if context:
        system.append({"type": "text", "text": CODING_PROMPT, "cache_control": {"type": "ephemeral"}})
    elif picture:
        system.append({"type": "text", "text": PICTURE_PROMPT, "cache_control": {"type": "ephemeral"}})
    lines = []
    for candidate in candidates[:3]:
        entry = candidate.get("entry") or {}
        lines.append(json.dumps({
            "id": entry.get("id", candidate.get("id")),
            "question": entry.get("question"),
            "headline": entry.get("headline"),
            "bullets": entry.get("bullets"),
            "approach": entry.get("approach"),
            "detail": entry.get("detail"),
        }, ensure_ascii=False))
    related = "\n".join(lines) or "(none)"
    user = (f"Interviewer question: {question}\n\n"
            + (f"{context}\n\n" if context else "")
            + "Related knowledge-base entries (English; use what fits, correct what does not):\n"
            f"{related}")
    return system, user


def user_content(user: str, images: list[str] | None) -> str | list[dict]:
    """The user message; with pictures (base64 JPEG) it becomes image blocks followed by the text."""
    if not images:
        return user
    blocks: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}
                          for data in images]
    return blocks + [{"type": "text", "text": user}]


def _answer_events(answer: Answer) -> list[AnswerEvent]:
    return [
        AnswerEvent("headline", answer.headline),
        AnswerEvent("bullet", list(answer.bullets)),
        AnswerEvent("approach", list(answer.approach)),
        AnswerEvent("detail", answer.detail),
        AnswerEvent("commands", list(answer.commands)),
        AnswerEvent("followups", list(answer.followups)),
    ]


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


class AnswerProvider(Protocol):
    def stream(self, question: str, language: Language, candidates: list[dict],
               context: str | None = None, images: list[str] | None = None) -> AsyncIterator[AnswerEvent]:
        ...


class PreparedProvider:
    """Replays a knowledge-base entry as events at once (prepared hits, no model call)."""

    def __init__(self, entry: dict[str, Any]) -> None:
        self.entry = entry

    async def stream(self, question: str, language: Language, candidates: list[dict],
                     context: str | None = None, images: list[str] | None = None) -> AsyncIterator[AnswerEvent]:
        answer = entry_to_answer(self.entry, language)
        for event in _answer_events(enforce(answer, language)):
            yield event
        yield AnswerEvent("done", {"usage": {}, "model": "prepared", "ms": 0.0, "first_token_ms": 0.0})


class NoModelProvider:
    """Prepared answers only: a question without a prepared answer ends here, and nothing is sent to any model."""

    model = None

    async def stream(self, question: str, language: Language, candidates: list[dict],
                     context: str | None = None, images: list[str] | None = None) -> AsyncIterator[AnswerEvent]:
        yield AnswerEvent("error", "No prepared answer for this question, and live answers are off (Settings).")


_RETRYABLE = (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError)


def thinking_params(model: str) -> dict:
    """Request fields that keep thinking from eating the token budget and delaying the headline.
    The API names the off switch per model family (found by calling it), so this is keyed on the family."""
    if "opus" in model:
        return {"thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}
    if "sonnet" in model:
        return {"thinking": {"type": "between_tools"}}
    if "haiku" in model:
        return {"thinking": {"type": "disabled"}}
    return {}


class AnthropicProvider:
    """Streams an answer from the Messages API.

    A retry happens only when the failure came before the first event was yielded, so the consumer never
    sees a headline followed by a second, different answer. Cancelling the consuming task closes the HTTP
    stream because the request runs inside `async with`.
    """

    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None,
                 max_tokens: int = 900, cost: CostMeter | None = None, timeout_s: float = 20.0,
                 retries: int = 1) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.cost = cost
        self.retries = retries
        if api_key is None:
            api_key = os.environ.get("ANTHROPIC_API_KEY")
        # The SDK's own retries are off; retries() below decides, so they can be limited to safe points.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, base_url=base_url,
                                                timeout=timeout_s, max_retries=0)

    async def stream(self, question: str, language: Language, candidates: list[dict],
                     context: str | None = None, images: list[str] | None = None) -> AsyncIterator[AnswerEvent]:
        if self.cost is not None and self.cost.over_cap:
            yield AnswerEvent("error", "cost cap reached for this session")
            return
        system, user = build_prompt(question, language, candidates, context, bool(images))
        attempts = self.retries + 1
        for attempt in range(attempts):
            emitted = False
            try:
                async with aclosing(self._attempt(system, user, language, images)) as events:
                    async for event in events:
                        emitted = True
                        yield event
                return
            except Exception as exc:  # noqa: BLE001 - every failure becomes an error event
                if isinstance(exc, _RETRYABLE) and not emitted and attempt < attempts - 1:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                yield AnswerEvent("error", _describe(exc))
                return

    async def _attempt(self, system: list[dict], user: str, language: Language,
                       images: list[str] | None = None) -> AsyncIterator[AnswerEvent]:
        parser = IncrementalAnswerParser(language)
        started = time.perf_counter()
        first_ms: float | None = None
        async with self._client.messages.stream(
            model=self.model,
            max_tokens=self.max_tokens,
            extra_body=thinking_params(self.model),
            system=system,
            messages=[{"role": "user", "content": user_content(user, images)}],
        ) as stream:
            async for text in stream.text_stream:
                if first_ms is None:
                    first_ms = (time.perf_counter() - started) * 1000
                for event in parser.feed(text):
                    yield event
            message = await stream.get_final_message()
            try:
                parser.finish()
            except ParseError as exc:
                if not (parser.has_headline and message.stop_reason == "max_tokens"):   # only a token-limit cut after the headline is kept
                    raise ParseError(f"{exc} (stop_reason={message.stop_reason}, output_tokens={message.usage.output_tokens})") from exc
                log.warning("answer cut off after the headline: %s (stop_reason=%s)", exc, message.stop_reason)
        usage = {
            "input_tokens": message.usage.input_tokens or 0,
            "output_tokens": message.usage.output_tokens or 0,
            "cache_read_input_tokens": message.usage.cache_read_input_tokens or 0,
            "cache_creation_input_tokens": message.usage.cache_creation_input_tokens or 0,
        }
        if self.cost is not None:
            self.cost.add(self.model, usage["input_tokens"], usage["output_tokens"],
                          usage["cache_read_input_tokens"], usage["cache_creation_input_tokens"])
        yield AnswerEvent("done", {
            "usage": usage,
            "model": message.model,
            "ms": (time.perf_counter() - started) * 1000,
            "first_token_ms": first_ms or 0.0,
        })
