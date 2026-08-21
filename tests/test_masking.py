"""Masking of signed URLs, resource names, and headers."""

import pytest

from app.analyzer.models import (
    FORBIDDEN_HEADERS,
    MASK,
    SENSITIVE_PARAMS,
    format_bytes,
    mask_query,
    mask_resource,
)
from app.analyzer.stream_detector import build_media_request, response_facts

SIGNED_URL = (
    "https://vod-adaptive-ak.vimeocdn.com/exp/1234/video/"
    "51936d55-9f2c1e77b4d3.mp4"
    "?pathsig=SECRETPATHSIG&hmac=SECRETHMAC&expires=1799999999&token=SECRETTOKEN&range=0-330751"
)


class TestMaskQuery:
    @pytest.mark.parametrize("name", sorted(SENSITIVE_PARAMS))
    def test_every_declared_sensitive_parameter_is_masked(self, name):
        masked = mask_query(f"{name}=LEAKED")
        assert "LEAKED" not in masked
        assert MASK in masked

    def test_parameter_names_stay_visible(self):
        """Knowing a pathsig was present is useful; its value is not."""
        assert "pathsig" in mask_query("pathsig=SECRET")

    def test_matching_is_case_insensitive(self):
        assert "SECRET" not in mask_query("PathSig=SECRET&TOKEN=SECRET")

    def test_harmless_parameters_are_left_alone(self):
        assert mask_query("range=0-330751") == "range=0-330751"

    def test_mixed_query_keeps_harmless_and_masks_sensitive(self):
        masked = mask_query("range=0-100&hmac=SECRET&quality=1080p")
        assert "range=0-100" in masked
        assert "quality=1080p" in masked
        assert "SECRET" not in masked

    def test_empty_query(self):
        assert mask_query("") == ""


class TestMaskResource:
    def test_long_identifier_is_truncated(self):
        assert mask_resource("/video/51936d55-9f2c1e77b4d3.mp4") == f"51936d55-{MASK}.mp4"

    def test_extension_survives(self):
        assert mask_resource("/a/b/abcdefghijkl.m4s").endswith(".m4s")

    def test_short_name_is_not_padded_with_a_mask(self):
        assert mask_resource("/x/master.m3u8") == "master.m3u8"

    def test_name_without_extension(self):
        assert mask_resource("/segments/abcdefghijklmnop") == f"abcdefgh{MASK}"

    def test_underscore_separator_is_kept_too(self):
        assert mask_resource("/v/51936d55_9f2c.mp4") == f"51936d55_{MASK}.mp4"

    def test_trailing_slash_has_no_name(self):
        assert mask_resource("/video/") == "(이름 없음)"

    def test_two_streams_stay_distinguishable(self):
        first = mask_resource("/v/51936d55-aaaa.mp4")
        second = mask_resource("/v/72e01f9a-bbbb.mp4")
        assert first != second


class TestNoSensitiveDataReachesTheModel:
    def test_signed_url_never_appears_in_the_stored_record(self):
        facts = response_facts(
            SIGNED_URL,
            "GET",
            206,
            {"content-type": "video/mp4", "content-range": "bytes 0-330751/12345678"},
            {"range": "bytes=0-330751"},
        )
        record = build_media_request(facts, "vimeo")
        rendered = record.summary() + repr(record)

        for secret in ("SECRETPATHSIG", "SECRETHMAC", "SECRETTOKEN", "1799999999"):
            assert secret not in rendered
        assert "9f2c1e77b4d3" not in rendered

    def test_cookie_and_authorization_headers_are_dropped(self):
        facts = response_facts(
            "https://cdn.example.com/a.mp4",
            "GET",
            200,
            {"content-type": "video/mp4", "set-cookie": "session=SECRET"},
            {"cookie": "session=SECRET", "authorization": "Bearer SECRET"},
        )
        record = build_media_request(facts, "generic")

        assert "SECRET" not in repr(facts)
        assert "SECRET" not in repr(record)

    def test_forbidden_header_list_covers_the_obvious_ones(self):
        assert {"cookie", "authorization"} <= FORBIDDEN_HEADERS

    def test_summary_block_has_no_url(self):
        facts = response_facts(SIGNED_URL, "GET", 200, {"content-type": "video/mp4"})
        summary = build_media_request(facts, "vimeo").summary()

        assert "http" not in summary
        assert "vimeocdn.com" in summary  # host alone is fine


class TestFormatBytes:
    @pytest.mark.parametrize(
        "size,expected",
        [(None, "-"), (0, "0 B"), (512, "512 B"), (330752, "323.0 KB"), (5 * 1024**2, "5.0 MB")],
    )
    def test_sizes(self, size, expected):
        assert format_bytes(size) == expected
