"""One lecture visit: open the page, watch, analyze, save, merge.

Everything happens while the browser context is alive, because both the login
session and the URLs the player obtained during playback are only valid for
as long as it is.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from pathlib import Path

from playwright.async_api import Error as PlaywrightError

from app import PROJECT_ROOT
from app.analyzer.ffprobe import FFPROBE_INSTALL_HINT, find_ffprobe
from app.analyzer.network_monitor import NetworkMonitor, make_console_reporter
from app.analyzer.protection_detector import EME_WATCH_SCRIPT
from app.browser.launcher import default_config, launched_browser
from app.browser.urls import redact_url, scrub_url
from app.downloader.models import DownloadJob, DownloadStatus
from app.downloader.progress import make_console_progress
from app.downloader.stream_downloader import (
    PlaywrightFetcher,
    destination_for,
    download_stream,
    probe_resource,
)
from app.media.merger import KEEP_TEMP_FILES_DEFAULT, merge_streams

TEMP_DIRNAME = "temp"
MERGE_CHOICE = "m"
DEFAULT_OUTPUT_NAME = "lecture"


def lecture_output_path(directory: Path, name: str = DEFAULT_OUTPUT_NAME) -> Path:
    """A free path under `directory`. Naming from the lecture title is stage 10."""
    stem = name or DEFAULT_OUTPUT_NAME
    candidate = directory / f"{stem}.mp4"
    counter = 2
    while candidate.exists():
        candidate = directory / f"{stem}_{counter}.mp4"
        counter += 1
    return candidate


def temp_directory() -> Path:
    return PROJECT_ROOT / "downloads" / TEMP_DIRNAME


def keep_temp_files(env=os.environ) -> bool:
    """Whether source streams survive a successful merge. Default: keep."""
    from app.browser.launcher import parse_bool

    return parse_bool(env.get("KEEP_TEMP_FILES"), default=KEEP_TEMP_FILES_DEFAULT)


async def _ask(prompt: str) -> str:
    return await asyncio.to_thread(input, prompt)


def downloadable(monitor: NetworkMonitor) -> list:
    return [stream for stream in monitor.streams if stream.eligibility.is_downloadable]


def pick_pair(streams: list) -> tuple[object, object] | None:
    """The largest video stream and the largest audio stream, if both exist.

    Largest by observed size: when a player offers several renditions, the one
    it actually pulled the most of is the one being watched.
    """
    videos = [s for s in streams if s.kind == "video"]
    audios = [s for s in streams if s.kind == "audio"]
    if not videos or not audios:
        return None
    largest = lambda group: max(group, key=lambda s: s.declared_total_size or s.total_observed_bytes)
    return largest(videos), largest(audios)


async def save_stream(fetcher, monitor, stream, index: int, directory: Path) -> DownloadJob | None:
    """Probe and download one stream. Returns the finished job, or None."""
    url = monitor.url_for(stream)
    if url is None:
        print(f"  {stream.resource_id}: 이 세션에 URL이 없습니다. 페이지를 다시 열고 재생하세요.")
        return None

    print(f"\nProbing resource structure for {stream.resource_id} ...")
    probe = await probe_resource(fetcher, url)
    print(probe.describe())
    if not probe.can_download:
        return None

    job = DownloadJob(
        stream_id=stream.resource_id,
        media_type=stream.kind,
        destination=destination_for(directory, index, stream.extension or ".mp4"),
    )
    print(f"\nDownloading:\n{stream.resource_id}\n")
    await download_stream(fetcher, url, job, probe, on_progress=make_console_progress())

    if job.status is DownloadStatus.COMPLETED:
        print(f"저장: {job.destination.name}  ({job.downloaded_bytes:,} bytes)")
    else:
        print(f"\n{job.status}: {job.error or '-'}")
        if job.part_path.exists():
            print(f"  부분 파일 보관: {job.part_path}")
    return job


async def offer_save(context, monitor: NetworkMonitor) -> None:
    """Offer the eligible streams, and merge a video/audio pair on request."""
    streams = downloadable(monitor)
    if not streams:
        print("\n저장 가능한 스트림이 없습니다.")
        return

    pair = pick_pair(streams)
    print("\n저장 가능한 스트림:")
    for number, stream in enumerate(streams, start=1):
        size = (
            f"{stream.declared_total_size:,} bytes" if stream.declared_total_size else "크기 미상"
        )
        print(f"  {number}. [{stream.kind.upper():5}] {stream.resource_id}  {size}")
    if pair:
        print(f"  {MERGE_CHOICE}. VIDEO + AUDIO 둘 다 받아서 하나로 병합")

    choice = await _prompt_choice(len(streams), offer_merge=bool(pair))
    if choice is None:
        print("저장을 건너뜁니다.")
        return

    fetcher = PlaywrightFetcher(context)
    directory = temp_directory()

    if choice == MERGE_CHOICE:
        await _save_and_merge(fetcher, monitor, pair, directory)
        return

    await save_stream(fetcher, monitor, streams[choice], choice + 1, directory)


async def _prompt_choice(count: int, *, offer_merge: bool) -> int | str | None:
    options = f"1~{count}" + (f" 또는 {MERGE_CHOICE}" if offer_merge else "")
    while True:
        raw = (await _ask(f"\n선택 ({options}, Enter로 건너뛰기) > ")).strip().lower()
        if not raw:
            return None
        if offer_merge and raw == MERGE_CHOICE:
            return MERGE_CHOICE
        if raw.isdigit() and 1 <= int(raw) <= count:
            return int(raw) - 1
        print(f"  {options} 중에서 입력하세요.")


async def _save_and_merge(fetcher, monitor, pair, directory: Path) -> None:
    video_stream, audio_stream = pair

    video_job = await save_stream(fetcher, monitor, video_stream, 1, directory)
    if video_job is None or video_job.status is not DownloadStatus.COMPLETED:
        print("\nVIDEO 저장에 실패해서 병합하지 않습니다.")
        return

    audio_job = await save_stream(fetcher, monitor, audio_stream, 2, directory)
    if audio_job is None or audio_job.status is not DownloadStatus.COMPLETED:
        print("\nAUDIO 저장에 실패해서 병합하지 않습니다. VIDEO 파일은 그대로 둡니다.")
        return

    output = lecture_output_path(PROJECT_ROOT / "downloads")
    print(f"\nMerging into {output.name} ...")
    result = await merge_streams(
        video_job.destination,
        audio_job.destination,
        output,
        keep_sources=keep_temp_files(),
    )

    print()
    print(result.describe())
    if result.ok and not result.removed_sources:
        print(f"\n임시 파일 유지: {directory}")


async def run_lecture_session(url: str) -> None:
    """Open a lecture page, observe playback, then offer to save."""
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
        async with launched_browser(config, prepare=prepare) as context:
            print("강의 페이지 열림. 현재 로그인 세션을 사용합니다.")
            print("\n이제 브라우저에서 영상을 재생하세요.")
            print("\nNetwork monitoring...")
            await _ask("\nEnter를 누르면 분석 종료 ")

            monitor.detach()
            print("\n스트림 분석 중...")
            await monitor.analyze()

            print()
            print("=" * 60)
            print(monitor.report())
            print("=" * 60)

            await offer_save(context, monitor)
            monitor.forget_urls()
    except PlaywrightError as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(f"페이지를 열지 못했습니다 — {scrub_url(first_line, url)}")
        return
