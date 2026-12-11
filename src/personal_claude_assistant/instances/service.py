"""The OS service manager for a Jarvis: launchd (macOS), systemd user units (Linux), none on Windows
(Task Scheduler/NSSM by hand, docs/platforms.md). Stdlib only."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .home import label, log_file

WINDOWS_HINT = (
    "no service manager integration on this OS: run `uv run assistant --instance <name>` from "
    "Task Scheduler or NSSM, or use Docker (docs/platforms.md)"
)


def service_kind(platform: str = sys.platform) -> str | None:
    """``launchd``, ``systemd`` or None (no supported service manager)."""
    if platform == "darwin":
        return "launchd"
    if platform.startswith("linux"):
        return "systemd"
    return None


@dataclass
class NoService:
    """Stand-in where no service manager is supported: nothing is installed, every action explains why."""

    name: str | None = None
    home: Path | None = None
    kind = "none"
    note = ""
    restart_hint = "restart the process by hand"

    @property
    def label(self) -> str:
        return label(self.name)

    @property
    def log(self) -> Path:
        return log_file(self.name)

    def installed(self) -> bool:
        return True  # nothing to install: start/stop report the hint instead of trying

    def loaded(self) -> bool:
        return False

    def install(self, uv: str | None = None, *, wait: float = 30) -> str:
        return WINDOWS_HINT

    def start(self) -> str:
        return WINDOWS_HINT

    restart = start

    def stop(self) -> None:
        return None

    uninstall = stop

    def status(self) -> dict[str, str]:
        return {}


def make_service(name: str | None = None, home: Path | None = None, *, platform: str = sys.platform, **kw):
    """Service object for this OS; ``kw`` goes to the launchd/systemd class (repo, runner, folder)."""
    kind = service_kind(platform)
    if kind == "launchd":
        from .launchd import Service

        return Service(name=name, home=home, **kw)
    if kind == "systemd":
        from .systemd import SystemdService

        return SystemdService(name=name, home=home, **kw)
    return NoService(name=name, home=home)
