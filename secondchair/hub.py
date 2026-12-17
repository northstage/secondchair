"""Fan-out of pipeline events to dashboard clients.

Every event is a plain dict. The hub keeps the last HISTORY events so a client that connects late
gets a snapshot first. Each subscriber has its own bounded queue; when a client falls behind, its
oldest pending event is dropped so the pipeline never waits on a slow browser.
"""
from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

HISTORY = 50
QUEUE_SIZE = 256


class Hub:
    def __init__(self, history: int = HISTORY, queue_size: int = QUEUE_SIZE) -> None:
        self._history: deque[dict[str, Any]] = deque(maxlen=history)
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.dropped = 0

    def publish(self, event: dict[str, Any], record: bool = True) -> None:
        """Record the event and hand it to every subscriber. Never blocks. `record=False` is for a stream of
        short-lived readings (the audio level) that must not push real events out of the history."""
        if record:
            self._history.append(event)
        for queue in list(self._subscribers):
            if queue.full():
                queue.get_nowait()          # drop this client's oldest pending event
                self.dropped += 1
            queue.put_nowait(event)

    def clear(self) -> None:
        """Forget the retained history, so a client that connects later starts from an empty page."""
        self._history.clear()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def snapshot(self) -> list[dict[str, Any]]:
        """The retained history, oldest first. Call it in the same step as subscribe() so no event is missed."""
        return list(self._history)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
