"""Results of scheduled delegations held back during quiet hours (small JSON file, survives restarts)."""

from __future__ import annotations

import json
from pathlib import Path

KEEP_SCHEDULED = 100


class ResultHold:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.scheduled: list[str] = []
        """Job ids started by a schedule (the only ones that are held)."""
        self.held: list[str] = []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.scheduled = [str(x) for x in data.get("scheduled", [])]
            self.held = [str(x) for x in data.get("held", [])]
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"scheduled": self.scheduled[-KEEP_SCHEDULED:], "held": self.held}
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def mark_scheduled(self, job_id: str) -> None:
        self.scheduled.append(job_id)
        self._save()

    def is_scheduled(self, job_id: str) -> bool:
        return job_id in self.scheduled

    def hold(self, job_id: str) -> None:
        if job_id not in self.held:
            self.held.append(job_id)
            self._save()

    def take_all(self) -> list[str]:
        ids, self.held = self.held, []
        if ids:
            self._save()
        return ids
