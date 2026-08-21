"""Download progress reporting.

Prints byte counts and percentages. Never prints a URL — the caller supplies
an already-masked stream id.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from app.analyzer.models import format_bytes

DEFAULT_INTERVAL_SECONDS = 0.5


@dataclass(frozen=True)
class Progress:
    """A snapshot of one download."""

    stream_id: str
    downloaded: int
    total: int | None = None

    @property
    def ratio(self) -> float | None:
        if not self.total:
            return None
        return min(self.downloaded / self.total, 1.0)

    def render(self) -> str:
        """One line, sized to what is actually known."""
        if self.total:
            return (
                f"{format_bytes(self.downloaded)} / {format_bytes(self.total)}  "
                f"{self.ratio * 100:.1f}%"
            )
        return f"Downloaded: {format_bytes(self.downloaded)}   Total size: unknown"


def make_console_progress(
    interval: float = DEFAULT_INTERVAL_SECONDS,
    now: Callable[[], float] = time.monotonic,
) -> Callable[[Progress], None]:
    """A reporter that rewrites one line instead of scrolling the terminal.

    Throttled: a chunked download fires hundreds of updates, and printing
    every one costs more than the download does.
    """
    last = {"at": 0.0}

    def report(progress: Progress) -> None:
        finished = progress.total is not None and progress.downloaded >= progress.total
        moment = now()
        if not finished and moment - last["at"] < interval:
            return
        last["at"] = moment
        print(f"\r  {progress.render():<60}", end="", flush=True)
        if finished:
            print()

    return report
