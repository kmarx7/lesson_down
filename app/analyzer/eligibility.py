"""Decide whether a detected stream may be used as a save target.

This module answers one question — is this ordinary, unprotected media the
application is able to handle? — and nothing else. It performs no network
access, opens no files, and starts no downloads.

Two rules shape everything here:

1. UNKNOWN is never promoted to DOWNLOADABLE. Absence of evidence that a
   stream is protected is not evidence that it is not.
2. A signed URL is not DRM. Vimeo's exp / pathsig / hmac / token / signature
   parameters are access control on an otherwise plain MP4. Treating them as
   protection would mark every lecture PROTECTED. Nothing here reads query
   parameters, and nothing here generates, forges, or refreshes a signature.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.analyzer.ffprobe import TrackInfo, codec_label
from app.analyzer.protection_detector import PROTECTED_MESSAGE, ProtectionSignal

# Containers the application can handle once a track is confirmed.
SUPPORTED_EXTENSIONS = frozenset({".mp4", ".m4s", ".m4a", ".m4v", ".mov", ".webm", ".ts", ""})

# Playlists and manifests describe where media lives; they are not media.
MANIFEST_EXTENSIONS = frozenset({".m3u8", ".mpd"})
MANIFEST_CONTENT_TYPES = frozenset(
    {
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "application/dash+xml",
        "application/vnd.ms-sstr+xml",
    }
)

SUPPORTED_VIDEO_CODECS = frozenset({"h264", "hevc", "av1", "vp9", "vp8", "mpeg4"})
SUPPORTED_AUDIO_CODECS = frozenset({"aac", "mp3", "opus", "vorbis", "flac", "ac3", "eac3"})

# How each detection point reads in a report.
_SIGNAL_REASONS = {
    "eme": "Encrypted Media Extensions detected.",
    "mp4-boxes": "Encrypted media metadata detected.",
    "license-request": "DRM license request detected.",
    "manifest": "Content protection declared in manifest.",
}


class Eligibility(str, Enum):
    """Whether a stream may be offered as a save target."""

    DOWNLOADABLE = "DOWNLOADABLE"
    PROTECTED = "PROTECTED"
    UNSUPPORTED = "UNSUPPORTED"
    UNKNOWN = "UNKNOWN"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class EligibilityVerdict:
    """A decision plus the reasoning behind it."""

    status: Eligibility
    reasons: tuple[str, ...] = ()

    @property
    def is_downloadable(self) -> bool:
        return self.status is Eligibility.DOWNLOADABLE

    @property
    def is_protected(self) -> bool:
        return self.status is Eligibility.PROTECTED

    def describe(self) -> str:
        """The Eligibility / Reason block in the summary."""
        lines = ["Eligibility:", str(self.status), "", "Reason:"]
        lines.extend(self.reasons or ("No reason recorded.",))
        if self.is_protected:
            lines.extend(["", PROTECTED_MESSAGE])
        return "\n".join(lines)


def _signal_reason(signal: ProtectionSignal) -> str:
    return _SIGNAL_REASONS.get(signal.detector, f"Protection signal: {signal.detail}")


def _is_manifest(extension: str, content_types: tuple[str, ...]) -> bool:
    return extension in MANIFEST_EXTENSIONS or any(
        content_type in MANIFEST_CONTENT_TYPES for content_type in content_types
    )


def _unsupported_codecs(tracks: tuple[TrackInfo, ...]) -> tuple[str, ...]:
    unsupported = []
    for track in tracks:
        allowed = SUPPORTED_VIDEO_CODECS if track.is_video else SUPPORTED_AUDIO_CODECS
        if track.codec_name and track.codec_name not in allowed:
            unsupported.append(codec_label(track.codec_name))
    return tuple(unsupported)


def assess(
    *,
    tracks: tuple[TrackInfo, ...] = (),
    protection_signals: tuple[ProtectionSignal, ...] = (),
    extension: str = "",
    content_types: tuple[str, ...] = (),
    unknown_reason: str | None = None,
) -> EligibilityVerdict:
    """Classify one stream.

    Checked in order, because the order encodes the safety policy: protection
    outranks everything, an unhandleable format is settled before metadata is
    consulted, and missing metadata falls to UNKNOWN rather than through to
    DOWNLOADABLE.
    """
    if protection_signals:
        reasons = tuple(dict.fromkeys(_signal_reason(s) for s in protection_signals))
        return EligibilityVerdict(Eligibility.PROTECTED, reasons)

    if _is_manifest(extension, content_types):
        return EligibilityVerdict(
            Eligibility.UNSUPPORTED,
            ("Playlist or manifest, not a media container.",),
        )

    if extension and extension not in SUPPORTED_EXTENSIONS:
        return EligibilityVerdict(
            Eligibility.UNSUPPORTED, (f"Unsupported container '{extension}'.",)
        )

    if not tracks:
        reason = unknown_reason or "No track metadata available."
        return EligibilityVerdict(
            Eligibility.UNKNOWN,
            (f"Could not identify the stream: {reason}", "Not treated as downloadable."),
        )

    unsupported = _unsupported_codecs(tracks)
    if unsupported:
        return EligibilityVerdict(
            Eligibility.UNSUPPORTED,
            (f"Unsupported codec: {', '.join(unsupported)}.",),
        )

    container = extension.lstrip(".").upper() or "media"
    kinds = "".join(
        label
        for label, present in (
            ("video", any(t.is_video for t in tracks)),
            ("audio", any(t.is_audio for t in tracks)),
        )
        if present
    )
    descriptor = {
        "videoaudio": "Standard %s media stream." % container,
        "video": "Standard %s video stream." % container,
        "audio": "Standard %s audio stream." % container,
    }[kinds]

    return EligibilityVerdict(
        Eligibility.DOWNLOADABLE,
        (descriptor, "No protection signal detected."),
    )
