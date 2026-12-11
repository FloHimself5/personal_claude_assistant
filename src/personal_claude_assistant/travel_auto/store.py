"""travel_auto.db: what was proposed already and the travel blocks that exist (ids and times only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..util.db import connect


class TravelStore:
    def __init__(self, path: Path | str = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = connect(str(path))
        self.db.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def get(self, key: str) -> Any | None:
        r = self.db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def set(self, key: str, value: Any = True) -> None:
        self.db.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
        self.db.commit()

    def mark(self, key: str) -> bool:
        """True the first time (and remembers it), False when already marked."""
        if self.get(key) is not None:
            return False
        self.set(key)
        return True

    def delete(self, key: str) -> None:
        self.db.execute("DELETE FROM kv WHERE key = ?", (key,))
        self.db.commit()
