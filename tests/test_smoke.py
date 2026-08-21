"""Smoke tests: the package imports and the entry point is wired up."""

from app import PROJECT_ROOT
from app.main import main, parse_menu_choice


def test_project_root_points_at_repository():
    assert (PROJECT_ROOT / "requirements.txt").is_file()
    assert (PROJECT_ROOT / "app").is_dir()


def test_main_is_callable():
    assert callable(main)
    assert callable(parse_menu_choice)
