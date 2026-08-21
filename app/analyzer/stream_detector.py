"""Decide whether a response is a media stream.

Pure logic: no Playwright, no network, no I/O. network_monitor.py adapts live
Playwright responses into ResponseFacts and hands them here.

Detectors are separate objects so a site-specific rule never becomes the only
rule. VimeoMediaDetector knows about Vimeo's CDN; GenericMediaDetector knows
nothing about any site and catches the rest.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Protocol
from urllib.parse import urlsplit

from app.analyzer.models import (
    FORBIDDEN_HEADERS,
    MediaRequest,
    extract_extension,
    mask_query,
    mask_resource,
    parse_content_range,
    parse_range_header,
)

MEDIA_EXTENSIONS = frozenset(
    {".mp4", ".m4s", ".m4a", ".m4v", ".ts", ".webm", ".mp3", ".aac", ".m3u8", ".mpd"}
)
MEDIA_CONTENT_TYPE_PREFIXES = ("video/", "audio/")
MEDIA_CONTENT_TYPES = frozenset(
    {
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "application/dash+xml",
        "application/vnd.ms-sstr+xml",
    }
)
MEDIA_STATUSES = frozenset({200, 206})

VIMEO_HOST_SUFFIXES = ("vimeocdn.com", "vimeo.com")


@dataclass(frozen=True)
class ResponseFacts:
    """The few things about a response that detection depends on.

    Transient by design — built per response and discarded. `query` is the raw
    query string and is masked before anything is stored or printed.
    """

    host: str
    path: str
    query: str
    method: str
    status: int
    content_type: str = ""
    content_length: int | None = None
    range_header: str | None = None
    content_range: str | None = None
    accept_ranges: str | None = None

    @property
    def extension(self) -> str:
        return extract_extension(self.path)


def response_facts(
    url: str,
    method: str,
    status: int,
    response_headers: dict[str, str],
    request_headers: dict[str, str] | None = None,
) -> ResponseFacts:
    """Build ResponseFacts from a URL and header maps.

    Header keys are matched case-insensitively. Cookie and Authorization are
    dropped before anything else happens — they are never read, not even
    briefly.
    """
    response_headers = _safe_headers(response_headers)
    request_headers = _safe_headers(request_headers or {})

    parts = urlsplit(url)
    content_length = response_headers.get("content-length", "")

    return ResponseFacts(
        host=(parts.hostname or "").lower(),
        path=parts.path,
        query=parts.query,
        method=method.upper(),
        status=status,
        content_type=response_headers.get("content-type", "").split(";")[0].strip().lower(),
        content_length=int(content_length) if content_length.isdigit() else None,
        range_header=request_headers.get("range"),
        content_range=response_headers.get("content-range"),
        accept_ranges=response_headers.get("accept-ranges"),
    )


def _safe_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        key.lower(): value
        for key, value in headers.items()
        if key.lower() not in FORBIDDEN_HEADERS
    }


def host_matches(host: str, suffixes: Iterable[str]) -> bool:
    """True when host equals a suffix or is a subdomain of one.

    Suffix comparison is anchored on a dot so `notvimeo.com` never matches
    `vimeo.com`.
    """
    host = host.lower()
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in suffixes)


def has_media_content_type(content_type: str) -> bool:
    return content_type.startswith(MEDIA_CONTENT_TYPE_PREFIXES) or content_type in (
        MEDIA_CONTENT_TYPES
    )


def has_media_extension(path: str) -> bool:
    return extract_extension(path) in MEDIA_EXTENSIONS


def is_media_response(facts: ResponseFacts) -> bool:
    """Generic rule: a successful GET that looks like media by type or by name."""
    if facts.method != "GET" or facts.status not in MEDIA_STATUSES:
        return False
    return has_media_content_type(facts.content_type) or has_media_extension(facts.path)


def is_ranged_binary(facts: ResponseFacts) -> bool:
    """A chunked byte-range fetch, whatever the server calls its content type.

    CDNs routinely serve segments as application/octet-stream. On its own this
    is too loose to trust, so only a host-scoped detector uses it.
    """
    if facts.method != "GET" or facts.status not in MEDIA_STATUSES:
        return False
    return bool(facts.content_range or facts.range_header or facts.accept_ranges == "bytes")


class MediaDetector(Protocol):
    """A named rule for recognizing media responses."""

    name: str

    def matches(self, facts: ResponseFacts) -> bool: ...


@dataclass(frozen=True)
class GenericMediaDetector:
    """Site agnostic. Knows nothing about Vimeo or any other provider."""

    name: str = "generic"

    def matches(self, facts: ResponseFacts) -> bool:
        return is_media_response(facts)


@dataclass(frozen=True)
class VimeoMediaDetector:
    """Vimeo's CDN, including segments served without a media content type."""

    name: str = "vimeo"
    host_suffixes: tuple[str, ...] = VIMEO_HOST_SUFFIXES

    def matches(self, facts: ResponseFacts) -> bool:
        if not host_matches(facts.host, self.host_suffixes):
            return False
        return is_media_response(facts) or is_ranged_binary(facts)


# Most specific first: a Vimeo hit should be labeled "vimeo", not "generic".
DEFAULT_DETECTORS: tuple[MediaDetector, ...] = (VimeoMediaDetector(), GenericMediaDetector())


def classify(facts: ResponseFacts, detectors: Iterable[MediaDetector]) -> str | None:
    """Name of the first detector that claims this response, else None."""
    for detector in detectors:
        if detector.matches(facts):
            return detector.name
    return None


def build_media_request(facts: ResponseFacts, source: str) -> MediaRequest:
    """Convert transient facts into the sanitized record we keep."""
    range_start, range_end = parse_range_header(facts.range_header)
    content_start, content_end, total = parse_content_range(facts.content_range)

    return MediaRequest(
        host=facts.host,
        resource_id=mask_resource(facts.path),
        extension=facts.extension,
        content_type=facts.content_type,
        status=facts.status,
        method=facts.method,
        source=source,
        content_length=facts.content_length,
        range_start=content_start if content_start is not None else range_start,
        range_end=content_end if content_end is not None else range_end,
        total_size=total,
        masked_query=mask_query(facts.query),
    )
