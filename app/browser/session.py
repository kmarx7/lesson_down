"""Login session persistence.

The LMS login lives in a Chromium profile directory on disk, not in this code.
The user logs in by hand once; Chromium keeps the cookies inside its own
profile and reuses them on the next run.

Deliberately absent, and intended to stay absent:

- reading anything out of the profile directory
- exporting cookies
- writing cookies to a JSON file
- storing an ID, password, OTP, or token anywhere

This module only answers questions about the profile *path* — whether it
exists and whether Chromium has initialized it. It never opens a file inside.
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_PROFILE_DIR = "data/browser-profile"

# Chromium creates this subdirectory the first time it writes a profile.
# Its presence is how we tell "already used" from "brand new" without
# looking at any file contents.
_PROFILE_MARKER = "Default"


def resolve_profile_dir(raw: str | None, project_root: Path) -> Path:
    """Turn a configured profile path into an absolute one.

    Relative paths resolve against the project root so the profile lands in
    the repository regardless of the shell's working directory.
    """
    candidate = Path((raw or DEFAULT_PROFILE_DIR).strip() or DEFAULT_PROFILE_DIR)
    if candidate.is_absolute():
        return candidate
    return (project_root / candidate).resolve()


def ensure_profile_dir(profile_dir: Path) -> Path:
    """Create the profile directory if it is not there yet."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


def has_existing_session(profile_dir: Path) -> bool:
    """Report whether Chromium has already written a profile here.

    True means a previous run may have left a login session behind. It does
    not mean the session is still valid — only the LMS can say that, which is
    why the user confirms it in the browser window.
    """
    return (profile_dir / _PROFILE_MARKER).is_dir()


def describe_session(profile_dir: Path) -> str:
    """One line for the CLI header. Reveals the path only, never contents."""
    state = "이전 세션 있음" if has_existing_session(profile_dir) else "새 프로필"
    return f"{state} ({profile_dir})"
