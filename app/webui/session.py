"""The one course run a web session is driving.

Single-run by design: the tool drives one visible browser that the user logs
into and presses play in, so a second concurrent run would fight it for the
same window. Starting one while another is active is refused.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from app import PROJECT_ROOT
from app.analyzer.protection_detector import EME_WATCH_SCRIPT
from app.browser.launcher import default_config, launched_browser
from app.browser.urls import redact_url
from app.course_download import already_downloaded, existing_output, run_course_download
from app.events import EventBus
from app.prompts import EventGate
from app.sites import ANCHOR_COLLECTOR_SCRIPT, anchors_from_records, build_course
from app.sites.base import Course, Lesson

LISTING_PROMPT = "브라우저에서 강의 목록이 다 보이면 계속을 누르세요."
SELECTION_PROMPT = "받을 강의를 고르세요."


@dataclass
class RunState:
    bus: EventBus = field(default_factory=EventBus)
    gate: EventGate = field(default_factory=EventGate)
    task: asyncio.Task | None = None
    course: Course | None = None
    stage: str = "idle"

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def snapshot(self) -> dict:
        return {
            "stage": self.stage,
            "running": self.running,
            "waiting": self.gate.prompt or None,
            "course": self.course.title if self.course else None,
        }


STATE = RunState()


def start(url: str, output_dir: Path | None = None) -> dict:
    """Begin a run. Refuses while one is already active."""
    if STATE.running:
        return {"ok": False, "error": "이미 실행 중입니다."}

    STATE.bus.clear()
    STATE.course = None
    STATE.stage = "opening"
    STATE.task = asyncio.create_task(_run(url, output_dir or PROJECT_ROOT / "downloads"))
    return {"ok": True}


def release(payload=None) -> dict:
    """Let the run past whatever it is waiting for."""
    if not STATE.gate.waiting:
        return {"ok": False, "error": "지금은 기다리는 중이 아닙니다."}
    STATE.gate.release(payload)
    return {"ok": True}


def cancel() -> dict:
    if not STATE.running:
        return {"ok": False, "error": "실행 중이 아닙니다."}
    STATE.task.cancel()
    return {"ok": True}


async def _run(url: str, output_dir: Path) -> None:
    bus, gate = STATE.bus, STATE.gate
    bus.publish("opening", url=redact_url(url))

    async def prepare(context):
        # Observation only: records that EME was requested, nothing more.
        await context.add_init_script(EME_WATCH_SCRIPT)

    try:
        config = default_config()
        config = config.__class__(profile_dir=config.profile_dir, start_url=url,
                                  headless=config.headless)
        async with launched_browser(config, prepare=prepare) as context:
            page = context.pages[0] if context.pages else await context.new_page()

            STATE.stage = "listing"
            bus.publish("awaiting_listing", text=LISTING_PROMPT)
            await gate.wait(LISTING_PROMPT)

            collected = await page.evaluate(ANCHOR_COLLECTOR_SCRIPT)
            anchors = anchors_from_records(collected.get("anchors", []))
            course = build_course(page.url, collected.get("title", ""), anchors)
            STATE.course = course

            if not course.lessons:
                bus.publish("no_lessons", text="목록을 찾지 못했습니다.")
                STATE.stage = "idle"
                return

            STATE.stage = "selecting"
            bus.publish("lessons", course=course.title,
                        lessons=[await _lesson_row(lesson, output_dir)
                                 for lesson in course.lessons])
            chosen = await gate.wait(SELECTION_PROMPT)

            lessons = _selected(course, chosen or [])
            if not lessons:
                bus.publish("cancelled", text="선택이 없어 종료합니다.")
                STATE.stage = "idle"
                return

            STATE.stage = "downloading"
            await run_course_download(
                context, course, lessons, output_dir=output_dir, gate=gate, bus=bus
            )
    except asyncio.CancelledError:
        bus.publish("cancelled", text="사용자가 중단했습니다.")
        raise
    except Exception as error:
        bus.publish("error", text=f"{type(error).__name__}: {error}")
    finally:
        STATE.stage = "idle"


async def _lesson_row(lesson: Lesson, output_dir: Path) -> dict:
    if not lesson.accessible:
        mark = "blocked"
    elif await already_downloaded(existing_output(output_dir, lesson)):
        mark = "done"
    else:
        mark = "pending"
    return {"index": lesson.index, "title": lesson.title, "state": mark}


def _selected(course: Course, indexes) -> list[Lesson]:
    wanted = {int(index) for index in indexes}
    return [lesson for lesson in course.lessons if lesson.index in wanted]
