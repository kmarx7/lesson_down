"""Selection parsing, naming, manifests, and the sequential batch model."""

import asyncio
import json

import pytest

from app.course_download import (
    CourseDownloadJob,
    LessonDownloadJob,
    LessonStatus,
    already_downloaded,
    existing_output,
)
from app.manifest import MANIFEST_NAME, ManifestEntry, read_manifest, write_manifest
from app.naming import lesson_filename, safe_filename, unique_path
from app.selection import parse_selection
from app.sites.base import Lesson


def lesson(index=1, title="1-1 AI Assistant 이해", accessible=True):
    return Lesson(index=index, title=title,
                  url=f"https://edu.example.ac.kr/course/7/lecture/{100 + index}",
                  accessible=accessible)


class TestSelectionParsing:
    def test_a_range(self):
        assert parse_selection("2-4", 5).indexes == (2, 3, 4)

    def test_a_comma_list(self):
        assert parse_selection("2,3,4", 5).indexes == (2, 3, 4)

    def test_a_single_number(self):
        assert parse_selection("3", 5).indexes == (3,)

    def test_ranges_and_singles_together(self):
        assert parse_selection("1,3-5", 6).indexes == (1, 3, 4, 5)

    def test_whitespace_is_tolerated(self):
        assert parse_selection(" 2 , 4 - 5 ", 5).indexes == (2, 4, 5)

    @pytest.mark.parametrize("raw", ["all", "ALL", "a", "전체", "*"])
    def test_all_keywords(self, raw):
        assert parse_selection(raw, 3).indexes == (1, 2, 3)

    def test_duplicates_collapse_and_order_is_ascending(self):
        assert parse_selection("4,2,2,3-4", 5).indexes == (2, 3, 4)

    def test_out_of_range_is_reported_not_dropped(self):
        """Silently ignoring a number would make the listing lie."""
        result = parse_selection("2,9", 5)

        assert any("9번" in problem for problem in result.problems)
        assert result.ok is False   # the caller re-prompts rather than using a partial list

    def test_a_backwards_range_is_reported(self):
        assert parse_selection("5-2", 6).problems

    def test_non_numeric_input_is_reported(self):
        assert parse_selection("abc", 5).problems

    def test_blank_input_is_reported(self):
        assert parse_selection("", 5).problems
        assert parse_selection("   ", 5).problems

    def test_a_valid_selection_is_ok(self):
        assert parse_selection("1-3", 5).ok is True


class TestSafeFilenames:
    def test_a_normal_title_survives(self):
        assert safe_filename("2-1 LangChain 구조 이해하기") == "2-1 LangChain 구조 이해하기"

    def test_path_separators_cannot_redirect_the_write(self):
        cleaned = safe_filename("../../etc/passwd")
        assert "/" not in cleaned and "\\" not in cleaned

    def test_windows_forbidden_characters_are_removed(self):
        for character in '<>:"/\\|?*':
            assert character not in safe_filename(f"a{character}b")

    def test_control_characters_are_removed(self):
        assert "\x00" not in safe_filename("a\x00b") and "\n" not in safe_filename("a\nb")

    def test_a_reserved_device_name_is_escaped(self):
        assert safe_filename("CON") == "CON_"
        assert safe_filename("lpt1") == "lpt1_"

    def test_an_empty_title_falls_back(self):
        assert safe_filename("") == "lecture"
        assert safe_filename("   ") == "lecture"
        assert safe_filename("...") == "lecture"

    def test_trailing_dots_and_spaces_are_stripped(self):
        """Windows drops them silently, which would merge two distinct titles."""
        assert safe_filename("강의 1. ") == "강의 1"

    def test_very_long_titles_are_truncated(self):
        assert len(safe_filename("가" * 400)) <= 120

    def test_lesson_filename_is_numbered_and_ordered(self):
        assert lesson_filename(3, "2-1 LangChain") == "03. 2-1 LangChain.mp4"

    def test_unique_path_avoids_an_existing_file(self, tmp_path):
        (tmp_path / "a.mp4").write_bytes(b"x")
        assert unique_path(tmp_path, "a.mp4").name == "a_2.mp4"

    def test_unique_path_returns_the_plain_name_when_free(self, tmp_path):
        assert unique_path(tmp_path, "a.mp4").name == "a.mp4"


class TestJobModel:
    def test_a_new_job_is_pending(self):
        assert LessonDownloadJob(lesson()).status is LessonStatus.PENDING

    def test_finishing_records_the_outcome(self, tmp_path):
        job = LessonDownloadJob(lesson())
        job.finish(LessonStatus.COMPLETED, output=tmp_path / "01. x.mp4")

        assert job.status is LessonStatus.COMPLETED
        assert job.completed_at is not None

    def test_summary_counts_every_outcome(self):
        batch = CourseDownloadJob("과정", [LessonDownloadJob(lesson(i)) for i in range(1, 5)])
        batch.jobs[0].finish(LessonStatus.COMPLETED)
        batch.jobs[1].finish(LessonStatus.COMPLETED)
        batch.jobs[2].finish(LessonStatus.SKIPPED)
        batch.jobs[3].finish(LessonStatus.FAILED, reason="media stream not detected")

        summary = batch.summary()
        assert "Selected: 4" in summary
        assert "Completed: 2" in summary
        assert "Skipped: 1" in summary
        assert "Failed: 1" in summary

    def test_every_specified_status_exists(self):
        for name in ("PENDING", "ANALYZING", "DOWNLOADING", "MERGING",
                     "COMPLETED", "SKIPPED", "FAILED"):
            assert LessonStatus[name]


class TestAlreadyDownloaded:
    @pytest.mark.asyncio
    async def test_a_missing_file_is_not_downloaded(self, tmp_path):
        assert await already_downloaded(tmp_path / "nope.mp4") is False

    @pytest.mark.asyncio
    async def test_a_garbage_file_does_not_count_as_downloaded(self, tmp_path):
        """A half-written file from a crash must not be mistaken for a lesson."""
        broken = tmp_path / "01. x.mp4"
        broken.write_bytes(b"not media" * 100)
        assert await already_downloaded(broken) is False

    @pytest.mark.asyncio
    async def test_a_real_media_file_counts_as_downloaded(self, synthetic_media):
        assert await already_downloaded(synthetic_media / "muxed.mp4") is True

    def test_expected_output_path_uses_the_lesson_title(self, tmp_path):
        path = existing_output(tmp_path, lesson(3, "2-1 LangChain 구조 이해하기"))
        assert path.name == "03. 2-1 LangChain 구조 이해하기.mp4"


class TestManifest:
    def test_entries_are_written(self, tmp_path):
        path = write_manifest(tmp_path / MANIFEST_NAME, "과정", [
            ManifestEntry(1, "1-1", "https://x/l/1", "COMPLETED",
                          output="01. 1-1.mp4", completed_at="2026-08-21T00:00:00+00:00"),
            ManifestEntry(2, "1-2", "https://x/l/2", "FAILED",
                          reason="media stream not detected"),
        ])
        document = json.loads(path.read_text(encoding="utf-8"))

        assert document["course"] == "과정"
        assert document["lessons"][0]["output"] == "01. 1-1.mp4"
        assert document["lessons"][1]["reason"] == "media stream not detected"

    def test_a_signed_url_never_reaches_the_manifest(self, tmp_path):
        path = write_manifest(tmp_path / MANIFEST_NAME, "과정", [
            ManifestEntry(1, "1-1",
                          "https://cdn/x.mp4?pathsig=SECRET&expires=1799999999", "COMPLETED"),
        ])
        raw = path.read_text(encoding="utf-8")

        assert "SECRET" not in raw
        assert "pathsig" not in raw
        assert "1799999999" not in raw

    @pytest.mark.parametrize(
        "marker", ["pathsig", "hmac", "signature", "token", "session", "authorization"]
    )
    def test_every_forbidden_marker_strips_the_query(self, marker):
        entry = ManifestEntry(1, "t", f"https://x/l/1?{marker}=LEAK", "COMPLETED")
        assert "LEAK" not in entry.to_dict()["url"]

    def test_a_clean_url_keeps_its_query(self):
        entry = ManifestEntry(1, "t", "https://x/l/1?page=2", "COMPLETED")
        assert entry.to_dict()["url"] == "https://x/l/1?page=2"

    def test_manifest_round_trips(self, tmp_path):
        path = write_manifest(tmp_path / MANIFEST_NAME, "과정",
                              [ManifestEntry(1, "1-1", "https://x/l/1", "COMPLETED")])
        assert read_manifest(path)["lessons"][0]["status"] == "COMPLETED"

    def test_reading_a_missing_manifest_returns_an_empty_one(self, tmp_path):
        assert read_manifest(tmp_path / "absent.json")["lessons"] == []

    def test_a_job_converts_to_a_manifest_entry(self, tmp_path):
        job = LessonDownloadJob(lesson(2, "1-2 GPTs"))
        job.finish(LessonStatus.COMPLETED, output=tmp_path / "02. 1-2 GPTs.mp4")
        entry = job.to_entry().to_dict()

        assert entry["index"] == 2
        assert entry["title"] == "1-2 GPTs"
        assert entry["output"] == "02. 1-2 GPTs.mp4"
        assert entry["status"] == "COMPLETED"
        assert entry["completed_at"]


class TestListingRendering:
    @pytest.mark.asyncio
    async def test_marks_reflect_each_lesson_state(self, synthetic_media, tmp_path):
        from app.course_batch import render_listing
        from app.sites.base import Course

        done = lesson(1, "이미 받은 강의")
        pending = lesson(2, "아직 안 받은 강의")
        blocked = lesson(3, "잠긴 강의", accessible=False)
        (tmp_path / existing_output(tmp_path, done).name).write_bytes(
            (synthetic_media / "muxed.mp4").read_bytes()
        )

        rendered = await render_listing(
            Course(title="과정", lessons=(done, pending, blocked)), tmp_path
        )

        assert "[x] 01. 이미 받은 강의" in rendered
        assert "[ ] 02. 아직 안 받은 강의" in rendered
        assert "[-] 03. 잠긴 강의" in rendered


class TestNoParallelism:
    def test_the_runner_never_gathers(self):
        """Lessons are handled one at a time, by construction."""
        from pathlib import Path

        source = Path("app/course_download.py").read_text(encoding="utf-8")
        for concurrent in ("asyncio.gather", "create_task", "TaskGroup", "as_completed"):
            assert concurrent not in source

    def test_playback_is_requested_not_forced(self):
        from pathlib import Path

        source = Path("app/course_download.py").read_text(encoding="utf-8")
        assert "Please start the lesson video in the browser." in source
        for forced in (".play()", "autoplay", "dispatchEvent", ".click()"):
            assert forced not in source
