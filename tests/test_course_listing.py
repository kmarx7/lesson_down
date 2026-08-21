"""Course listing extraction, driven by HTML fixtures."""

import json

import pytest

from app.sites import (
    Course,
    GenericCourseAdapter,
    GoormAdapter,
    Lesson,
    adapter_for,
    anchors_from_html,
    canonical_lesson_url,
    course_from_html,
    deduplicate,
    load_course,
    path_shape,
    save_course,
)
from app.sites.dom import Anchor, anchors_from_records, parse_html
from app.sites.survey import survey_report

# Directory-shaped, as a real course page is: relative hrefs on /course/7
# would resolve to /course/lecture/... instead, exactly as a browser does.
COURSE_URL = "https://edu.example.ac.kr/course/7/"


@pytest.fixture
def course(fixture_text):
    return course_from_html(COURSE_URL, fixture_text("course_page.html"))


class TestCourseTitle:
    def test_title_is_extracted(self, course):
        assert course.title == "AI 어시스턴트 업무 자동화 실습"

    def test_site_name_after_a_separator_is_dropped(self):
        adapter = GenericCourseAdapter()
        assert adapter.get_course_title("긴 과정 제목입니다 | 사이트", ()) == "긴 과정 제목입니다"

    def test_site_name_before_a_separator_is_dropped_too(self):
        adapter = GenericCourseAdapter()
        assert adapter.get_course_title("goorm - 데이터 분석 심화 과정", ()) == "데이터 분석 심화 과정"

    def test_a_title_without_a_separator_survives(self):
        assert GenericCourseAdapter().get_course_title("단일 제목", ()) == "단일 제목"


class TestLessonExtraction:
    def test_lessons_are_found(self, course):
        assert len(course.lessons) == 6

    def test_titles_are_in_page_order(self, course):
        assert [lesson.title for lesson in course.lessons][:4] == [
            "1-1 AI Assistant 이해",
            "1-2 GPTs",
            "2-1 LangChain 구조 이해하기",
            "2-2 PromptTemplate",
        ]

    def test_lessons_are_numbered_from_one(self, course):
        assert [lesson.index for lesson in course.lessons] == [1, 2, 3, 4, 5, 6]

    def test_navigation_links_are_excluded(self, course):
        titles = " ".join(lesson.title for lesson in course.lessons)
        for word in ("홈으로", "검색", "마이페이지", "로그아웃"):
            assert word not in titles

    def test_non_navigational_schemes_are_excluded(self, course):
        joined = " ".join(lesson.url for lesson in course.lessons)
        assert "mailto:" not in joined and "javascript:" not in joined

    def test_no_url_is_invented(self, fixture_text, course):
        """Every stored URL must correspond to an href in the page."""
        hrefs = {anchor.href for anchor in anchors_from_html(fixture_text("course_page.html"))}
        resolved = {canonical_lesson_url(COURSE_URL, href) for href in hrefs}
        assert {lesson.url for lesson in course.lessons} <= resolved

    def test_lesson_ids_are_not_enumerated(self, course):
        """107 is not in the page, so it must not be in the listing."""
        assert not any(lesson.url.endswith("107") for lesson in course.lessons)


class TestUrlNormalization:
    def test_relative_urls_become_absolute(self, course):
        assert course.lessons[0].url == "https://edu.example.ac.kr/course/7/lecture/101"

    def test_absolute_urls_are_kept(self, course):
        assert course.lessons[3].url == "https://edu.example.ac.kr/course/7/lecture/104"

    def test_session_parameters_are_stripped(self, course):
        joined = " ".join(lesson.url for lesson in course.lessons)
        assert "session=" not in joined
        assert "SHOULD_NOT_BE_SAVED" not in joined

    def test_fragments_are_stripped(self, course):
        assert not any("#" in lesson.url for lesson in course.lessons)

    @pytest.mark.parametrize(
        "href", ["#tab", "javascript:void(0)", "mailto:a@b.c", "tel:+8210", ""]
    )
    def test_non_page_hrefs_are_rejected(self, href):
        assert canonical_lesson_url(COURSE_URL, href) is None

    def test_harmless_query_parameters_survive(self):
        assert canonical_lesson_url(COURSE_URL, "lecture/1?page=2") == (
            "https://edu.example.ac.kr/course/7/lecture/1?page=2"
        )

    def test_trailing_slashes_are_normalized(self):
        assert canonical_lesson_url(COURSE_URL, "lecture/1/") == (
            "https://edu.example.ac.kr/course/7/lecture/1"
        )


class TestDuplicateRemoval:
    def test_the_same_lesson_linked_twice_appears_once(self, course):
        urls = [lesson.url for lesson in course.lessons]
        assert len(urls) == len(set(urls))

    def test_the_first_appearance_wins(self, course):
        """The sidebar '이어서 학습하기' repeat must not replace the real title."""
        first = next(lesson for lesson in course.lessons if lesson.url.endswith("101"))
        assert first.title == "1-1 AI Assistant 이해"

    def test_deduplicate_renumbers(self):
        deduped = deduplicate([
            Lesson(1, "a", "https://x/1"),
            Lesson(2, "b", "https://x/2"),
            Lesson(3, "a again", "https://x/1"),
        ])
        assert [lesson.index for lesson in deduped] == [1, 2]

    def test_deduplicate_preserves_order(self):
        deduped = deduplicate([Lesson(1, "b", "https://x/2"), Lesson(2, "a", "https://x/1")])
        assert [lesson.title for lesson in deduped] == ["b", "a"]


class TestInaccessibleLessons:
    def test_locked_lessons_are_listed_not_hidden(self, course):
        """Hiding them would conceal that the course has more in it."""
        locked = [lesson for lesson in course.lessons if not lesson.accessible]
        assert {lesson.title for lesson in locked} == {"3-1 RAG 파이프라인", "3-2 벡터 DB"}

    def test_aria_disabled_marks_a_lesson_inaccessible(self):
        assert Anchor("/x", "t", aria_disabled="true").looks_locked is True

    def test_a_locked_class_marks_a_lesson_inaccessible(self):
        assert Anchor("/x", "t", classes="item is-locked").looks_locked is True

    def test_an_item_without_an_href_is_inaccessible(self):
        assert Anchor("", "t", has_href=False).looks_locked is True

    def test_an_ordinary_link_is_accessible(self):
        assert Anchor("/x", "t", classes="lesson-item").looks_locked is False

    def test_describe_marks_blocked_lessons(self, course):
        rendered = course.describe()
        assert "접근 불가" in rendered
        assert "접근 불가로 표시된 항목: 2개" in rendered


class TestEmptyPage:
    def test_a_login_wall_yields_no_lessons(self, fixture_text):
        result = course_from_html(COURSE_URL, fixture_text("course_page_empty.html"))
        assert result.lessons == ()

    def test_too_few_links_is_not_a_lesson_list(self):
        markup = '<a href="/course/1/x/1">a</a><a href="/course/1/x/2">b</a>'
        assert course_from_html(COURSE_URL, markup).lessons == ()


class TestAdapterSelection:
    @pytest.mark.parametrize(
        "url",
        ["https://edu.goorm.io/course/7", "https://goorm.io/x", "https://sub.goorm.dev/c/1"],
    )
    def test_goorm_urls_pick_the_goorm_adapter(self, url):
        assert adapter_for(url).name == "goorm"

    def test_other_sites_fall_back_to_generic(self):
        assert adapter_for("https://lms.example.ac.kr/course/1").name == "generic"

    def test_a_lookalike_domain_is_not_goorm(self):
        assert adapter_for("https://notgoorm.io/course/1").name == "generic"

    def test_the_generic_adapter_claims_everything(self):
        assert GenericCourseAdapter().can_handle("https://anything.example/x") is True

    def test_goorm_reads_the_same_fixture(self, fixture_text):
        """Until its DOM is inspected, Goorm defers to the shape-based reader."""
        markup = fixture_text("course_page.html")
        generic = GenericCourseAdapter().get_lessons(COURSE_URL, anchors_from_html(markup))
        goorm = GoormAdapter().get_lessons(COURSE_URL, anchors_from_html(markup))
        assert generic == goorm


class TestPathShape:
    def test_numeric_identifiers_are_blanked(self):
        assert path_shape("https://x/course/12/lesson/34") == "/course/*/lesson/*"

    def test_uuid_identifiers_are_blanked(self):
        shaped = path_shape("https://x/l/51936d55-9f2c-1e77-b4d3/play")
        assert shaped == "/l/*/play"

    def test_two_lessons_of_one_course_share_a_shape(self):
        assert path_shape("https://x/c/1/l/2") == path_shape("https://x/c/1/l/9")


class TestPersistence:
    def test_saved_file_has_titles_and_urls(self, course, tmp_path):
        path = save_course(course, tmp_path / "course.json")
        document = json.loads(path.read_text(encoding="utf-8"))

        assert document["title"] == "AI 어시스턴트 업무 자동화 실습"
        assert len(document["lessons"]) == 6
        assert document["lessons"][0]["url"].startswith("https://")

    def test_saved_file_carries_no_secrets(self, course, tmp_path):
        raw = save_course(course, tmp_path / "course.json").read_text(encoding="utf-8")

        assert "SHOULD_NOT_BE_SAVED" not in raw
        for forbidden in ("session", "cookie", "token", "authorization", "pathsig"):
            assert forbidden not in raw.lower()

    def test_accessibility_survives_a_round_trip(self, course, tmp_path):
        path = save_course(course, tmp_path / "course.json")
        restored = load_course(path)

        assert len(restored.lessons) == len(course.lessons)
        assert [l.accessible for l in restored.lessons] == [
            l.accessible for l in course.lessons
        ]


class TestSurvey:
    def test_survey_names_the_dominant_shape(self, fixture_text):
        title, anchors = parse_html(fixture_text("course_page.html"))
        report = survey_report(COURSE_URL, title, anchors)

        assert "/course/*/lecture/*" in report
        assert "anchors found" in report

    def test_survey_on_a_login_wall_shows_there_is_nothing_to_group(self, fixture_text):
        title, anchors = parse_html(fixture_text("course_page_empty.html"))
        report = survey_report(COURSE_URL, title, anchors)

        assert "anchors found  : 1" in report
        assert "/course/*/lecture/*" not in report

    def test_survey_on_a_page_with_no_links_at_all_says_so(self):
        report = survey_report(COURSE_URL, "빈 페이지", ())
        assert "링크 후보 없음" in report


class TestLiveCollectorRecords:
    def test_records_from_the_page_script_become_anchors(self):
        anchors = anchors_from_records([
            {"href": "/c/1/l/1", "text": " 1-1  제목 ", "classes": "a", "has_href": True},
            {"href": "", "text": "잠김", "classes": "locked", "has_href": False},
        ])
        assert anchors[0].text == "1-1  제목".replace("  ", "  ")
        assert anchors[1].looks_locked is True

    def test_malformed_records_are_skipped(self):
        assert anchors_from_records([None, "nope", 42]) == ()

    def test_the_collector_script_only_reads(self):
        from app.sites.dom import ANCHOR_COLLECTOR_SCRIPT

        for forbidden in (".click(", ".play(", "location.href =", "window.open"):
            assert forbidden not in ANCHOR_COLLECTOR_SCRIPT
