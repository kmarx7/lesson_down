"""Launch the local web UI: `python -m app.web [--port N]`."""

from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv

from app.webui.server import HOST, PORT, serve


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="app.web", description="Lecture Archive web UI")
    parser.add_argument("--port", type=int, default=PORT, help=f"기본값 {PORT}")
    parser.add_argument(
        "--host", default=HOST,
        help="기본값 127.0.0.1. 이 서버는 LMS 로그인 세션을 가진 브라우저를 조작하므로 "
             "외부 인터페이스에 바인딩하지 마세요.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    options = parse_args(argv)
    if options.host != HOST:
        print("경고: 이 서버는 인증이 없고 로그인된 브라우저를 조작합니다.")
        print("      로컬이 아닌 주소로 노출하면 그 세션을 넘겨주는 것과 같습니다.")
    return serve(options.host, options.port)


if __name__ == "__main__":
    sys.exit(main())
