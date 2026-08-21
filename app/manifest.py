"""The record of what a course download did.

Holds lesson titles, canonical lesson URLs, outcomes, and output file names.
It deliberately holds no signed media URL, no cookie, no authorization
header, and no session token — a manifest outlives the session that produced
it, and none of those should.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

MANIFEST_NAME = "course-manifest.json"

# Query parameters that must never appear in a stored URL. Checked on write so
# a future change cannot quietly start persisting one.
FORBIDDEN_URL_MARKERS = (
    "pathsig", "hmac", "signature", "token", "session", "authorization", "expires",
)


@dataclass(frozen=True)
class ManifestEntry:
    index: int
    title: str
    url: str
    status: str
    output: str | None = None
    reason: str | None = None
    completed_at: str | None = None

    def to_dict(self) -> dict:
        entry = {
            "index": self.index,
            "title": self.title,
            "url": _scrubbed(self.url),
            "status": self.status,
        }
        if self.output:
            entry["output"] = self.output
        if self.reason:
            entry["reason"] = self.reason
        if self.completed_at:
            entry["completed_at"] = self.completed_at
        return entry


def _scrubbed(url: str) -> str:
    """Drop the query entirely if it carries anything sensitive.

    Course URLs are canonicalized before they reach here; this is the second
    line, not the first.
    """
    lowered = (url or "").lower()
    if any(marker in lowered for marker in FORBIDDEN_URL_MARKERS):
        return url.split("?", 1)[0]
    return url


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_manifest(path: Path, course_title: str, entries: list[ManifestEntry]) -> Path:
    """Write the manifest. Called after every lesson, so a crash keeps a record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "course": course_title,
        "updated_at": now_iso(),
        "lessons": [entry.to_dict() for entry in entries],
    }
    path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def read_manifest(path: Path) -> dict:
    if not Path(path).is_file():
        return {"course": "", "lessons": []}
    return json.loads(Path(path).read_text(encoding="utf-8"))
