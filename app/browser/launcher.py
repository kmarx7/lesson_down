"""Launch a headed Chromium the user can drive by hand.

Uses launch_persistent_context() rather than a throwaway context so the login
session written in one run is still there in the next. See session.py.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
import inspect
from typing import Any, Awaitable, AsyncIterator, Callable, Mapping

from playwright.async_api import BrowserContext, async_playwright

from app.browser.session import ensure_profile_dir, resolve_profile_dir

DEFAULT_START_URL = "about:blank"

_TRUE_VALUES = frozenset({"1", "true", "yes", "y", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "n", "off"})


@dataclass(frozen=True)
class BrowserConfig:
    profile_dir: Path
    start_url: str
    headless: bool


def parse_bool(raw: str | None, *, default: bool) -> bool:
    """Read a boolean env var, falling back on anything unrecognized."""
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    return default


def resolve_start_url(raw: str | None) -> str:
    """The page to open on launch. Blank config means a blank tab."""
    return (raw or "").strip() or DEFAULT_START_URL


def config_from_env(env: Mapping[str, str], project_root: Path) -> BrowserConfig:
    """Build the launch config from environment variables.

    headless defaults to False: the whole point of this stage is a window the
    user can see and log in through.
    """
    return BrowserConfig(
        profile_dir=resolve_profile_dir(env.get("BROWSER_PROFILE_DIR"), project_root),
        start_url=resolve_start_url(env.get("LMS_BASE_URL")),
        headless=parse_bool(env.get("HEADLESS"), default=False),
    )


def build_context_options(config: BrowserConfig) -> dict[str, Any]:
    """Keyword arguments for chromium.launch_persistent_context()."""
    return {
        "user_data_dir": str(config.profile_dir),
        "headless": config.headless,
        # The user resizes the window themselves; don't pin a viewport to it.
        "no_viewport": True,
        "args": ["--start-maximized"],
    }


@asynccontextmanager
async def launched_browser(
    config: BrowserConfig,
    *,
    prepare: Callable[[BrowserContext], Any | Awaitable[Any]] | None = None,
) -> AsyncIterator[BrowserContext]:
    """Open the persistent browser, yield it, and close it on exit.

    `prepare` runs after the context exists but before the first navigation,
    which is where event listeners and init scripts have to be installed so
    nothing is missed. It may be sync or async; an awaitable is awaited.

    Closing is what flushes the session to disk, so it runs even if the caller
    raises — and tolerates the user having closed the window already.
    """
    ensure_profile_dir(config.profile_dir)

    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            **build_context_options(config)
        )
        try:
            if prepare is not None:
                result = prepare(context)
                if inspect.isawaitable(result):
                    await result
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(config.start_url)
            yield context
        finally:
            try:
                await context.close()
            except Exception:
                # The window was already gone. The profile is still flushed.
                pass


def default_config() -> BrowserConfig:
    from app import PROJECT_ROOT

    return config_from_env(os.environ, PROJECT_ROOT)
