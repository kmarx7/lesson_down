"""Entry point for Lecture Archive.

A menu over two actions: open a browser to log into by hand, and visit a
lecture page. The lecture flow itself lives in app.lecture_session.
"""

from __future__ import annotations

import asyncio

from dotenv import load_dotenv

from app.browser.launcher import default_config, launched_browser
from app.browser.session import describe_session
from app.browser.urls import InvalidLectureUrl, validate_lecture_url
from app.course_batch import run_course_batch
from app.course_listing import run_course_listing
from app.lecture_session import run_lecture_session

OPEN_BROWSER = "1"
OPEN_LECTURE = "2"
LIST_COURSE = "3"
BATCH_COURSE = "4"
QUIT = "5"

MENU = """
Lecture Archive
  1. 브라우저 열기
  2. 강의 페이지 열기 (분석·저장)
  3. 강의 목록 보기
  4. 여러 강의 내려받기
  5. 종료
"""


def parse_menu_choice(raw: str) -> str | None:
    """Normalize menu input. None means 'not a valid choice, ask again'."""
    choice = raw.strip()
    return (
        choice
        if choice in (OPEN_BROWSER, OPEN_LECTURE, LIST_COURSE, BATCH_COURSE, QUIT)
        else None
    )


async def wait_for_enter(prompt: str) -> None:
    """Block on stdin without stalling the event loop."""
    await asyncio.to_thread(input, prompt)


async def prompt_url(label: str = "강의 URL") -> str | None:
    """Ask until the input is a valid http(s) URL. Blank input cancels."""
    while True:
        raw = await asyncio.to_thread(input, f"\n{label} (그냥 Enter를 누르면 취소)\n> ")
        if not raw.strip():
            return None
        try:
            return validate_lecture_url(raw)
        except InvalidLectureUrl as exc:
            print(f"  사용할 수 없는 URL입니다 — {exc}")


async def open_browser() -> None:
    async with launched_browser(default_config()):
        print("\n브라우저가 열렸습니다. 로그인 상태를 직접 확인하세요.")
        print("로그인이 필요하면 지금 브라우저에서 직접 로그인하면 됩니다.")
        await wait_for_enter("완료했으면 Enter를 누르세요 (브라우저 종료) ")
    print("브라우저를 닫았습니다. 세션은 프로필에 저장되었습니다.")


async def open_lecture_page() -> None:
    url = await prompt_url("강의 URL")
    if url is None:
        print("취소했습니다.")
        return
    await run_lecture_session(url)


async def list_course() -> None:
    url = await prompt_url("강의 과정(목록) URL")
    if url is None:
        print("취소했습니다.")
        return
    survey = (await asyncio.to_thread(
        input, "페이지 구조 조사도 함께 볼까요? (y/N) > ")).strip().lower() == "y"
    await run_course_listing(url, show_survey=survey)


async def batch_course() -> None:
    url = await prompt_url("강의 과정(목록) URL")
    if url is None:
        print("취소했습니다.")
        return
    survey = (await asyncio.to_thread(
        input, "페이지 구조 조사도 함께 볼까요? (y/N) > ")).strip().lower() == "y"
    await run_course_batch(url, show_survey=survey)


async def run() -> None:
    load_dotenv()
    config = default_config()

    while True:
        print(MENU)
        print(f"로그인 세션: {describe_session(config.profile_dir)}\n")

        choice = parse_menu_choice(await asyncio.to_thread(input, "선택> "))
        if choice == QUIT:
            print("종료합니다.")
            return
        if choice == OPEN_BROWSER:
            await open_browser()
        elif choice == OPEN_LECTURE:
            await open_lecture_page()
        elif choice == LIST_COURSE:
            await list_course()
        elif choice == BATCH_COURSE:
            await batch_course()
        else:
            print("1~5 중에서 입력하세요.")


def main() -> None:
    try:
        asyncio.run(run())
    except (KeyboardInterrupt, EOFError):
        print("\n종료합니다.")


if __name__ == "__main__":
    main()
