"""Download several lessons, one after another.

Strictly sequential. One browser context stays open for the whole run and
each lesson is handled to completion before the next begins — that keeps the
session stable, keeps player detection unambiguous, keeps each signed URL
used while it is still fresh, makes a failure attributable to one lesson, and
keeps the load on the site close to a person watching the course.

Playback is not automated. Where a site or the browser requires a real user
gesture to start a video, this asks for one rather than working around it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from playwright.async_api import Error as PlaywrightError

from app import PROJECT_ROOT
from app.downloader.models import DownloadStatus
from app.lecture_session import (
    downloadable,
    keep_temp_files,
    pick_pair,
    save_stream,
    temp_directory,
)
from app.manifest import MANIFEST_NAME, ManifestEntry, now_iso, write_manifest
from app.media.merger import merge_streams
from app.media.probe import probe_file
from app.events import EventBus
from app.naming import lesson_filename, unique_path
from app.prompts import ConsoleGate, UserGate
from app.sites.base import Course, Lesson

PLAYBACK_PROMPT = (
    "Please start the lesson video in the browser.\n"
    "Press Enter after playback begins. "
)
SEPARATOR = "-" * 33


class LessonStatus(str, Enum):
    PENDING = "PENDING"
    ANALYZING = "ANALYZING"
    DOWNLOADING = "DOWNLOADING"
    MERGING = "MERGING"
    COMPLETED = "COMPLETED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"

    def __str__(self) -> str:
        return self.value


@dataclass
class LessonDownloadJob:
    lesson: Lesson
    status: LessonStatus = LessonStatus.PENDING
    output: Path | None = None
    reason: str | None = None
    completed_at: datetime | None = None

    def finish(self, status: LessonStatus, *, output: Path | None = None,
               reason: str | None = None) -> None:
        self.status = status
        self.output = output or self.output
        self.reason = reason
        self.completed_at = datetime.now(timezone.utc)

    def to_entry(self) -> ManifestEntry:
        return ManifestEntry(
            index=self.lesson.index,
            title=self.lesson.title,
            url=self.lesson.url,
            status=str(self.status),
            output=self.output.name if self.output else None,
            reason=self.reason,
            completed_at=now_iso() if self.completed_at else None,
        )


@dataclass
class CourseDownloadJob:
    course_title: str
    jobs: list[LessonDownloadJob] = field(default_factory=list)

    def count(self, status: LessonStatus) -> int:
        return sum(1 for job in self.jobs if job.status is status)

    def summary(self) -> str:
        return "\n".join([
            "Course download completed.",
            "",
            f"Selected: {len(self.jobs)}",
            f"Completed: {self.count(LessonStatus.COMPLETED)}",
            f"Skipped: {self.count(LessonStatus.SKIPPED)}",
            f"Failed: {self.count(LessonStatus.FAILED)}",
        ])


async def already_downloaded(path: Path) -> bool:
    """True when a verified final file for this lesson is already on disk.

    Verification matters: a half-written file from an earlier crash must not
    be mistaken for a finished lesson. Byte-level resume is deliberately not
    implemented — re-fetching is simpler and a signed URL expires anyway.
    """
    if not path.is_file():
        return False
    info = await probe_file(path)
    return info.ok and bool(info.duration and info.duration > 0)


def existing_output(directory: Path, lesson: Lesson) -> Path:
    return directory / lesson_filename(lesson.index, lesson.title)


async def run_course_download(
    context,
    course: Course,
    lessons: list[Lesson],
    *,
    output_dir: Path | None = None,
    gate: UserGate | None = None,
    bus: EventBus | None = None,
) -> CourseDownloadJob:
    """Handle each selected lesson in turn. One failure never stops the run."""
    from app.analyzer.network_monitor import NetworkMonitor

    gate = gate or ConsoleGate()
    output_dir = output_dir or (PROJECT_ROOT / "downloads")
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / MANIFEST_NAME

    batch = CourseDownloadJob(course.title, [LessonDownloadJob(lesson) for lesson in lessons])
    total = len(batch.jobs)

    _emit(bus, "batch_started", course=course.title, total=total,
          lessons=[job.lesson.title for job in batch.jobs])

    for position, job in enumerate(batch.jobs, start=1):
        print(f"\n[{position}/{total}]")
        print(job.lesson.title)
        print()
        _emit(bus, "lesson_started", position=position, total=total,
              index=job.lesson.index, title=job.lesson.title)

        try:
            await _run_one(context, job, output_dir, NetworkMonitor, gate, bus)
        except (asyncio.CancelledError, KeyboardInterrupt):
            job.finish(LessonStatus.FAILED, reason="interrupted")
            write_manifest(manifest_path, course.title, [j.to_entry() for j in batch.jobs])
            raise
        except PlaywrightError as error:
            job.finish(LessonStatus.FAILED, reason=f"page error: {type(error).__name__}")
        except Exception as error:  # one lesson's problem is not the run's problem
            job.finish(LessonStatus.FAILED, reason=f"{type(error).__name__}: {error}")

        if job.status is LessonStatus.FAILED:
            print(f"\nLesson {job.lesson.index:02d} FAILED")
            print(f"Reason: {job.reason}")
            if position < total:
                print(f"\nContinue with Lesson {batch.jobs[position].lesson.index:02d}.")

        _emit(bus, "lesson_finished", position=position, index=job.lesson.index,
              title=job.lesson.title, status=str(job.status), reason=job.reason,
              output=job.output.name if job.output else None)

        # Written after every lesson so an interrupted run still leaves a record.
        write_manifest(manifest_path, course.title, [j.to_entry() for j in batch.jobs])
        if position < total:
            print(f"\n{SEPARATOR}")

    print()
    print("=" * 60)
    print(batch.summary())
    print("=" * 60)
    print(f"\nManifest: {manifest_path}")
    _emit(bus, "batch_finished", summary=batch.summary(),
          completed=batch.count(LessonStatus.COMPLETED),
          skipped=batch.count(LessonStatus.SKIPPED),
          failed=batch.count(LessonStatus.FAILED),
          selected=len(batch.jobs), manifest=str(manifest_path))
    return batch


def _emit(bus: EventBus | None, kind: str, **fields) -> None:
    if bus is not None:
        bus.publish(kind, **fields)


async def _run_one(context, job: LessonDownloadJob, output_dir: Path,
                   monitor_class, gate: UserGate, bus: EventBus | None) -> None:
    lesson = job.lesson

    if not lesson.accessible:
        job.finish(LessonStatus.SKIPPED, reason="lesson is not accessible")
        print("Not accessible. Skip.")
        _emit(bus, "status", text="Not accessible. Skip.")
        return

    destination = existing_output(output_dir, lesson)
    if await already_downloaded(destination):
        job.finish(LessonStatus.SKIPPED, output=destination, reason="already downloaded")
        print("Already downloaded.\nSkip.")
        _emit(bus, "status", text="Already downloaded. Skip.")
        return

    monitor = monitor_class()
    job.status = LessonStatus.ANALYZING
    print("Analyzing...")
    _emit(bus, "status", text="Analyzing...")

    page = context.pages[0] if context.pages else await context.new_page()
    monitor.attach(context)
    try:
        await page.goto(lesson.url)
        _emit(bus, "awaiting_playback", text=PLAYBACK_PROMPT)
        await gate.wait(PLAYBACK_PROMPT)
    finally:
        monitor.detach()

    await monitor.analyze()
    streams = downloadable(monitor)

    if not streams:
        protected = [s for s in monitor.streams if s.is_protected]
        reason = (
            "protected media detected" if protected else "media stream not detected"
        )
        job.finish(LessonStatus.FAILED, reason=reason)
        monitor.forget_urls()
        return

    pair = pick_pair(streams)
    print(f"Video stream found." if pair or any(s.kind == "video" for s in streams)
          else "Video stream not found.")
    print("Audio stream found." if pair or any(s.kind == "audio" for s in streams)
          else "Audio stream not found.")
    print("Protection: none detected.")
    _emit(bus, "streams", video=bool(pair or any(s.kind == "video" for s in streams)),
          audio=bool(pair or any(s.kind == "audio" for s in streams)), protection="none detected")

    try:
        await _fetch_and_assemble(context, monitor, job, streams, pair, destination, bus)
    finally:
        monitor.forget_urls()


async def _fetch_and_assemble(context, monitor, job, streams, pair, destination: Path,
                              bus: EventBus | None = None) -> None:
    from app.downloader.stream_downloader import PlaywrightFetcher

    fetcher = PlaywrightFetcher(context)
    directory = temp_directory()
    job.status = LessonStatus.DOWNLOADING

    if pair is None:
        # One stream carrying both tracks, or only one usable stream.
        print("\nDownloading stream...")
        _emit(bus, "status", text="Downloading stream...")
        single = await save_stream(fetcher, monitor, streams[0], job.lesson.index, directory)
        if single is None or single.status is not DownloadStatus.COMPLETED:
            job.finish(LessonStatus.FAILED, reason=single.error if single else "download failed")
            return
        final = unique_path(destination.parent, destination.name)
        single.destination.replace(final)
        job.finish(LessonStatus.COMPLETED, output=final)
        print(f"Completed.\n{final.name}")
        _emit(bus, "status", text=f"Completed. {final.name}")
        return

    video_stream, audio_stream = pair
    print("\nDownloading video...")
    _emit(bus, "status", text="Downloading video...")
    video_job = await save_stream(fetcher, monitor, video_stream, 1, directory)
    if video_job is None or video_job.status is not DownloadStatus.COMPLETED:
        job.finish(LessonStatus.FAILED,
                   reason=video_job.error if video_job else "video download failed")
        return

    print("\nDownloading audio...")
    _emit(bus, "status", text="Downloading audio...")
    audio_job = await save_stream(fetcher, monitor, audio_stream, 2, directory)
    if audio_job is None or audio_job.status is not DownloadStatus.COMPLETED:
        job.finish(LessonStatus.FAILED,
                   reason=audio_job.error if audio_job else "audio download failed")
        return

    job.status = LessonStatus.MERGING
    print("\nMerging...")
    _emit(bus, "status", text="Merging...")
    final = unique_path(destination.parent, destination.name)
    result = await merge_streams(
        video_job.destination, audio_job.destination, final, keep_sources=keep_temp_files()
    )
    if not result.ok:
        job.finish(LessonStatus.FAILED, reason=result.error)
        return

    job.finish(LessonStatus.COMPLETED, output=final)
    print(f"Completed.\n{final.name}")
    _emit(bus, "status", text=f"Completed. {final.name}")
