"""Local stand-in for the Anthropic Messages API, using only the standard library (asyncio streams).

Serves POST /v1/messages. With "stream": true it sends server-sent events in the Messages streaming
format (message_start, content_block_start, content_block_delta with text_delta, content_block_stop,
message_delta with usage, message_stop). Otherwise it sends one JSON message.

Behaviour is set per instance and can be changed between requests:
  answer           the answer text to stream (str, or a dict that is dumped as JSON); default is a valid answer
  chunk_size       characters per content_block_delta
  delay_ms         pause before each delta after the first
  initial_delay_ms pause before the response starts (time to first byte)
  failure          None | '500' | '429' | 'drop_midstream' (the connection closes before message_stop)
  usage            input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens
  requests         parsed request bodies, in order

Usage:
    async with FakeAnthropic(chunk_size=40) as srv:
        client = AnthropicProvider(model, api_key="test", base_url=srv.base_url)
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

DEFAULT_ANSWER: dict[str, Any] = {
    "headline": "Check the Events and the scheduler's reason before changing the pod.",
    "bullets": [
        "**Events:** kubectl describe shows scheduler reason",
        "**Resources:** requests exceed free node capacity",
        "**Taints:** no node tolerates the taints",
    ],
    "approach": [
        "Clarify which pod and namespace are affected.",
        "Hypothesis: the scheduler cannot place it.",
        "Check events first, then node capacity.",
        "Decide: fix the requests or add capacity.",
    ],
    "detail": ("Pending means the scheduler has not placed the pod on a node yet. Describe the pod and "
               "read the Events section for the reason: usually insufficient CPU or memory, a taint "
               "without a toleration, or an unbound PersistentVolumeClaim."),
    "commands": ["kubectl describe pod web-0 -n app", "kubectl get events -n app --sort-by=.lastTimestamp"],
    "followups": ["What do you do if the events are empty?"],
}

FAILURES = (None, "500", "429", "drop_midstream")
_REASONS = {200: "OK", 404: "Not Found", 429: "Too Many Requests", 500: "Internal Server Error"}


async def _send_json(writer: asyncio.StreamWriter, status: int, obj: Any) -> None:
    body = json.dumps(obj).encode("utf-8")
    head = (f"HTTP/1.1 {status} {_REASONS[status]}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n")
    writer.write(head.encode("latin-1") + body)
    await writer.drain()


async def _send_event(writer: asyncio.StreamWriter, name: str, data: dict[str, Any]) -> None:
    writer.write(f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8"))
    await writer.drain()


class FakeAnthropic:
    def __init__(self, answer: str | dict[str, Any] | None = None, *, chunk_size: int = 16,
                 delay_ms: float = 0.0, initial_delay_ms: float = 0.0, failure: str | None = None,
                 usage: dict[str, int] | None = None, model: str = "claude-fake-1") -> None:
        if failure not in FAILURES:
            raise ValueError(f"unknown failure mode {failure!r}")
        if chunk_size < 1:
            raise ValueError("chunk_size must be at least 1")
        self.answer = answer
        self.chunk_size = chunk_size
        self.delay_ms = delay_ms
        self.initial_delay_ms = initial_delay_ms
        self.failure = failure
        self.usage = {"input_tokens": 1000, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0, **(usage or {})}
        self.model = model
        self.requests: list[dict[str, Any]] = []
        self.disconnects = 0
        self.base_url = ""
        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task] = set()

    async def __aenter__(self) -> FakeAnthropic:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    def _answer_text(self) -> str:
        if self.answer is None:
            return json.dumps(DEFAULT_ANSWER, ensure_ascii=False)
        if isinstance(self.answer, str):
            return self.answer
        return json.dumps(self.answer, ensure_ascii=False)

    def _usage(self, text: str) -> dict[str, int]:
        output = self.usage.get("output_tokens", max(1, len(text) // 4))
        return {**self.usage, "output_tokens": output}

    def _message(self, text: str) -> dict[str, Any]:
        return {
            "id": "msg_fake", "type": "message", "role": "assistant", "model": self.model,
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn", "stop_sequence": None, "usage": self._usage(text),
        }

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            await self._serve(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            self.disconnects += 1
        finally:
            if task is not None:
                self._tasks.discard(task)
            writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        method, path = lines[0].split(" ")[:2]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0"))
        body = await reader.readexactly(length) if length else b""
        if method != "POST" or path != "/v1/messages":
            await _send_json(writer, 404, {"type": "error", "error": {
                "type": "not_found_error", "message": f"no route {method} {path}"}})
            return
        payload = json.loads(body or b"{}")
        self.requests.append(payload)
        if self.initial_delay_ms:
            await asyncio.sleep(self.initial_delay_ms / 1000)
        if self.failure == "500":
            await _send_json(writer, 500, {"type": "error", "error": {
                "type": "api_error", "message": "fake failure"}})
            return
        if self.failure == "429":
            await _send_json(writer, 429, {"type": "error", "error": {
                "type": "rate_limit_error", "message": "fake rate limit"}})
            return
        if not payload.get("stream"):
            await _send_json(writer, 200, self._message(self._answer_text()))
            return
        await self._stream(writer)

    async def _stream(self, writer: asyncio.StreamWriter) -> None:
        text = self._answer_text()
        chunks = [text[i:i + self.chunk_size] for i in range(0, len(text), self.chunk_size)]
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                     b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n")
        await writer.drain()
        start_usage = {**self._usage(text), "output_tokens": 1}
        await _send_event(writer, "message_start", {"type": "message_start", "message": {
            "id": "msg_fake", "type": "message", "role": "assistant", "model": self.model,
            "content": [], "stop_reason": None, "stop_sequence": None, "usage": start_usage}})
        await _send_event(writer, "content_block_start", {
            "type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        for index, chunk in enumerate(chunks):
            if index and self.delay_ms:
                await asyncio.sleep(self.delay_ms / 1000)
            if self.failure == "drop_midstream" and index == len(chunks) // 2:
                return  # the connection is closed by the caller's finally block
            await _send_event(writer, "content_block_delta", {
                "type": "content_block_delta", "index": 0,
                "delta": {"type": "text_delta", "text": chunk}})
        await _send_event(writer, "content_block_stop", {"type": "content_block_stop", "index": 0})
        await _send_event(writer, "message_delta", {
            "type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": self._usage(text)["output_tokens"]}})
        await _send_event(writer, "message_stop", {"type": "message_stop"})
