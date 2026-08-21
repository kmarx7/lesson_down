"""Read track metadata out of a captured MP4 prefix using ffprobe.

Why a prefix is enough: a faststart or fragmented MP4 puts `ftyp` and `moov`
at the front of the file, and `moov` carries every track's codec, dimensions,
sample rate, and channel count. Measured on this machine, 16 KB is sufficient
for faststart and fragmented MP4 alike. A file whose `moov` sits at the end
cannot be identified from a prefix at all — that case reports UNKNOWN rather
than pulling down the whole file.

Nothing here fetches anything. It is handed bytes the browser already
received and writes them to a temporary file for ffprobe to read.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from dataclasses import dataclass

FFPROBE_BINARY = "ffprobe"
FFPROBE_TIMEOUT_SECONDS = 15

FFPROBE_INSTALL_HINT = (
    "ffprobe를 찾을 수 없습니다. FFmpeg를 설치하면 스트림 판별이 가능해집니다.\n"
    "  brew install ffmpeg\n"
    "설치는 직접 실행해 주세요. 이 도구는 설치를 대신 실행하지 않습니다."
)

REASON_NO_FFPROBE = "ffprobe not installed"
REASON_NO_SAMPLE = "no sample bytes captured"
REASON_INSUFFICIENT = "insufficient MP4 metadata"

# Display names for the codecs that actually turn up in lecture video.
_CODEC_LABELS = {
    "h264": "H.264",
    "hevc": "H.265/HEVC",
    "av1": "AV1",
    "vp9": "VP9",
    "vp8": "VP8",
    "aac": "AAC",
    "mp3": "MP3",
    "opus": "Opus",
    "vorbis": "Vorbis",
    "flac": "FLAC",
    "ac3": "AC-3",
}


def find_ffprobe() -> str | None:
    """Absolute path to ffprobe, or None when FFmpeg is not installed."""
    return shutil.which(FFPROBE_BINARY)


def codec_label(codec_name: str) -> str:
    """Human-facing codec name. Unknown codecs fall back to their raw name."""
    return _CODEC_LABELS.get(codec_name.lower(), codec_name.upper() or "-")


def parse_frame_rate(raw: str | None) -> float | None:
    """Turn ffprobe's `30000/1001` rational into 29.97.

    ffprobe reports `0/0` for streams with no meaningful frame rate.
    """
    if not raw:
        return None
    numerator, _, denominator = raw.partition("/")
    try:
        top, bottom = float(numerator), float(denominator or 1)
    except ValueError:
        return None
    if bottom == 0:
        return None
    return round(top / bottom, 3)


def _to_int(value: object) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class TrackInfo:
    """One track inside a media container."""

    codec_type: str
    codec_name: str
    codec_tag: str = ""
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    bit_rate: int | None = None
    sample_rate: int | None = None
    channels: int | None = None

    @property
    def is_video(self) -> bool:
        return self.codec_type == "video"

    @property
    def is_audio(self) -> bool:
        return self.codec_type == "audio"

    @property
    def resolution(self) -> str | None:
        if self.width and self.height:
            return f"{self.width}x{self.height}"
        return None

    def describe(self) -> list[str]:
        """Lines for the summary, matching the track type."""
        lines = [f"Codec: {codec_label(self.codec_name)}"]
        if self.is_video:
            if self.resolution:
                lines.append(f"Resolution: {self.resolution}")
            if self.fps:
                lines.append(f"FPS: {self.fps:g}")
        elif self.is_audio:
            if self.sample_rate:
                lines.append(f"Sample Rate: {self.sample_rate} Hz")
            if self.channels:
                lines.append(f"Channels: {self.channels}")
        if self.bit_rate:
            lines.append(f"Bit rate: {self.bit_rate // 1000} kbps")
        return lines


def parse_ffprobe_streams(payload: str) -> tuple[TrackInfo, ...]:
    """Parse `ffprobe -print_format json -show_streams` output.

    Pure and total: malformed or empty output yields an empty tuple rather
    than raising, because ffprobe emits `{}` for input it cannot decode.
    """
    try:
        document = json.loads(payload)
    except (ValueError, TypeError):
        return ()
    if not isinstance(document, dict):
        return ()

    tracks = []
    for stream in document.get("streams") or []:
        if not isinstance(stream, dict):
            continue
        codec_type = str(stream.get("codec_type", "")).lower()
        if codec_type not in ("video", "audio"):
            continue  # subtitles, data, and attachments are not our concern
        tracks.append(
            TrackInfo(
                codec_type=codec_type,
                codec_name=str(stream.get("codec_name", "")).lower(),
                codec_tag=str(stream.get("codec_tag_string", "")).lower(),
                width=_to_int(stream.get("width")),
                height=_to_int(stream.get("height")),
                fps=parse_frame_rate(stream.get("avg_frame_rate") or stream.get("r_frame_rate")),
                bit_rate=_to_int(stream.get("bit_rate")),
                sample_rate=_to_int(stream.get("sample_rate")),
                channels=_to_int(stream.get("channels")),
            )
        )
    return tuple(tracks)


def parse_duration(payload: str) -> float | None:
    """Read a duration out of `ffprobe -show_format -show_streams` output.

    Prefers the container's own duration and falls back to the longest track,
    because a fragmented MP4 header often reports one but not the other.
    """
    try:
        document = json.loads(payload)
    except (ValueError, TypeError):
        return None
    if not isinstance(document, dict):
        return None

    candidates = [(document.get("format") or {}).get("duration")]
    candidates += [
        stream.get("duration")
        for stream in document.get("streams") or []
        if isinstance(stream, dict)
    ]

    durations = []
    for raw in candidates:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            durations.append(value)
    return max(durations) if durations else None


def format_duration(seconds: float | None) -> str:
    """Seconds as HH:MM:SS."""
    if not seconds or seconds <= 0:
        return "unknown"
    total = int(round(seconds))
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


async def probe_sample(sample: bytes, ffprobe_path: str | None = None) -> tuple[TrackInfo, ...]:
    """Run ffprobe over captured bytes and return the tracks it found.

    Returns an empty tuple when ffprobe is missing, the sample is empty, or
    the prefix does not contain a readable `moov`.
    """
    if not sample:
        return ()
    binary = ffprobe_path or find_ffprobe()
    if binary is None:
        return ()

    handle, path = tempfile.mkstemp(suffix=".mp4")
    try:
        with os.fdopen(handle, "wb") as sample_file:
            sample_file.write(sample)
        process = await asyncio.create_subprocess_exec(
            binary, "-v", "error", "-print_format", "json", "-show_streams", path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(
                process.communicate(), timeout=FFPROBE_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return ()
    except OSError:
        return ()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    return parse_ffprobe_streams(stdout.decode("utf-8", errors="replace"))
