"""Deterministic deadline reminders for todos (no model calls)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

from ..config import RemindersConfig
from ..core.interfaces import LIST_COLLAPSED_AFTER, Card, CardRow
from ..todos.store import AUTOMATION_SOURCES, Todo, TodoStore, parse_due

log = logging.getLogger(__name__)

SentKey = tuple[str, str]
KEEP_DAYS = 30
"""How long the store remembers what was sent."""


@dataclass(frozen=True)
class Reminder:
    todo_id: int
    kind: str  # "lead" | "at" | "remind" | "due_today" | "overdue"
    text: str
    key: SentKey
    rings: bool = False
    """The user set it for a certain time: it is delivered during quiet hours too."""


def _morning(cfg: RemindersConfig) -> time:
    h, m = cfg.morning_time.split(":")
    return time(int(h), int(m))


def short_notice(todo: Todo, due: datetime, lead: timedelta) -> bool:
    """A timed todo created inside its own lead window ("remind me in 20 minutes"): it is announced once at
    its due time instead of right away (lead) and never listed as overdue."""
    try:
        created = datetime.fromisoformat(todo.created_at)
    except (TypeError, ValueError):
        return False
    if created.tzinfo is not None:
        created = created.astimezone().replace(tzinfo=None)  # stored in UTC; due is naive local time
    return due - lead < created <= due


def due_reminders(
    todos: Iterable[Todo],
    now: datetime,
    cfg: RemindersConfig,
    already_sent: set[SentKey],
) -> list[Reminder]:
    after_morning = now.time() >= _morning(cfg)
    today = now.date().isoformat()
    lead = timedelta(minutes=cfg.timed_lead_minutes)
    out: list[Reminder] = []
    for t in todos:
        own = t.source not in AUTOMATION_SOURCES  # a time that an automation took from a mail does not ring
        if t.status == "open" and t.remind_at:  # explicit "remind me at": once, even after a restart
            at = parse_due(t.remind_at)
            key = ("remind", f"{t.id}|{t.remind_at}")
            if at <= now < at + timedelta(days=1) and key not in already_sent:
                out.append(Reminder(t.id, "remind", f"⏰ {t.text} (#{t.id})", key, rings=True))
        if t.status != "open" or not t.due:
            continue
        due = parse_due(t.due)
        timed = " " in t.due
        if timed:
            if short_notice(t, due, lead):
                key = ("at", f"{t.id}|{t.due}")
                # up to KEEP_DAYS: the "sent" mark is gone after that, and the note must not come back
                if due <= now < due + timedelta(days=KEEP_DAYS) and key not in already_sent:
                    text = f"⏰ {t.text} (#{t.id}, {due:%H:%M})"
                    out.append(Reminder(t.id, "at", text, key, rings=own))
                continue
            if due - lead <= now < due:
                key = ("lead", f"{t.id}|{t.due}")
                if key not in already_sent:
                    mins = max(1, round((due - now).total_seconds() / 60))
                    text = f"⏰ In {mins} min: {t.text} (#{t.id}, due {due:%H:%M})"
                    out.append(Reminder(t.id, "lead", text, key, rings=own))
                continue
            overdue = due <= now
        else:
            if due.date().isoformat() == today:
                key = ("today", f"{t.id}|{today}")
                if after_morning and key not in already_sent:
                    out.append(Reminder(t.id, "due_today", f"• {t.text} (#{t.id})", key))
                continue
            overdue = due.date() < now.date()
        if overdue and after_morning:
            key = ("overdue", f"{t.id}|{today}")
            if key not in already_sent:
                out.append(Reminder(t.id, "overdue", f"• {t.text} (#{t.id}, due {t.due})", key))
    return out


def morning_card(reminders: list[Reminder], todos: list[Todo]) -> Card | None:
    """The morning reminders as a compact list card (grouped Today/Overdue, Done = the todo)."""
    by_id = {t.id: t for t in todos}
    rows = [
        CardRow(
            f"#{r.todo_id} {by_id[r.todo_id].text}" if r.todo_id in by_id else r.text,
            group=title,
            action=f"todo.done:{r.todo_id}",
        )
        for kind, title in (("due_today", "Today"), ("overdue", "Overdue"))
        for r in reminders
        if r.kind == kind
    ]
    if not rows:
        return None
    return Card(title="Reminders", kind="list", rows=rows, collapsed_after=LIST_COLLAPSED_AFTER)


def format_morning(reminders: list[Reminder]) -> str:
    parts: list[str] = []
    for kind, title in (("due_today", "Today"), ("overdue", "Overdue")):
        lines = [r.text for r in reminders if r.kind == kind]
        if lines:
            parts.append(f"**{title}**\n" + "\n".join(lines))
    return "\n".join(parts) + "\nReply /done <id> when finished."


class ReminderStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS reminders_sent (key TEXT PRIMARY KEY, sent_at TEXT NOT NULL)"
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _k(key: SentKey) -> str:
        return f"{key[0]}|{key[1]}"

    def has(self, key: SentKey) -> bool:
        row = self._db.execute("SELECT 1 FROM reminders_sent WHERE key=?", (self._k(key),))
        return row.fetchone() is not None

    def add(self, key: SentKey, now: datetime | None = None) -> None:
        stamp = (now or datetime.now()).isoformat(timespec="seconds")
        self._db.execute(
            "INSERT OR REPLACE INTO reminders_sent (key, sent_at) VALUES (?,?)",
            (self._k(key), stamp),
        )
        self._db.commit()

    def sent_keys(self) -> set[SentKey]:
        rows = self._db.execute("SELECT key FROM reminders_sent").fetchall()
        return {tuple(r[0].split("|", 1)) for r in rows}  # type: ignore[misc]

    def prune(self, now: datetime | None = None, days: int = KEEP_DAYS) -> int:
        cutoff = ((now or datetime.now()) - timedelta(days=days)).isoformat(timespec="seconds")
        cur = self._db.execute("DELETE FROM reminders_sent WHERE sent_at < ?", (cutoff,))
        self._db.commit()
        return cur.rowcount


class ReminderService:
    def __init__(
        self,
        todo_store: TodoStore,
        reminder_store: ReminderStore,
        send: Callable[..., Awaitable[None]],
        cfg: RemindersConfig,
        notifier: Any | None = None,
        cards: bool = False,
        ring: Callable[..., Awaitable[None]] | None = None,
    ) -> None:
        self.ring = ring or send
        """Sender for reminders that ring during quiet hours (`Reminder.rings`); default: `send`."""
        self.cards = cards
        """The sender takes ``card=`` (the app channel): the morning reminders go out as a list card."""
        self.notifier = notifier
        self.todos = todo_store
        self.store = reminder_store
        self.send = send
        self.cfg = cfg

    async def _deliver(
        self, text: str, items: list[Reminder], now: datetime, card: Card | None = None
    ) -> None:
        try:
            if card is not None and self.cards:
                await self.send(text, card=card)  # type: ignore[call-arg]
            else:
                await (self.ring if all(r.rings for r in items) else self.send)(text)
        except Exception:
            log.exception("Reminder send failed; will retry on the next tick")
            return
        for r in items:
            self.store.add(r.key, now)
        if self.notifier is not None:
            await self.notifier.notify("reminder", "Reminder", text)

    async def tick(self, now: datetime) -> None:
        sent = self.store.sent_keys()
        due = due_reminders(self.todos.list("open"), now, self.cfg, sent)
        for r in (r for r in due if r.kind in ("lead", "at", "remind")):
            await self._deliver(r.text, [r], now)
        morning = [r for r in due if r.kind not in ("lead", "at", "remind")]
        if morning:
            card = morning_card(morning, self.todos.list("open"))
            await self._deliver(format_morning(morning), morning, now, card)
        self.store.prune(now)

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await self.tick(datetime.now())
            except Exception:
                log.exception("Reminder tick failed")
            try:
                await asyncio.wait_for(stop_event.wait(), self.cfg.check_interval_seconds)
            except TimeoutError:
                pass
