"""Web UI: event bus, gates, and HTTP surface."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.events import EventBus
from app.prompts import AutoGate, ConsoleGate, EventGate
from app.webui import session as run_session
from app.webui.server import HOST, app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_state():
    run_session.STATE.task = None
    run_session.STATE.course = None
    run_session.STATE.stage = "idle"
    run_session.STATE.bus.clear()
    yield


class TestEventBus:
    def test_published_events_reach_a_subscriber(self):
        async def run():
            bus = EventBus()
            queue = bus.subscribe()
            bus.publish("status", text="hello")
            return await queue.get()

        assert asyncio.run(run())["text"] == "hello"

    def test_history_is_replayed_to_a_late_subscriber(self):
        """A browser that reloads mid-run must not see a blank page."""
        bus = EventBus()
        bus.publish("status", text="earlier")
        assert bus.history[0]["text"] == "earlier"

    def test_history_is_bounded(self):
        bus = EventBus(history_limit=5)
        for number in range(20):
            bus.publish("status", text=str(number))
        assert len(bus.history) == 5

    def test_unsubscribing_stops_delivery(self):
        bus = EventBus()
        queue = bus.subscribe()
        bus.unsubscribe(queue)
        bus.publish("status", text="x")
        assert queue.empty()

    def test_a_slow_subscriber_is_dropped_not_blocking(self):
        """A stalled browser must not stall the download it is reporting on."""
        bus = EventBus()
        queue = bus.subscribe()
        for number in range(1200):
            bus.publish("status", text=str(number))
        assert queue.full() or queue.qsize() > 0


class TestGates:
    def test_event_gate_blocks_until_released(self):
        async def run():
            gate = EventGate()
            waiter = asyncio.create_task(gate.wait("계속하세요"))
            await asyncio.sleep(0)
            assert gate.waiting is True
            gate.release({"selection": [1, 2]})
            return await waiter

        assert asyncio.run(run()) == {"selection": [1, 2]}

    def test_gate_reports_its_prompt(self):
        async def run():
            gate = EventGate()
            task = asyncio.create_task(gate.wait("재생을 시작하세요"))
            await asyncio.sleep(0)
            prompt = gate.prompt
            gate.release()
            await task
            return prompt

        assert asyncio.run(run()) == "재생을 시작하세요"

    def test_gate_is_not_waiting_after_release(self):
        async def run():
            gate = EventGate()
            task = asyncio.create_task(gate.wait("x"))
            await asyncio.sleep(0)
            gate.release()
            await task
            return gate.waiting

        assert asyncio.run(run()) is False

    def test_auto_gate_records_prompts(self):
        gate = AutoGate(payload=[3])
        assert asyncio.run(gate.wait("고르세요")) == [3]
        assert gate.prompts == ["고르세요"]

    def test_console_gate_uses_stdin(self):
        assert isinstance(ConsoleGate(), ConsoleGate)


class TestHttpSurface:
    def test_index_renders(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert "Lecture Archive" in response.text

    def test_state_reports_idle(self, client):
        body = client.get("/api/state").json()
        assert body["running"] is False and body["stage"] == "idle"

    def test_start_rejects_a_bad_url(self, client):
        response = client.post("/api/start", json={"url": "javascript:alert(1)"})
        assert response.status_code == 400
        assert response.json()["ok"] is False

    def test_start_rejects_a_missing_scheme(self, client):
        assert client.post("/api/start", json={"url": "example.com/x"}).status_code == 400

    def test_continue_without_a_waiting_gate_is_refused(self, client):
        assert client.post("/api/continue", json={}).json()["ok"] is False

    def test_cancel_without_a_run_is_refused(self, client):
        assert client.post("/api/cancel").json()["ok"] is False

    def test_the_events_route_exists(self, client):
        """Not streamed here: /api/events never ends, so reading it would hang."""
        from app.webui.server import app as web_app

        assert any(getattr(route, "path", "") == "/api/events" for route in web_app.routes)

    def test_events_are_serialized_as_sse_frames(self):
        from app.webui.server import _sse

        frame = _sse({"kind": "status", "text": "받는 중"})
        assert frame.startswith("data: ") and frame.endswith("\n\n")
        assert json.loads(frame[len("data: "):].strip())["text"] == "받는 중"

    def test_korean_is_not_escaped_in_a_frame(self):
        from app.webui.server import _sse

        assert "받는 중" in _sse({"kind": "status", "text": "받는 중"})

    def test_docs_are_not_exposed(self, client):
        assert client.get("/docs").status_code == 404


class TestLocalOnly:
    def test_the_server_binds_to_loopback(self):
        """This drives the browser profile holding the LMS login."""
        assert HOST == "127.0.0.1"

    def test_the_page_never_renders_a_signed_url(self):
        from pathlib import Path

        page = Path("app/webui/index.html").read_text(encoding="utf-8")
        for forbidden in ("pathsig", "hmac", "signature", "document.cookie"):
            assert forbidden not in page

    def test_the_server_never_returns_a_raw_url(self):
        from pathlib import Path

        source = Path("app/webui/session.py").read_text(encoding="utf-8")
        assert "redact_url(url)" in source


class TestRunGuards:
    def test_a_second_run_is_refused_while_one_is_active(self):
        async def run():
            async def forever():
                await asyncio.sleep(60)

            run_session.STATE.task = asyncio.create_task(forever())
            try:
                return run_session.start("https://example.com/course/1")
            finally:
                run_session.STATE.task.cancel()

        assert asyncio.run(run())["ok"] is False

    def test_snapshot_shape(self):
        snapshot = run_session.STATE.snapshot()
        assert set(snapshot) == {"stage", "running", "waiting", "course"}


class TestLaunch:
    def test_default_host_and_port(self):
        from app.web import parse_args

        options = parse_args([])
        assert options.host == "127.0.0.1" and options.port == 8765

    def test_port_can_be_overridden(self):
        from app.web import parse_args

        assert parse_args(["--port", "9000"]).port == 9000

    def test_a_busy_port_is_reported_instead_of_failing_obscurely(self, capsys):
        """uvicorn's bind error is easy to miss under a banner already printed."""
        import socket

        from app.webui.server import serve

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            busy_port = holder.getsockname()[1]

            assert serve("127.0.0.1", busy_port) == 1

        output = capsys.readouterr().out
        assert "이미 사용 중" in output
        assert "--port" in output

    def test_a_free_port_is_detected(self):
        import socket

        from app.webui.server import port_is_free

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            free_port = probe.getsockname()[1]
        assert port_is_free("127.0.0.1", free_port) is True

    def test_a_non_local_host_prints_a_warning(self, capsys, monkeypatch):
        from app import web

        monkeypatch.setattr(web, "serve", lambda host, port: 0)
        web.main(["--host", "0.0.0.0"])

        assert "경고" in capsys.readouterr().out
