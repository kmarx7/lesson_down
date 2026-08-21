"""Fold repeated byte-range requests into one logical stream.

A player fetches the same file dozens of times, each time a different byte
range. models.MediaRequest describes one of those responses; MediaStream here
describes the file they all belong to.

Grouping key is (host, masked resource id). The masked id keeps the leading
characters of the original name, which is enough to tell two streams apart for
the length of a session without retaining anything identifying.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.analyzer.eligibility import EligibilityVerdict, assess
from app.analyzer.ffprobe import (
    REASON_INSUFFICIENT,
    REASON_NO_FFPROBE,
    REASON_NO_SAMPLE,
    TrackInfo,
)
from app.analyzer.models import MediaRequest, format_bytes
from app.analyzer.protection_detector import ProtectionSignal

# A Vimeo CDN response labeled video/mp4 may carry an audio-only track — the
# MIME type describes the container, not what is inside it. Kind is therefore
# never inferred from the content type; it comes from ffprobe or stays unknown.
KIND_UNKNOWN = "unknown"
KIND_VIDEO = "video"
KIND_AUDIO = "audio"
KIND_MUXED = "muxed"          # video and audio in one container
KIND_PROTECTED = "protected"


@dataclass(frozen=True)
class StreamAnalysis:
    """What ffprobe and the DRM detectors concluded about one stream."""

    kind: str = KIND_UNKNOWN
    tracks: tuple[TrackInfo, ...] = ()
    reason: str | None = None
    drm_signals: tuple[ProtectionSignal, ...] = ()

    @property
    def is_protected(self) -> bool:
        return bool(self.drm_signals)


def classify_tracks(
    tracks: tuple[TrackInfo, ...],
    drm_signals: tuple[ProtectionSignal, ...] = (),
    *,
    had_sample: bool = True,
    had_ffprobe: bool = True,
) -> StreamAnalysis:
    """Decide a stream's kind from its tracks. Never from its MIME type.

    Protection wins over everything: a protected stream is reported as such
    even when its tracks are readable, because it must not be downloaded.
    """
    if drm_signals:
        return StreamAnalysis(KIND_PROTECTED, tracks, "protected media", drm_signals)

    if tracks:
        has_video = any(track.is_video for track in tracks)
        has_audio = any(track.is_audio for track in tracks)
        if has_video and has_audio:
            return StreamAnalysis(KIND_MUXED, tracks)
        if has_video:
            return StreamAnalysis(KIND_VIDEO, tracks)
        if has_audio:
            return StreamAnalysis(KIND_AUDIO, tracks)

    if not had_ffprobe:
        return StreamAnalysis(KIND_UNKNOWN, (), REASON_NO_FFPROBE)
    if not had_sample:
        return StreamAnalysis(KIND_UNKNOWN, (), REASON_NO_SAMPLE)
    return StreamAnalysis(KIND_UNKNOWN, (), REASON_INSUFFICIENT)


@dataclass
class MediaStream:
    """One logical media file, assembled from every range request for it."""

    host: str
    resource_id: str
    extension: str
    source: str
    observed_requests: int = 0
    sized_requests: int = 0
    total_observed_bytes: int = 0
    range_min: int | None = None
    range_max: int | None = None
    declared_total_size: int | None = None
    analysis: StreamAnalysis | None = None
    _content_types: dict[str, int] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        """Unknown until an analysis says otherwise.

        Derived rather than stored so a kind can only ever come from
        classify_tracks(), never from a MIME type or a chunk size.
        """
        return self.analysis.kind if self.analysis else KIND_UNKNOWN

    @property
    def tracks(self) -> tuple[TrackInfo, ...]:
        return self.analysis.tracks if self.analysis else ()

    @property
    def is_protected(self) -> bool:
        return bool(self.analysis and self.analysis.is_protected)

    @property
    def eligibility(self) -> EligibilityVerdict:
        """Whether this stream may be offered as a save target.

        Derived, never stored, so it cannot drift out of step with the
        analysis it is based on. An unanalyzed stream is UNKNOWN — never
        downloadable by default.
        """
        if self.analysis is None:
            return assess(
                extension=self.extension,
                content_types=self.content_types,
                unknown_reason="stream not analyzed yet",
            )
        return assess(
            tracks=self.analysis.tracks,
            protection_signals=self.analysis.drm_signals,
            extension=self.extension,
            content_types=self.content_types,
            unknown_reason=self.analysis.reason,
        )

    @property
    def content_types(self) -> tuple[str, ...]:
        """Every distinct content type seen, most frequent first."""
        return tuple(
            content_type
            for content_type, _ in sorted(
                self._content_types.items(), key=lambda item: item[1], reverse=True
            )
        )

    @property
    def average_chunk_size(self) -> int | None:
        """Mean size of the responses whose size was actually known."""
        if not self.sized_requests:
            return None
        return self.total_observed_bytes // self.sized_requests

    @property
    def observed_span(self) -> int | None:
        """Distance from the lowest to the highest byte offset seen."""
        if self.range_min is None or self.range_max is None:
            return None
        return self.range_max - self.range_min + 1

    def observe(self, request: MediaRequest) -> None:
        self.observed_requests += 1

        chunk = request.chunk_size
        if chunk is not None:
            self.sized_requests += 1
            self.total_observed_bytes += chunk

        if request.content_type:
            self._content_types[request.content_type] = (
                self._content_types.get(request.content_type, 0) + 1
            )

        if request.range_start is not None:
            self.range_min = (
                request.range_start
                if self.range_min is None
                else min(self.range_min, request.range_start)
            )
        if request.range_end is not None:
            self.range_max = (
                request.range_end
                if self.range_max is None
                else max(self.range_max, request.range_end)
            )

        if request.total_size is not None:
            self.declared_total_size = request.total_size

    def describe(self, index: int) -> str:
        """The per-stream block in the summary. Every value already masked."""
        content_type = " / ".join(self.content_types) or "-"
        total = format_bytes(self.total_observed_bytes)
        if self.declared_total_size:
            total += f" / {format_bytes(self.declared_total_size)}"

        lines = [f"Stream #{index}", f"Type: {self.kind.upper()}"]

        # A protected stream's reason is stated once, in the Eligibility block.
        if self.analysis and self.analysis.reason and not self.tracks and not self.is_protected:
            lines.append(f"Reason: {self.analysis.reason}")

        for track in self.tracks:
            lines.extend(track.describe())

        verdict = self.eligibility
        lines.extend(["", verdict.describe()])
        if self.analysis and self.analysis.drm_signals:
            lines.extend(f"  - {signal}" for signal in self.analysis.drm_signals)
        lines.append("")

        lines.extend([
            f"Resource ID: {self.resource_id}",
            f"Host: {self.host}",
            f"Content-Type: {content_type}",
            f"Requests: {self.observed_requests}",
            f"Average chunk: {format_bytes(self.average_chunk_size)}",
            f"Total observed: {total}",
        ])
        if self.range_min is not None and self.range_max is not None:
            lines.append(f"Byte range: {self.range_min:,} - {self.range_max:,}")
        return "\n".join(lines)


class StreamAggregator:
    """Routes MediaRequest records into MediaStream buckets."""

    def __init__(self) -> None:
        self._streams: dict[tuple[str, str], MediaStream] = {}

    def add(self, request: MediaRequest) -> tuple[MediaStream, bool]:
        """Record one request. Returns its stream and whether it is new."""
        stream = self._streams.get(request.key)
        is_new = stream is None
        if stream is None:
            stream = MediaStream(
                host=request.host,
                resource_id=request.resource_id,
                extension=request.extension,
                source=request.source,
            )
            self._streams[request.key] = stream

        stream.observe(request)
        return stream, is_new

    @property
    def streams(self) -> tuple[MediaStream, ...]:
        """Streams ordered by how much data was seen, largest first."""
        return tuple(
            sorted(self._streams.values(), key=lambda s: s.total_observed_bytes, reverse=True)
        )

    def __len__(self) -> int:
        return len(self._streams)

    def report(self) -> str:
        """Full summary printed when monitoring ends."""
        streams = self.streams
        if not streams:
            return (
                "Detected Streams: 0\n\n"
                "감지된 미디어 요청이 없습니다.\n"
                "브라우저에서 영상을 재생했는지, 재생이 실제로 시작됐는지 확인하세요."
            )

        blocks = [f"Detected Streams: {len(streams)}"]
        blocks.extend(stream.describe(index) for index, stream in enumerate(streams, start=1))
        downloadable = [s for s in streams if s.eligibility.is_downloadable]
        blocks.append(
            f"저장 대상으로 쓸 수 있는 스트림: {len(downloadable)} / {len(streams)}"
        )

        if any(stream.is_protected for stream in streams):
            blocks.append(
                "보호된 미디어가 포함되어 있습니다. 해당 스트림은 이후 단계에서도 "
                "다운로드 대상에서 제외됩니다."
            )
        elif all(stream.kind == KIND_UNKNOWN for stream in streams):
            blocks.append(
                "모든 스트림이 UNKNOWN입니다. Reason을 확인하세요. "
                "'insufficient MP4 metadata'는 파일의 moov 박스가 앞부분에 없어서 "
                "선두 조각만으로는 판별할 수 없다는 뜻입니다."
            )
        return "\n\n".join(blocks)
