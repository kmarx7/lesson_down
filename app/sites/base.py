"""Course and lesson models, URL canonicalization, and the adapter contract.

Collection is limited to links the logged-in user's page already contains.
Nothing here constructs a lesson URL, walks an id range, or retries a lesson
the page marks inaccessible.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit

from app.analyzer.models import SENSITIVE_PARAMS
from app.sites.dom import Anchor

# Session identifiers a course page may carry. Dropped from stored URLs, on
# top of the signature parameters shared with the media analyzer.
SESSION_PARAMS = frozenset(
    {"session", "sessionid", "jsessionid", "sid", "access_token", "id_token",
     "refresh_token", "ticket", "key", "apikey", "api_key"}
) | SENSITIVE_PARAMS

_NUMERIC_SEGMENT = re.compile(r"^\d+$")
_UUID_SEGMENT = re.compile(r"^[0-9a-f]{8}-[0-9a-f-]{4,}$", re.IGNORECASE)


@dataclass(frozen=True)
class Lesson:
    index: int
    title: str
    url: str
    accessible: bool = True

    def describe(self) -> str:
        mark = "" if self.accessible else "  (접근 불가)"
        return f"[{self.index:02d}] {self.title}{mark}"


@dataclass(frozen=True)
class Course:
    title: str
    lessons: tuple[Lesson, ...] = ()
    source_url: str = ""

    @property
    def accessible_lessons(self) -> tuple[Lesson, ...]:
        return tuple(lesson for lesson in self.lessons if lesson.accessible)

    def describe(self) -> str:
        lines = ["Course:", self.title or "(제목 없음)", "", f"Lessons found: {len(self.lessons)}"]
        if self.lessons:
            lines.append("")
            lines.extend(lesson.describe() for lesson in self.lessons)
        blocked = len(self.lessons) - len(self.accessible_lessons)
        if blocked:
            lines.extend(["", f"접근 불가로 표시된 항목: {blocked}개 (열지 않습니다)"])
        return "\n".join(lines)


class SiteAdapter(Protocol):
    """How one site's course page is read."""

    name: str

    def can_handle(self, url: str) -> bool: ...

    def get_course_title(self, document_title: str, anchors: tuple[Anchor, ...]) -> str: ...

    def get_lessons(self, base_url: str, anchors: tuple[Anchor, ...]) -> tuple[Lesson, ...]: ...


# --- URL handling -------------------------------------------------------------


def canonical_lesson_url(base_url: str, href: str) -> str | None:
    """Absolute, session-free lesson URL, or None when the href is not one.

    Query parameters that carry a session or a signature are dropped rather
    than stored: a course listing is meant to outlive one login.
    """
    candidate = (href or "").strip()
    if not candidate or candidate.startswith(("#", "javascript:", "mailto:", "tel:")):
        return None

    absolute = urljoin(base_url, candidate)
    parts = urlsplit(absolute)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None

    kept = [
        chunk
        for chunk in parts.query.split("&")
        if chunk and chunk.split("=", 1)[0].lower() not in SESSION_PARAMS
    ]
    # The fragment is dropped too: it never identifies a different lesson.
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") or "/",
                       "&".join(kept), ""))


def path_shape(url: str) -> str:
    """A URL path with its identifiers blanked out.

    `/course/12/lesson/34` and `/course/12/lesson/35` share a shape, which is
    how a lesson list is recognized without knowing the site.
    """
    parts = urlsplit(url)
    segments = [
        "*" if (_NUMERIC_SEGMENT.match(segment) or _UUID_SEGMENT.match(segment)) else segment
        for segment in parts.path.split("/")
    ]
    return "/".join(segments)


def deduplicate(lessons: list[Lesson]) -> tuple[Lesson, ...]:
    """Drop repeated URLs, keeping the first appearance and renumbering.

    A course page commonly links the same lesson twice — a sidebar entry and
    a "continue" button. The first occurrence keeps its position.
    """
    seen: set[str] = set()
    unique: list[Lesson] = []
    for lesson in lessons:
        if lesson.url in seen:
            continue
        seen.add(lesson.url)
        unique.append(lesson)
    return tuple(
        Lesson(index=position, title=lesson.title, url=lesson.url, accessible=lesson.accessible)
        for position, lesson in enumerate(unique, start=1)
    )


# --- Persistence --------------------------------------------------------------


def course_to_dict(course: Course) -> dict:
    """A JSON-safe course. Carries no cookie, token, or signed media URL."""
    return {
        "title": course.title,
        "source_url": canonical_lesson_url(course.source_url, course.source_url) or "",
        "lessons": [
            {
                "index": lesson.index,
                "title": lesson.title,
                "url": lesson.url,
                "accessible": lesson.accessible,
            }
            for lesson in course.lessons
        ],
    }


def save_course(course: Course, path: Path) -> Path:
    """Write the listing to disk. Only titles and canonical URLs are stored."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(course_to_dict(course), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def load_course(path: Path) -> Course:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return Course(
        title=document.get("title", ""),
        source_url=document.get("source_url", ""),
        lessons=tuple(
            Lesson(
                index=entry.get("index", position),
                title=entry.get("title", ""),
                url=entry.get("url", ""),
                accessible=entry.get("accessible", True),
            )
            for position, entry in enumerate(document.get("lessons", []), start=1)
        ),
    )
