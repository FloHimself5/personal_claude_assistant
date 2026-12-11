"""Error tracking: ERROR+ log records grouped by fingerprint in state.db, plus rate-limited chat notes."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
import re
import sqlite3
import threading
import time
import traceback
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .redact import hide_personal, redact

log = logging.getLogger(__name__)

MAX_MESSAGE = 300
MAX_TRACEBACK = 4096
PKG = "personal_claude_assistant"

_NOTIFYING: contextvars.ContextVar[bool] = contextvars.ContextVar("error_notifying", default=False)
"""Set inside the notify task: errors logged while sending a note are recorded but never notified."""


@dataclass(frozen=True)
class ErrorGroup:
    id: int
    first_seen: str
    last_seen: str
    count: int
    component: str
    fingerprint: str
    message: str
    last_traceback: str


_COLS = "id, first_seen, last_seen, count, component, fingerprint, message, last_traceback"

# --- normalization ----------------------------------------------------------------------------

_PATH = re.compile(r"(?:~|\.{1,2})?(?:/[\w.@%+-]+){2,}/?")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
_HEXID = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{6,}\b", re.IGNORECASE)
_NUM = re.compile(r"\d+(?:\.\d+)?")
_QUOTED = re.compile(r"(['\"])(?:(?!\1).){1,80}\1")


def normalize(message: str) -> str:
    """Message without volatile parts (numbers, ids, paths, quoted values), so repeats group together."""
    text = redact(message or "").strip().splitlines()[0] if (message or "").strip() else ""
    text = _UUID.sub("<id>", text)
    text = _PATH.sub("<path>", text)
    text = _HEXID.sub("<id>", text)
    text = _QUOTED.sub("<q>", text)
    text = _NUM.sub("<n>", text)
    return " ".join(text.split())[:200]


def fingerprint(exc_class: str, message: str) -> str:
    return hashlib.sha1(f"{exc_class}|{normalize(message)}".encode()).hexdigest()[:16]


def component(logger_name: str) -> str:
    """'personal_claude_assistant.calendar_g.client' → 'calendar_g'; 'assistant' → 'main'."""
    name = logger_name or "root"
    if name in ("assistant", "__main__", f"{PKG}.main"):
        return "main"
    if name.startswith(PKG + "."):
        name = name[len(PKG) + 1 :]
    return name.split(".")[0]


def _clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: n - 1] + "…"


def _now() -> datetime:
    return datetime.now().astimezone()


# --- store ------------------------------------------------------------------------------------


class ErrorStore:
    """`errors` table in state.db: one row per fingerprint (count, first/last seen, last traceback)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS errors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 1,
                component TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
                message TEXT NOT NULL, last_traceback TEXT NOT NULL DEFAULT '')"""
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS errors_last_seen ON errors(last_seen)")
        self._db.commit()

    def record(
        self, comp: str, fp: str, message: str, tb: str = "", now: datetime | None = None
    ) -> tuple[ErrorGroup, datetime | None]:
        """Inserts or bumps a group. Returns it and the previous last_seen (None if the group is new)."""
        ts = (now or _now()).isoformat(timespec="seconds")
        message = _clip(redact(message), MAX_MESSAGE)
        tb = redact(tb)[-MAX_TRACEBACK:]
        with self._lock:
            row = self._db.execute("SELECT last_seen FROM errors WHERE fingerprint = ?", (fp,)).fetchone()
            if row is None:
                self._db.execute(
                    "INSERT INTO errors (first_seen, last_seen, count, component, fingerprint, message, "
                    "last_traceback) VALUES (?, ?, 1, ?, ?, ?, ?)",
                    (ts, ts, comp, fp, message, tb),
                )
            else:
                self._db.execute(
                    "UPDATE errors SET last_seen = ?, count = count + 1, message = ?, "
                    "last_traceback = CASE WHEN ? != '' THEN ? ELSE last_traceback END WHERE fingerprint = ?",
                    (ts, message, tb, tb, fp),
                )
            self._db.commit()
            got = self._db.execute(f"SELECT {_COLS} FROM errors WHERE fingerprint = ?", (fp,)).fetchone()
        prev = datetime.fromisoformat(row[0]) if row else None
        return ErrorGroup(*got), prev

    def get(self, error_id: int) -> ErrorGroup | None:
        with self._lock:
            r = self._db.execute(f"SELECT {_COLS} FROM errors WHERE id = ?", (error_id,)).fetchone()
        return ErrorGroup(*r) if r else None

    def since(self, since: datetime, limit: int = 50) -> list[ErrorGroup]:
        """Groups seen since `since`, most frequent first."""
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_COLS} FROM errors WHERE last_seen >= ? "
                "ORDER BY count DESC, last_seen DESC LIMIT ?",
                (since.astimezone().isoformat(timespec="seconds"), limit),
            ).fetchall()
        return [ErrorGroup(*r) for r in rows]

    def top(self, limit: int = 10) -> list[ErrorGroup]:
        with self._lock:
            rows = self._db.execute(
                f"SELECT {_COLS} FROM errors ORDER BY count DESC, last_seen DESC LIMIT ?", (limit,)
            ).fetchall()
        return [ErrorGroup(*r) for r in rows]

    def close(self) -> None:
        self._db.close()


# --- notifications ----------------------------------------------------------------------------


def note_text(g: ErrorGroup, muted: int = 0) -> str:
    """One short plain-language line for the main channel."""
    short = _clip(" ".join(hide_personal(g.message).split()), 140)
    extra = f" · {muted} more muted" if muted else ""
    return f"⚠️ {g.component}: {short} (×{g.count}) · error #{g.id}{extra}"


class RateLimit:
    """At most `per_hour` events in any sliding hour."""

    def __init__(self, per_hour: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_hour = per_hour
        self.clock = clock
        self._sent: deque[float] = deque()

    def allow(self) -> bool:
        now = self.clock()
        while self._sent and now - self._sent[0] >= 3600:
            self._sent.popleft()
        if len(self._sent) >= self.per_hour:
            return False
        self._sent.append(now)
        return True


class ErrorTracker(logging.Handler):
    """ERROR+ handler: groups records in `store`; announces new (or long-quiet) groups via `send`.

    `send` is async and runs on the loop passed to `start()`; `emit` may be called from any thread."""

    def __init__(
        self,
        store: ErrorStore,
        send: Callable[[str], Awaitable[None]] | None = None,
        per_hour: int = 5,
        requiet: timedelta = timedelta(hours=24),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(level=logging.ERROR)
        self.store = store
        self.send = send
        self.requiet = requiet
        self.limit = RateLimit(per_hour, clock)
        self.muted = 0
        self.loop: asyncio.AbstractEventLoop | None = None
        self.tasks: set[asyncio.Task] = set()
        self._local = threading.local()
        self.investigate: Callable[[int], Awaitable[None]] | None = None
        """Set by the app (debugger): adds an "Investigate" button to each note (arg: error id)."""
        self.send_actions: (
            Callable[[str, dict[str, Callable[[], Awaitable[None]]]], Awaitable[None]] | None
        ) = None
        """Posts a note with buttons (label -> callback); used together with `investigate`."""

    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.loop = loop or asyncio.get_running_loop()

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self._local, "busy", False):  # an error raised while recording one: drop it
            return
        self._local.busy = True
        try:
            self._handle(record)
        except Exception:
            pass  # never log from here (would recurse)
        finally:
            self._local.busy = False

    def _handle(self, record: logging.LogRecord) -> None:
        exc = record.exc_info[1] if record.exc_info else None
        cls = type(exc).__name__ if exc is not None else ""
        raw = record.getMessage()
        fp = fingerprint(cls, raw)
        message = f"{raw} | {cls}: {exc}" if exc is not None else raw
        tb = record.exc_text or (
            "".join(traceback.format_exception(*record.exc_info)) if record.exc_info and exc else ""
        )
        group, prev = self.store.record(component(record.name), fp, message, tb)
        if _NOTIFYING.get() or record.name == __name__:
            return  # errors while notifying are recorded, never announced
        if prev is not None and _now() - prev < self.requiet:
            return  # known and recent: mute the repeat
        self._schedule(group)

    def _schedule(self, group: ErrorGroup) -> None:
        if self.send is None or self.loop is None or self.loop.is_closed():
            return
        if not self.limit.allow():
            self.muted += 1
            return
        muted, self.muted = self.muted, 0
        text = note_text(group, muted)

        def create() -> None:
            task = self.loop.create_task(self._notify(text, group.id))  # type: ignore[union-attr]
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            create()
        else:
            self.loop.call_soon_threadsafe(create)

    def note_actions(self, error_id: int) -> dict[str, Callable[[], Awaitable[None]]]:
        """Buttons for an error note: "Investigate" when a debugger is wired."""
        inv = self.investigate
        if inv is None or self.send_actions is None:
            return {}
        return {"Investigate": lambda: inv(error_id)}

    async def _notify(self, text: str, error_id: int | None = None) -> None:
        _NOTIFYING.set(True)  # task-local copy of the context
        assert self.send is not None
        try:
            actions = self.note_actions(error_id) if error_id is not None else {}
            if actions and self.send_actions is not None:
                await self.send_actions(text, actions)
            else:
                await self.send(text)
        except Exception:
            log.warning("could not post error note", exc_info=True)
