"""The "Jarvis did" log: one row per autonomous action (``autonomy.db`` in the instance data dir).

A row holds the kind, the level it ran at, a short title (shown in the app feed), the state, the payloads
needed to do (ask) or undo (act) it, and until when the undo works. States:

- ``done``: acted (silent / tell); ``undone``: reversed by the user; ``failed``: the handler raised.
- ``pending``: an ask waiting for the user; ``approved`` (then done) / ``denied``.

Every new row and state change is also written to the admin audit log (kind, level, id, state; never the
title or payloads). Rows are pruned after 30 days."""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..util.db import connect

log = logging.getLogger(__name__)

UNDO_TTL = 24 * 3600.0
ASK_TTL = 7 * 86400.0
KEEP = 30 * 86400.0
TITLE_MAX = 160
STATES = ("done", "undone", "failed", "pending", "approved", "denied")

_COLS = ("id", "kind", "level", "title", "state", "created", "expires", "decided", "payload", "undo", "card",
         "source")  # fmt: skip


class DoneLog:
    def __init__(
        self, path: Path | str = ":memory:", clock: Callable[[], float] = time.time, audit: Any = None
    ) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.audit = audit
        """admin_console/audit.AuditLog (optional)."""
        self._db = connect(str(path))
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS done (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, level TEXT NOT NULL, title TEXT NOT NULL,
                state TEXT NOT NULL, created REAL NOT NULL, expires REAL, decided REAL,
                payload TEXT NOT NULL DEFAULT '{}', undo TEXT, card INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT '')"""
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS done_kind ON done (kind, created)")
        self._db.commit()

    def _audit(self, row_id: str, kind: str, level: str, state: str) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record("autonomy", f"autonomy.{state}", kind, {"id": row_id, "level": level}, state)
        except Exception:  # noqa: BLE001 - the audit log never blocks an action
            log.exception("autonomy: audit entry not written")

    def record(
        self,
        kind: str,
        level: str,
        title: str,
        state: str = "done",
        *,
        payload: dict[str, Any] | None = None,
        undo: dict[str, Any] | None = None,
        ttl: float | None = None,
        source: str = "",
    ) -> str:
        """New row; `undo` = the inverse payload (None: nothing to undo); `ttl` = how long the undo (or the
        ask) works (default 24 h for an undo, 7 days for an ask)."""
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        rid = secrets.token_urlsafe(9)
        now = self.clock()
        if ttl is None:
            ttl = ASK_TTL if state == "pending" else UNDO_TTL
        expires = now + ttl if (undo is not None or state == "pending") else None
        self._db.execute(
            "INSERT INTO done (id, kind, level, title, state, created, expires, payload, undo, source)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                rid,
                kind,
                level,
                " ".join(title.split())[:TITLE_MAX],
                state,
                now,
                expires,
                json.dumps(payload or {}),
                None if undo is None else json.dumps(undo),
                source,
            ),
        )
        self._db.commit()
        self._audit(rid, kind, level, state)
        return rid

    def _row(self, r: tuple) -> dict[str, Any]:
        d = dict(zip(_COLS, r, strict=True))
        d["payload"] = json.loads(d["payload"] or "{}")
        d["undo"] = None if d["undo"] is None else json.loads(d["undo"])
        d["card"] = bool(d["card"])
        return d

    def get(self, row_id: str) -> dict[str, Any] | None:
        r = self._db.execute(f"SELECT {', '.join(_COLS)} FROM done WHERE id = ?", (row_id,)).fetchone()
        return self._row(r) if r else None

    def set_state(self, row_id: str, state: str, *, only_from: tuple[str, ...] = ()) -> bool:
        """Change the state (atomically only from `only_from` when given); False when nothing changed."""
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        with self._db.lock:
            row = self.get(row_id)
            if row is None or (only_from and row["state"] not in only_from):
                return False
            self._db.execute(
                "UPDATE done SET state = ?, decided = ? WHERE id = ?", (state, self.clock(), row_id)
            )
            self._db.commit()
        self._audit(row_id, row["kind"], row["level"], state)
        return True

    def mark_undone_for(self, kind: str, key: str, value: Any) -> int:
        """The user reversed an action outside the feed (e.g. in the app): mark the matching still-undoable
        rows of `kind` whose undo payload has `key == value` as undone. Returns how many changed."""
        n = 0
        rows = self._db.execute(
            "SELECT id FROM done WHERE kind = ? AND state IN ('done', 'approved') AND undo IS NOT NULL",
            (kind,),
        ).fetchall()
        for (rid,) in rows:
            row = self.get(rid)
            if (
                row
                and (row["undo"] or {}).get(key) == value
                and self.set_state(rid, "undone", only_from=("done", "approved"))
            ):
                n += 1
        return n

    def set_undo(self, row_id: str, undo: dict[str, Any], ttl: float = UNDO_TTL) -> None:
        """An approved ask was done: it can now be undone for `ttl` seconds."""
        self._db.execute(
            "UPDATE done SET undo = ?, expires = ? WHERE id = ?",
            (json.dumps(undo), self.clock() + ttl, row_id),
        )
        self._db.commit()

    def mark_card(self, row_id: str) -> None:
        self._db.execute("UPDATE done SET card = 1 WHERE id = ?", (row_id,))
        self._db.commit()

    def can_undo(self, row: dict[str, Any]) -> bool:
        return (
            row["state"] in ("done", "approved")
            and row["undo"] is not None
            and row["expires"] is not None
            and self.clock() <= row["expires"]
        )

    def can_decide(self, row: dict[str, Any]) -> bool:
        return row["state"] == "pending" and (row["expires"] is None or self.clock() <= row["expires"])

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            f"SELECT {', '.join(_COLS)} FROM done ORDER BY created DESC LIMIT ?", (max(1, min(limit, 500)),)
        ).fetchall()
        return [self._row(r) for r in rows]

    def pending(self) -> list[dict[str, Any]]:
        rows = self._db.execute(
            f"SELECT {', '.join(_COLS)} FROM done WHERE state = 'pending' ORDER BY created DESC"
        ).fetchall()
        return [d for d in (self._row(r) for r in rows) if self.can_decide(d)]

    def count(self, kind: str, state: str | None, since: float) -> int:
        """Rows of `kind` created since `since` (in `state`, or any state but denied/failed)."""
        if state is None:
            q = (
                "SELECT COUNT(*) FROM done WHERE kind = ? AND created >= ?"
                " AND state NOT IN ('denied', 'failed')"
            )
            return int(self._db.execute(q, (kind, since)).fetchone()[0])
        q = "SELECT COUNT(*) FROM done WHERE kind = ? AND created >= ? AND state = ?"
        return int(self._db.execute(q, (kind, since, state)).fetchone()[0])

    def approval_streak(self, kind: str) -> int:
        """Approved asks in a row (newest first) before a denial, undo or failure."""
        n = 0
        for (state,) in self._db.execute(
            "SELECT state FROM done WHERE kind = ? AND state IN ('approved', 'denied', 'undone', 'failed')"
            " ORDER BY created DESC LIMIT 50",
            (kind,),
        ):
            if state != "approved":
                break
            n += 1
        return n

    def prune(self) -> int:
        cur = self._db.execute(
            "DELETE FROM done WHERE created < ? AND state != 'pending'", (self.clock() - KEEP,)
        )
        self._db.commit()
        return cur.rowcount

    def close(self) -> None:
        self._db.close()
