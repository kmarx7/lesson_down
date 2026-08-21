"""A local control panel for the download workflow.

Binds to localhost with no authentication, because it drives the browser
profile holding the user's LMS login. Exposing it to a network would hand
that session to whoever reached it, so it is not made reachable.

The visible browser is still part of the workflow: the user logs in there and
presses play there. This page is the control surface, not a replacement.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from app.browser.urls import InvalidLectureUrl, validate_lecture_url
from app.webui import session as run_session

HOST = "127.0.0.1"
PORT = 8765
HEARTBEAT_SECONDS = 15

INDEX = Path(__file__).parent / "index.html"

app = FastAPI(title="Lecture Archive", docs_url=None, redoc_url=None)


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse(INDEX.read_text(encoding="utf-8"))


@app.get("/api/state")
async def state() -> JSONResponse:
    return JSONResponse(run_session.STATE.snapshot())


@app.post("/api/start")
async def start(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        url = validate_lecture_url(body.get("url", ""))
    except InvalidLectureUrl as error:
        return JSONResponse({"ok": False, "error": str(error)}, status_code=400)
    return JSONResponse(run_session.start(url))


@app.post("/api/continue")
async def proceed(request: Request) -> JSONResponse:
    body = await request.json() if await request.body() else {}
    return JSONResponse(run_session.release(body.get("selection")))


@app.post("/api/cancel")
async def cancel() -> JSONResponse:
    return JSONResponse(run_session.cancel())


@app.get("/api/events")
async def events() -> StreamingResponse:
    """Server-sent events. Replays history so a reload is not a blank page."""
    bus = run_session.STATE.bus
    queue = bus.subscribe()

    async def stream():
        try:
            for event in bus.history:
                yield _sse(event)
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield _sse(event)
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def port_is_free(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return probe.connect_ex((host, port)) != 0


def serve(host: str = HOST, port: int = PORT) -> int:
    """Start the server. Returns the exit status.

    The port is checked first: uvicorn's bind failure is easy to miss under a
    banner that has already announced a URL, and a busy port here usually
    means an unrelated process, not a second copy of this tool.
    """
    import uvicorn

    if not port_is_free(host, port):
        print(f"포트 {port}가 이미 사용 중입니다.")
        print(f"  다른 포트로 실행: python -m app.web --port {port + 1}")
        return 1

    print(f"Lecture Archive — http://{host}:{port}")
    print("로컬 전용입니다. 이 주소를 외부에 노출하지 마세요.")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0
