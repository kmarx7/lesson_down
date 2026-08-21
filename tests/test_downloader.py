"""Saving one stream, driven by a local HTTP server.

No real Vimeo URL is hardcoded anywhere. tests/media_server.py reproduces the
CDN behaviours instead.
"""

import asyncio
from pathlib import Path

import pytest

from app.downloader.models import (
    EXPIRED_MESSAGE,
    AccessStrategy,
    DownloadJob,
    DownloadStatus,
    ResourceProbe,
)
from app.downloader.progress import Progress, make_console_progress
from app.downloader.stream_downloader import (
    destination_for,
    download_stream,
    probe_resource,
    strip_range_param,
    with_query_range,
)
from tests.media_server import MediaServer, ServerBehaviour, UrllibFetcher

MEDIA = bytes(range(256)) * 4000          # 1,024,000 bytes
CHUNK = 100_000


def job_for(tmp_path: Path, name="51936d55-****.mp4", media_type="video") -> DownloadJob:
    return DownloadJob(stream_id=name, media_type=media_type,
                       destination=tmp_path / "stream_001.mp4")


async def fetch_all(behaviour, *, chunk_size=CHUNK, tmp_path, url_chunk="0-99999", **kwargs):
    with MediaServer(behaviour) as server:
        fetcher = UrllibFetcher()
        url = server.signed_url(chunk=url_chunk)
        probe = await probe_resource(fetcher, url)
        job = job_for(tmp_path)
        await download_stream(fetcher, url, job, probe, chunk_size=chunk_size, **kwargs)
        return job, probe, server.behaviour


# --- URL rewriting ------------------------------------------------------------

class TestUrlRewriting:
    def test_range_parameter_is_removed(self):
        url, param = strip_range_param("https://cdn/x.mp4?sig=A&range=100-200&q=1")
        assert url == "https://cdn/x.mp4?sig=A&q=1"
        assert param == "range"

    def test_url_without_a_range_parameter_is_untouched(self):
        url, param = strip_range_param("https://cdn/x.mp4?sig=A")
        assert url == "https://cdn/x.mp4?sig=A" and param is None

    def test_signature_encoding_is_preserved_exactly(self):
        """Re-encoding the query would invalidate the signature it covers."""
        signed = "https://cdn/x.mp4?pathsig=aB%2Fc%3D%3D~xyz&range=0-99"
        stripped, _ = strip_range_param(signed)
        assert stripped == "https://cdn/x.mp4?pathsig=aB%2Fc%3D%3D~xyz"

    def test_query_range_replaces_an_existing_value(self):
        assert with_query_range("https://cdn/x.mp4?sig=A&range=5-9", "range", 0, 99) == (
            "https://cdn/x.mp4?sig=A&range=0-99"
        )

    def test_query_range_is_appended_when_absent(self):
        assert with_query_range("https://cdn/x.mp4?sig=A", "range", 0, 99) == (
            "https://cdn/x.mp4?sig=A&range=0-99"
        )


# --- Probing: the structure is measured, not assumed ---------------------------

class TestProbing:
    @pytest.mark.asyncio
    async def test_http_range_server_is_detected(self):
        with MediaServer(ServerBehaviour(body=MEDIA)) as server:
            probe = await probe_resource(UrllibFetcher(), server.signed_url())

        assert probe.strategy is AccessStrategy.HTTP_RANGE
        assert probe.total_bytes == len(MEDIA)

    @pytest.mark.asyncio
    async def test_query_range_server_is_detected(self):
        """Signature covers ?range=, so the stripped URL is refused."""
        behaviour = ServerBehaviour(body=MEDIA, accept_http_range=False,
                                    accept_query_range=True, require_range_param=True)
        with MediaServer(behaviour) as server:
            probe = await probe_resource(UrllibFetcher(), server.signed_url())

        assert probe.strategy is AccessStrategy.QUERY_RANGE
        assert probe.range_param == "range"
        assert probe.total_bytes == len(MEDIA)

    @pytest.mark.asyncio
    async def test_server_without_ranges_returns_whole(self):
        behaviour = ServerBehaviour(body=MEDIA, accept_http_range=False)
        with MediaServer(behaviour) as server:
            probe = await probe_resource(UrllibFetcher(), server.signed_url())

        assert probe.strategy is AccessStrategy.WHOLE
        assert probe.total_bytes == len(MEDIA)

    @pytest.mark.asyncio
    async def test_missing_total_is_reported_as_unknown(self):
        behaviour = ServerBehaviour(body=MEDIA, accept_http_range=False,
                                    accept_query_range=True, require_range_param=True,
                                    report_total=False)
        with MediaServer(behaviour) as server:
            probe = await probe_resource(UrllibFetcher(), server.signed_url())

        assert probe.total_bytes is None
        assert "did not report a total size" in probe.detail

    @pytest.mark.asyncio
    async def test_expired_url_is_reported_not_worked_around(self):
        behaviour = ServerBehaviour(body=MEDIA, expired=True, require_range_param=True)
        with MediaServer(behaviour) as server:
            probe = await probe_resource(UrllibFetcher(), server.signed_url())

        assert probe.expired is True
        assert probe.can_download is False
        assert probe.detail == EXPIRED_MESSAGE


# --- Downloading --------------------------------------------------------------

class TestSuccessfulDownload:
    @pytest.mark.asyncio
    async def test_http_range_download_reassembles_the_whole_file(self, tmp_path):
        job, probe, _ = await fetch_all(ServerBehaviour(body=MEDIA), tmp_path=tmp_path)

        assert job.status is DownloadStatus.COMPLETED
        assert job.destination.read_bytes() == MEDIA

    @pytest.mark.asyncio
    async def test_query_range_download_reassembles_the_whole_file(self, tmp_path):
        behaviour = ServerBehaviour(body=MEDIA, accept_http_range=False,
                                    accept_query_range=True, require_range_param=True)
        job, probe, _ = await fetch_all(behaviour, tmp_path=tmp_path)

        assert probe.strategy is AccessStrategy.QUERY_RANGE
        assert job.destination.read_bytes() == MEDIA

    @pytest.mark.asyncio
    async def test_one_captured_chunk_is_not_saved_as_the_whole_file(self, tmp_path):
        """The captured URL asks for 100 KB; the saved file must be the full 1 MB."""
        job, _, _ = await fetch_all(ServerBehaviour(body=MEDIA), tmp_path=tmp_path,
                                    url_chunk="0-99999")
        assert job.downloaded_bytes == len(MEDIA) > 100_000

    @pytest.mark.asyncio
    async def test_whole_file_strategy(self, tmp_path):
        job, probe, _ = await fetch_all(
            ServerBehaviour(body=MEDIA, accept_http_range=False), tmp_path=tmp_path
        )
        assert probe.strategy is AccessStrategy.WHOLE
        assert job.destination.read_bytes() == MEDIA

    @pytest.mark.asyncio
    async def test_download_without_a_declared_total_still_completes(self, tmp_path):
        behaviour = ServerBehaviour(body=MEDIA, accept_http_range=False,
                                    accept_query_range=True, require_range_param=True,
                                    report_total=False)
        job, probe, _ = await fetch_all(behaviour, tmp_path=tmp_path)

        assert probe.total_bytes is None
        assert job.destination.read_bytes() == MEDIA


class TestPartFileHandling:
    @pytest.mark.asyncio
    async def test_part_file_is_renamed_on_success(self, tmp_path):
        job, _, _ = await fetch_all(ServerBehaviour(body=MEDIA), tmp_path=tmp_path)

        assert job.destination.exists()
        assert not job.part_path.exists()

    @pytest.mark.asyncio
    async def test_partial_file_keeps_the_part_suffix_on_failure(self, tmp_path):
        behaviour = ServerBehaviour(body=MEDIA, expire_after_bytes=200_000)
        job, _, _ = await fetch_all(behaviour, tmp_path=tmp_path)

        assert job.status is DownloadStatus.FAILED
        assert job.part_path.exists()
        assert not job.destination.exists()

    def test_part_path_sits_next_to_the_destination(self, tmp_path):
        job = job_for(tmp_path)
        assert job.part_path.name == "stream_001.mp4.part"
        assert job.part_path.parent == job.destination.parent


class TestExpiration:
    @pytest.mark.asyncio
    async def test_expiry_midway_reports_the_specified_message(self, tmp_path):
        behaviour = ServerBehaviour(body=MEDIA, expire_after_bytes=300_000)
        job, _, _ = await fetch_all(behaviour, tmp_path=tmp_path)

        assert job.status is DownloadStatus.FAILED
        assert job.error == EXPIRED_MESSAGE
        assert "Reload the authorized lecture page" in job.error

    @pytest.mark.asyncio
    async def test_partial_bytes_survive_an_expiry(self, tmp_path):
        behaviour = ServerBehaviour(body=MEDIA, expire_after_bytes=300_000)
        job, _, _ = await fetch_all(behaviour, tmp_path=tmp_path)

        assert 0 < job.part_path.stat().st_size < len(MEDIA)

    @pytest.mark.asyncio
    async def test_no_retry_loop_after_expiry(self, tmp_path):
        """Expiry must stop the download, not trigger a re-request storm."""
        behaviour = ServerBehaviour(body=MEDIA, expire_after_bytes=100_000)
        job, _, state = await fetch_all(behaviour, tmp_path=tmp_path, chunk_size=50_000)

        assert job.status is DownloadStatus.FAILED
        assert len(state.request_log) < 20


class TestPartialAndTimeout:
    @pytest.mark.asyncio
    async def test_short_responses_are_handled(self, tmp_path):
        """A server returning fewer bytes than asked for must not loop forever."""
        behaviour = ServerBehaviour(body=MEDIA, truncate_to=10_000)
        job, _, _ = await fetch_all(behaviour, tmp_path=tmp_path, chunk_size=CHUNK)

        assert job.status is DownloadStatus.COMPLETED
        assert job.downloaded_bytes == len(MEDIA)

    @pytest.mark.asyncio
    async def test_timeout_fails_without_leaving_a_final_file(self, tmp_path):
        behaviour = ServerBehaviour(body=MEDIA, hang_seconds=2.0)
        with MediaServer(behaviour) as server:
            fetcher = UrllibFetcher(timeout=0.3)
            url = server.signed_url()
            probe = await probe_resource(fetcher, url)
            job = job_for(tmp_path)
            await download_stream(fetcher, url, job, probe)

        assert not job.destination.exists()

    @pytest.mark.asyncio
    async def test_server_returning_nothing_is_a_failure(self, tmp_path):
        job, _, _ = await fetch_all(ServerBehaviour(body=b""), tmp_path=tmp_path)
        assert job.status is DownloadStatus.FAILED
        assert not job.destination.exists()


class TestCancellation:
    @pytest.mark.asyncio
    async def test_cancel_stops_the_download_and_keeps_the_part_file(self, tmp_path):
        cancel = asyncio.Event()
        behaviour = ServerBehaviour(body=MEDIA)

        with MediaServer(behaviour) as server:
            fetcher = UrllibFetcher()
            url = server.signed_url()
            probe = await probe_resource(fetcher, url)
            job = job_for(tmp_path)

            def stop_after_first(progress):
                cancel.set()

            await download_stream(fetcher, url, job, probe, chunk_size=CHUNK,
                                  on_progress=stop_after_first, cancel=cancel)

        assert job.status is DownloadStatus.CANCELLED
        assert job.part_path.exists()
        assert not job.destination.exists()

    @pytest.mark.asyncio
    async def test_cancel_before_starting_writes_nothing_final(self, tmp_path):
        cancel = asyncio.Event()
        cancel.set()
        with MediaServer(ServerBehaviour(body=MEDIA)) as server:
            fetcher = UrllibFetcher()
            url = server.signed_url()
            probe = await probe_resource(fetcher, url)
            job = job_for(tmp_path)
            await download_stream(fetcher, url, job, probe, cancel=cancel)

        assert job.status is DownloadStatus.CANCELLED
        assert not job.destination.exists()


class TestProtectedStreamsAreRefused:
    @pytest.mark.asyncio
    async def test_an_unavailable_probe_never_downloads(self, tmp_path):
        job = job_for(tmp_path)
        probe = ResourceProbe(AccessStrategy.UNAVAILABLE, detail="not fetchable")

        await download_stream(None, "https://cdn/x.mp4", job, probe)

        assert job.status is DownloadStatus.FAILED
        assert not job.destination.exists()
        assert not job.part_path.exists()


# --- Reporting ----------------------------------------------------------------

class TestProgress:
    def test_known_total_renders_a_percentage(self):
        rendered = Progress("51936d55-****.mp4", 44_669_337, 134_637_158).render()
        assert "42.6 MB" in rendered and "128.4 MB" in rendered and "33.2%" in rendered

    def test_unknown_total_says_so(self):
        rendered = Progress("x", 44_669_337).render()
        assert "Downloaded: 42.6 MB" in rendered
        assert "Total size: unknown" in rendered

    def test_progress_never_contains_a_url(self):
        assert "http" not in Progress("51936d55-****.mp4", 1, 2).render()

    def test_console_reporter_throttles(self, capsys):
        clock = {"t": 0.0}
        report = make_console_progress(interval=1.0, now=lambda: clock["t"])
        for _ in range(10):
            report(Progress("x", 1, 100))
        assert capsys.readouterr().out.count("Downloaded") + 1 <= 2

    def test_console_reporter_always_prints_the_final_update(self, capsys):
        report = make_console_progress(interval=1000.0, now=lambda: 0.0)
        report(Progress("x", 100, 100))
        assert "100.0%" in capsys.readouterr().out


class TestSensitiveUrlMasking:
    @pytest.mark.asyncio
    async def test_nothing_in_the_job_carries_the_url(self, tmp_path):
        job, _, _ = await fetch_all(ServerBehaviour(body=MEDIA), tmp_path=tmp_path)
        rendered = repr(job)

        assert "FAKESIGNATURE" not in rendered
        assert "sig=" not in rendered
        assert "http" not in rendered

    def test_the_job_model_has_no_url_field(self):
        assert not any("url" in name.lower() for name in DownloadJob.__dataclass_fields__)

    def test_stream_id_is_the_masked_name(self, tmp_path):
        assert "****" in job_for(tmp_path).stream_id


class TestDestinationNaming:
    def test_files_are_numbered_not_named_after_the_url(self, tmp_path):
        assert destination_for(tmp_path, 1).name == "stream_001.mp4"
        assert destination_for(tmp_path, 42, ".m4a").name == "stream_042.m4a"

    def test_extension_without_a_dot_is_accepted(self, tmp_path):
        assert destination_for(tmp_path, 2, "mp4").name == "stream_002.mp4"
