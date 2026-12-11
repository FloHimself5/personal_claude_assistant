"""Driving mode: the phone app tells the server the car is connected (`POST /api/v1/context/driving`).

State is one small JSON file in the data dir, read on demand, so the agent, the notice gate and the API
share it without wiring each other. A flag the phone never cleared (missed disconnect) expires by itself."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

MAX_AGE = 6 * 3600.0
"""A driving flag older than this counts as off."""

HINT = (
    "[driving: the user is driving. Reply in one to three short, spoken-style sentences: route or ETA "
    "first, no lists, no markdown, no questions that need reading. Longer answers wait until they park.]"
)


class DrivingState:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock

    @property
    def on(self) -> bool:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return bool(data.get("on")) and 0 <= self.clock() - float(data.get("ts", 0)) <= MAX_AGE
        except (OSError, ValueError, AttributeError, TypeError):
            return False

    def set(self, on: bool) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"on": bool(on), "ts": self.clock()}), encoding="utf-8")
        tmp.replace(self.path)

    def hint(self) -> str | None:
        return HINT if self.on else None
