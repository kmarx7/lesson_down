"""Launch configuration. No browser is launched here."""

from pathlib import Path

from app.browser.launcher import (
    DEFAULT_START_URL,
    BrowserConfig,
    build_context_options,
    config_from_env,
    parse_bool,
    resolve_start_url,
)


class TestParseBool:
    def test_recognized_true_values(self):
        for raw in ("1", "true", "TRUE", " yes ", "y", "on"):
            assert parse_bool(raw, default=False) is True

    def test_recognized_false_values(self):
        for raw in ("0", "false", "FALSE", " no ", "n", "off"):
            assert parse_bool(raw, default=True) is False

    def test_missing_value_uses_default(self):
        assert parse_bool(None, default=True) is True
        assert parse_bool(None, default=False) is False

    def test_unrecognized_value_uses_default(self):
        assert parse_bool("maybe", default=False) is False
        assert parse_bool("", default=True) is True


class TestResolveStartUrl:
    def test_configured_url_is_used(self):
        assert resolve_start_url("https://lms.example.ac.kr") == "https://lms.example.ac.kr"

    def test_blank_or_missing_falls_back_to_blank_page(self):
        assert resolve_start_url(None) == DEFAULT_START_URL
        assert resolve_start_url("   ") == DEFAULT_START_URL


class TestConfigFromEnv:
    def test_empty_env_defaults_to_headed_blank_page(self, tmp_path):
        config = config_from_env({}, tmp_path)

        assert config.headless is False
        assert config.start_url == DEFAULT_START_URL
        assert config.profile_dir == tmp_path / "data" / "browser-profile"

    def test_env_values_override_defaults(self, tmp_path):
        config = config_from_env(
            {
                "BROWSER_PROFILE_DIR": "custom/profile",
                "LMS_BASE_URL": "https://lms.example.ac.kr/course/1",
                "HEADLESS": "true",
            },
            tmp_path,
        )

        assert config.headless is True
        assert config.start_url == "https://lms.example.ac.kr/course/1"
        assert config.profile_dir == tmp_path / "custom" / "profile"


class TestBuildContextOptions:
    def test_persistent_profile_is_passed_as_user_data_dir(self, tmp_path):
        profile = tmp_path / "profile"
        options = build_context_options(
            BrowserConfig(profile_dir=profile, start_url="about:blank", headless=False)
        )

        # launch_persistent_context() takes a string path, not a Path.
        assert options["user_data_dir"] == str(profile)
        assert isinstance(options["user_data_dir"], str)

    def test_headed_mode_is_carried_through(self, tmp_path):
        options = build_context_options(
            BrowserConfig(profile_dir=tmp_path, start_url="about:blank", headless=False)
        )
        assert options["headless"] is False

    def test_options_are_accepted_by_playwright_signature(self, tmp_path):
        """Guard against a typo'd keyword silently reaching Playwright."""
        import inspect

        from playwright.async_api import BrowserType

        accepted = set(inspect.signature(BrowserType.launch_persistent_context).parameters)
        options = build_context_options(
            BrowserConfig(profile_dir=tmp_path, start_url="about:blank", headless=False)
        )

        assert set(options) <= accepted
