"""Messages between Jarvis instances: send (now or timed), deliver as a card with quick-reply buttons,
delivery/read receipts for the sender as quiet lines.

Each member instance runs `run()`: every `poll_seconds` it posts its due incoming messages (via `post`, the
proactive notify path) and the receipt lines for messages it sent. A message counts as read when a quick
reply button is pressed or the recipient writes their next chat message after delivery (`seen`).

A ``todo`` message is not shown as a card: the recipient's poller adds it to its own todo store (marked
"(from <person>)"), posts one quiet line, and the sender gets "✓ on <person>'s todo list".

A ``system`` message is a user instance's system notice (core/notify.py audience "system") for the admin
instance: shown there as "<person>'s Jarvis: <text>" with Restart / Details buttons, no receipts."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING, Any

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card, CardButton
from ..todos.store import MAX_TEXT as TODO_MAX_TEXT
from ..todos.store import TodoRejected, parse_due
from .store import Message, MessageStore, now_iso

if TYPE_CHECKING:
    from ..todos.store import TodoStore

log = logging.getLogger(__name__)

QUICK_REPLIES = ("👍", "Got it")
ASK_REPLIES = ("Yes", "Something else", "Not home")
DATE_REPLIES = ("Yes", "Other day", "No")
"""Answers to a date-night ask (kind ``date``, from the us date planner)."""
"""The answer buttons of an ``ask`` message (one tap on the recipient's side)."""
SNIPPET = 40

Post = Callable[..., Awaitable[list[str]]]
"""``post(text, actions, *, card=, importance=, once=)`` -> posted ids (core/notify ``Notify.send``)."""


def snippet(text: str, n: int = SNIPPET) -> str:
    one = " ".join(text.split())
    return one if len(one) <= n else one[: n - 1] + "…"


class MessageService:
    def __init__(
        self,
        store: MessageStore,
        me: str,
        members: dict[str, str],
        post: Post | None = None,
        poll_seconds: float = 5.0,
        tz: tzinfo | None = None,
        todos: TodoStore | None = None,
        admin: str = "",
    ) -> None:
        self.admin = admin
        """The admin instance (gets this instance's system notices when this one is a user)."""
        self.restart: Callable[[str], Awaitable[str]] | None = None
        """Admin side: restart an instance by name (``jarvis-instances restart``) -> status line."""
        self.details: Callable[[str], Awaitable[str]] | None = None
        """Admin side: counts-only status of an instance by name (the ops summary) -> text."""
        self.store = store
        self.me = me
        self.members = dict(members)
        """Member instance name -> person display name (this instance included)."""
        self.post = post
        self.poll_seconds = poll_seconds
        self.tz = tz
        self.todos = todos
        """This instance's own todo store: incoming ``todo`` messages are added here."""
        self.held: Callable[[str, str | None], bool] | None = None
        """(kind, tier) -> the notice gate would hold such a post now (quiet hours, driving): the message
        stays queued and is delivered as its real card afterwards."""

        async def quick(p: dict[str, Any]) -> None:  # durable quick-reply buttons (core/actions.py)
            try:
                await self.quick_reply(int(p["mid"]), str(p["text"]))
            except Exception:
                log.exception("messages: quick reply failed")

        register_action("messages.quick_reply", quick)

    def close(self) -> None:
        self.store.close()

    # ---- people ------------------------------------------------------------------------------

    def person(self, name: str) -> str:
        return self.members.get(name) or name.capitalize()

    @property
    def others(self) -> dict[str, str]:
        return {n: p for n, p in self.members.items() if n != self.me}

    def others_text(self) -> str:
        return ", ".join(f"{p} ({n})" for n, p in self.others.items()) or "nobody"

    def latest(self) -> dict[str, Any]:
        """{message: {id, person, text, at, unread}|null, sent: {person, text, at} | null, to: [person]}: the
        last message received by this instance, the last one it sent, and who it can write to."""
        sent = next(
            (m for m in self.store.recent(self.me, 20) if m.from_instance == self.me and m.kind != "system"),
            None,
        )
        extra: dict[str, Any] = {
            "sent": None
            if sent is None
            else {
                "person": self.person(sent.to_instance),
                "text": snippet(sent.text, 120),
                "at": sent.created,
            },
            "to": list(self.others.values()),
        }
        m = self.store.latest_received(self.me)
        if m is None:
            return {"message": None, **extra}
        return {
            **extra,
            "message": {
                "id": m.id,
                "person": self.person(m.from_instance),
                "text": snippet(m.text, 120),
                "at": m.delivered_at or m.created,
                "unread": m.read_at is None,
            },
        }

    def resolve(self, who: str) -> str:
        """Another member's instance name for `who` (instance or person name, case-insensitive)."""
        key = who.strip().lstrip("@").casefold()
        for name, person in self.others.items():
            if key in (name.casefold(), person.casefold()):
                return name
        if key in (self.me.casefold(), self.person(self.me).casefold()):
            raise LookupError("that's this Jarvis; name someone else")
        raise LookupError(f"unknown recipient {who!r} (members: {self.others_text()})")

    # ---- sending -----------------------------------------------------------------------------

    def _now(self) -> datetime:
        return datetime.now(self.tz).astimezone(self.tz)

    def parse_at(self, at: str, now: datetime | None = None) -> datetime:
        """ISO local date-time (or ``HH:MM`` = next occurrence) -> aware datetime."""
        now = now or self._now()
        s = at.strip()
        try:
            if len(s) <= 5 and ":" in s:
                t = time.fromisoformat(s.zfill(5))
                when = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                return when if when > now else when + timedelta(days=1)
            when = datetime.fromisoformat(s)
        except ValueError as e:
            raise ValueError(f"bad time {at!r}; use ISO local time like 2026-01-31T18:00") from e
        return when if when.tzinfo else when.replace(tzinfo=now.tzinfo)

    def send(
        self, to: str | None, text: str, at: str | None = None, reply_to: int | None = None
    ) -> tuple[Message, str]:
        """Store a message; returns it and the confirmation line for the sender."""
        original = None
        if reply_to is not None:
            original = self.store.get(int(reply_to))
            if original is None or self.me not in (original.from_instance, original.to_instance):
                raise LookupError(f"no message #{reply_to} of this Jarvis")
        if to:
            name = self.resolve(to)
        elif original is not None:
            name = original.to_instance if original.from_instance == self.me else original.from_instance
        else:
            raise ValueError("say who the message is for")
        when = self.parse_at(at) if at else None
        if when is not None and when <= self._now():
            when = None  # in the past: deliver now
        msg = self.store.add(self.me, name, text, when, original.id if original else None)
        if original is not None and original.to_instance == self.me:
            self.store.mark_read(original.id)
        who = self.person(name)
        if when is None:
            return msg, f"Sent to {who}."
        return msg, f"Scheduled for {who} at {when.astimezone(self.tz).strftime('%a %d.%m. %H:%M')}."

    def add_todo_for(self, to: str, text: str, due: str | None = None) -> tuple[Message, str]:
        """Queue a todo for another member's list; their poller adds it (never their DB directly)."""
        name = self.resolve(to)
        text = " ".join(text.split())
        if not text:
            raise ValueError("empty todo")
        limit = TODO_MAX_TEXT - 40  # room for the "(from <person>)" marker
        if len(text) > limit:
            raise ValueError(f"todo too long (max {limit} characters)")
        due = (due or "").strip() or None
        if due is not None:
            parse_due(due)
        msg = self.store.add(self.me, name, text, kind="todo", due=due)
        return msg, f"Sent to {self.person(name)}'s todo list."

    def ask(self, to: str, text: str) -> Message:
        """Queue a question with the fixed answer buttons (`ASK_REPLIES`); the answer comes back as a reply
        message (`store.replies(id)`)."""
        return self.store.add(self.me, self.resolve(to), " ".join(text.split()), kind="ask")

    def ask_date(self, to: str, text: str) -> Message:
        """A date-night question with Yes / Other day / No buttons (`DATE_REPLIES`)."""
        return self.store.add(self.me, self.resolve(to), " ".join(text.split()), kind="date")

    def _todo_marker(self, m: Message) -> str:
        return f"{m.text} (from {self.person(m.from_instance)})"

    async def _apply_todo(self, m: Message) -> bool:
        if self.todos is None:
            return False  # no todo store here: leave it pending
        try:
            try:
                self.todos.add(self._todo_marker(m), due=m.due, source="message")
            except TodoRejected:
                raise
            except ValueError:
                log.warning("messages: bad todo #%s, adding without due date", m.id)
                self.todos.add(self._todo_marker(m), source="message")
        except TodoRejected as e:  # not a to-do (an idea, an error, a test step): say so, do not retry
            self.store.mark_delivered(m.id)
            self.store.mark_read(m.id)
            await self._note(f"📝 {self.person(m.from_instance)} sent: {m.text}\nNot added to the list: {e}")
            return True
        self.store.mark_delivered(m.id)
        self.store.mark_read(m.id)  # nothing to read: no "read by" line for todos
        due = f" (due {m.due})" if m.due else ""
        await self._note(f"📝 {self.person(m.from_instance)} added: {m.text}{due}")
        return True

    async def send_system(self, text: str) -> bool:
        """Queue a system notice for the admin instance (no receipt lines for the sender)."""
        if not self.admin or self.admin == self.me or self.admin not in self.members:
            return False
        msg = self.store.add(self.me, self.admin, text[:3000], kind="system")
        self.store.note(msg.id, "delivered")
        self.store.note(msg.id, "read")
        return True

    async def quick_reply(self, mid: int, text: str) -> None:
        """A quick-reply button: send `text` back (no receipts for it) and mark the message read."""
        original = self.store.get(mid)
        if original is None or self._replied(mid):
            return  # unknown, or already answered (e.g. from another channel's copy)
        reply, _ = self.send(None, text, reply_to=mid)
        self.store.note(reply.id, "delivered")
        self.store.note(reply.id, "read")

    def _replied(self, mid: int) -> bool:
        return any(m.reply_to == mid and m.from_instance == self.me for m in self.store.recent(self.me, 50))

    # ---- receiving ---------------------------------------------------------------------------

    def _is_ack(self, m: Message) -> bool:
        return m.reply_to is not None and (
            m.text in QUICK_REPLIES or m.text in ASK_REPLIES or m.text in DATE_REPLIES
        )

    def _replies_for(self, m: Message) -> tuple[str, ...]:
        return {"ask": ASK_REPLIES, "date": DATE_REPLIES}.get(m.kind, QUICK_REPLIES)

    def card(self, m: Message) -> tuple[str, Card]:
        who = self.person(m.from_instance)
        footer = ""
        if m.reply_to is not None and (orig := self.store.get(m.reply_to)) is not None:
            # quote only a message this instance sent or received: a reply may be addressed to a
            # third member, who must not read what two others wrote to each other
            if self.me in (orig.from_instance, orig.to_instance):
                footer = f"↩ {snippet(orig.text)}"
        buttons = [] if self._is_ack(m) else [CardButton(q) for q in self._replies_for(m)]
        card = Card(title=f"💬 From {who}", subtitle=m.text, buttons=buttons, footer=footer)
        return f"💬 From {who}: {m.text}", card

    async def _deliver(self, m: Message) -> bool:
        if self.post is None:
            return False
        text, card = self.card(m)
        actions: dict[str, Any] = {}
        if card.buttons:
            actions = durable_choices(
                {q: ("messages.quick_reply", {"mid": m.id, "text": q}) for q in self._replies_for(m)}
            )
        ids = await self.post(
            text, actions or None, card=card, importance="normal", once=True, kind="conversation", open="chat"
        )
        if not ids:
            return False
        self.store.mark_delivered(m.id)
        if self._is_ack(m):
            self.store.mark_read(m.id)
        return True

    def system_card(self, m: Message) -> tuple[str, Card]:
        head, _, rest = m.text.strip().partition("\n")
        head = head.removeprefix("⚠️").strip()
        title = f"{self.person(m.from_instance)}'s Jarvis: {head}"
        buttons = [CardButton(b) for b, fn in (("Restart", self.restart), ("Details", self.details)) if fn]
        card = Card(
            title=title, subtitle=rest.strip(), buttons=buttons, accent="attention", footer=m.from_instance
        )
        return title + (f"\n{rest.strip()}" if rest.strip() else ""), card

    async def _deliver_system(self, m: Message) -> bool:
        if self.post is None:
            return False
        text, card = self.system_card(m)
        actions: dict[str, Callable[[], Awaitable[None]]] = {}
        for label, fn in (("Restart", self.restart), ("Details", self.details)):
            if fn is None:
                continue

            async def act(fn: Callable[[str], Awaitable[str]] = fn, name: str = m.from_instance) -> None:
                try:
                    reply = await fn(name)
                except Exception as e:
                    reply = f"{name}: failed ({e})"
                await self._note(reply)

            actions[label] = act
        ids = await self.post(
            text, actions or None, card=card, importance="alert", once=True, kind="report", tier="for_you",
            open="chat",
        )  # fmt: skip
        if not ids:
            return False
        self.store.mark_delivered(m.id)
        self.store.mark_read(m.id)
        return True

    async def _note(self, text: str) -> None:
        if self.post is not None:
            card = Card(title=text, accent="ok", kind="quiet")
            await self.post(text, None, card=card, importance="low", once=False, kind="nudge", open="chat")

    async def poll_once(self, now: str | None = None) -> None:
        for m in self.store.due(self.me, now or now_iso()):
            if m.kind == "todo":
                await self._apply_todo(m)
                continue
            if self.held is not None and self.held(
                *(("report", "for_you") if m.kind == "system" else ("conversation", None))
            ):
                continue
            if m.kind == "system":
                if not await self._deliver_system(m):
                    break
                continue
            if not await self._deliver(m):
                break  # no channel right now: retry on the next poll
        delivered, read = self.store.receipts(self.me)
        for m in delivered:
            self.store.note(m.id, "delivered")
            if m.kind == "todo":
                await self._note(f"✓ on {self.person(m.to_instance)}'s todo list · {snippet(m.text)}")
            else:
                await self._note(f"✓ delivered to {self.person(m.to_instance)} · {snippet(m.text)}")
        for m in read:
            self.store.note(m.id, "read")
            if m.kind == "todo":
                continue
            await self._note(f"👁 read by {self.person(m.to_instance)} · {snippet(m.text)}")

    async def seen(self, _msg: Any = None) -> None:
        """The user wrote to this Jarvis: everything delivered so far counts as read."""
        for m in self.store.unread(self.me):
            self.store.mark_read(m.id)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.poll_once()
            except Exception:
                log.exception("messages: poll failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.poll_seconds)
            except TimeoutError:
                pass

    # ---- listings ----------------------------------------------------------------------------

    def recent_text(self, limit: int = 10) -> str:
        rows = self.store.recent(self.me, limit)
        if not rows:
            return "No messages yet."
        out = []
        for m in rows:
            if m.kind == "system":
                continue  # system notices are not conversation
            if m.from_instance == self.me:
                state = "read" if m.read_at else "delivered" if m.delivered_at else "pending"
                head = f"#{m.id} to {self.person(m.to_instance)} ({state})"
            else:
                head = f"#{m.id} from {self.person(m.from_instance)}"
            re_ = f" ↩#{m.reply_to}" if m.reply_to else ""
            todo = " [todo]" if m.kind == "todo" else ""
            out.append(f"{head}{re_}{todo}: {m.text}")
        return "\n".join(out) or "No messages yet."
