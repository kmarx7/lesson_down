"""Site adapters. Most specific first, generic last."""

from app.sites.base import (
    Course,
    Lesson,
    SiteAdapter,
    canonical_lesson_url,
    course_to_dict,
    deduplicate,
    load_course,
    path_shape,
    save_course,
)
from app.sites.dom import (
    ANCHOR_COLLECTOR_SCRIPT,
    Anchor,
    anchors_from_html,
    anchors_from_records,
    parse_html,
)
from app.sites.generic import GenericCourseAdapter
from app.sites.goorm import GoormAdapter

ADAPTERS: tuple[SiteAdapter, ...] = (GoormAdapter(), GenericCourseAdapter())


def adapter_for(url: str) -> SiteAdapter:
    """The first adapter that claims this URL. Generic always claims."""
    for adapter in ADAPTERS:
        if adapter.can_handle(url):
            return adapter
    return GenericCourseAdapter()


def build_course(url: str, document_title: str, anchors: tuple[Anchor, ...]) -> Course:
    """Read one course page's listing with the right adapter."""
    adapter = adapter_for(url)
    return Course(
        title=adapter.get_course_title(document_title, anchors),
        lessons=adapter.get_lessons(url, anchors),
        source_url=url,
    )


def course_from_html(url: str, markup: str) -> Course:
    """Read a listing from static HTML. Used by tests and non-JS pages."""
    title, anchors = parse_html(markup)
    return build_course(url, title, anchors)


__all__ = [
    "Course", "Lesson", "SiteAdapter", "canonical_lesson_url", "course_to_dict",
    "deduplicate", "load_course", "path_shape", "save_course",
    "ANCHOR_COLLECTOR_SCRIPT", "Anchor", "anchors_from_html", "anchors_from_records",
    "parse_html", "GenericCourseAdapter", "GoormAdapter",
    "ADAPTERS", "adapter_for", "build_course", "course_from_html",
]
