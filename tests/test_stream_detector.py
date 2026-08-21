"""Media detection rules. No browser, no network."""

import pytest

from app.analyzer.stream_detector import (
    DEFAULT_DETECTORS,
    GenericMediaDetector,
    VimeoMediaDetector,
    classify,
    has_media_content_type,
    has_media_extension,
    host_matches,
    is_media_response,
    response_facts,
)


def facts(url, method="GET", status=200, response_headers=None, request_headers=None):
    return response_facts(url, method, status, response_headers or {}, request_headers or {})


class TestHostMatching:
    def test_exact_host(self):
        assert host_matches("vimeo.com", ("vimeo.com",)) is True

    def test_subdomain(self):
        assert host_matches("vod-adaptive-ak.vimeocdn.com", ("vimeocdn.com",)) is True

    def test_lookalike_domain_is_not_a_match(self):
        """A suffix check anchored on a dot; 'notvimeo.com' must not match."""
        assert host_matches("notvimeo.com", ("vimeo.com",)) is False
        assert host_matches("vimeo.com.evil.example", ("vimeo.com",)) is False

    def test_case_insensitive(self):
        assert host_matches("VOD-ADAPTIVE-AK.VimeoCDN.com", ("vimeocdn.com",)) is True


class TestContentTypeDetection:
    @pytest.mark.parametrize(
        "content_type",
        ["video/mp4", "video/webm", "audio/mp4", "audio/mpeg", "application/dash+xml",
         "application/vnd.apple.mpegurl", "application/x-mpegurl"],
    )
    def test_media_types_are_recognized(self, content_type):
        assert has_media_content_type(content_type) is True

    @pytest.mark.parametrize(
        "content_type",
        ["text/html", "application/json", "image/jpeg", "text/css",
         "application/javascript", "application/octet-stream", ""],
    )
    def test_non_media_types_are_not(self, content_type):
        assert has_media_content_type(content_type) is False

    def test_charset_suffix_is_stripped(self):
        parsed = facts("https://x.com/a", response_headers={
            "content-type": "application/vnd.apple.mpegurl; charset=utf-8"
        })
        assert parsed.content_type == "application/vnd.apple.mpegurl"

    def test_content_type_case_is_normalized(self):
        assert facts("https://x.com/a", response_headers={"content-type": "VIDEO/MP4"}).content_type == "video/mp4"


class TestExtensionDetection:
    @pytest.mark.parametrize("path", ["/a.mp4", "/a.m4s", "/a.m4a", "/a.ts", "/a.webm",
                                      "/a.m3u8", "/a.mpd", "/a.MP4"])
    def test_media_extensions(self, path):
        assert has_media_extension(path) is True

    @pytest.mark.parametrize("path", ["/a.html", "/a.js", "/a.jpg", "/a", "/", "/a.json"])
    def test_non_media_extensions(self, path):
        assert has_media_extension(path) is False


class TestGenericRules:
    def test_media_content_type_is_enough(self):
        assert is_media_response(facts("https://cdn.example.com/x",
                                       response_headers={"content-type": "video/mp4"})) is True

    def test_media_extension_is_enough(self):
        assert is_media_response(facts("https://cdn.example.com/x.mp4")) is True

    def test_non_get_is_rejected(self):
        assert is_media_response(facts("https://cdn.example.com/x.mp4", method="POST")) is False

    @pytest.mark.parametrize("status", [204, 301, 302, 304, 403, 404, 500])
    def test_unsuccessful_status_is_rejected(self, status):
        assert is_media_response(facts("https://cdn.example.com/x.mp4", status=status)) is False

    @pytest.mark.parametrize("status", [200, 206])
    def test_successful_statuses_are_accepted(self, status):
        assert is_media_response(facts("https://cdn.example.com/x.mp4", status=status)) is True

    def test_html_page_is_not_media(self):
        assert is_media_response(facts("https://lms.example.ac.kr/lesson/1",
                                       response_headers={"content-type": "text/html"})) is False

    def test_thumbnail_is_not_media(self):
        assert is_media_response(facts("https://i.vimeocdn.com/video/thumb.jpg",
                                       response_headers={"content-type": "image/jpeg"})) is False


class TestDetectorSeparation:
    def test_generic_detector_knows_nothing_about_vimeo(self):
        """The generic rule must fire on any host, not just known ones."""
        detector = GenericMediaDetector()
        for host in ("cdn.someotherlms.ac.kr", "media.example.org", "localhost:8080"):
            assert detector.matches(facts(f"https://{host}/lesson.mp4")) is True

    def test_vimeo_detector_ignores_other_hosts(self):
        assert VimeoMediaDetector().matches(facts("https://cdn.example.com/a.mp4")) is False

    def test_vimeo_detector_accepts_its_cdn(self):
        assert VimeoMediaDetector().matches(
            facts("https://vod-adaptive-ak.vimeocdn.com/exp/1/video/51936d55.mp4",
                  response_headers={"content-type": "video/mp4"})
        ) is True

    def test_vimeo_detector_catches_octet_stream_segments(self):
        """CDNs often serve segments as octet-stream; the generic rule misses those."""
        segment = facts(
            "https://vod-adaptive-ak.vimeocdn.com/exp/1/seg-3",
            status=206,
            response_headers={"content-type": "application/octet-stream",
                              "content-range": "bytes 0-99/1000"},
            request_headers={"range": "bytes=0-99"},
        )
        assert GenericMediaDetector().matches(segment) is False
        assert VimeoMediaDetector().matches(segment) is True

    def test_vimeo_detector_still_rejects_non_media_on_its_own_host(self):
        assert VimeoMediaDetector().matches(
            facts("https://player.vimeo.com/video/123",
                  response_headers={"content-type": "text/html"})
        ) is False


class TestClassify:
    def test_vimeo_wins_over_generic_for_its_own_cdn(self):
        parsed = facts("https://vod-adaptive-ak.vimeocdn.com/a.mp4",
                       response_headers={"content-type": "video/mp4"})
        assert classify(parsed, DEFAULT_DETECTORS) == "vimeo"

    def test_other_hosts_fall_through_to_generic(self):
        parsed = facts("https://cdn.otherlms.ac.kr/a.mp4",
                       response_headers={"content-type": "video/mp4"})
        assert classify(parsed, DEFAULT_DETECTORS) == "generic"

    def test_nothing_matches_returns_none(self):
        parsed = facts("https://lms.example.ac.kr/lesson",
                       response_headers={"content-type": "text/html"})
        assert classify(parsed, DEFAULT_DETECTORS) is None

    def test_real_world_vimeo_signature(self):
        """The exact shape observed by hand: ranged mp4 off the adaptive CDN."""
        parsed = facts(
            "https://vod-adaptive-ak.vimeocdn.com/exp/1/video/51936d55-9f2c.mp4?pathsig=x",
            status=206,
            response_headers={"content-type": "video/mp4", "accept-ranges": "bytes",
                              "content-range": "bytes 0-330751/48000000",
                              "content-length": "330752"},
            request_headers={"range": "bytes=0-330751"},
        )
        assert classify(parsed, DEFAULT_DETECTORS) == "vimeo"
