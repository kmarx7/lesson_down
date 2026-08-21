"""URL validation and redaction. No browser and no network here."""

import pytest

from app.browser.urls import (
    InvalidLectureUrl,
    redact_url,
    scrub_url,
    validate_lecture_url,
)


class TestAcceptedUrls:
    def test_https_url_passes_through(self):
        url = "https://example.com/lesson/123"
        assert validate_lecture_url(url) == url

    def test_http_is_allowed(self):
        url = "http://example.com/lesson/123"
        assert validate_lecture_url(url) == url

    def test_surrounding_whitespace_is_trimmed(self):
        assert validate_lecture_url("  https://example.com/a  ") == "https://example.com/a"

    def test_query_string_is_preserved(self):
        url = "https://example.com/lesson?id=123&token=abc"
        assert validate_lecture_url(url) == url

    def test_port_and_fragment_are_preserved(self):
        url = "https://example.com:8443/lesson/1#part2"
        assert validate_lecture_url(url) == url

    def test_scheme_and_host_are_lowercased(self):
        assert validate_lecture_url("HTTPS://Example.COM/Lesson") == "https://example.com/Lesson"

    def test_path_case_is_not_touched(self):
        """Paths are case sensitive on most servers; only the host is folded."""
        assert validate_lecture_url("https://example.com/AbC") == "https://example.com/AbC"

    def test_any_domain_works(self):
        """No site is hardcoded — a different LMS must validate the same way."""
        for host in ("lms.university.ac.kr", "learn.example.org", "localhost:3000"):
            assert validate_lecture_url(f"https://{host}/x").startswith("https://")

    def test_internationalized_and_encoded_paths_survive(self):
        url = "https://example.com/%EA%B0%95%EC%9D%98/1"
        assert validate_lecture_url(url) == url


class TestRejectedUrls:
    @pytest.mark.parametrize("raw", ["", "   ", "\t\n"])
    def test_blank_input_is_rejected(self, raw):
        with pytest.raises(InvalidLectureUrl):
            validate_lecture_url(raw)

    @pytest.mark.parametrize(
        "raw",
        [
            "javascript:alert(1)",
            "data:text/html,<h1>hi</h1>",
            "file:///etc/passwd",
            "ftp://example.com/x",
            "chrome://settings",
            "about:blank",
        ],
    )
    def test_non_http_schemes_are_rejected(self, raw):
        """These are exactly the inputs a browser would act on if we let them by."""
        with pytest.raises(InvalidLectureUrl):
            validate_lecture_url(raw)

    @pytest.mark.parametrize("raw", ["example.com/lesson", "//example.com/lesson", "/lesson/1"])
    def test_missing_scheme_is_rejected(self, raw):
        with pytest.raises(InvalidLectureUrl):
            validate_lecture_url(raw)

    @pytest.mark.parametrize("raw", ["https://", "https:///lesson"])
    def test_missing_host_is_rejected(self, raw):
        with pytest.raises(InvalidLectureUrl):
            validate_lecture_url(raw)

    @pytest.mark.parametrize(
        "raw",
        [
            "https://example.com/a b",
            "https://exa mple.com/a",
            "https://example.com/a\nb",
            "https://example.com/a\tb",
            "https://example.com/a\x00b",
        ],
    )
    def test_whitespace_and_control_characters_are_rejected(self, raw):
        with pytest.raises(InvalidLectureUrl):
            validate_lecture_url(raw)

    def test_invalid_port_is_rejected(self):
        with pytest.raises(InvalidLectureUrl):
            validate_lecture_url("https://example.com:notaport/lesson")

    def test_rejection_carries_a_reason(self):
        with pytest.raises(InvalidLectureUrl) as caught:
            validate_lecture_url("ftp://example.com/x")
        assert str(caught.value).strip()


class TestRedactUrl:
    def test_scheme_host_and_path_stay_visible(self):
        assert redact_url("https://example.com/lesson/123") == "https://example.com/lesson/123"

    def test_query_values_are_never_shown(self):
        redacted = redact_url("https://example.com/lesson?token=SECRET&id=42")

        assert "SECRET" not in redacted
        assert "token" not in redacted
        assert "42" not in redacted
        assert "https://example.com/lesson" in redacted
        assert "query 2개 숨김" in redacted

    def test_fragment_is_hidden(self):
        redacted = redact_url("https://example.com/lesson#SECRETFRAGMENT")
        assert "SECRETFRAGMENT" not in redacted
        assert "fragment 숨김" in redacted

    def test_embedded_credentials_are_hidden(self):
        redacted = redact_url("https://user:PASSWORD@example.com/lesson")
        assert "PASSWORD" not in redacted
        assert "user" not in redacted
        assert "계정정보 숨김" in redacted

    def test_port_is_kept(self):
        assert redact_url("https://example.com:8443/x") == "https://example.com:8443/x"

    def test_unparseable_input_does_not_raise(self):
        assert redact_url("https://example.com:notaport/x") == "<해석할 수 없는 URL>"


class TestScrubUrl:
    def test_raw_url_is_replaced_inside_a_message(self):
        url = "https://example.com/lesson?token=SECRET"
        message = f"net::ERR_ABORTED at {url}"

        scrubbed = scrub_url(message, url)

        assert "SECRET" not in scrubbed
        assert "net::ERR_ABORTED" in scrubbed

    def test_message_without_the_url_is_unchanged(self):
        assert scrub_url("Timeout 30000ms exceeded", "https://example.com/x") == (
            "Timeout 30000ms exceeded"
        )
