"""Sanitized data model for detected media requests.

This module is the redaction boundary. A signed CDN URL arrives as a transient
argument, gets stripped down here, and only the stripped form is kept. Nothing
below ever stores or returns a full signed URL, a cookie, or an auth header.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote_plus

# Query parameters that carry a signature, a token, or an expiry. Matched
# case-insensitively against the whole parameter name.
SENSITIVE_PARAMS = frozenset(
    {
        "pathsig",
        "hmac",
        "signature",
        "sig",
        "token",
        "auth",
        "authorization",
        "expires",
        "exp",
    }
)

# Headers that must never be read into the model or printed.
FORBIDDEN_HEADERS = frozenset({"cookie", "set-cookie", "authorization", "proxy-authorization"})

MASK = "****"
_VISIBLE_RESOURCE_CHARS = 8
_UNITS = ("B", "KB", "MB", "GB", "TB")


def mask_query(query: str) -> str:
    """Replace the value of every sensitive parameter with a mask.

    Parameter *names* stay visible — knowing that a `pathsig` was present is
    useful when reasoning about expiry; knowing its value is not.
    """
    if not query:
        return ""

    masked = []
    for key, value in parse_qsl(query, keep_blank_values=True):
        # The mask is written literally; percent-encoding it would render as
        # %2A%2A%2A%2A and defeat the point of a readable placeholder.
        safe_value = MASK if key.lower() in SENSITIVE_PARAMS else quote_plus(value)
        masked.append(f"{quote_plus(key)}={safe_value}")
    return "&".join(masked)


def mask_resource(path: str) -> str:
    """Turn a URL path into a short, recognizable, non-identifying name.

    `/abc/51936d55-9f2c1e77b4.mp4` becomes `51936d55-****.mp4`: enough to tell
    two streams apart across a session, not enough to reconstruct the URL.
    """
    name = path.rsplit("/", 1)[-1]
    if not name:
        return "(이름 없음)"

    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""

    visible = stem[:_VISIBLE_RESOURCE_CHARS]
    if len(stem) > _VISIBLE_RESOURCE_CHARS:
        # Keep a separator that sits right on the cut so the result reads as a
        # truncated name (51936d55-****) rather than a run-on (51936d55****).
        separator = stem[_VISIBLE_RESOURCE_CHARS]
        visible += separator if separator in "-_." else ""
        visible += MASK

    return f"{visible}.{extension}" if extension else visible


def extract_extension(path: str) -> str:
    """Lowercased file extension including the dot, or '' when there is none."""
    name = path.rsplit("/", 1)[-1]
    _, dot, extension = name.rpartition(".")
    return f".{extension.lower()}" if dot and extension else ""


def parse_range_header(header: str | None) -> tuple[int | None, int | None]:
    """Parse a request `Range: bytes=0-330751` header into (start, end)."""
    if not header:
        return (None, None)
    _, _, spec = header.partition("=")
    return _parse_byte_span(spec)


def parse_content_range(header: str | None) -> tuple[int | None, int | None, int | None]:
    """Parse a response `Content-Range: bytes 0-330751/12345678`."""
    if not header:
        return (None, None, None)
    _, _, remainder = header.strip().partition(" ")
    span, _, total = remainder.partition("/")
    start, end = _parse_byte_span(span)
    return (start, end, _to_int(total))


def _parse_byte_span(spec: str) -> tuple[int | None, int | None]:
    first, sep, last = spec.strip().partition("-")
    if not sep:
        return (None, None)
    return (_to_int(first), _to_int(last))


def _to_int(raw: str) -> int | None:
    raw = raw.strip()
    return int(raw) if raw.isdigit() else None


def format_bytes(size: int | None) -> str:
    """Human-readable byte count. `None` becomes a dash."""
    if size is None:
        return "-"
    value = float(size)
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} {_UNITS[-1]}"


@dataclass(frozen=True)
class MediaRequest:
    """One detected media response, already stripped of anything sensitive."""

    host: str
    resource_id: str
    extension: str
    content_type: str
    status: int
    method: str
    source: str
    content_length: int | None = None
    range_start: int | None = None
    range_end: int | None = None
    total_size: int | None = None
    masked_query: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def is_range_request(self) -> bool:
        return self.range_start is not None or self.status == 206

    @property
    def chunk_size(self) -> int | None:
        """Bytes carried by this single response."""
        if self.content_length is not None:
            return self.content_length
        if self.range_start is not None and self.range_end is not None:
            return self.range_end - self.range_start + 1
        return None

    @property
    def key(self) -> tuple[str, str]:
        """Groups repeated chunk requests for the same stream."""
        return (self.host, self.resource_id)

    def summary(self) -> str:
        """The [MEDIA DETECTED] block. Safe to print."""
        lines = [
            "[MEDIA DETECTED]",
            "",
            f"Host: {self.host}",
            f"Resource: {self.resource_id}",
            f"Status: {self.status}",
            f"Content-Type: {self.content_type or '-'}",
            f"Range request: {'yes' if self.is_range_request else 'no'}",
            f"Chunk size: {format_bytes(self.chunk_size)}",
        ]
        if self.total_size is not None:
            lines.append(f"Total size: {format_bytes(self.total_size)}")
        lines.append(f"Detector: {self.source}")
        return "\n".join(lines)

