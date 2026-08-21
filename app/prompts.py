"""Where the run waits for the person driving it.

The workflow has points only a human can pass: logging in, scrolling a course
list into view, pressing play. Those are not automated away, so the code has
to stop and wait — on a terminal in the CLI, on an HTTP request in the web UI.

Both are the same shape, so one runner serves both.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol


class UserGate(Protocol):
    """A point the run cannot pass without the user."""

    async def wait(self, prompt: str) -> Any: ...


class ConsoleGate:
    """Waits on stdin. Used by the CLI."""

    async def wait(self, prompt: str) -> Any:
        return await asyncio.to_thread(input, prompt)


class EventGate:
    """Waits until something else calls release(). Used by the web UI.

    A payload can ride along, which is how a lesson selection made in the
    browser reaches the runner.
    """

    def __init__(self) -> None:
        self._ready = asyncio.Event()
        self._payload: Any = None
        self.prompt: str = ""

    async def wait(self, prompt: str) -> Any:
        self.prompt = prompt
        self._ready.clear()
        self._payload = None
        await self._ready.wait()
        self.prompt = ""
        return self._payload

    def release(self, payload: Any = None) -> None:
        self._payload = payload
        self._ready.set()

    @property
    def waiting(self) -> bool:
        return bool(self.prompt)


class AutoGate:
    """Passes immediately with a fixed payload. For tests."""

    def __init__(self, payload: Any = None) -> None:
        self._payload = payload
        self.prompts: list[str] = []

    async def wait(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        return self._payload
