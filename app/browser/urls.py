"""Lecture URL validation and safe-to-log formatting.

Site agnostic on purpose: no domain is hardcoded anywhere here, so the same
code works against any LMS the user has access to.

A lecture URL routinely carries a session token, a signed parameter, or an
enrollment id in its query string. Nothing in this project prints a raw URL —
everything user-facing goes through redact_url() first.
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})


class InvalidLectureUrl(ValueError):
    """Input is not a usable http(s) URL. Carries a reason for the CLI."""


def _has_forbidden_characters(candidate: str) -> bool:
    return any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate)


def validate_lecture_url(raw: str) -> str:
    """Return a normalized http(s) URL, or raise InvalidLectureUrl.

    Anything this rejects never reaches the browser. That includes schemes
    like javascript:, data:, and file:, which a browser would happily act on.
    """
    candidate = (raw or "").strip()

    if not candidate:
        raise InvalidLectureUrl("URL이 비어 있습니다.")
    if _has_forbidden_characters(candidate):
        raise InvalidLectureUrl("URL에 공백이나 제어 문자가 들어 있습니다.")

    try:
        parts = urlsplit(candidate)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise InvalidLectureUrl("URL 형식을 해석할 수 없습니다.") from exc

    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise InvalidLectureUrl("http:// 또는 https:// 로 시작하는 주소만 사용할 수 있습니다.")
    if not hostname:
        raise InvalidLectureUrl("호스트 이름이 없는 주소입니다.")

    # Rebuild rather than pass the raw string through, so scheme and host are
    # normalized while credentials, port, path, and query survive untouched.
    netloc = hostname if port is None else f"{hostname}:{port}"
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo = f"{userinfo}:{parts.password}"
        netloc = f"{userinfo}@{netloc}"

    return urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, parts.fragment))


def redact_url(url: str) -> str:
    """Shorten a URL to something safe to print.

    Keeps scheme, host, and path — enough to recognize the lecture. Drops the
    query string, the fragment, and any embedded credentials, reporting only
    that they were there.
    """
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return "<해석할 수 없는 URL>"

    host = hostname or "?"
    if port is not None:
        host = f"{host}:{port}"
    visible = f"{parts.scheme}://{host}{parts.path}" if parts.scheme else f"{host}{parts.path}"

    hidden = []
    if parts.query:
        count = len([pair for pair in parts.query.split("&") if pair])
        hidden.append(f"query {count}개 숨김")
    if parts.fragment:
        hidden.append("fragment 숨김")
    if parts.username:
        hidden.append("계정정보 숨김")

    return f"{visible} [{', '.join(hidden)}]" if hidden else visible


def scrub_url(text: str, url: str) -> str:
    """Replace a raw URL with its redacted form inside a message.

    Playwright error messages quote the URL they failed on, so anything from
    the library gets scrubbed before it reaches the console.
    """
    return text.replace(url, redact_url(url)) if url else text
