"""The files all instances of the machine share, so there is one party at a time and it can be cleaned up:

- `party.lock`: held by the process whose party runs (dropped by the system when that process dies)
- `party.json`: written by the lock holder only: how everything was before (kept until it is put back), the
  phase, and when parties started (the limit per hour)
- `party-wish.json`: "more" or "stop" from anybody to the lock holder"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.limits import Slot
from ..plugs.quiet import read_json, write_json
from ..util.filelock import try_lock


class Journal:
    def __init__(self, folder: Path, clock: Callable[[], float] = time.time) -> None:
        self.folder, self.clock = folder, clock
        self.path = folder / "party.json"
        self.wishes = folder / "party-wish.json"

    def lock(self) -> Slot | None:
        """None: another party (or its cleaning up) holds it, here or in another instance."""
        self.folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.folder / "party.lock", os.O_RDWR | os.O_CREAT, 0o644)
        if try_lock(fd):
            return Slot(fd, 0)
        os.close(fd)
        return None

    def read(self) -> dict[str, Any]:
        """`{phase, saved, starts: [epoch], before: {host: on}, hue: {lights, scenes} | None}`."""
        j = read_json(self.path)
        return {
            "phase": j.get("phase", ""),
            "saved": j.get("saved", 0.0),
            "starts": j.get("starts") or [],
            "before": j.get("before") or {},
            "hue": j.get("hue"),
        }

    def write(self, data: dict[str, Any]) -> None:
        write_json(self.path, data)

    def wish(self, what: str) -> None:
        write_json(self.wishes, {"id": time.time_ns(), "what": what})

    def last_wish(self) -> tuple[Any, str]:
        w = read_json(self.wishes)
        return w.get("id"), str(w.get("what", ""))
