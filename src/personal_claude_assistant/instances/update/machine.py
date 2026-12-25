"""The machine under an update: its battery, and keeping it awake meanwhile."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIN_BATTERY = 30
"""Percent; below that a server running on its battery is not updated."""


def on_battery(folder: Path = Path("/sys/class/power_supply")) -> int | None:
    """Charge in percent while the machine runs on its battery; None when plugged in or without one."""

    def read(p: Path) -> str:
        try:
            return p.read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return ""

    levels = [
        int(read(d / "capacity"))
        for d in (folder.iterdir() if folder.is_dir() else ())
        if read(d / "type") == "Battery"
        and read(d / "scope") != "Device"  # a mouse or a game controller
        and read(d / "status") == "Discharging"
        and read(d / "capacity").isdigit()
    ]
    return min(levels, default=None)


@contextmanager
def awake() -> Iterator[None]:
    """Ask systemd not to suspend while this runs. Best effort: logind may refuse it to a process outside a
    login session; a machine that sleeps anyway goes on with the update when it wakes up."""
    tool, child = shutil.which("systemd-inhibit"), None
    if tool:
        until_we_end = f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 2; done"
        cmd = [tool, "--what=sleep:idle", "--who=jarvis-update", "--why=update running"]
        try:
            child = subprocess.Popen([*cmd, "sh", "-c", until_we_end], stdin=subprocess.DEVNULL)
            child.wait(1)
            print("the server may go to sleep meanwhile: systemd-inhibit was refused", flush=True)
        except subprocess.TimeoutExpired:
            pass  # still there: it holds the lock
        except OSError:
            child = None
    try:
        yield
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            child.wait()
