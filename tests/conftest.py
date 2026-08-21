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


@pytest.fixture(scope="session")
def synthetic_media(tmp_path_factory):
    """Tiny media generated with FFmpeg, built once per test session.

    Generated rather than committed: no copyrighted material belongs in this
    repository, and a one-second clip costs nothing to make.
    """
    import shutil
    import subprocess

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")

    directory = tmp_path_factory.mktemp("synthetic_media")
    recipes = {
        "video_only.mp4": [
            "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15", "-t", "1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
        ],
        "audio_only.m4a": [
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "1",
            "-ac", "2", "-c:a", "aac",
        ],
        "muxed.mp4": [
            "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        ],
    }
    for name, arguments in recipes.items():
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *arguments,
             str(directory / name)],
            check=True,
        )

    (directory / "broken.mp4").write_bytes(b"not a media file" * 64)
    (directory / "empty.mp4").write_bytes(b"")
    return directory
