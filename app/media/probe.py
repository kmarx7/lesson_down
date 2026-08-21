"""Inspect a media file on disk.

Reuses the ffprobe output parsers from app.analyzer.ffprobe rather than
reimplementing them; the difference here is the input — a finished file
instead of a captured byte prefix — and the addition of duration.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from app.analyzer.ffprobe import (
    FFPROBE_TIMEOUT_SECONDS,
    TrackInfo,
    codec_label,
    find_ffprobe,
    format_duration,
    parse_duration,
    parse_ffprobe_streams,
)
from app.media.ffmpeg import safe_path_argument


@dataclass(frozen=True)
class MediaFileInfo:
    """What ffprobe reports about one file."""

    path: Path
    tracks: tuple[TrackInfo, ...] = ()
    duration: float | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.tracks)

    @property
    def video_tracks(self) -> tuple[TrackInfo, ...]:
        return tuple(track for track in self.tracks if track.is_video)

    @property
    def audio_tracks(self) -> tuple[TrackInfo, ...]:
        return tuple(track for track in self.tracks if track.is_audio)

    @property
    def has_video(self) -> bool:
        return bool(self.video_tracks)

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_tracks)

    @property
    def duration_text(self) -> str:
        return format_duration(self.duration)


async def probe_file(path: Path, ffprobe_path: str | None = None) -> MediaFileInfo:
    """Read tracks and duration from a file.

    Never raises: a missing file, an unreadable file, or a missing ffprobe all
    come back as a MediaFileInfo carrying an error.
    """
    target = Path(path)
    if not target.is_file():
        return MediaFileInfo(target, error=f"file not found: {target.name}")

    binary = ffprobe_path or find_ffprobe()
    if binary is None:
        return MediaFileInfo(target, error="ffprobe not installed")

    try:
        process = await asyncio.create_subprocess_exec(
            binary, "-v", "error", "-print_format", "json",
            "-show_streams", "-show_format", safe_path_argument(target),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(
            process.communicate(), timeout=FFPROBE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return MediaFileInfo(target, error="ffprobe timed out")
    except OSError as error:
        return MediaFileInfo(target, error=f"ffprobe failed: {type(error).__name__}")

    payload = stdout.decode("utf-8", errors="replace")
    tracks = parse_ffprobe_streams(payload)
    if not tracks:
        return MediaFileInfo(target, error="no readable media tracks")

    return MediaFileInfo(target, tracks=tracks, duration=parse_duration(payload))


def describe_track(track: TrackInfo) -> list[str]:
    """Summary lines for one track, in the report's shape."""
    if track.is_video:
        lines = [codec_label(track.codec_name)]
        if track.resolution:
            lines.append(track.resolution)
        return lines

    lines = [codec_label(track.codec_name)]
    if track.sample_rate:
        lines.append(f"{track.sample_rate} Hz")
    if track.channels:
        lines.append({1: "Mono", 2: "Stereo"}.get(track.channels, f"{track.channels} channels"))
    return lines
