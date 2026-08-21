"""Watch a browser context for media responses.

Listens at the *context* level, not the page level: the Vimeo player lives in
an iframe, and iframe traffic never reaches a page-level handler.

Nothing here fetches, replays, or stores a URL. It observes what the browser
already did because the user pressed play. The one thing it keeps is a small
prefix of each stream's first chunk — the bytes ffprobe needs to identify the
tracks — capped at SAMPLE_LIMIT and never written to disk by this module.
"""

from __future__ import annotations

import asyncio
from typing import Callable, Iterable

from playwright.async_api import BrowserContext, ConsoleMessage, Response

from app.analyzer.protection_detector import (
    ProtectionSignal,
    looks_like_license_request,
    parse_eme_console_message,
    scan_manifest_for_protection,
    scan_sample_for_protection,
)
from app.analyzer.ffprobe import find_ffprobe, probe_sample
from app.analyzer.streams import classify_tracks

from app.analyzer.models import MediaRequest
from app.analyzer.streams import MediaStream, StreamAggregator
from app.analyzer.stream_detector import (
    DEFAULT_DETECTORS,
    MediaDetector,
    build_media_request,
    classify,
    response_facts,
)

# How often to print a liveness line while the same stream keeps chunking.
PROGRESS_EVERY = 25

# Enough for ffprobe to read a faststart or fragmented MP4 header. Measured
# minimum on this machine is 16 KB; 256 KB leaves generous headroom without
# amounting to downloading the media.
SAMPLE_LIMIT = 256 * 1024

# Manifests are small; this is only to bound a pathological response.
MANIFEST_LIMIT = 512 * 1024
_MANIFEST_TYPES = ("mpegurl", "dash+xml", "xml")


class NetworkMonitor:
    """Collects sanitized MediaRequest records from a live browser context."""

    def __init__(
        self,
        detectors: Iterable[MediaDetector] = DEFAULT_DETECTORS,
        on_detect: Callable[[MediaRequest, bool], None] | None = None,
    ) -> None:
        self._detectors = tuple(detectors)
        self._on_detect = on_detect
        self._records: list[MediaRequest] = []
        self._aggregator = StreamAggregator()
        self._context: BrowserContext | None = None
        self._samples: dict[tuple[str, str], bytes] = {}
        # Box-scan findings belong to one stream. Session signals (EME,
        # license requests, manifests) apply to every stream on the page.
        self._sample_signals: dict[tuple[str, str], ProtectionSignal] = {}
        # Live signed URLs, first chunk per stream. In memory only, for the
        # length of this session. Never printed, never written to disk.
        self._urls: dict[tuple[str, str], str] = {}
        self._pending: set[asyncio.Task] = set()
        self._drm_signals: list[ProtectionSignal] = []

    def attach(self, context: BrowserContext) -> None:
        context.on("response", self._handle_response)
        context.on("console", self._handle_console)
        self._context = context

    def detach(self) -> None:
        if self._context is not None:
            for event, handler in (
                ("response", self._handle_response),
                ("console", self._handle_console),
            ):
                try:
                    self._context.remove_listener(event, handler)
                except Exception:
                    # Context already torn down; the listener died with it.
                    pass
            self._context = None

    def _handle_console(self, message: ConsoleMessage) -> None:
        """Pick up the EME init script's report that a key system was asked for."""
        try:
            signal = parse_eme_console_message(message.text)
        except Exception:
            return
        if signal is not None:
            self._add_drm_signal(signal)

    def _add_drm_signal(self, signal: ProtectionSignal) -> None:
        if signal not in self._drm_signals:
            self._drm_signals.append(signal)

    def _handle_response(self, response: Response) -> None:
        """Playwright event handler. Must never raise into the event loop."""
        try:
            self._check_for_license_request(response)
            record = self._inspect(response)
        except Exception:
            return
        if record is None:
            return

        self._records.append(record)
        self._urls.setdefault(record.key, response.url)
        _, is_new = self._aggregator.add(record)

        if self._wants_sample(record):
            self._schedule(self._capture_sample(response, record.key))
        elif self._is_manifest(record.content_type):
            self._schedule(self._capture_manifest(response))

        if self._on_detect is not None:
            self._on_detect(record, is_new)

    def _check_for_license_request(self, response: Response) -> None:
        """DRM detection point: a request aimed at a license server."""
        signal = looks_like_license_request(
            response.url, response.headers.get("content-type", "")
        )
        if signal is not None:
            self._add_drm_signal(signal)

    @staticmethod
    def _is_manifest(content_type: str) -> bool:
        return any(marker in content_type for marker in _MANIFEST_TYPES)

    def _wants_sample(self, record: MediaRequest) -> bool:
        """Sample only the head of a stream we have not sampled yet.

        A chunk from the middle of a file has no `moov` box, so it is useless
        for identification and not worth holding on to.
        """
        if record.key in self._samples or self._is_manifest(record.content_type):
            return False
        return record.range_start in (None, 0)

    def _schedule(self, coroutine) -> None:
        """Run an async follow-up from a synchronous event handler."""
        try:
            task = asyncio.get_running_loop().create_task(coroutine)
        except RuntimeError:
            coroutine.close()
            return
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _capture_sample(self, response: Response, key: tuple[str, str]) -> None:
        """Keep the first bytes of a stream so ffprobe can read its header."""
        try:
            body = await response.body()
        except Exception:
            # Aborted, redirected, or served from cache — nothing to keep.
            return
        if not body or key in self._samples:
            return
        self._samples[key] = body[:SAMPLE_LIMIT]

        signal = scan_sample_for_protection(self._samples[key])
        if signal is not None:
            self._sample_signals[key] = signal

    async def _capture_manifest(self, response: Response) -> None:
        """DRM detection point: protection declared inside a DASH/HLS manifest."""
        try:
            body = await response.body()
        except Exception:
            return
        signal = scan_manifest_for_protection(
            body[:MANIFEST_LIMIT].decode("utf-8", errors="replace")
        )
        if signal is not None:
            self._add_drm_signal(signal)

    def _inspect(self, response: Response) -> MediaRequest | None:
        request = response.request
        facts = response_facts(
            url=response.url,
            method=request.method,
            status=response.status,
            response_headers=response.headers,
            request_headers=request.headers,
        )
        source = classify(facts, self._detectors)
        return build_media_request(facts, source) if source else None

    @property
    def records(self) -> tuple[MediaRequest, ...]:
        return tuple(self._records)

    @property
    def streams(self) -> tuple[MediaStream, ...]:
        """Detected streams, largest first."""
        return self._aggregator.streams

    def url_for(self, stream: MediaStream) -> str | None:
        """The live signed URL the browser used for this stream.

        Handed to a download so it can fetch what the player fetched. It is
        the browser's own URL, obtained by normal playback of an authorized
        page — nothing here generates, forges, or refreshes a signature.
        """
        return self._urls.get((stream.host, stream.resource_id))

    def forget_urls(self) -> None:
        """Drop every retained URL. Call once downloads are done."""
        self._urls.clear()

    @property
    def drm_signals(self) -> tuple[ProtectionSignal, ...]:
        """Session-wide signals only; per-stream findings live on the stream."""
        return tuple(self._drm_signals)

    async def analyze(self) -> None:
        """Identify every detected stream. Run after monitoring stops.

        Kind comes from ffprobe reading real container metadata — never from
        the MIME type or the chunk size.
        """
        if self._pending:
            await asyncio.gather(*tuple(self._pending), return_exceptions=True)

        ffprobe_path = find_ffprobe()

        # EME use, a license request, or a protected manifest means DRM is in
        # play on this page. Which stream it guards is not knowable from those
        # signals alone, so every stream inherits them.
        session_signals = tuple(self._drm_signals)

        for stream in self._aggregator.streams:
            key = (stream.host, stream.resource_id)
            sample = self._samples.get(key, b"")
            tracks = await probe_sample(sample, ffprobe_path) if ffprobe_path else ()

            # This one is specific to this stream's own bytes.
            signals = list(session_signals)
            own = self._sample_signals.get(key)
            if own is not None and own not in signals:
                signals.append(own)

            stream.analysis = classify_tracks(
                tracks,
                tuple(signals),
                had_sample=bool(sample),
                had_ffprobe=ffprobe_path is not None,
            )

    def report(self) -> str:
        """End-of-session summary. Every field already masked."""
        return self._aggregator.report()


def make_console_reporter() -> Callable[[MediaRequest, bool], None]:
    """Print the full block for a new stream, then throttled progress lines.

    A single lecture fires hundreds of chunk requests for the same file. One
    block per chunk would bury the information the user is looking for.
    """
    seen: dict[tuple[str, str], int] = {}

    def report(record: MediaRequest, is_new: bool) -> None:
        count = seen.get(record.key, 0) + 1
        seen[record.key] = count

        if is_new:
            print()
            print(record.summary())
            return
        if count % PROGRESS_EVERY == 0:
            print(f"  … {record.resource_id} +{count} chunks")

    return report
