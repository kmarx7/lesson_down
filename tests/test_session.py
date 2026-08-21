"""Profile path handling. No browser is launched here."""

from pathlib import Path

from app.browser.session import (
    DEFAULT_PROFILE_DIR,
    describe_session,
    ensure_profile_dir,
    has_existing_session,
    resolve_profile_dir,
)


def test_relative_path_resolves_under_project_root(tmp_path):
    assert resolve_profile_dir("data/browser-profile", tmp_path) == (
        tmp_path / "data" / "browser-profile"
    )


def test_absolute_path_is_left_alone(tmp_path):
    absolute = tmp_path / "elsewhere" / "profile"
    assert resolve_profile_dir(str(absolute), tmp_path) == absolute


def test_missing_and_blank_config_fall_back_to_default(tmp_path):
    expected = tmp_path / DEFAULT_PROFILE_DIR
    assert resolve_profile_dir(None, tmp_path) == expected
    assert resolve_profile_dir("   ", tmp_path) == expected


def test_ensure_profile_dir_creates_nested_path(tmp_path):
    target = tmp_path / "data" / "browser-profile"
    assert not target.exists()

    ensure_profile_dir(target)

    assert target.is_dir()


def test_ensure_profile_dir_is_idempotent(tmp_path):
    target = tmp_path / "profile"
    ensure_profile_dir(target)
    ensure_profile_dir(target)
    assert target.is_dir()


def test_fresh_profile_reports_no_existing_session(tmp_path):
    target = ensure_profile_dir(tmp_path / "profile")
    assert has_existing_session(target) is False


def test_profile_with_chromium_marker_reports_existing_session(tmp_path):
    target = ensure_profile_dir(tmp_path / "profile")
    (target / "Default").mkdir()
    assert has_existing_session(target) is True


def test_describe_session_names_the_state_and_path(tmp_path):
    target = ensure_profile_dir(tmp_path / "profile")

    assert "새 프로필" in describe_session(target)

    (target / "Default").mkdir()
    described = describe_session(target)
    assert "이전 세션 있음" in described
    assert str(target) in described


def test_describe_session_does_not_read_profile_contents(tmp_path):
    """The session summary must never surface cookies or credentials."""
    target = ensure_profile_dir(tmp_path / "profile")
    (target / "Default").mkdir()
    (target / "Default" / "Cookies").write_text("super-secret-session-token")

    assert "super-secret-session-token" not in describe_session(target)
