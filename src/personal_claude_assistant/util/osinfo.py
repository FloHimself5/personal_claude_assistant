"""Which OS we run on and where per-OS things live (stdlib only; see docs/platforms.md)."""

from __future__ import annotations

import os
import platform as _platform
import sys
from collections.abc import Mapping
from pathlib import Path

CONTAINER_ENV = "JARVIS_CONTAINER"


def os_name(platform: str | None = None) -> str:
    """``macos``, ``linux``, ``windows`` or ``other`` for a ``sys.platform`` value."""
    p = sys.platform if platform is None else platform
    if p == "darwin":
        return "macos"
    if p.startswith("linux"):
        return "linux"
    if p in ("win32", "cygwin"):
        return "windows"
    return "other"


def is_apple_silicon(platform: str | None = None, machine: str | None = None) -> bool:
    return os_name(platform) == "macos" and (machine or _platform.machine()) == "arm64"


def in_container(env: Mapping[str, str] | None = None) -> bool:
    """True in the Docker image (it sets ``JARVIS_CONTAINER=1``) or any Docker container."""
    env = os.environ if env is None else env
    return bool(env.get(CONTAINER_ENV)) or Path("/.dockerenv").exists()


def log_root(platform: str | None = None, env: Mapping[str, str] | None = None) -> Path:
    """Folder for service logs, unexpanded: ``~/Library/Logs`` (macOS), ``$XDG_STATE_HOME`` or
    ``~/.local/state`` (Linux), ``%LOCALAPPDATA%`` (Windows)."""
    env = os.environ if env is None else env
    name = os_name(platform)
    if name == "macos":
        return Path("~/Library/Logs")
    if name == "windows":
        return Path(env.get("LOCALAPPDATA") or "~/AppData/Local")
    return Path(env.get("XDG_STATE_HOME") or "~/.local/state")
