"""ffprobe discovery and output parsing.

Fixtures are real ffprobe output captured from the first 16 KB of test MP4s
generated with FFmpeg — a muxed faststart file, a fragmented video-only file,
a fragmented audio-only file, and a file whose moov sits at the end.
"""

import pytest

from app.analyzer.ffprobe import (
    FFPROBE_INSTALL_HINT,
    TrackInfo,
    codec_label,
    find_ffprobe,
    parse_ffprobe_streams,
    parse_frame_rate,
)


class TestFindFfprobe:
    def test_returns_a_path_or_none(self):
        found = find_ffprobe()
        assert found is None or found.endswith("ffprobe")

    def test_install_hint_names_the_brew_command(self):
        assert "brew install ffmpeg" in FFPROBE_INSTALL_HINT

    def test_install_hint_says_it_will_not_install_for_you(self):
        assert "직접" in FFPROBE_INSTALL_HINT


class TestParseFrameRate:
    @pytest.mark.parametrize(
        "raw,expected",
        [("30/1", 30.0), ("30000/1001", 29.97), ("25/1", 25.0), ("60/1", 60.0)],
    )
    def test_rationals(self, raw, expected):
        assert parse_frame_rate(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "0/0", "garbage", "1/0"])
    def test_unusable_values_yield_none(self, raw):
        assert parse_frame_rate(raw) is None


class TestParseMuxedFixture:
    def test_both_tracks_are_found(self, fixture_text):
        tracks = parse_ffprobe_streams(fixture_text("ffprobe_muxed.json"))
        assert {track.codec_type for track in tracks} == {"video", "audio"}

    def test_video_metadata(self, fixture_text):
        video = next(
            t for t in parse_ffprobe_streams(fixture_text("ffprobe_muxed.json")) if t.is_video
        )
        assert video.codec_name == "h264"
        assert (video.width, video.height) == (1920, 1080)
        assert video.fps == 30.0
        assert video.resolution == "1920x1080"

    def test_audio_metadata(self, fixture_text):
        audio = next(
            t for t in parse_ffprobe_streams(fixture_text("ffprobe_muxed.json")) if t.is_audio
        )
        assert audio.codec_name == "aac"
        assert audio.sample_rate == 44100
        assert audio.channels == 1


class TestParseSingleTrackFixtures:
    def test_video_only_fixture(self, fixture_text):
        tracks = parse_ffprobe_streams(fixture_text("ffprobe_video.json"))
        assert len(tracks) == 1
        assert tracks[0].is_video and tracks[0].codec_name == "h264"

    def test_audio_only_fixture(self, fixture_text):
        tracks = parse_ffprobe_streams(fixture_text("ffprobe_audio.json"))
        assert len(tracks) == 1
        assert tracks[0].is_audio and tracks[0].sample_rate == 44100

    def test_audio_only_fixture_has_no_dimensions(self, fixture_text):
        """An audio track in an mp4 container must not report a resolution."""
        track = parse_ffprobe_streams(fixture_text("ffprobe_audio.json"))[0]
        assert track.width is None and track.resolution is None


class TestParseFailures:
    def test_empty_ffprobe_document_yields_no_tracks(self, fixture_text):
        """What ffprobe emits for a prefix with no readable moov."""
        assert parse_ffprobe_streams(fixture_text("ffprobe_insufficient.json")) == ()

    @pytest.mark.parametrize("payload", ["", "not json", "[]", "null", '{"streams": null}'])
    def test_malformed_output_does_not_raise(self, payload):
        assert parse_ffprobe_streams(payload) == ()

    def test_non_media_track_types_are_skipped(self):
        payload = '{"streams":[{"codec_type":"subtitle","codec_name":"mov_text"},'\
                  '{"codec_type":"data","codec_name":"bin_data"}]}'
        assert parse_ffprobe_streams(payload) == ()

    def test_missing_fields_become_none(self):
        tracks = parse_ffprobe_streams('{"streams":[{"codec_type":"video"}]}')
        assert tracks[0].width is None and tracks[0].fps is None


class TestCodecLabel:
    @pytest.mark.parametrize(
        "raw,expected",
        [("h264", "H.264"), ("hevc", "H.265/HEVC"), ("aac", "AAC"), ("opus", "Opus")],
    )
    def test_known_codecs(self, raw, expected):
        assert codec_label(raw) == expected

    def test_unknown_codec_falls_back_to_its_name(self):
        assert codec_label("weirdcodec") == "WEIRDCODEC"


class TestTrackDescribe:
    def test_video_lines(self):
        lines = TrackInfo("video", "h264", width=1920, height=1080, fps=30).describe()
        assert lines[0] == "Codec: H.264"
        assert "Resolution: 1920x1080" in lines

    def test_audio_lines(self):
        lines = TrackInfo("audio", "aac", sample_rate=48000, channels=2).describe()
        assert "Sample Rate: 48000 Hz" in lines
        assert "Channels: 2" in lines

    def test_audio_never_reports_a_resolution(self):
        lines = TrackInfo("audio", "aac", sample_rate=48000, channels=2).describe()
        assert not any("Resolution" in line for line in lines)
