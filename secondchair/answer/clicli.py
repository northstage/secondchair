"""Live answers through the Claude CLI on the user's Claude subscription (Max), with no API key and no API spend.

A `claude -p` process in stream-json mode answers one question, then is thrown away so the conversation never grows.
One spare process per system prompt is always started ahead, so the start-up cost is paid before the question
arrives: measured warm, the first words came after 0.9 to 1.5 s, close to the API. A spare costs memory (a few
hundred MB), so only the newest system prompt keeps one: switching the interview language starts a new spare.

The CLI reads its login from the macOS keychain, so the server has to run in the user's desktop session (or have
CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`). API variables are removed from its environment on purpose, so
the CLI can never fall back to billing an API key.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import aclosing
from pathlib import Path
from typing import Any

from secondchair.answer.provider import IncrementalAnswerParser, ParseError, build_prompt, user_content
from secondchair.types import AnswerEvent, Language

log = logging.getLogger(__name__)

STRIPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "SECONDCHAIR_API_KEY")
# Thinking is off, as on the API path: a question outside the KB made the CLI think for about 10 s before the first word.
NO_THINKING_ENV = {"CLAUDE_CODE_DISABLE_THINKING": "1", "MAX_THINKING_TOKENS": "0"}
FIRST_EVENT_TIMEOUT_S = 25.0
NOT_LOGGED_IN = ("The Claude CLI is not logged in on this Mac. Open Terminal in the desktop session, run `claude`, "
                 "then /login (or set CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`).")


def find_cli() -> list[str] | None:
    """The command that starts the CLI, or None when it is not installed."""
    found = shutil.which("claude")
    if found is None:
        local = Path.home() / ".local" / "bin" / "claude"
        found = str(local) if local.is_file() else None
    return [found] if found else None


def cli_env(env: dict[str, str] | None = None) -> dict[str, str]:
    kept = {k: v for k, v in (os.environ if env is None else env).items() if k not in STRIPPED_ENV}
    return {**kept, **NO_THINKING_ENV}


async def check_cli(command: Sequence[str] | None = None, timeout_s: float = 10.0) -> str | None:
    """None when the CLI is installed and logged in, else one sentence. No model call, so it costs nothing."""
    command = list(command or find_cli() or [])
    if not command:
        return "The Claude CLI is not installed on this Mac, so live answers cannot work (install Claude Code and log in)."
    try:
        proc = await asyncio.create_subprocess_exec(*command, "auth", "status", stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, env=cli_env())
        out, _ = await asyncio.wait_for(proc.communicate(), timeout_s)
    except (OSError, asyncio.TimeoutError):
        return "The Claude CLI did not answer the login check. Live answers may not work."
    try:
        status = json.loads(out.decode(errors="replace"))
    except ValueError:
        return NOT_LOGGED_IN
    return None if status.get("loggedIn") else NOT_LOGGED_IN


class _Proc:
    """One started CLI process that has not been given a question yet."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process

    def alive(self) -> bool:
        return self.process.returncode is None

    async def close(self) -> None:
        if self.alive():
            try:
                self.process.kill()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(self.process.wait(), 2)
        except asyncio.TimeoutError:
            pass


class ClaudeCliProvider:
    """Same interface as AnthropicProvider (`stream` yields AnswerEvents, headline first); no dollars are involved."""

    def __init__(self, model: str, command: Sequence[str] | None = None, retries: int = 1) -> None:
        self.model = model
        self.retries = retries
        self._command = list(command or find_cli() or ["claude"])
        self._spare: tuple[str, _Proc] | None = None
        self._closed = False               # set by aclose (Stop): no spare is started until warm() is called again

    async def _spawn(self, system_text: str) -> _Proc:
        process = await asyncio.create_subprocess_exec(
            *self._command, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--model", self.model, "--tools", "", "--no-session-persistence",
            "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--system-prompt", system_text,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=cli_env(), limit=1 << 22)
        return _Proc(process)

    async def prewarm(self, system_text: str) -> None:
        """Start the spare for this system prompt now; a spare for another prompt (language) is closed."""
        if self._closed:
            return
        if self._spare is not None:
            text, proc = self._spare
            if text == system_text and proc.alive():
                return
            self._spare = None
            await proc.close()
        self._spare = (system_text, await self._spawn(system_text))

    async def _take(self, system_text: str) -> _Proc:
        if self._spare is not None and self._spare[0] == system_text and self._spare[1].alive():
            proc = self._spare[1]
            self._spare = None
        else:
            proc = await self._spawn(system_text)
        return proc

    async def warm(self, language: Language) -> None:
        """Have a process ready for the next question in this language (the usual prompt, without a screen or picture)."""
        self._closed = False
        system, _ = build_prompt("", language, [])
        await self.prewarm("\n\n".join(block["text"] for block in system))

    async def aclose(self) -> None:
        self._closed = True
        if self._spare is not None:
            _, proc = self._spare
            self._spare = None
            await proc.close()

    async def stream(self, question: str, language: Language, candidates: list[dict],
                     context: str | None = None, images: list[str] | None = None) -> AsyncIterator[AnswerEvent]:
        system, user = build_prompt(question, language, candidates, context, bool(images))
        system_text = "\n\n".join(block["text"] for block in system)
        for attempt in range(self.retries + 1):
            emitted = False
            proc = await self._take(system_text)
            asyncio.ensure_future(self.prewarm(system_text))          # the next question finds a warm process
            try:
                async with aclosing(self._attempt(proc, user, language, images)) as events:
                    async for event in events:
                        emitted = True
                        yield event
                return
            except Exception as exc:  # noqa: BLE001 - every failure becomes an error event
                if not emitted and attempt < self.retries and not isinstance(exc, _NotLoggedIn):
                    await asyncio.sleep(0.2)
                    continue
                yield AnswerEvent("error", str(exc) if isinstance(exc, _NotLoggedIn) else f"{type(exc).__name__}: {exc}"[:300])
                return
            finally:
                await proc.close()

    async def _attempt(self, proc: _Proc, user: str, language: Language,
                       images: list[str] | None) -> AsyncIterator[AnswerEvent]:
        parser = IncrementalAnswerParser(language)
        started = time.perf_counter()
        first_ms: float | None = None
        message = {"type": "user", "message": {"role": "user", "content": user_content(user, images)}}
        assert proc.process.stdin is not None and proc.process.stdout is not None
        proc.process.stdin.write((json.dumps(message) + "\n").encode())
        await proc.process.stdin.drain()
        result: dict[str, Any] | None = None
        while True:
            try:
                line = await asyncio.wait_for(proc.process.stdout.readline(), FIRST_EVENT_TIMEOUT_S)
            except asyncio.TimeoutError as exc:
                raise TimeoutError("the Claude CLI gave no answer in time") from exc
            if not line:
                raise RuntimeError("the Claude CLI stopped before it answered")
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "stream_event":
                delta = (event.get("event") or {}).get("delta") or {}
                if delta.get("type") == "text_delta":
                    if first_ms is None:
                        first_ms = (time.perf_counter() - started) * 1000
                    for out in parser.feed(delta.get("text", "")):
                        yield out
            elif kind == "result":
                result = event
                break
        if result.get("is_error"):
            text = str(result.get("result") or "")
            if "not logged in" in text.lower() or "/login" in text:
                raise _NotLoggedIn(NOT_LOGGED_IN)
            raise RuntimeError(text[:200] or "the Claude CLI reported an error")
        try:
            parser.finish()
        except ParseError as exc:
            if not (parser.has_headline and result.get("stop_reason") == "max_tokens"):
                raise
            log.warning("answer cut off after the headline: %s", exc)
        usage = result.get("usage") or {}
        yield AnswerEvent("done", {
            "usage": {
                "input_tokens": usage.get("input_tokens") or 0,
                "output_tokens": usage.get("output_tokens") or 0,
                "cache_read_input_tokens": usage.get("cache_read_input_tokens") or 0,
                "cache_creation_input_tokens": usage.get("cache_creation_input_tokens") or 0,
            },
            "model": next(iter(result.get("modelUsage") or {}), self.model),
            "ms": (time.perf_counter() - started) * 1000,
            "first_token_ms": first_ms or 0.0,
        })


class _NotLoggedIn(RuntimeError):
    """The CLI has no login: retrying cannot help, and the message tells the user what to do."""
