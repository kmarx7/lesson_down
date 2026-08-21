from pathlib import Path

# Repository root: app/__init__.py -> app/ -> lecture-archive/
PROJECT_ROOT = Path(__file__).resolve().parent.parent

__all__ = ["PROJECT_ROOT"]
