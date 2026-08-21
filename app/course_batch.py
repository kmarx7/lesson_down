"""Pick lessons from a course and download them one after another.

The listing and the downloads share one browser context: the login session
and each lesson's media URLs are only valid inside it, and reopening the
browser per lesson would throw both away.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from playwright.async_api import Error as PlaywrightError

from app import PROJECT_ROOT
from app.browser.launcher import default_config, launched_browser
from app.browser.urls import redact_url, scrub_url
from app.course_download import existing_output, already_downloaded, run_course_download
from app.prompts import ConsoleGate
from app.selection import parse_selection
from app.sites import ANCHOR_COLLECTOR_SCRIPT, anchors_from_records, build_course
from app.sites.base import Course, Lesson
from app.sites.survey import survey_report
from app.analyzer.protection_detector import EME_WATCH_SCRIPT

DOWNLOADED_MARK = "x"
BLOCKED_MARK = "-"
PENDING_MARK = " "


async def _ask(prompt: str) -> str:
    return await asyncio.to_thread(input, prompt)


async def render_listing(course: Course, output_dir: Path) -> str:
    """The course with a mark per lesson: done, blocked, or pending."""
    lines = ["Course:", course.title or "(제목 없음)", ""]
    for lesson in course.lessons:
        if not lesson.accessible:
            mark = BLOCKED_MARK
        elif await already_downloaded(existing_output(output_dir, lesson)):
            mark = DOWNLOADED_MARK
        else:
            mark = PENDING_MARK
        lines.append(f"[{mark}] {lesson.index:02d}. {lesson.title}")

    lines.extend([
        "",
        f"[{DOWNLOADED_MARK}] 이미 받음   [{BLOCKED_MARK}] 접근 불가   "
        f"[{PENDING_MARK}] 미다운로드",
    ])
    return "\n".join(lines)


async def prompt_selection(count: int) -> tuple[int, ...] | None:
    """Ask which lessons to take. Blank input cancels."""
    while True:
        raw = await _ask("\n선택 (예: 2-4, 2,3,4, all / Enter로 취소)\n> ")
        if not raw.strip():
            return None
        selection = parse_selection(raw, count)
        if selection.problems:
            for problem in selection.problems:
                print(f"  {problem}")
            continue
        return selection.indexes


async def run_course_batch(url: str, *, show_survey: bool = False) -> None:
    """Open the course page, choose lessons, then download them in order."""
    print(f"\nOpening course page... {redact_url(url)}")
    config = replace(default_config(), start_url=url)
    output_dir = PROJECT_ROOT / "downloads"

    async def prepare(context):
        # Observation only: records that EME was requested, nothing more.
        await context.add_init_script(EME_WATCH_SCRIPT)

    try:
        async with launched_browser(config, prepare=prepare) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            print("페이지가 열렸습니다. 목록이 다 보이면 Enter를 누르세요.")
            await _ask("\nEnter > ")

            collected = await page.evaluate(ANCHOR_COLLECTOR_SCRIPT)
            anchors = anchors_from_records(collected.get("anchors", []))
            course = build_course(page.url, collected.get("title", ""), anchors)

            if show_survey:
                print()
                print(survey_report(page.url, collected.get("title", ""), anchors))

            if not course.lessons:
                print("\n목록을 찾지 못했습니다. 구조 조사를 켜고 다시 시도해 보세요.")
                return

            print()
            print(await render_listing(course, output_dir))

            indexes = await prompt_selection(len(course.lessons))
            if indexes is None:
                print("취소했습니다.")
                return

            lessons = _selected_lessons(course, indexes)
            print(f"\n{len(lessons)}개 강의를 순서대로 처리합니다. 동시 다운로드는 하지 않습니다.")
            await run_course_download(
                context, course, lessons, output_dir=output_dir, gate=ConsoleGate()
            )
    except PlaywrightError as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(f"페이지를 열지 못했습니다 — {scrub_url(first_line, url)}")


def _selected_lessons(course: Course, indexes: tuple[int, ...]) -> list[Lesson]:
    by_index = {lesson.index: lesson for lesson in course.lessons}
    return [by_index[index] for index in indexes if index in by_index]
