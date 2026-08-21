"""Download eligibility. Fixture-driven, no network and no downloading."""

import pytest

from app.analyzer.eligibility import Eligibility, EligibilityVerdict, assess
from app.analyzer.ffprobe import (
    REASON_INSUFFICIENT,
    REASON_NO_FFPROBE,
    TrackInfo,
    parse_ffprobe_streams,
)
from app.analyzer.protection_detector import (
    ProtectionSignal,
    scan_manifest_for_protection,
    scan_sample_for_protection,
)


@pytest.fixture
def tracks_from(fixture_text):
    return lambda name: parse_ffprobe_streams(fixture_text(name))


# --- 1. 일반 MP4 (video) ------------------------------------------------------

class TestPlainVideoMp4:
    def test_video_mp4_is_downloadable(self, tracks_from):
        verdict = assess(tracks=tracks_from("ffprobe_video.json"), extension=".mp4")
        assert verdict.status is Eligibility.DOWNLOADABLE

    def test_reason_names_the_container(self, tracks_from):
        verdict = assess(tracks=tracks_from("ffprobe_video.json"), extension=".mp4")
        assert "Standard MP4 video stream." in verdict.reasons
        assert "No protection signal detected." in verdict.reasons

    def test_muxed_mp4_is_downloadable(self, tracks_from):
        verdict = assess(tracks=tracks_from("ffprobe_muxed.json"), extension=".mp4")
        assert verdict.status is Eligibility.DOWNLOADABLE
        assert "Standard MP4 media stream." in verdict.reasons


# --- 2. 일반 AUDIO MP4 --------------------------------------------------------

class TestPlainAudioMp4:
    def test_audio_only_is_downloadable(self, tracks_from):
        verdict = assess(tracks=tracks_from("ffprobe_audio.json"), extension=".m4a")
        assert verdict.status is Eligibility.DOWNLOADABLE
        assert "Standard M4A audio stream." in verdict.reasons

    def test_audio_served_as_video_mp4_is_still_downloadable(self, tracks_from):
        """Vimeo labels audio-only streams video/mp4; the tracks decide."""
        verdict = assess(
            tracks=tracks_from("ffprobe_audio.json"),
            extension=".mp4",
            content_types=("video/mp4",),
        )
        assert verdict.status is Eligibility.DOWNLOADABLE


# --- 3. DRM indicator가 있는 sample metadata ----------------------------------

class TestProtectedMedia:
    def test_encrypted_mp4_sample_is_protected(self, fixture_bytes):
        signal = scan_sample_for_protection(fixture_bytes("encrypted_head.bin"))
        verdict = assess(protection_signals=(signal,), extension=".mp4")

        assert verdict.status is Eligibility.PROTECTED
        assert "Encrypted media metadata detected." in verdict.reasons

    def test_protected_dash_manifest_is_protected(self, fixture_text):
        signal = scan_manifest_for_protection(fixture_text("dash_protected.mpd"))
        verdict = assess(protection_signals=(signal,), extension=".mpd")

        assert verdict.status is Eligibility.PROTECTED
        assert "Content protection declared in manifest." in verdict.reasons

    def test_eme_signal_is_protected(self):
        signal = ProtectionSignal("eme", "page requested key system 'com.widevine.alpha'")
        verdict = assess(protection_signals=(signal,), extension=".mp4")

        assert verdict.status is Eligibility.PROTECTED
        assert "Encrypted Media Extensions detected." in verdict.reasons

    def test_license_request_is_protected(self):
        verdict = assess(
            protection_signals=(ProtectionSignal("license-request", "URL contains 'widevine'"),),
            extension=".mp4",
        )
        assert "DRM license request detected." in verdict.reasons

    def test_protection_outranks_readable_tracks(self, tracks_from):
        """Readable metadata must not override a protection signal."""
        verdict = assess(
            tracks=tracks_from("ffprobe_muxed.json"),
            protection_signals=(ProtectionSignal("mp4-boxes", "sinf present"),),
            extension=".mp4",
        )
        assert verdict.status is Eligibility.PROTECTED

    def test_protected_verdict_says_download_disabled(self):
        verdict = assess(
            protection_signals=(ProtectionSignal("eme", "widevine"),), extension=".mp4"
        )
        rendered = verdict.describe()

        assert "Protected media detected." in rendered
        assert "Download disabled." in rendered

    def test_duplicate_signals_do_not_repeat_the_reason(self):
        verdict = assess(
            protection_signals=(
                ProtectionSignal("eme", "widevine"),
                ProtectionSignal("eme", "playready"),
            ),
            extension=".mp4",
        )
        assert verdict.reasons.count("Encrypted Media Extensions detected.") == 1


# --- 4. unsupported format ----------------------------------------------------

class TestUnsupported:
    def test_hls_playlist_is_unsupported_not_unknown(self, fixture_text):
        """A plain playlist carries no protection, but it is not a container."""
        assert scan_manifest_for_protection(fixture_text("hls_playlist.m3u8")) is None
        verdict = assess(extension=".m3u8")

        assert verdict.status is Eligibility.UNSUPPORTED
        assert "Playlist or manifest, not a media container." in verdict.reasons

    def test_dash_manifest_content_type_is_unsupported(self):
        verdict = assess(content_types=("application/dash+xml",))
        assert verdict.status is Eligibility.UNSUPPORTED

    def test_unsupported_codec_is_flagged(self, tracks_from):
        verdict = assess(
            tracks=tracks_from("ffprobe_unsupported_codec.json"), extension=".mp4"
        )
        assert verdict.status is Eligibility.UNSUPPORTED
        assert any("RV40" in reason for reason in verdict.reasons)

    @pytest.mark.parametrize("extension", [".exe", ".zip", ".pdf", ".rm"])
    def test_unsupported_container_extensions(self, extension):
        assert assess(extension=extension).status is Eligibility.UNSUPPORTED


# --- 5. insufficient metadata -------------------------------------------------

class TestInsufficientMetadata:
    def test_empty_ffprobe_output_yields_unknown(self, tracks_from):
        verdict = assess(
            tracks=tracks_from("ffprobe_insufficient.json"),
            extension=".mp4",
            unknown_reason=REASON_INSUFFICIENT,
        )
        assert verdict.status is Eligibility.UNKNOWN
        assert any(REASON_INSUFFICIENT in reason for reason in verdict.reasons)

    def test_missing_ffprobe_yields_unknown(self):
        verdict = assess(extension=".mp4", unknown_reason=REASON_NO_FFPROBE)
        assert verdict.status is Eligibility.UNKNOWN

    def test_unknown_is_never_downloadable(self):
        verdict = assess(extension=".mp4", unknown_reason=REASON_INSUFFICIENT)
        assert verdict.is_downloadable is False

    def test_unknown_says_so_explicitly(self):
        verdict = assess(extension=".mp4")
        assert "Not treated as downloadable." in verdict.reasons

    def test_no_information_at_all_is_unknown(self):
        assert assess().status is Eligibility.UNKNOWN


# --- signed URLs are access control, not DRM ----------------------------------

class TestSignedUrlsAreNotDrm:
    def test_assess_takes_no_url_at_all(self):
        """The signature cannot be misread as protection if it is never seen."""
        import inspect

        assert "url" not in inspect.signature(assess).parameters

    def test_a_stream_from_a_signed_url_is_still_downloadable(self, tracks_from):
        """exp / pathsig / hmac guard access to an otherwise plain MP4."""
        verdict = assess(
            tracks=tracks_from("ffprobe_muxed.json"),
            extension=".mp4",
            content_types=("video/mp4",),
        )
        assert verdict.status is Eligibility.DOWNLOADABLE

    def test_no_signature_machinery_exists_in_the_module(self):
        from pathlib import Path

        source = Path("app/analyzer/eligibility.py").read_text(encoding="utf-8")
        for forbidden in ("hmac", "hashlib", "sign(", "requests", "urlopen"):
            assert forbidden not in source.replace("hmac / token", "")


class TestVerdictRendering:
    def test_downloadable_block_matches_the_specified_shape(self):
        verdict = assess(
            tracks=(TrackInfo("video", "h264", width=1920, height=1080),), extension=".mp4"
        )
        assert verdict.describe() == (
            "Eligibility:\nDOWNLOADABLE\n\nReason:\n"
            "Standard MP4 video stream.\nNo protection signal detected."
        )

    def test_status_renders_as_its_name(self):
        assert str(Eligibility.DOWNLOADABLE) == "DOWNLOADABLE"

    def test_verdict_is_immutable(self):
        verdict = EligibilityVerdict(Eligibility.UNKNOWN)
        with pytest.raises(Exception):
            verdict.status = Eligibility.DOWNLOADABLE
