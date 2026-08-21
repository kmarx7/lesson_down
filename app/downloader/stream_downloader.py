"""Save one non-protected media stream to a local file.

Two parts:

- probe_resource() asks the server how the complete resource can be fetched
  and reports what the responses actually said. Nothing is assumed; if the
  whole resource cannot be fetched by ordinary HTTP, that is reported rather
  than worked around.
- download_stream() fetches it in bounded chunks into a .part file and
  renames on success.

The URL comes from the browser's own playback of an authorized lecture page.
This module never generates, forges, refreshes, or reverse-engineers a
signature, and never bypasses authentication. When a URL expires the answer
is to reload the lecture page, not to route around the expiry.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import urlsplit, urlunsplit

from app.analyzer.models import parse_content_range
from app.downloader.models import (
    EXPIRED_MESSAGE,
    EXPIRY_STATUSES,
    AccessStrategy,
    DownloadJob,
    ResourceProbe,
)
from app.downloader.progress import Progress

# Query parameters a CDN may use to express a byte range in the URL itself.
RANGE_PARAM_NAMES = ("range",)

DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024
PROBE_SPAN = 1  # bytes 0-1; enough to read Content-Range, cheap enough to waste
REQUEST_TIMEOUT_MS = 60_000


@dataclass(frozen=True)
class FetchResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class Fetcher(Protocol):
    """Minimal GET, so the download logic is testable without a browser."""

    async def get(self, url: str, headers: dict[str, str] | None = None) -> FetchResponse: ...


class PlaywrightFetcher:
    """Fetches through the browser context, reusing its login session.

    context.request shares the context's cookie jar, so no cookie is ever
    exported, copied, or written anywhere.
    """

    def __init__(self, context, timeout_ms: int = REQUEST_TIMEOUT_MS) -> None:
        self._context = context
        self._timeout_ms = timeout_ms

    async def get(self, url: str, headers: dict[str, str] | None = None) -> FetchResponse:
        response = await self._context.request.get(
            url, headers=headers or {}, timeout=self._timeout_ms, fail_on_status_code=False
        )
        try:
            body = await response.body()
        finally:
            await response.dispose()
        return FetchResponse(response.status, dict(response.headers), body)


# --- URL rewriting ------------------------------------------------------------
#
# The query string is edited as text rather than parsed and re-encoded. A
# signature covers the exact bytes of the query, and urlencode() would
# normalize percent-encoding and break it.


def strip_range_param(url: str) -> tuple[str, str | None]:
    """Remove a range query parameter. Returns (url, removed parameter name)."""
    parts = urlsplit(url)
    if not parts.query:
        return url, None

    kept: list[str] = []
    found: str | None = None
    for chunk in parts.query.split("&"):
        name = chunk.split("=", 1)[0]
        if found is None and name.lower() in RANGE_PARAM_NAMES:
            found = name
            continue
        kept.append(chunk)

    if found is None:
        return url, None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "&".join(kept), parts.fragment)), found


def with_query_range(url: str, param: str, start: int, end: int) -> str:
    """Set `param=start-end`, replacing an existing value or appending one."""
    parts = urlsplit(url)
    spec = f"{param}={start}-{end}"

    chunks = [chunk for chunk in parts.query.split("&") if chunk] if parts.query else []
    rewritten: list[str] = []
    replaced = False
    for chunk in chunks:
        if not replaced and chunk.split("=", 1)[0] == param:
            rewritten.append(spec)
            replaced = True
        else:
            rewritten.append(chunk)
    if not replaced:
        rewritten.append(spec)

    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, "&".join(rewritten), parts.fragment)
    )


def _content_length(headers: dict[str, str]) -> int | None:
    raw = headers.get("content-length", "")
    return int(raw) if raw.isdigit() else None


def _total_from(headers: dict[str, str]) -> int | None:
    _, _, total = parse_content_range(headers.get("content-range"))
    return total if total is not None else None


# --- Probing ------------------------------------------------------------------


async def probe_resource(fetcher: Fetcher, url: str) -> ResourceProbe:
    """Establish how the complete resource can be fetched, from real responses.

    Tried in order:
      1. the URL with any range parameter removed, plus a Range header
      2. the URL as captured, with its range parameter narrowed

    Step 1 failing with 401/403/410 is informative rather than fatal: it means
    the signature covers the range parameter, so the resource is only
    reachable the way the player reaches it.
    """
    base_url, range_param = strip_range_param(url)

    probe = await _probe_without_range_param(fetcher, base_url)
    if probe is not None:
        return probe

    if range_param is not None:
        probe = await _probe_with_query_range(fetcher, url, range_param)
        if probe is not None:
            return probe

    return ResourceProbe(
        AccessStrategy.UNAVAILABLE,
        range_param=range_param,
        detail="No request returned a usable response for the complete resource.",
    )


async def _probe_without_range_param(fetcher: Fetcher, base_url: str) -> ResourceProbe | None:
    try:
        response = await fetcher.get(base_url, {"Range": f"bytes=0-{PROBE_SPAN}"})
    except Exception as error:
        return ResourceProbe(
            AccessStrategy.UNAVAILABLE, detail=f"Probe request failed: {type(error).__name__}"
        )

    if response.status == 206:
        return ResourceProbe(
            AccessStrategy.HTTP_RANGE,
            total_bytes=_total_from(response.headers),
            detail="Server honors HTTP Range headers on the URL without its range parameter.",
        )

    if response.status == 200:
        return ResourceProbe(
            AccessStrategy.WHOLE,
            total_bytes=_content_length(response.headers),
            detail="Server returns the complete resource in one response.",
        )

    if response.status in EXPIRY_STATUSES:
        # Could be an expired signature, or a signature that covers the range
        # parameter we just removed. The next probe tells them apart.
        return None

    return None


async def _probe_with_query_range(
    fetcher: Fetcher, url: str, range_param: str
) -> ResourceProbe | None:
    narrowed = with_query_range(url, range_param, 0, PROBE_SPAN)
    try:
        response = await fetcher.get(narrowed)
    except Exception as error:
        return ResourceProbe(
            AccessStrategy.UNAVAILABLE, detail=f"Probe request failed: {type(error).__name__}"
        )

    if response.status in EXPIRY_STATUSES:
        return ResourceProbe(
            AccessStrategy.UNAVAILABLE,
            range_param=range_param,
            detail=EXPIRED_MESSAGE,
            expired=True,
        )

    if response.status in (200, 206):
        total = _total_from(response.headers)
        return ResourceProbe(
            AccessStrategy.QUERY_RANGE,
            total_bytes=total,
            range_param=range_param,
            detail=(
                f"Resource is addressed by a '{range_param}' query parameter."
                + ("" if total else " The response did not report a total size.")
            ),
        )

    return ResourceProbe(
        AccessStrategy.UNAVAILABLE,
        range_param=range_param,
        detail=f"Range probe returned HTTP {response.status}.",
    )


# --- Downloading --------------------------------------------------------------


async def download_stream(
    fetcher: Fetcher,
    url: str,
    job: DownloadJob,
    probe: ResourceProbe,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    on_progress: Callable[[Progress], None] | None = None,
    cancel: asyncio.Event | None = None,
) -> DownloadJob:
    """Fetch the complete resource into job.destination.

    Bytes land in a .part file and are renamed on success, so an interrupted
    run never leaves a truncated file wearing the final name.
    """
    if not probe.can_download:
        job.fail(probe.detail or "Resource cannot be fetched.")
        return job

    job.total_bytes = probe.total_bytes
    job.start()
    part = job.part_path
    part.parent.mkdir(parents=True, exist_ok=True)

    def report() -> None:
        if on_progress is not None:
            on_progress(Progress(job.stream_id, job.downloaded_bytes, job.total_bytes))

    try:
        with open(part, "wb") as sink:
            async for chunk in _iter_chunks(fetcher, url, job, probe, chunk_size, cancel):
                sink.write(chunk)
                job.advance(len(chunk))
                report()
    except _Expired:
        job.fail(EXPIRED_MESSAGE)
        return job
    except _Cancelled:
        job.cancel()
        return job
    except (asyncio.CancelledError, KeyboardInterrupt):
        job.cancel()
        raise
    except Exception as error:
        job.fail(f"{type(error).__name__}: {error}")
        return job

    if job.downloaded_bytes == 0:
        job.fail("Server returned no data.")
        return job

    job.total_bytes = job.total_bytes or job.downloaded_bytes
    os.replace(part, job.destination)
    job.complete()
    report()
    return job


class _Expired(Exception):
    """The signed URL stopped being accepted mid-download."""


class _Cancelled(Exception):
    """The caller asked to stop."""


async def _iter_chunks(fetcher, url, job, probe, chunk_size, cancel):
    if probe.strategy is AccessStrategy.WHOLE:
        base_url, _ = strip_range_param(url)
        response = await fetcher.get(base_url)
        _guard(response)
        yield response.body
        return

    offset = 0
    while True:
        if cancel is not None and cancel.is_set():
            raise _Cancelled

        end = offset + chunk_size - 1
        if probe.total_bytes is not None:
            if offset >= probe.total_bytes:
                return
            end = min(end, probe.total_bytes - 1)

        if probe.strategy is AccessStrategy.HTTP_RANGE:
            base_url, _ = strip_range_param(url)
            response = await fetcher.get(base_url, {"Range": f"bytes={offset}-{end}"})
        else:
            response = await fetcher.get(
                with_query_range(url, probe.range_param or "range", offset, end)
            )

        _guard(response)
        if not response.body:
            return

        yield response.body
        offset += len(response.body)

        # Without a declared total, a short response is the end of the file.
        if probe.total_bytes is None and len(response.body) < chunk_size:
            return


def _guard(response: FetchResponse) -> None:
    if response.status in EXPIRY_STATUSES:
        raise _Expired
    if response.status >= 400:
        raise RuntimeError(f"HTTP {response.status}")


def destination_for(directory: Path, index: int, extension: str = ".mp4") -> Path:
    """downloads/temp/stream_001.mp4 — numbered, never named after the URL."""
    suffix = extension if extension.startswith(".") else f".{extension}"
    return directory / f"stream_{index:03d}{suffix}"
