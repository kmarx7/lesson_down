"""A local HTTP server that mimics the CDN behaviours we have to handle.

No real Vimeo URL appears anywhere in the test suite. This server reproduces
the shapes instead: a signed query string, byte ranges expressed either as an
HTTP header or as a query parameter, expiry, truncation, and hanging.
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from app.downloader.stream_downloader import FetchResponse

SIGNATURE = "FAKESIGNATURE"


@dataclass
class ServerBehaviour:
    """Knobs the tests turn to reproduce one CDN quirk at a time."""

    body: bytes = b""
    accept_http_range: bool = True
    accept_query_range: bool = False
    require_range_param: bool = False   # signature covers ?range=, so removing it 403s
    expired: bool = False
    expire_after_bytes: int | None = None   # start refusing partway through
    report_total: bool = True
    truncate_to: int | None = None      # return fewer bytes than asked for
    hang_seconds: float = 0.0
    served_bytes: int = 0
    request_log: list[str] = field(default_factory=list)


class _Handler(BaseHTTPRequestHandler):
    behaviour: ServerBehaviour

    def log_message(self, *args):  # noqa: D102 - silence the default logging
        pass

    def _refuse(self, status: int = 403) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # noqa: N802 - required name
        state = self.behaviour
        parts = urlsplit(self.path)
        query = parse_qs(parts.query, keep_blank_values=True)
        state.request_log.append(self.path)

        if state.hang_seconds:
            time.sleep(state.hang_seconds)

        if state.expired or query.get("sig", [""])[0] != SIGNATURE:
            return self._refuse()
        if state.expire_after_bytes is not None and state.served_bytes >= state.expire_after_bytes:
            return self._refuse(410)

        has_range_param = "range" in query
        if state.require_range_param and not has_range_param:
            return self._refuse()

        total = len(state.body)
        start, end = 0, total - 1
        partial = False

        if has_range_param and state.accept_query_range:
            raw = query["range"][0]
            first, _, last = raw.partition("-")
            start, end = int(first), min(int(last), total - 1)
            partial = True
        elif "Range" in self.headers and state.accept_http_range:
            raw = self.headers["Range"].split("=", 1)[1]
            first, _, last = raw.partition("-")
            start = int(first)
            end = min(int(last), total - 1) if last else total - 1
            partial = True

        chunk = state.body[start:end + 1]
        if state.truncate_to is not None:
            chunk = chunk[: state.truncate_to]

        state.served_bytes += len(chunk)

        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(chunk)))
        if partial and state.report_total:
            self.send_header("Content-Range", f"bytes {start}-{start + len(chunk) - 1}/{total}")
        elif partial:
            self.send_header("Content-Range", f"bytes {start}-{start + len(chunk) - 1}/*")
        self.end_headers()
        self.wfile.write(chunk)


class MediaServer:
    """Runs _Handler on a free port for the length of one test."""

    def __init__(self, behaviour: ServerBehaviour) -> None:
        self.behaviour = behaviour
        handler = type("BoundHandler", (_Handler,), {"behaviour": behaviour})
        self._server = HTTPServer(("127.0.0.1", 0), handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "MediaServer":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def signed_url(self, name: str = "51936d55-9f2c.mp4", chunk: str | None = "0-330751") -> str:
        """A URL shaped like the ones observed: signature plus a range param."""
        url = f"http://127.0.0.1:{self.port}/video/{name}?sig={SIGNATURE}&expires=1799999999"
        return f"{url}&range={chunk}" if chunk else url


class UrllibFetcher:
    """Fetcher backed by the standard library, for tests only."""

    def __init__(self, timeout: float = 5.0) -> None:
        self._timeout = timeout

    async def get(self, url: str, headers: dict[str, str] | None = None) -> FetchResponse:
        request = urllib.request.Request(url, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return FetchResponse(
                    response.status,
                    {key.lower(): value for key, value in response.headers.items()},
                    response.read(),
                )
        except urllib.error.HTTPError as error:
            return FetchResponse(
                error.code,
                {key.lower(): value for key, value in (error.headers or {}).items()},
                error.read() or b"",
            )
