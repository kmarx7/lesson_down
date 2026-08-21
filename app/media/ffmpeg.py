"""Locating and running FFmpeg.

Every invocation goes through run_ffmpeg(), which takes an argument list and
never a command string. No shell is ever involved, so a file name cannot
become part of a command.
"""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path

FFMPEG_BINARY = "ffmpeg"
DEFAULT_TIMEOUT_SECONDS = 60 * 30

FFMPEG_INSTALL_HINT = (
    "ffmpeg를 찾을 수 없습니다. 병합에는 FFmpeg가 필요합니다.\n"
    "  brew install ffmpeg\n"
    "설치는 직접 실행해 주세요. 이 도구는 설치를 대신 실행하지 않습니다."
)

REASON_NO_FFMPEG = "ffmpeg not installed"


def find_ffmpeg() -> str | None:
    """Absolute path to ffmpeg, or None when it is not installed."""
    return shutil.which(FFMPEG_BINARY)


def safe_path_argument(path: Path) -> str:
    """An absolute path string, safe to pass as an FFmpeg argument.

    Resolving to absolute matters beyond tidiness: a relative name beginning
    with a dash would be read by FFmpeg as an option. An absolute path always
    starts with a separator, so it can only ever be a path.
    """
    return str(Path(path).expanduser().resolve())


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def last_error_line(self) -> str:
        """The final non-empty stderr line — where FFmpeg states the problem."""
        lines = [line.strip() for line in self.stderr.splitlines() if line.strip()]
        return lines[-1] if lines else "ffmpeg failed without a message"


async def run_ffmpeg(
    arguments: list[str],
    *,
    binary: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> CommandResult:
    """Run FFmpeg with an argument list. No shell is involved."""
    executable = binary or find_ffmpeg()
    if executable is None:
        return CommandResult(127, FFMPEG_INSTALL_HINT)

    process = await asyncio.create_subprocess_exec(
        executable,
        *arguments,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return CommandResult(124, f"ffmpeg timed out after {timeout:.0f}s")

    return CommandResult(process.returncode or 0, stderr.decode("utf-8", errors="replace"))
