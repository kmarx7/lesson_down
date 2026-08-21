"""DRM detection points. Detection only — nothing here bypasses anything."""

import pytest

from app.analyzer.protection_detector import (
    EME_WATCH_SCRIPT,
    PROTECTED_MESSAGE,
    looks_like_license_request,
    parse_eme_console_message,
    scan_manifest_for_protection,
    scan_sample_for_protection,
)


class TestSampleScan:
    def test_encrypted_mp4_head_is_flagged(self, fixture_bytes):
        """Real CENC-encrypted MP4 header, first 4 KB."""
        signal = scan_sample_for_protection(fixture_bytes("encrypted_head.bin"))

        assert signal is not None
        assert signal.detector == "mp4-boxes"
        for box in ("sinf", "schm", "tenc", "encv"):
            assert box in signal.detail

    def test_clear_mp4_head_is_not_flagged(self, fixture_bytes):
        assert scan_sample_for_protection(fixture_bytes("clear_head.bin")) is None

    def test_this_is_the_check_ffprobe_cannot_do(self, fixture_bytes):
        """ffprobe reports CENC content as plain avc1/mp4a with no encryption
        field, so the byte scan is the detection point that actually works."""
        from app.analyzer.ffprobe import parse_ffprobe_streams

        clear_tracks = parse_ffprobe_streams(
            (__import__("pathlib").Path("tests/fixtures/ffprobe_muxed.json")).read_text()
        )
        assert all(track.codec_tag in ("avc1", "mp4a") for track in clear_tracks)
        assert scan_sample_for_protection(fixture_bytes("encrypted_head.bin")) is not None

    def test_empty_sample_is_not_flagged(self):
        assert scan_sample_for_protection(b"") is None

    def test_ordinary_bytes_are_not_flagged(self):
        assert scan_sample_for_protection(b"\x00" * 4096) is None


class TestLicenseRequests:
    @pytest.mark.parametrize(
        "url",
        [
            "https://license.example.com/widevine/acquire",
            "https://drm.example.com/playready/rightsmanager.asmx",
            "https://cdn.example.com/licenseproxy?x=1",
            "https://example.com/drm/keys",
            "https://fps.example.com/fairplay/license",
        ],
    )
    def test_license_urls_are_flagged(self, url):
        assert looks_like_license_request(url) is not None

    @pytest.mark.parametrize(
        "url",
        [
            "https://vod-adaptive-ak.vimeocdn.com/exp/1/video/abc.mp4",
            "https://lms.example.ac.kr/lesson/123",
            "https://example.com/app.js",
        ],
    )
    def test_ordinary_urls_are_not_flagged(self, url):
        assert looks_like_license_request(url) is None

    def test_license_content_type_is_flagged(self):
        assert looks_like_license_request(
            "https://example.com/x", "application/vnd.widevine.license"
        ) is not None


class TestManifestScan:
    def test_dash_content_protection_is_flagged(self):
        mpd = '<MPD><ContentProtection schemeIdUri="urn:mpeg:dash:mp4protection:2011"/></MPD>'
        assert scan_manifest_for_protection(mpd) is not None

    def test_widevine_system_id_is_flagged(self):
        mpd = '<MPD><ContentProtection schemeIdUri="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"/></MPD>'
        assert scan_manifest_for_protection(mpd) is not None

    def test_hls_sample_aes_is_flagged(self):
        playlist = '#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://key"\n'
        signal = scan_manifest_for_protection(playlist)
        assert signal is not None and "SAMPLE-AES" in signal.detail

    def test_hls_aes_128_is_not_drm(self):
        """AES-128 is ordinary segment encryption every player handles."""
        playlist = '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="https://x/key"\n'
        assert scan_manifest_for_protection(playlist) is None

    def test_plain_manifest_is_not_flagged(self):
        assert scan_manifest_for_protection('#EXTM3U\n#EXTINF:6,\nseg1.ts\n') is None

    def test_empty_manifest(self):
        assert scan_manifest_for_protection("") is None


class TestEmeWatcher:
    def test_script_only_observes(self):
        """It must forward the original call, not intercept keys or licenses."""
        assert "return original(" in EME_WATCH_SCRIPT
        for forbidden in ("createSession", "generateRequest", "keyStatuses", "update("):
            assert forbidden not in EME_WATCH_SCRIPT

    def test_console_message_becomes_a_signal(self):
        signal = parse_eme_console_message("[lecture-archive] EME requested: com.widevine.alpha")
        assert signal is not None
        assert signal.detector == "eme"
        assert "com.widevine.alpha" in signal.detail

    def test_unrelated_console_output_is_ignored(self):
        assert parse_eme_console_message("some other log line") is None


class TestProtectedMessage:
    def test_message_matches_the_specified_wording(self):
        assert PROTECTED_MESSAGE == (
            "Protected media detected.\nDownload disabled."
        )
