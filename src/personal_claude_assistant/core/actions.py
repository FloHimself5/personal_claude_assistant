"""Durable card actions: buttons that survive a restart.

A button's callback normally lives in memory and dies with the process ("this button expired"). A
durable action is stored in SQLite (``actions.db`` in the instance data dir) as {kind, payload, created,
expires, used}; features register a named handler per kind at startup (``register_action("lidl.save",
handler)``) that rebuilds the work from the payload. Producers pass `DurableAction`s instead of lambdas
to `send_with_actions`; channels learn the key -> action id map (``durable=`` on `send_actions`) and,
when their in-memory callback is gone, resolve the click here.

Actions created together with `durable_choices` share a group: using one (Save) uses them all (Discard
then answers "already done"). A handler's optional `alive(payload)` says whether the work can still be
done (a sub-agent waiting for an approval dies with the process): when False the click answers expired.
Ad-hoc lambdas keep the old in-memory path."""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..util.db import connect

log = logging.getLogger(__name__)

ActionState = Literal["ok", "used", "expired", "unknown"]
Handler = Callable[[dict[str, Any]], Awaitable[None]]
Alive = Callable[[dict[str, Any]], bool]
DEFAULT_TTL = 7 * 86400.0
"""How long a durable button works (seconds)."""
KEEP_AFTER = 30 * 86400.0
"""Expired or used rows are pruned after this long."""
DURABLE_ID_PREFIX = "jact:"
"""Discord custom_id prefix of a durable button."""
MESSAGES: dict[str, str] = {
    "used": "Already done.",
    "expired": "This button expired, ask again.",
    "unknown": "This button is no longer known, ask again.",
}
"""What a click on a closed durable button answers."""


@dataclass
class _Kind:
    handler: Handler
    alive: Alive | None = None


_HANDLERS: dict[str, _Kind] = {}


def register_action(kind: str, handler: Handler, alive: Alive | None = None) -> None:
    """Register (or replace) the handler that rebuilds the work of `kind` from its payload."""
    _HANDLERS[kind] = _Kind(handler, alive)


def registered(kind: str) -> bool:
    return kind in _HANDLERS


class ActionRegistry:
    """The stored actions of one instance (`path` = the SQLite file; ``:memory:`` for a throwaway)."""

    def __init__(self, path: Path | str = ":memory:", clock: Callable[[], float] = time.time) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self._db = connect(str(path))
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS actions (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL,
                grp TEXT NOT NULL DEFAULT '',
                once INTEGER NOT NULL DEFAULT 1,
                created REAL NOT NULL,
                expires REAL NOT NULL,
                used REAL
            )"""
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS actions_grp ON actions (grp)")
        self._db.commit()

    def create(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        ttl: float = DEFAULT_TTL,
        group: str = "",
        once: bool = True,
    ) -> str:
        """Store a new action; returns its id (stable, unguessable)."""
        aid = secrets.token_urlsafe(12)
        now = self.clock()
        self._db.execute(
            "INSERT INTO actions (id, kind, payload, grp, once, created, expires)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (aid, kind, json.dumps(payload or {}), group, int(once), now, now + ttl),
        )
        self._db.commit()
        return aid

    def get(self, action_id: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT id, kind, payload, grp, once, created, expires, used FROM actions WHERE id = ?",
            (action_id,),
        ).fetchone()
        if row is None:
            return None
        keys = ("id", "kind", "payload", "group", "once", "created", "expires", "used")
        d = dict(zip(keys, row, strict=True))
        d["payload"] = json.loads(d["payload"])
        d["once"] = bool(d["once"])
        return d

    def state(self, action_id: str, check_alive: bool = True) -> ActionState:
        """ok (clickable) | used | expired (timed out, or the work can no longer be done) | unknown.
        `check_alive` False skips the handler's alive check (the in-memory callback is still there)."""
        a = self.get(action_id)
        if a is None:
            return "unknown"
        if a["used"] is not None:
            return "used"
        if self.clock() > a["expires"]:
            return "expired"
        k = _HANDLERS.get(a["kind"])
        if check_alive and k is not None and k.alive is not None:
            try:
                if not k.alive(a["payload"]):
                    return "expired"
            except Exception:
                log.exception("actions: alive check of %s failed", a["kind"])
                return "expired"
        return "ok"

    def once(self, action_id: str) -> bool:
        a = self.get(action_id)
        return a is None or a["once"]

    def claim(self, action_id: str, check_alive: bool = True) -> tuple[ActionState, dict[str, Any] | None]:
        """Check and (for one-shot actions) mark used, with the whole group; returns (state, row)."""
        with self._db.lock:
            st = self.state(action_id, check_alive)
            a = self.get(action_id)
            if st != "ok" or a is None:
                return st, a
            if a["once"]:
                now = self.clock()
                if a["group"]:
                    self._db.execute(
                        "UPDATE actions SET used = ? WHERE grp = ? AND used IS NULL", (now, a["group"])
                    )
                else:
                    self._db.execute("UPDATE actions SET used = ? WHERE id = ?", (now, action_id))
                self._db.commit()
            return "ok", a

    async def run(self, action_id: str, live: Callable[[], Awaitable[None]] | None = None) -> ActionState:
        """Claim the action, then run `live` (the in-memory callback, while the process that posted it
        still runs) or the registered handler with the stored payload."""
        st, a = self.claim(action_id, check_alive=live is None)
        if st != "ok" or a is None:
            return st
        if live is not None:
            await live()
            return "ok"
        k = _HANDLERS.get(a["kind"])
        if k is None:
            log.warning("actions: no handler for %s", a["kind"])
            return "expired"
        await k.handler(a["payload"])
        return "ok"

    def prune(self) -> int:
        cut = self.clock() - KEEP_AFTER
        cur = self._db.execute(
            "DELETE FROM actions WHERE expires < ? OR (used IS NOT NULL AND used < ?)", (cut, cut)
        )
        self._db.commit()
        return cur.rowcount


_registry: ActionRegistry | None = None


def set_registry(reg: ActionRegistry | None) -> None:
    global _registry
    _registry = reg


def registry() -> ActionRegistry:
    """The instance's registry (an in-memory one until startup opens the real file)."""
    global _registry
    if _registry is None:
        _registry = ActionRegistry()
    return _registry


def open_registry(data_dir: Path) -> ActionRegistry:
    """Open ``<data_dir>/actions.db`` as the instance registry (startup)."""
    reg = ActionRegistry(Path(data_dir) / "actions.db")
    try:
        reg.prune()
    except Exception:
        log.exception("actions: prune failed")
    set_registry(reg)
    return reg


class DurableAction:
    """A button callback backed by a stored action. Calling it runs `live` (or the registered handler)
    once; channels resolve `action_id` themselves after a restart."""

    def __init__(self, action_id: str, live: Callable[[], Awaitable[None]] | None = None) -> None:
        self.action_id = action_id
        self.live = live

    async def __call__(self) -> None:
        await registry().run(self.action_id, self.live)


def durable(
    kind: str,
    payload: dict[str, Any] | None = None,
    live: Callable[[], Awaitable[None]] | None = None,
    *,
    ttl: float = DEFAULT_TTL,
    group: str = "",
    once: bool = True,
) -> DurableAction:
    """One durable button: `kind` names the registered handler, `payload` is what it needs."""
    return DurableAction(registry().create(kind, payload, ttl=ttl, group=group, once=once), live)


LiveCallback = Callable[[], Awaitable[None]]
Choice = tuple[str, dict[str, Any]] | tuple[str, dict[str, Any], LiveCallback | None]


def durable_choices(
    choices: dict[str, Choice],
    *,
    ttl: float = DEFAULT_TTL,
) -> dict[str, DurableAction]:
    """Mutually exclusive buttons ({label: (kind, payload[, live])}): the first click uses all of them."""
    group = secrets.token_urlsafe(9)
    out: dict[str, DurableAction] = {}
    for label, spec in choices.items():
        kind, payload = spec[0], spec[1]
        live = spec[2] if len(spec) > 2 else None  # type: ignore[misc]
        out[label] = durable(kind, payload, live, ttl=ttl, group=group)
    return out


def durable_ids(actions: dict[str, Any] | None) -> dict[str, str]:
    """{key: action id} of the durable callbacks among `actions`."""
    return {k: v.action_id for k, v in (actions or {}).items() if isinstance(v, DurableAction)}


def message_for(state: str) -> str:
    return MESSAGES.get(state, "")
