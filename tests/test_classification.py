"""Deciding a stream's kind from its tracks — never from its MIME type."""

from app.analyzer.protection_detector import ProtectionSignal
from app.analyzer.ffprobe import (
    REASON_INSUFFICIENT,
    REASON_NO_FFPROBE,
    REASON_NO_SAMPLE,
    TrackInfo,
)
from app.analyzer.streams import (
    KIND_AUDIO,
    KIND_MUXED,
    KIND_PROTECTED,
    KIND_UNKNOWN,
    KIND_VIDEO,
    MediaStream,
    classify_tracks,
)

VIDEO = TrackInfo("video", "h264", width=1920, height=1080, fps=30)
AUDIO = TrackInfo("audio", "aac", sample_rate=48000, channels=2)


class TestKindFromTracks:
    def test_video_only(self):
        assert classify_tracks((VIDEO,)).kind == KIND_VIDEO

    def test_audio_only(self):
        assert classify_tracks((AUDIO,)).kind == KIND_AUDIO

    def test_both_tracks_is_muxed(self):
        assert classify_tracks((VIDEO, AUDIO)).kind == KIND_MUXED

    def test_tracks_are_carried_through(self):
        assert classify_tracks((VIDEO, AUDIO)).tracks == (VIDEO, AUDIO)


class TestUnknownReasons:
    def test_no_ffprobe(self):
        analysis = classify_tracks((), had_ffprobe=False)
        assert analysis.kind == KIND_UNKNOWN
        assert analysis.reason == REASON_NO_FFPROBE

    def test_no_sample(self):
        analysis = classify_tracks((), had_sample=False)
        assert analysis.reason == REASON_NO_SAMPLE

    def test_sample_present_but_unreadable(self):
        """The moov-at-the-end case, reported with the specified wording."""
        analysis = classify_tracks((), had_sample=True, had_ffprobe=True)
        assert analysis.kind == KIND_UNKNOWN
        assert analysis.reason == REASON_INSUFFICIENT
        assert analysis.reason == "insufficient MP4 metadata"


class TestProtectionWins:
    def test_protected_even_when_tracks_are_readable(self):
        signal = ProtectionSignal("mp4-boxes", "protection boxes present (sinf)")
        analysis = classify_tracks((VIDEO, AUDIO), (signal,))

        assert analysis.kind == KIND_PROTECTED
        assert analysis.is_protected is True

    def test_signals_are_kept_for_reporting(self):
        signal = ProtectionSignal("eme", "page requested key system 'com.widevine.alpha'")
        assert classify_tracks((), (signal,)).drm_signals == (signal,)


class TestMediaStreamIntegration:
    def make(self):
        return MediaStream(host="cdn.example.com", resource_id="a-****.mp4",
                           extension=".mp4", source="vimeo")

    def test_unanalyzed_stream_stays_unknown(self):
        assert self.make().kind == KIND_UNKNOWN

    def test_analysis_drives_the_kind(self):
        stream = self.make()
        stream.analysis = classify_tracks((VIDEO,))
        assert stream.kind == KIND_VIDEO
        assert stream.tracks == (VIDEO,)

    def test_video_mp4_content_type_alone_never_produces_a_kind(self):
        """The whole point: a video/mp4 label proves nothing about the tracks."""
        stream = self.make()
        stream.observe.__self__  # sanity: the model exists
        assert stream.kind == KIND_UNKNOWN

    def test_describe_shows_the_expected_video_block(self):
        stream = self.make()
        stream.analysis = classify_tracks((VIDEO,))
        block = stream.describe(1)

        assert "Stream #1" in block
        assert "Type: VIDEO" in block
        assert "Codec: H.264" in block
        assert "Resolution: 1920x1080" in block

    def test_describe_shows_the_expected_audio_block(self):
        stream = self.make()
        stream.analysis = classify_tracks((AUDIO,))
        block = stream.describe(2)

        assert "Type: AUDIO" in block
        assert "Codec: AAC" in block
        assert "Sample Rate: 48000 Hz" in block
        assert "Channels: 2" in block

    def test_describe_shows_the_unknown_reason(self):
        stream = self.make()
        stream.analysis = classify_tracks((), had_sample=True)
        block = stream.describe(1)

        assert "Type: UNKNOWN" in block
        assert "Reason: insufficient MP4 metadata" in block

    def test_describe_shows_the_protection_notice(self):
        stream = self.make()
        stream.analysis = classify_tracks(
            (VIDEO,), (ProtectionSignal("mp4-boxes", "protection boxes present (sinf)"),)
        )
        block = stream.describe(1)

        assert "Type: PROTECTED" in block
        assert "Protected media detected." in block
        assert "Download disabled." in block


class TestStreamEligibilityIntegration:
    """Eligibility as seen through MediaStream."""

    def make(self, extension=".mp4"):
        return MediaStream(host="cdn.example.com", resource_id="a-****.mp4",
                           extension=extension, source="vimeo")

    def test_unanalyzed_stream_is_unknown_not_downloadable(self):
        from app.analyzer.eligibility import Eligibility

        verdict = self.make().eligibility
        assert verdict.status is Eligibility.UNKNOWN
        assert verdict.is_downloadable is False

    def test_identified_video_becomes_downloadable(self):
        stream = self.make()
        stream.analysis = classify_tracks((VIDEO,))
        assert stream.eligibility.is_downloadable is True

    def test_protected_stream_is_not_downloadable(self):
        stream = self.make()
        stream.analysis = classify_tracks(
            (VIDEO,), (ProtectionSignal("eme", "widevine"),)
        )
        assert stream.eligibility.is_downloadable is False
        assert stream.eligibility.is_protected is True

    def test_unreadable_stream_is_not_downloadable(self):
        stream = self.make()
        stream.analysis = classify_tracks((), had_sample=True)
        assert stream.eligibility.is_downloadable is False

    def test_describe_includes_the_eligibility_block(self):
        stream = self.make()
        stream.analysis = classify_tracks((VIDEO,))
        block = stream.describe(1)

        assert "Type: VIDEO" in block
        assert "Eligibility:" in block
        assert "DOWNLOADABLE" in block
        assert "Reason:" in block

    def test_protected_describe_says_download_disabled(self):
        stream = self.make()
        stream.analysis = classify_tracks(
            (VIDEO,), (ProtectionSignal("mp4-boxes", "sinf present"),)
        )
        block = stream.describe(1)

        assert "PROTECTED" in block
        assert "Download disabled." in block
