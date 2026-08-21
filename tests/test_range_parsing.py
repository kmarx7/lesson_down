"""Byte-range header parsing."""

import pytest

from app.analyzer.models import parse_content_range, parse_range_header
from app.analyzer.stream_detector import build_media_request, response_facts


class TestParseRangeHeader:
    def test_closed_span(self):
        assert parse_range_header("bytes=0-330751") == (0, 330751)

    def test_open_ended_span(self):
        assert parse_range_header("bytes=1000-") == (1000, None)

    def test_suffix_span(self):
        assert parse_range_header("bytes=-500") == (None, 500)

    def test_whitespace_is_tolerated(self):
        assert parse_range_header("bytes= 0-100 ") == (0, 100)

    @pytest.mark.parametrize("header", [None, "", "bytes=abc", "garbage"])
    def test_unusable_input_yields_nothing(self, header):
        assert parse_range_header(header) == (None, None)


class TestParseContentRange:
    def test_full_header(self):
        assert parse_content_range("bytes 0-330751/12345678") == (0, 330751, 12345678)

    def test_unknown_total(self):
        assert parse_content_range("bytes 0-100/*") == (0, 100, None)

    @pytest.mark.parametrize("header", [None, "", "garbage"])
    def test_unusable_input_yields_nothing(self, header):
        assert parse_content_range(header) == (None, None, None)


class TestChunkSize:
    def test_content_length_is_preferred(self):
        facts = response_facts(
            "https://cdn.example.com/a.mp4",
            "GET",
            206,
            {"content-type": "video/mp4", "content-length": "330752"},
            {"range": "bytes=0-330751"},
        )
        assert build_media_request(facts, "generic").chunk_size == 330752

    def test_chunk_size_falls_back_to_the_range_span(self):
        facts = response_facts(
            "https://cdn.example.com/a.mp4",
            "GET",
            206,
            {"content-type": "video/mp4", "content-range": "bytes 0-330751/999"},
            {},
        )
        assert build_media_request(facts, "generic").chunk_size == 330752

    def test_unknown_size_stays_none(self):
        facts = response_facts("https://cdn.example.com/a.mp4", "GET", 200, {})
        assert build_media_request(facts, "generic").chunk_size is None

    def test_206_counts_as_a_range_request_without_a_range_header(self):
        facts = response_facts("https://cdn.example.com/a.mp4", "GET", 206, {})
        assert build_media_request(facts, "generic").is_range_request is True

    def test_plain_200_without_range_is_not_a_range_request(self):
        facts = response_facts(
            "https://cdn.example.com/a.mp4", "GET", 200, {"content-type": "video/mp4"}
        )
        assert build_media_request(facts, "generic").is_range_request is False

    def test_total_size_comes_from_content_range(self):
        facts = response_facts(
            "https://cdn.example.com/a.mp4",
            "GET",
            206,
            {"content-range": "bytes 0-99/12345678"},
            {},
        )
        assert build_media_request(facts, "generic").total_size == 12345678
