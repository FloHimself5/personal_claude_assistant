"""`data/connections.json`: per-service settings, the "last sent" log (P08) and media aliases."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

MAX_SETTINGS_BYTES = 8192


class ConnectionsStore:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.path)

    def settings(self, svc: str) -> dict[str, Any]:
        v = self._load().get("settings", {}).get(svc)
        return dict(v) if isinstance(v, dict) else {}

    def set_settings(self, svc: str, settings: dict[str, Any]) -> None:
        if len(json.dumps(settings)) > MAX_SETTINGS_BYTES:
            raise ValueError("settings too large")
        with self._lock:
            data = self._load()
            data.setdefault("settings", {})[svc] = settings
            self._save(data)

    def record(self, svc: str, summary: str) -> None:
        """Remember what was last received from the phone for `svc` (e.g. "14 events")."""
        with self._lock:
            data = self._load()
            data.setdefault("sync", {})[svc] = {"at": self.clock(), "summary": summary}
            self._save(data)

    def last(self, svc: str) -> dict[str, Any] | None:
        v = self._load().get("sync", {}).get(svc)
        return dict(v) if isinstance(v, dict) else None

    def paused(self) -> set[str]:
        """Services the admin paused (admin console): nothing is taken in for them until resumed."""
        v = self._load().get("paused", [])
        return {str(x) for x in v} if isinstance(v, list) else set()

    def set_paused(self, svc: str, on: bool) -> None:
        with self._lock:
            data = self._load()
            names = set(data.get("paused") or []) if isinstance(data.get("paused"), list) else set()
            names = names | {svc} if on else names - {svc}
            data["paused"] = sorted(names)
            self._save(data)

    def aliases(self) -> dict[str, str]:
        v = self._load().get("aliases", {})
        return dict(v) if isinstance(v, dict) else {}

    def set_alias(self, name: str, uri: str | None) -> None:
        with self._lock:
            data = self._load()
            al = data.setdefault("aliases", {})
            if uri is None:
                al.pop(name, None)
            else:
                al[name] = uri
            self._save(data)

    def forget(self, svc: str) -> None:
        """Drop settings and the sync log of one service."""
        with self._lock:
            data = self._load()
            data.get("settings", {}).pop(svc, None)
            data.get("sync", {}).pop(svc, None)
            self._save(data)
