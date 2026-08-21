"""Goorm course pages.

The DOM of a logged-in Goorm course page has not been inspected — it needs a
real account, and no lesson URL is guessed here to compensate. So this adapter
claims the host and otherwise defers to the shape-based generic reader, which
does not depend on markup that may have changed.

`app.sites.survey` prints what a real page actually contains. Once that has
run against a Goorm course, LESSON_PATH_HINTS and the title selector below can
be narrowed to match, and the fallback stops being needed.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.sites.base import Lesson
from app.sites.dom import Anchor
from app.sites.generic import GenericCourseAdapter

GOORM_HOST_SUFFIXES = ("goorm.io", "goorm.dev", "edu.goorm.io")

# Path fragments a Goorm lesson URL is expected to contain. Used to prefer one
# candidate group over another, never to build a URL.
LESSON_PATH_HINTS = ("/lecture", "/lesson", "/learn", "/course")


@dataclass(frozen=True)
class GoormAdapter:
    """Host-scoped adapter. Extraction is still shape-based until verified."""

    name: str = "goorm"
    _generic: GenericCourseAdapter = GenericCourseAdapter()

    def can_handle(self, url: str) -> bool:
        from app.analyzer.stream_detector import host_matches
        from urllib.parse import urlsplit

        host = (urlsplit(url).hostname or "").lower()
        return host_matches(host, GOORM_HOST_SUFFIXES)

    def get_course_title(self, document_title: str, anchors: tuple[Anchor, ...]) -> str:
        return self._generic.get_course_title(document_title, anchors)

    def get_lessons(self, base_url: str, anchors: tuple[Anchor, ...]) -> tuple[Lesson, ...]:
        return self._generic.get_lessons(base_url, anchors)
