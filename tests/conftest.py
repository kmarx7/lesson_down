from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixture_text():
    """Read a fixture file as text."""
    return lambda name: (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def fixture_bytes():
    """Read a fixture file as bytes."""
    return lambda name: (FIXTURES / name).read_bytes()
