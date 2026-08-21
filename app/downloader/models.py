"""Data model for saving one media stream.

Nothing here holds a signed URL. A URL lives only in the monitor's in-memory
session map and is passed as an argument when a download runs; it is never
stored on a job, never logged, and never written to disk.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

PART_SUFFIX = ".part"

EXPIRED_MESSAGE = "Media URL expired.\nReload the authorized lecture page and retry."

# Statuses a CDN returns when a signed URL is no longer valid. None of them is
# worked around: the answer is to re-open the lecture page and capture a fresh
# URL through normal playback.
EXPIRY_STATUSES = frozenset({401, 403, 410})


class DownloadStatus(str, Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    def __str__(self) -> str:
        return self.value


class AccessStrategy(str, Enum):
    """How the complete resource can be fetched, established by probing."""

    WHOLE = "whole"                # one GET returns the entire file
    HTTP_RANGE = "http-range"      # server honors a Range request header
    QUERY_RANGE = "query-range"    # the URL carries ?range=start-end
    UNAVAILABLE = "unavailable"    # the whole resource cannot be fetched

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class ResourceProbe:
    """What a real response says about how this resource can be fetched.

    Every field comes from an observed response. Nothing here is assumed.
    """

    strategy: AccessStrategy
    total_bytes: int | None = None
    range_param: str | None = None
    detail: str = ""
    expired: bool = False

    @property
    def can_download(self) -> bool:
        return self.strategy is not AccessStrategy.UNAVAILABLE

    def describe(self) -> str:
        lines = [f"Access strategy: {self.strategy}"]
        if self.total_bytes is not None:
            lines.append(f"Total size: {self.total_bytes:,} bytes")
        else:
            lines.append("Total size: unknown")
        if self.range_param:
            lines.append(f"Range query parameter: {self.range_param}")
        if self.detail:
            lines.append(self.detail)
        return "\n".join(lines)


@dataclass
class DownloadJob:
    """One stream being saved to one file."""

    stream_id: str          # already masked, e.g. 51936d55-****.mp4
    media_type: str         # video / audio / muxed
    destination: Path
    status: DownloadStatus = DownloadStatus.PENDING
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error: str | None = None
    _observers: list = field(default_factory=list, repr=False)

    @property
    def part_path(self) -> Path:
        """Where bytes land until the download completes."""
        return self.destination.with_name(self.destination.name + PART_SUFFIX)

    @property
    def progress_ratio(self) -> float | None:
        if not self.total_bytes:
            return None
        return min(self.downloaded_bytes / self.total_bytes, 1.0)

    @property
    def is_finished(self) -> bool:
        return self.status in (
            DownloadStatus.COMPLETED,
            DownloadStatus.FAILED,
            DownloadStatus.CANCELLED,
        )

    def start(self) -> None:
        self.status = DownloadStatus.DOWNLOADING
        self.started_at = datetime.now(timezone.utc)

    def advance(self, chunk_size: int) -> None:
        self.downloaded_bytes += chunk_size

    def complete(self) -> None:
        self.status = DownloadStatus.COMPLETED
        self.completed_at = datetime.now(timezone.utc)

    def fail(self, reason: str) -> None:
        self.status = DownloadStatus.FAILED
        self.error = reason
        self.completed_at = datetime.now(timezone.utc)

    def cancel(self) -> None:
        self.status = DownloadStatus.CANCELLED
        self.completed_at = datetime.now(timezone.utc)
