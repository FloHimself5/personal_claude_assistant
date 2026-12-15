"""Append-only audit log of admin actions (``<root>/shared/admin/audit.db``), chained by SHA-256.

A row holds who, what, which instance and the changed setting names/values (never secrets or content).
Each row stores the hash of the previous row, so a deleted or edited row breaks ``verify()``."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..util.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    detail TEXT NOT NULL,
    result TEXT NOT NULL,
    prev TEXT NOT NULL,
    hash TEXT NOT NULL
);
"""
GENESIS = "0" * 64
MAX_TEXT = 300
MAX_DETAIL = 2000


@dataclass
class AuditEntry:
    id: int
    at: float
    actor: str
    action: str
    target: str
    detail: dict[str, Any]
    result: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clip(text: Any) -> str:
    return " ".join(str(text).split())[:MAX_TEXT]


def _detail(text: str | None) -> dict[str, Any]:
    """The stored detail; a row written before long details were wrapped (cut in the middle of its
    JSON) is shown as text instead of breaking the whole listing."""
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {"truncated": (text or "")[:MAX_TEXT]}
    return value if isinstance(value, dict) else {"value": value}


def _digest(prev: str, at: float, actor: str, action: str, target: str, detail: str, result: str) -> str:
    body = json.dumps([prev, repr(float(at)), actor, action, target, detail, result], ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._db = connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.executescript(SCHEMA)
        self._db.commit()
        self.clock = clock

    def record(
        self,
        actor: str,
        action: str,
        target: str = "",
        detail: dict[str, Any] | None = None,
        result: str = "",
    ) -> AuditEntry:
        """Append one entry. `detail` must only hold setting names and values, never secrets."""
        at = float(self.clock())
        actor, action, target, result = _clip(actor), _clip(action), _clip(target), _clip(result)
        det = json.dumps(detail or {}, ensure_ascii=False, sort_keys=True, default=str)
        if len(det) > MAX_DETAIL:  # cut text is no JSON any more: keep the start as one readable value
            det = json.dumps({"truncated": det[: MAX_DETAIL - 100]}, ensure_ascii=False)
        with self._db.lock:
            self._db.execute("BEGIN IMMEDIATE")  # other instances may append at the same time
            try:
                row = self._db.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
                prev = row[0] if row else GENESIS
                h = _digest(prev, at, actor, action, target, det, result)
                cur = self._db.execute(
                    "INSERT INTO audit (at, actor, action, target, detail, result, prev, hash) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (at, actor, action, target, det, result, prev, h),
                )
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return AuditEntry(int(cur.lastrowid or 0), at, actor, action, target, json.loads(det), result)

    def recent(self, limit: int = 100) -> list[AuditEntry]:
        rows = self._db.execute(
            "SELECT id, at, actor, action, target, detail, result FROM audit ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 1000)),),
        ).fetchall()
        return [AuditEntry(r[0], r[1], r[2], r[3], r[4], _detail(r[5]), r[6]) for r in rows]

    def verify(self) -> bool:
        """True when every row's hash matches its content and links to the row before it."""
        prev = GENESIS
        for r in self._db.execute(
            "SELECT at, actor, action, target, detail, result, prev, hash FROM audit ORDER BY id"
        ).fetchall():
            at, actor, action, target, detail, result, stored_prev, h = r
            if stored_prev != prev or _digest(prev, at, actor, action, target, detail, result) != h:
                return False
            prev = h
        return True

    def close(self) -> None:
        self._db.close()
