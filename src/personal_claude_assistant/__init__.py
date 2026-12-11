"""Self-hosted Claude personal assistant."""

from __future__ import annotations

from pathlib import Path


def _read_version() -> str:
    """The repo's VERSION file (single source of truth) when running from a checkout, else the installed
    package metadata."""
    f = Path(__file__).resolve().parents[2] / "VERSION"
    try:
        if f.is_file():
            return f.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("personal-claude-assistant")
    except PackageNotFoundError:
        return "0"


__version__ = _read_version()
