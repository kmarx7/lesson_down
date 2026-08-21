"""Combine a video stream and an audio stream into one MP4.

Three guarantees:

- Inputs are verified before the merge. A file that ffprobe cannot read, or
  that lacks the track it is supposed to supply, is refused rather than fed
  to FFmpeg to fail obscurely.
- The output is verified after the merge. FFmpeg exiting zero is not taken as
  proof; the result is probed for a video track, an audio track, and a
  duration above zero.
- Temporary inputs survive a failure. They are only ever removed after a
  verified success, and only when the caller asks for it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.analyzer.ffprobe import TrackInfo, format_duration
from app.media.ffmpeg import (
    FFMPEG_INSTALL_HINT,
    REASON_NO_FFMPEG,
    CommandResult,
    find_ffmpeg,
    run_ffmpeg,
    safe_path_argument,
)
from app.media.probe import MediaFileInfo, describe_track, probe_file

# Keeping the sources is the safe default while this is still being built.
KEEP_TEMP_FILES_DEFAULT = True

PART_SUFFIX = ".part"


@dataclass(frozen=True)
class MergeResult:
    ok: bool
    output: Path | None = None
    video: TrackInfo | None = None
    audio: TrackInfo | None = None
    duration: float | None = None
    error: str | None = None
    removed_sources: tuple[Path, ...] = ()

    def describe(self) -> str:
        if not self.ok:
            return f"Merge failed.\n\n{self.error or 'unknown error'}"

        lines = ["Merge completed.", ""]
        if self.video:
            lines.append("Video:")
            lines.extend(describe_track(self.video))
            lines.append("")
        if self.audio:
            lines.append("Audio:")
            lines.extend(describe_track(self.audio))
            lines.append("")
        lines.extend(["Duration:", format_duration(self.duration), "", "Output:", str(self.output)])
        return "\n".join(lines)


def build_merge_arguments(video: Path, audio: Path, output: Path) -> list[str]:
    """The FFmpeg argument list. Stream copy — no re-encoding.

    Returned as a list so it can be asserted on in tests and so no part of it
    can ever be interpreted as shell syntax.
    """
    return [
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i", safe_path_argument(video),
        "-i", safe_path_argument(audio),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c", "copy",
        # MP4 needs its index at the front to be seekable before it is complete.
        "-movflags", "+faststart",
        # The container is stated rather than inferred: the merge writes to a
        # .part file first, and FFmpeg cannot guess a muxer from that suffix.
        "-f", "mp4",
        safe_path_argument(output),
    ]


async def _validate_source(path: Path, *, want_video: bool) -> tuple[MediaFileInfo | None, str | None]:
    info = await probe_file(path)
    if not info.ok:
        return None, f"{path.name}: {info.error or 'unreadable'}"

    if want_video and not info.has_video:
        return None, f"{path.name}: no video track (codec_type=video not found)"
    if not want_video and not info.has_audio:
        return None, f"{path.name}: no audio track (codec_type=audio not found)"
    return info, None


async def merge_streams(
    video_path: Path,
    audio_path: Path,
    output_path: Path,
    *,
    keep_sources: bool = KEEP_TEMP_FILES_DEFAULT,
) -> MergeResult:
    """Merge the two files into output_path, verifying before and after."""
    if find_ffmpeg() is None:
        return MergeResult(False, error=f"{REASON_NO_FFMPEG}\n\n{FFMPEG_INSTALL_HINT}")

    video_info, error = await _validate_source(Path(video_path), want_video=True)
    if error:
        return MergeResult(False, error=f"Input rejected — {error}")

    audio_info, error = await _validate_source(Path(audio_path), want_video=False)
    if error:
        return MergeResult(False, error=f"Input rejected — {error}")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Merge into a .part so a failed run cannot leave a broken lecture file.
    working = output.with_name(output.name + PART_SUFFIX)

    result: CommandResult = await run_ffmpeg(
        build_merge_arguments(Path(video_path), Path(audio_path), working)
    )
    if not result.ok:
        working.unlink(missing_ok=True)
        return MergeResult(False, error=f"ffmpeg failed: {result.last_error_line()}")

    verified = await probe_file(working)
    problem = _verification_problem(verified)
    if problem:
        working.unlink(missing_ok=True)
        return MergeResult(False, error=f"Output verification failed — {problem}")

    os.replace(working, output)

    removed: tuple[Path, ...] = ()
    if not keep_sources:
        removed = _remove_sources(Path(video_path), Path(audio_path))

    return MergeResult(
        True,
        output=output,
        video=verified.video_tracks[0],
        audio=verified.audio_tracks[0],
        duration=verified.duration,
        removed_sources=removed,
    )


def _verification_problem(info: MediaFileInfo) -> str | None:
    """Why the merged file is not acceptable, or None when it is."""
    if not info.ok:
        return info.error or "output is unreadable"
    if not info.has_video:
        return "no video stream in the output"
    if not info.has_audio:
        return "no audio stream in the output"
    if not info.duration or info.duration <= 0:
        return "output duration is zero"
    return None


def _remove_sources(*paths: Path) -> tuple[Path, ...]:
    removed = []
    for path in paths:
        try:
            path.unlink()
        except OSError:
            continue  # a source we cannot remove is not a merge failure
        removed.append(path)
    return tuple(removed)
