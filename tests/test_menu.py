"""CLI menu input handling."""

from app.main import (
    BATCH_COURSE,
    LIST_COURSE,
    OPEN_BROWSER,
    OPEN_LECTURE,
    QUIT,
    parse_menu_choice,
)


def test_valid_choices_are_returned():
    assert parse_menu_choice("1") == OPEN_BROWSER
    assert parse_menu_choice("2") == OPEN_LECTURE
    assert parse_menu_choice("3") == LIST_COURSE
    assert parse_menu_choice("4") == BATCH_COURSE
    assert parse_menu_choice("5") == QUIT


def test_surrounding_whitespace_is_ignored():
    assert parse_menu_choice("  2  ") == OPEN_LECTURE


def test_invalid_input_returns_none():
    for raw in ("", "6", "q", "11", "1 2"):
        assert parse_menu_choice(raw) is None
