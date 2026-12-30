"""Plugs that are switched on purpose for a moment (a party): nothing may draw conclusions from them.

A small file `{host: until epoch}` in the folder every instance of the machine shares, so the readings, rules
and alerts of the other Jarvis stay calm too. Keyed by host: each instance may name a plug differently."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

FILE = "plugs-quiet.json"
MAX_AHEAD = 120.0
"""Seconds; an entry further ahead is wrong (the clock was set back) and does not count."""


def common_dir(settings: Any, data_dir: Path) -> Path:
    """Folder for files and locks about things all instances share: `<root>/shared/locks`, else data_dir."""
    if getattr(getattr(settings, "instance", None), "managed", False):
        from ..instances.home import jarvis_root

        return jarvis_root() / "shared" / "locks"
    return Path(data_dir)


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Whole file or nothing: a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


class QuietPlugs:
    def __init__(self, folder: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = folder / FILE
        self.clock = clock

    def __contains__(self, host: object) -> bool:
        until = read_json(self.path).get(str(host))
        return isinstance(until, int | float) and 0 < until - self.clock() <= MAX_AHEAD

    def mute(self, hosts: Iterable[str], seconds: float) -> None:
        now = self.clock()
        keep = {h: u for h, u in read_json(self.path).items() if isinstance(u, int | float) and u > now}
        write_json(self.path, keep | {h: now + seconds for h in hosts})
