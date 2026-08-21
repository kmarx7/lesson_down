"""Read a course page's lesson list in the logged-in browser.

Opens the page the user names, reads the links already rendered there, and
prints them. It never opens a lesson, never plays a video, and never
downloads.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from playwright.async_api import Error as PlaywrightError

from app import PROJECT_ROOT
from app.browser.launcher import default_config, launched_browser
from app.browser.urls import redact_url, scrub_url
from app.sites import ANCHOR_COLLECTOR_SCRIPT, anchors_from_records, build_course, save_course
from app.sites.survey import survey_report

COURSE_FILE = "course.json"


async def _ask(prompt: str) -> str:
    return await asyncio.to_thread(input, prompt)


async def collect_course(url: str, *, show_survey: bool = False):
    """Open the course page and return the extracted Course, or None."""
    print(f"\nOpening course page... {redact_url(url)}")
    config = replace(default_config(), start_url=url)

    try:
        async with launched_browser(config) as context:
            page = context.pages[0] if context.pages else await context.new_page()
            print("페이지가 열렸습니다. 목록이 다 보이면 Enter를 누르세요.")
            print("(스크롤이나 펼치기가 필요하면 지금 브라우저에서 직접 하세요.)")
            await _ask("\nEnter > ")

            collected = await page.evaluate(ANCHOR_COLLECTOR_SCRIPT)
            anchors = anchors_from_records(collected.get("anchors", []))
            document_title = collected.get("title", "")
            current_url = page.url
    except PlaywrightError as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(f"페이지를 열지 못했습니다 — {scrub_url(first_line, url)}")
        return None

    if show_survey:
        print()
        print(survey_report(current_url, document_title, anchors))

    return build_course(current_url, document_title, anchors)


async def run_course_listing(url: str, *, show_survey: bool = False) -> None:
    course = await collect_course(url, show_survey=show_survey)
    if course is None:
        return

    print()
    print("=" * 60)
    print(course.describe())
    print("=" * 60)

    if not course.lessons:
        print("\n목록을 찾지 못했습니다. --survey로 페이지 구조를 확인해 보세요.")
        return

    answer = (await _ask(f"\n{COURSE_FILE}에 저장할까요? (y/N) > ")).strip().lower()
    if answer != "y":
        return

    path = save_course(course, PROJECT_ROOT / "data" / COURSE_FILE)
    print(f"저장: {path}")
    print("제목과 정규화된 URL만 저장했습니다. 쿠키·토큰·서명 URL은 저장하지 않습니다.")
