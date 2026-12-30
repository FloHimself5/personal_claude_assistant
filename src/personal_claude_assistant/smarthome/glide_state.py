"""The files behind the colour glide, next to the Hue credentials: every instance on this bridge shares them.

- `glide.json`: which lamps glide, how, and how they looked before. Anybody changes it (`change`), and so asks
  the one loop for something; it also is what the loop goes on from after a restart.
- `glide-state.lock`: held for the moment of a change
- `glide.lock`: held by the process whose loop drives the lamps (dropped by the system when it dies)"""

from __future__ import annotations

import asyncio
import copy
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.limits import Slot
from ..plugs.quiet import read_json, write_json
from ..util.filelock import try_lock

log = logging.getLogger(__name__)


class GlideState:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.path = folder / "glide.json"
        self._seen: tuple[int, int] | None = None
        self._data: dict[str, Any] = {"lamps": {}, "paused": {}}

    def _lock(self, name: str) -> Slot | None:
        self.folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.folder / name, os.O_RDWR | os.O_CREAT, 0o644)
        if try_lock(fd):
            return Slot(fd, 0)
        os.close(fd)
        return None

    def loop_lock(self) -> Slot | None:
        """None: another instance drives the lamps."""
        return self._lock("glide.lock")

    def read(self) -> dict[str, Any]:
        """`{lamps: {light id: entry}, paused: {light id: until epoch}}`; not to be changed by the caller."""
        try:
            st = self.path.stat()
        except OSError:
            self._seen, self._data = None, {"lamps": {}, "paused": {}}
            return self._data
        if self._seen != (st.st_mtime_ns, st.st_ino):
            raw = read_json(self.path)
            self._data = {k: v if isinstance(v := raw.get(k), dict) else {} for k in ("lamps", "paused")}
            self._seen = (st.st_mtime_ns, st.st_ino)
        return self._data

    async def change(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        """Let `fn` edit the newest state; nothing is written when it changed nothing. Raises OSError."""
        for _ in range(200):
            if (lock := self._lock("glide-state.lock")) is not None:
                break
            await asyncio.sleep(0.01)
        else:
            raise OSError("glide state is locked")
        try:
            self._seen = None  # a file time can be too coarse to show a change of a moment ago
            old = self.read()
            new = copy.deepcopy(old)
            fn(new)
            if new != old:
                write_json(self.path, new)
                self._seen = None
        finally:
            lock.release()
