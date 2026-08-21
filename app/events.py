"""A small fan-out bus for progress events.

The runner emits plain dictionaries. The CLI prints them; the web UI streams
them to the browser. Neither knows about the other.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

HISTORY_LIMIT = 500


class EventBus:
    """Broadcasts events to every subscriber, and remembers recent ones.

    History matters here: a browser that connects mid-run, or reconnects
    after a dropped stream, would otherwise see a blank page during a
    download that is already underway.
    """

    def __init__(self, history_limit: int = HISTORY_LIMIT) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._history: deque[dict[str, Any]] = deque(maxlen=history_limit)

    def publish(self, kind: str, **fields: Any) -> dict[str, Any]:
        event = {"kind": kind, **fields}
        self._history.append(event)
        for queue in tuple(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A subscriber that cannot keep up is dropped rather than
                # allowed to stall the download it is reporting on.
                self._subscribers.discard(queue)
        return event

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    @property
    def history(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._history)

    def clear(self) -> None:
        self._history.clear()
