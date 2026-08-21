"""Turn a lesson title into a safe file name.

A title comes from a web page, so it can contain anything: path separators,
control characters, characters Windows forbids, or nothing at all. None of
that is allowed to decide where a file lands.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# Forbidden on Windows, plus the separators that would redirect the write.
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE = re.compile(r"\s+")

# Reserved device names on Windows, which cannot be file names even with an
# extension.
_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{digit}" for digit in range(1, 10)}
    | {f"lpt{digit}" for digit in range(1, 10)}
)

MAX_STEM_LENGTH = 120
FALLBACK_STEM = "lecture"


def safe_filename(title: str, fallback: str = FALLBACK_STEM) -> str:
    """A file name stem that is safe on every platform.

    Never returns an empty string, a name that traverses directories, or a
    reserved device name.
    """
    normalized = unicodedata.normalize("NFC", title or "")
    cleaned = _ILLEGAL.sub(" ", normalized)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()

    # A trailing dot or space is silently dropped by Windows, which would turn
    # two distinct titles into one file.
    cleaned = cleaned.rstrip(". ")

    if not cleaned or set(cleaned) <= {"."}:
        return fallback
    if cleaned.lower() in _RESERVED:
        return f"{cleaned}_"

    if len(cleaned) > MAX_STEM_LENGTH:
        cleaned = cleaned[:MAX_STEM_LENGTH].rstrip(". ")
    return cleaned or fallback


def lesson_filename(index: int, title: str, suffix: str = ".mp4") -> str:
    """`03. 2-1 LangChain 구조 이해하기.mp4` — ordered and readable."""
    return f"{index:02d}. {safe_filename(title)}{suffix}"


def unique_path(directory: Path, name: str) -> Path:
    """A path under `directory` that does not exist yet."""
    candidate = directory / name
    if not candidate.exists():
        return candidate

    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while True:
        candidate = directory / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1
