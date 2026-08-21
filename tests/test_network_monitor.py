"""Monitor bookkeeping, driven by fake Playwright responses."""

from dataclasses import dataclass, field

from app.analyzer.network_monitor import NetworkMonitor


@dataclass
class FakeRequest:
    method: str = "GET"
    headers: dict = field(default_factory=dict)


@dataclass
class FakeResponse:
    url: str
    status: int = 200
    headers: dict = field(default_factory=dict)
    request: FakeRequest = field(default_factory=FakeRequest)


def video_chunk(resource="51936d55-9f2c.mp4", start=0, end=330751):
    return FakeResponse(
        url=f"https://vod-adaptive-ak.vimeocdn.com/exp/1/video/{resource}?pathsig=SECRET",
        status=206,
        headers={
            "content-type": "video/mp4",
            "content-length": str(end - start + 1),
            "content-range": f"bytes {start}-{end}/48000000",
            "accept-ranges": "bytes",
        },
        request=FakeRequest(headers={"range": f"bytes={start}-{end}"}),
    )


def video_chunk_for(host="vod-adaptive-ak.vimeocdn.com", resource="a-****.mp4"):
    """A MediaRequest record, bypassing the Playwright adapter."""
    from app.analyzer.models import MediaRequest

    return MediaRequest(host=host, resource_id=resource, extension=".mp4",
                        content_type="video/mp4", status=206, method="GET",
                        source="vimeo", content_length=1000, range_start=0, range_end=999)


def feed(monitor, *responses):
    for response in responses:
        monitor._handle_response(response)


class TestRecording:
    def test_media_response_is_recorded(self):
        monitor = NetworkMonitor()
        feed(monitor, video_chunk())

        assert len(monitor.records) == 1
        assert monitor.records[0].source == "vimeo"
        assert monitor.records[0].host == "vod-adaptive-ak.vimeocdn.com"

    def test_non_media_traffic_is_ignored(self):
        monitor = NetworkMonitor()
        feed(
            monitor,
            FakeResponse("https://lms.example.ac.kr/lesson/1", headers={"content-type": "text/html"}),
            FakeResponse("https://lms.example.ac.kr/app.js", headers={"content-type": "application/javascript"}),
            FakeResponse("https://i.vimeocdn.com/t.jpg", headers={"content-type": "image/jpeg"}),
        )
        assert monitor.records == ()

    def test_chunks_of_one_stream_collapse_into_a_single_stream(self):
        monitor = NetworkMonitor()
        feed(monitor, *(video_chunk(start=i * 1000, end=i * 1000 + 999) for i in range(5)))

        assert len(monitor.records) == 5
        assert len(monitor.streams) == 1
        assert monitor.streams[0].observed_requests == 5
        assert monitor.streams[0].total_observed_bytes == 5000

    def test_separate_resources_become_separate_streams(self):
        monitor = NetworkMonitor()
        feed(monitor, video_chunk(resource="aaaaaaaa-1111.mp4"),
                      video_chunk(resource="bbbbbbbb-2222.m4a"))
        assert len(monitor.streams) == 2

    def test_new_stream_flag_is_true_only_once(self):
        seen = []
        monitor = NetworkMonitor(on_detect=lambda record, is_new: seen.append(is_new))
        feed(monitor, video_chunk(), video_chunk(start=1000, end=1999), video_chunk(start=2000, end=2999))

        assert seen == [True, False, False]

    def test_a_broken_response_does_not_raise_into_the_event_loop(self):
        class Exploding:
            url = "https://vod-adaptive-ak.vimeocdn.com/a.mp4"
            status = 200

            @property
            def request(self):
                raise RuntimeError("connection went away")

        monitor = NetworkMonitor()
        feed(monitor, Exploding())  # must not raise
        assert monitor.records == ()


class TestReport:
    def test_empty_report_explains_itself(self):
        assert "재생" in NetworkMonitor().report()

    def test_report_mentions_counts_and_host(self):
        monitor = NetworkMonitor()
        feed(monitor, video_chunk(), video_chunk(start=1000, end=1999))
        report = monitor.report()

        assert "vod-adaptive-ak.vimeocdn.com" in report
        assert "Detected Streams: 1" in report
        assert "Requests: 2" in report

    def test_report_never_leaks_the_signed_url(self):
        monitor = NetworkMonitor()
        feed(monitor, video_chunk())
        report = monitor.report()

        assert "SECRET" not in report
        assert "pathsig" not in report
        assert "https://" not in report
        assert "9f2c" not in report


class TestDetach:
    def test_detach_without_attach_is_harmless(self):
        NetworkMonitor().detach()

    def test_detach_survives_a_dead_context(self):
        class DeadContext:
            def on(self, event, handler): pass
            def remove_listener(self, event, handler):
                raise RuntimeError("context closed")

        monitor = NetworkMonitor()
        monitor.attach(DeadContext())
        monitor.detach()  # must not raise


class TestDrmSignalScoping:
    """Regression: one protected stream must not mark the others protected."""

    def test_a_box_scan_finding_stays_on_its_own_stream(self, fixture_bytes):
        import asyncio

        monitor = NetworkMonitor()
        clear_key = ("cdn.example.com", "clear-****.mp4")
        protected_key = ("cdn.example.com", "drm-****.mp4")

        # Simulate what _capture_sample stores for each stream.
        monitor._samples[clear_key] = fixture_bytes("clear_head.bin")
        monitor._samples[protected_key] = fixture_bytes("encrypted_head.bin")
        from app.analyzer.protection_detector import scan_sample_for_protection

        for key in (clear_key, protected_key):
            signal = scan_sample_for_protection(monitor._samples[key])
            if signal is not None:
                monitor._sample_signals[key] = signal

        for key in (clear_key, protected_key):
            monitor._aggregator.add(
                video_chunk_for(host=key[0], resource=key[1])
            )
        asyncio.run(monitor.analyze())

        verdicts = {stream.resource_id: stream.is_protected for stream in monitor.streams}
        assert verdicts == {"clear-****.mp4": False, "drm-****.mp4": True}

    def test_session_signals_apply_to_every_stream(self):
        """EME use is not stream specific, so nothing on the page is safe."""
        import asyncio

        from app.analyzer.protection_detector import ProtectionSignal

        monitor = NetworkMonitor()
        monitor._drm_signals.append(ProtectionSignal("eme", "page requested key system 'widevine'"))
        for name in ("a-****.mp4", "b-****.mp4"):
            monitor._aggregator.add(video_chunk_for(resource=name))
        asyncio.run(monitor.analyze())

        assert all(stream.is_protected for stream in monitor.streams)


class TestSessionUrlRetention:
    """Signed URLs live in memory for the session, and nowhere else."""

    def _monitor_with_url(self):
        monitor = NetworkMonitor()
        feed(monitor, video_chunk())
        return monitor

    def test_url_is_available_for_a_detected_stream(self):
        monitor = self._monitor_with_url()
        assert monitor.url_for(monitor.streams[0]).startswith("https://")

    def test_the_first_url_seen_is_the_one_kept(self):
        """Later chunks carry their own range; the head URL is the useful one."""
        monitor = NetworkMonitor()
        first, second = video_chunk(start=0, end=999), video_chunk(start=1000, end=1999)
        second.url = second.url.replace("pathsig=SECRET", "pathsig=LATER")
        feed(monitor, first, second)

        assert "pathsig=SECRET" in monitor.url_for(monitor.streams[0])

    def test_unknown_stream_has_no_url(self):
        from app.analyzer.streams import MediaStream

        stranger = MediaStream(host="other.example.com", resource_id="x", extension=".mp4",
                               source="generic")
        assert self._monitor_with_url().url_for(stranger) is None

    def test_forget_urls_clears_them(self):
        monitor = self._monitor_with_url()
        monitor.forget_urls()
        assert monitor.url_for(monitor.streams[0]) is None

    def test_the_url_never_reaches_the_report(self):
        monitor = self._monitor_with_url()
        assert "pathsig" not in monitor.report()
        assert "SECRET" not in monitor.report()

    def test_the_url_never_reaches_the_stream_model(self):
        monitor = self._monitor_with_url()
        assert "SECRET" not in repr(monitor.streams[0])
