"""A site-agnostic reader for course pages.

Rather than encode one site's markup, this finds the repeated link structure
that a lesson list always is: several links whose paths differ only in their
identifiers. It works on any site the user can already see, and it is what a
site-specific adapter falls back to before it has been tuned.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from app.sites.base import Lesson, canonical_lesson_url, deduplicate, path_shape
from app.sites.dom import Anchor

# Fewer links than this is navigation, not a lesson list.
MIN_GROUP_SIZE = 3

# Words that mark chrome rather than course content.
NAVIGATION_WORDS = (
    "로그인", "로그아웃", "마이페이지", "장바구니", "고객센터", "이용약관",
    "개인정보", "회원가입", "홈으로", "검색",
    "login", "logout", "sign in", "sign up", "cart", "search", "home",
    "privacy", "terms", "help", "support",
)

MAX_TITLE_LENGTH = 200


@dataclass(frozen=True)
class GenericCourseAdapter:
    """Reads any course page by shape rather than by selector."""

    name: str = "generic"

    def can_handle(self, url: str) -> bool:
        """Handles anything, so it is always the last adapter consulted."""
        return True

    def get_course_title(self, document_title: str, anchors: tuple[Anchor, ...]) -> str:
        """The document title, minus the site name a separator usually adds."""
        title = (document_title or "").strip()
        for separator in (" | ", " - ", " · ", " :: "):
            if separator in title:
                head, _, tail = title.partition(separator)
                title = head if len(head) >= len(tail) else tail
                break
        return title.strip()

    def get_lessons(self, base_url: str, anchors: tuple[Anchor, ...]) -> tuple[Lesson, ...]:
        candidates = self._usable(base_url, anchors)
        if not candidates:
            return ()

        groups: dict[str, list[tuple[Anchor, str]]] = defaultdict(list)
        for anchor, url in candidates:
            groups[path_shape(url)].append((anchor, url))

        best = max(groups.values(), key=len)
        if len(best) < MIN_GROUP_SIZE:
            return ()

        return deduplicate(
            [
                Lesson(
                    index=position,
                    title=self._title_for(anchor, url),
                    url=url,
                    accessible=not anchor.looks_locked,
                )
                for position, (anchor, url) in enumerate(best, start=1)
            ]
        )

    def _usable(self, base_url: str, anchors: tuple[Anchor, ...]) -> list[tuple[Anchor, str]]:
        """Anchors that resolve to a lesson-shaped URL and read as content.

        A locked item is kept — it belongs in the listing, marked inaccessible.
        Dropping it would hide from the user that the course has more in it.
        """
        usable = []
        for anchor in anchors:
            if self._is_navigation(anchor.text):
                continue
            url = canonical_lesson_url(base_url, anchor.href)
            if url is None:
                continue
            usable.append((anchor, url))
        return usable

    @staticmethod
    def _is_navigation(text: str) -> bool:
        lowered = text.strip().lower()
        return any(word in lowered for word in NAVIGATION_WORDS)

    @staticmethod
    def _title_for(anchor: Anchor, url: str) -> str:
        """Link text, or the URL's last segment when the link has no text."""
        title = " ".join(anchor.text.split())
        if title:
            return title[:MAX_TITLE_LENGTH]
        tail = url.rstrip("/").rsplit("/", 1)[-1]
        return tail or "(제목 없음)"
