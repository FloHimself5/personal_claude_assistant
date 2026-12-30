"""Server -> phone commands over the app event stream, acked by `POST /api/v1/commands/<id>/ack`.

A command goes out as the live event `command` ``{id, type, payload}``. `persist=True` commands
(calendar.write) are kept in `data/connections.db` until acked or expired, so a phone that was offline
gets them from `GET /api/v1/commands` when it reconnects ("queued"). Ephemeral ones (contacts.lookup,
media.*) are never stored and are dropped when nobody answers ("unreachable")."""

from __future__ import annotations

import asyncio
import json
import secrets
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DONE, QUEUED, UNREACHABLE, FAILED = "done", "queued", "unreachable", "failed"


@dataclass
class Outcome:
    state: str
    """done (acked ok) | failed (acked with an error) | queued (kept for later) | unreachable."""
    id: str = ""
    result: dict[str, Any] | None = None

    @property
    def error(self) -> str:
        return str((self.result or {}).get("error") or "unknown error")


class CommandQueue:
    def __init__(
        self,
        db: Path,
        ttl_s: float = 86400,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db, self.ttl_s, self.clock = db, ttl_s, clock
        self.publish: Callable[[str, dict[str, Any]], None] | None = None
        self.online: Callable[[], bool] = lambda: False
        self._waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._ephemeral: set[str] = set()
        self._late: dict[str, Callable[[dict[str, Any]], None]] = {}
        db.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY, type TEXT, payload TEXT, "
                "state TEXT, created REAL, result TEXT)"
            )
            c.commit()

    def bind(self, channel: Any) -> None:
        """Use the app channel: live events out, `online` while an event stream is open."""
        self.publish = channel.broadcast
        self.online = channel.has_listeners

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        return c

    def _event(self, cid: str, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"id": cid, "type": kind, "payload": payload, "created": self.clock()}

    async def send(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        timeout: float,
        persist: bool = False,
        late: Callable[[dict[str, Any]], None] | None = None,
    ) -> Outcome:
        """`late` gets every further "ok" to an ephemeral command: from a phone that was asleep and did it
        only after the timeout, or from a second phone."""
        cid = secrets.token_hex(6)
        event = self._event(cid, kind, payload)
        online = self.online()
        if persist:
            with closing(self._conn()) as c:
                c.execute(
                    "INSERT INTO commands VALUES(?,?,?,?,?,NULL)",
                    (cid, kind, json.dumps(payload), "pending", event["created"]),
                )
                c.commit()
        elif not online:
            return Outcome(UNREACHABLE, cid)
        else:
            self._ephemeral.add(cid)
            if late is not None:
                self._late[cid] = late
                while len(self._late) > 32:
                    del self._late[next(iter(self._late))]
        if not online:
            return Outcome(QUEUED, cid)  # offline: waits in the queue for the phone
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiters[cid] = fut
        if self.publish is not None:
            self.publish("command", event)
        try:
            result = await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            self._waiters.pop(cid, None)
            if persist:
                return Outcome(QUEUED, cid)
            self._ephemeral.discard(cid)
            return Outcome(UNREACHABLE, cid)
        return Outcome(DONE if result.get("ok", True) else FAILED, cid, result)

    def ack(self, cid: str, result: dict[str, Any]) -> bool:
        """Record the phone's answer. False when the id is unknown or already expired."""
        ok = result.get("ok", True) is not False
        found = cid in self._ephemeral
        self._ephemeral.discard(cid)
        with closing(self._conn()) as c:
            row = c.execute("SELECT state FROM commands WHERE id=?", (cid,)).fetchone()
            if row is not None:
                found = True
                c.execute(
                    "UPDATE commands SET state=?, result=? WHERE id=?",
                    ("acked" if ok else "failed", json.dumps(result)[:2000], cid),
                )
                c.commit()
        if not found:
            if (late := self._late.get(cid)) is None:
                return False
            if ok:
                late(result)
            return True
        fut = self._waiters.pop(cid, None)
        if fut is not None and not fut.done():
            fut.set_result(result)
        return True

    def pending(self) -> list[dict[str, Any]]:
        """Persisted commands the phone has not acked yet. Expired ones are dropped first, and so are
        answered ones older than the TTL (an ack that arrives after that gets "unknown or expired")."""
        with closing(self._conn()) as c:
            cutoff = self.clock() - self.ttl_s
            c.execute("UPDATE commands SET state='expired' WHERE state='pending' AND created<?", (cutoff,))
            # answered and expired commands are not read again: their payload (event details) goes
            c.execute("DELETE FROM commands WHERE state!='pending' AND created<?", (cutoff,))
            c.commit()
            rows = c.execute("SELECT * FROM commands WHERE state='pending' ORDER BY created").fetchall()
        return [
            {"id": r["id"], "type": r["type"], "payload": json.loads(r["payload"]), "created": r["created"]}
            for r in rows
        ]

    def clear(self) -> None:
        with closing(self._conn()) as c:
            c.execute("DELETE FROM commands")
            c.commit()
