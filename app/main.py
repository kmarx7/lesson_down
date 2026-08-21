"""Entry point for Lecture Archive.

Opens a browser the user logs into by hand, opens lecture pages in that
same logged-in session, and observes which media requests the browser makes
when the user presses play.

Nothing is downloaded, replayed, or written to disk. Later stages do that.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from dotenv import load_dotenv
from playwright.async_api import Error as PlaywrightError

from app.analyzer.protection_detector import EME_WATCH_SCRIPT
from app.analyzer.ffprobe import FFPROBE_INSTALL_HINT, find_ffprobe
from app.analyzer.network_monitor import NetworkMonitor, make_console_reporter
from app.browser.launcher import default_config, launched_browser
from app.browser.session import describe_session
from app.browser.urls import (
    InvalidLectureUrl,
    redact_url,
    scrub_url,
    validate_lecture_url,
)

OPEN_BROWSER = "1"
OPEN_LECTURE = "2"
QUIT = "3"

MENU = """
Lecture Archive
  1. 브라우저 열기
  2. 강의 페이지 열기
  3. 종료
"""


def parse_menu_choice(raw: str) -> str | None:
    """Normalize menu input. None means 'not a valid choice, ask again'."""
    choice = raw.strip()
    return choice if choice in (OPEN_BROWSER, OPEN_LECTURE, QUIT) else None


async def wait_for_enter(prompt: str) -> None:
    """Block on stdin without stalling the event loop."""
    await asyncio.to_thread(input, prompt)


async def prompt_lecture_url() -> str | None:
    """Ask until the input is a valid http(s) URL. Blank input cancels."""
    while True:
        raw = await asyncio.to_thread(input, "\n강의 URL (그냥 Enter를 누르면 취소)\n> ")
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
    url = await prompt_lecture_url()
    if url is None:
        print("취소했습니다.")
        return

    # Only the redacted form is ever printed; the raw URL goes to the browser.
    print(f"\nOpening lecture page... {redact_url(url)}")
    config = replace(default_config(), start_url=url)
    monitor = NetworkMonitor(on_detect=make_console_reporter())

    if find_ffprobe() is None:
        print()
        print(FFPROBE_INSTALL_HINT)
        print("계속 진행하지만 스트림 종류는 UNKNOWN으로 표시됩니다.")

    async def prepare(context):
        # Observation only: records that EME was requested, nothing more.
        await context.add_init_script(EME_WATCH_SCRIPT)
        monitor.attach(context)

    try:
        # Listeners attach before the first navigation so nothing is missed.
        async with launched_browser(config, prepare=prepare):
            print("강의 페이지 열림. 현재 로그인 세션을 사용합니다.")
            print("\n이제 브라우저에서 영상을 재생하세요.")
            print("\nNetwork monitoring...")
            await wait_for_enter("\nEnter를 누르면 분석 종료 ")
    except PlaywrightError as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(f"페이지를 열지 못했습니다 — {scrub_url(first_line, url)}")
        return
    finally:
        monitor.detach()

    print("\n스트림 분석 중...")
    await monitor.analyze()

    print()
    print("=" * 60)
    print(monitor.report())
    print("=" * 60)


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
        else:
            print("1, 2, 3 중에서 입력하세요.")


def main() -> None:
    try:
        asyncio.run(run())
    except (KeyboardInterrupt, EOFError):
        print("\n종료합니다.")


if __name__ == "__main__":
    main()
