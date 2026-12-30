"""Proactive messages (briefing, reminders, alerts, job results): where they go.

`notify.target` names one channel or "both" (every usable one). `resolve_targets` turns it into
(channel, chat) pairs; `FanoutChannel` posts to all current targets behind one channel name
(``notify``, chat ``main``), so services that keep a (channel name, chat id) — jobs, routines, tool
buttons — work with any target. Targets are resolved on every post: pairing the app later takes effect
without a restart, and an unusable channel falls back to the next one.

Audience: a notice is for the ``user`` (default) or the ``system`` (errors, doctor system checks, the
security check, connectivity, backups, the self-check). On the admin instance both are delivered here; on a
user instance system notices go to the admin (`Notify.system_sink`, the shared messages db) and the user
sees only an optional plain `user_text`."""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .interfaces import (
    Card,
    Channel,
    Importance,
    MessageHandler,
    Notice,
    OutgoingMessage,
    send_with_actions,
    takes_kwarg,
)
from .notice import importance_of, make_notice

log = logging.getLogger(__name__)

APP = "app"
FANOUT = "notify"
MAIN = "main"
BOTH = "both"
USER_AUDIENCE, SYSTEM_AUDIENCE = "user", "system"
_REMEMBER = 2000
"""Posted message ids kept for edits (progress lines, item cards)."""
READY_GRACE = 10.0
"""How long a notice waits for a second channel that is not connected (seconds)."""


NOTICE_RETRY = 300.0
"""Pause (seconds) before a pending notice that reached no channel is tried again."""


class NotDelivered(RuntimeError):
    """A post that must arrive reached none of its channels."""


@dataclass(frozen=True)
class Target:
    channel: str
    chat_id: str


def resolve_targets(target: str, chats: Mapping[str, str | None]) -> list[Target]:
    """`chats`: channel name -> chat for proactive posts, for channels usable now (None/"" = not usable),
    in fallback order. `target` "both" gives all of them; a channel name gives that one, else the first."""
    usable = [Target(name, str(chat)) for name, chat in chats.items() if chat]
    if target == BOTH:
        return usable
    return [t for t in usable if t.channel == target] or usable[:1]


_Posted = tuple[str, str, str]
"""(channel name, chat id, message id) of one copy of a message."""


class FanoutChannel:
    """A Channel that posts to every current target. Chat ids: ``main`` (each target's chat) or
    ``#<name>`` (a named sub-channel where a target has one, see `find_text_channel`; else its chat).
    Returned message ids are the targets' own; editing one edits its copies in the other targets.
    One-shot buttons answered in one target run once and close where the channel can (`close_actions`)."""

    name = FANOUT

    def __init__(self, channels: Mapping[str, Channel], targets: Callable[[], list[Target]]) -> None:
        self.channels = channels
        self.targets = targets
        self._stopped = asyncio.Event()
        self._subs: dict[tuple[str, str], str] = {}
        self._copies: OrderedDict[str, list[_Posted]] = OrderedDict()

    # ---- helpers -----------------------------------------------------------------------------

    def _live(self) -> list[tuple[Target, Any]]:
        return [
            (t, ch)
            for t in self.targets()
            if t.channel != FANOUT and (ch := self.channels.get(t.channel)) is not None
        ]

    def _chat(self, t: Target, chat_id: str) -> str:
        if chat_id.startswith("#"):
            return self._subs.get((t.channel, chat_id), t.chat_id)
        return t.chat_id

    def _remember(self, posted: list[tuple[str, str, list[str]]]) -> list[str]:
        """Link each copy's ids to the last id of every copy (the one edits target); returns all ids."""
        lasts = [(name, chat, ids[-1]) for name, chat, ids in posted if ids]
        out: list[str] = []
        for name, chat, ids in posted:
            for mid in ids:
                self._copies[mid] = lasts if mid == ids[-1] else [(name, chat, mid)]
                self._copies.move_to_end(mid)
                out.append(mid)
        while len(self._copies) > _REMEMBER:
            self._copies.popitem(last=False)
        return out

    def _copies_of(self, message_id: str) -> list[tuple[Any, str, str]]:
        return [
            (ch, chat, mid)
            for name, chat, mid in self._copies.get(message_id, [])
            if (ch := self.channels.get(name)) is not None
        ]

    def _owner(self, message_id: str | None) -> str | None:
        copies = self._copies.get(message_id or "")
        return copies[0][0] if copies and len(copies) == 1 else None

    # ---- Channel protocol --------------------------------------------------------------------

    @property
    def message_limit(self) -> int:
        limits = [getattr(ch, "message_limit", 2000) for _, ch in self._live()]
        return min(limits) if limits else 2000

    async def start(self, on_message: MessageHandler) -> None:
        self._stopped.clear()
        await self._stopped.wait()  # sends only; the real channels deliver incoming messages

    async def stop(self) -> None:
        self._stopped.set()

    async def wait_ready(self) -> None:
        """Until a target can take a post. The others get `READY_GRACE` to connect: one channel that is
        down must not hold back a notice the other one can deliver."""
        live = self._live()
        waits = [asyncio.ensure_future(w()) for _, ch in live if (w := getattr(ch, "wait_ready", None))]
        if not waits:
            return
        try:
            if len(waits) == len(live):  # none is always ready (like the app): wait for the first one
                await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            await asyncio.wait(waits, timeout=READY_GRACE)
            for w in waits:
                if w.done() and len(live) == 1:
                    w.result()  # the only channel: its error is the caller's
        finally:
            for w in waits:
                w.cancel()

    def session_key(self, chat_id: str) -> str:
        """The first target's conversation (job results relayed here continue that chat's session)."""
        live = self._live()
        if not live:
            return f"{FANOUT}:{chat_id}"
        t, ch = live[0]
        own = getattr(ch, "session_key", None)
        chat = self._chat(t, chat_id)
        return own(chat) if callable(own) else f"{t.channel}:{chat}"

    async def find_text_channel(self, chat_id: str, name: str) -> str | None:
        """``#<name>`` when some target has a sub-channel of that name (others use their chat)."""
        found = False
        for t, ch in self._live():
            find = getattr(ch, "find_text_channel", None)
            if find is None:
                continue
            try:
                sub = await find(t.chat_id, name)
            except Exception:
                log.exception("notify: looking up #%s on %s failed", name, t.channel)
                continue
            if sub:
                self._subs[(t.channel, f"#{name}")] = sub
                found = True
        return f"#{name}" if found else None

    def _silent_for(self, live: list[tuple[Target, Any]], channel: str) -> bool:
        """The app got the notification: every other target gets a silent copy (no ping)."""
        return channel != APP and any(t.channel == APP for t, _ in live)

    def _copy_notice(self, notice: Notice | None, silent: bool) -> Notice | None:
        if not silent:
            return notice
        return replace(notice, silent=True) if notice is not None else Notice(silent=True)

    async def send(self, msg: OutgoingMessage) -> list[str]:
        posted = []
        owner = self._owner(msg.reply_to)
        live = self._live()
        for t, ch in live:
            if msg.notice is not None and msg.notice.live and t.channel != APP:
                continue  # live leave-by updates are for the app only
            chat = self._chat(t, msg.chat_id)
            reply_to = msg.reply_to if owner == t.channel else None
            notice = self._copy_notice(msg.notice, self._silent_for(live, t.channel))
            try:
                ids = await ch.send(replace(msg, chat_id=chat, reply_to=reply_to, notice=notice)) or []
            except Exception:
                log.exception("notify: posting to %s failed", t.channel)
                continue
            posted.append((t.channel, chat, list(ids)))
        return self._remember(posted)

    async def progress(
        self, chat_id: str, job_id: str, agent: str, state: str, elapsed: int = 0, done: bool = False
    ) -> None:
        """A job's progress entry on the targets that show one (the app); others show nothing."""
        for t, ch in self._live():
            fn = getattr(ch, "progress", None)
            if fn is None:
                continue
            try:
                await fn(self._chat(t, chat_id), job_id, agent, state, elapsed, done)
            except Exception:
                log.exception("notify: progress on %s failed", t.channel)

    @asynccontextmanager
    async def typing(self, chat_id: str) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for t, ch in self._live():
                await stack.enter_async_context(ch.typing(self._chat(t, chat_id)))
            yield

    async def edit(self, chat_id: str, message_id: str, text: str) -> bool:
        ok = False
        for ch, chat, mid in self._copies_of(message_id):
            edit = getattr(ch, "edit", None)
            if edit is not None:
                try:
                    ok = bool(await edit(chat, mid, text)) or ok
                except Exception:
                    log.exception("notify: edit on %s failed", ch.name)
        return ok

    async def edit_card(self, chat_id: str, message_id: str, card: Card) -> bool:
        ok = False
        for ch, chat, mid in self._copies_of(message_id):
            try:
                if (edit_card := getattr(ch, "edit_card", None)) is not None:
                    ok = bool(await edit_card(chat, mid, card)) or ok
                elif (edit := getattr(ch, "edit", None)) is not None:
                    ok = bool(await edit(chat, mid, f"{card.title}\n{card.subtitle}".strip())) or ok
            except Exception:
                log.exception("notify: card edit on %s failed", ch.name)
        return ok

    async def close_actions(self, chat_id: str, message_id: str) -> None:
        """Close a message's buttons in every copy whose channel can (e.g. a re-posted prompt's old card)."""
        await self._close([(name, chat, [mid]) for name, chat, mid in self._copies.get(message_id, [])])

    async def delete_message(self, chat_id: str, message_id: str) -> None:
        for ch, chat, mid in self._copies_of(message_id):
            delete = getattr(ch, "delete_message", None)
            if delete is not None:
                await delete(chat, mid)

    async def ask_buttons(
        self,
        chat_id: str,
        text: str,
        options: list[str],
        on_choice: Callable[[str], Awaitable[None]],
        timeout: float = 600,
    ) -> None:
        await self._post_actions(chat_id, text, options, on_choice, timeout, once=True, ask=True)

    async def send_actions(
        self,
        chat_id: str,
        text: str,
        actions: list[str],
        on_action: Callable[[str], Awaitable[None]],
        timeout: float = 86400,
        once: bool = False,
        reply_to: str | None = None,
        card: Card | None = None,
        files: list[Path] | None = None,
        importance: Importance | None = None,
        notice: Notice | None = None,
        durable: dict[str, str] | None = None,
    ) -> list[str]:
        return await self._post_actions(
            chat_id, text, actions, on_action, timeout, once, False, reply_to, card, files, importance,
            notice, durable,
        )  # fmt: skip

    async def _post_actions(
        self,
        chat_id: str,
        text: str,
        actions: list[str],
        on_action: Callable[[str], Awaitable[None]],
        timeout: float,
        once: bool,
        ask: bool = False,
        reply_to: str | None = None,
        card: Card | None = None,
        files: list[Path] | None = None,
        importance: Importance | None = None,
        notice: Notice | None = None,
        durable: dict[str, str] | None = None,
    ) -> list[str]:
        posted: list[tuple[str, str, list[str]]] = []
        answered = False

        async def handler(label: str) -> None:
            nonlocal answered
            if once:
                if answered:
                    return
                answered = True
                await self._close(posted)
            await on_action(label)

        owner = self._owner(reply_to)
        live = self._live()
        for t, ch in live:
            chat = self._chat(t, chat_id)
            try:
                if ask and getattr(ch, "close_actions", None) is None:
                    await ch.ask_buttons(chat, text, actions, handler, timeout=timeout)
                    continue
                extra: dict[str, Any] = {"card": card} if card is not None else {}
                if files:
                    extra["files"] = list(files)
                if importance is not None and takes_kwarg(ch.send_actions, "importance"):
                    extra["importance"] = importance
                n = self._copy_notice(notice, self._silent_for(live, t.channel))
                if n is not None and takes_kwarg(ch.send_actions, "notice"):
                    extra["notice"] = n
                if owner == t.channel:
                    extra["reply_to"] = reply_to
                if durable and takes_kwarg(ch.send_actions, "durable"):
                    extra["durable"] = dict(durable)
                ids = await ch.send_actions(chat, text, actions, handler, timeout=timeout, once=once, **extra)
            except Exception:
                log.exception("notify: posting buttons to %s failed", t.channel)
                continue
            posted.append((t.channel, chat, list(ids or [])))
        return self._remember(posted)

    async def _close(self, posted: list[tuple[str, str, list[str]]]) -> None:
        for name, chat, ids in posted:
            close = getattr(self.channels.get(name), "close_actions", None)
            if close is None or not ids:
                continue
            try:
                await close(chat, ids[-1])
            except Exception:
                log.exception("notify: closing buttons on %s failed", name)


class Notify:
    """Proactive posting for the app wiring. `route()` is the (channel, chat) services keep; `send()`
    posts now to the current targets (with an optional notification `importance`)."""

    def __init__(
        self,
        channels: dict[str, Channel],
        target: str,
        chats: Callable[[], Mapping[str, str | None]],
        direct: frozenset[str] = frozenset(),
    ) -> None:
        self.channels = channels
        self.target = target
        self.chats = chats
        self.direct = direct
        """Channels that, as the only target, are routed directly (their usability never changes)."""
        self.awaits_pairing = False
        """The app is on but no phone is paired yet: services start and post once there is one."""
        self.fanout = FanoutChannel(channels, self.targets)
        self.gate: Any = None
        """core/noticegate.NoticeGate (quiet hours, digests); None = every message goes out at once."""
        self.role = "admin"
        """``user``: system notices are handed to `system_sink` instead of being posted here."""
        self.system_sink: Callable[[str], Awaitable[bool]] | None = None
        """User instance: hands a system notice's text to the admin (True when handed over)."""
        self.counter: Any = None
        """core/notice_count.NoticeCounter: sent/held counts per day, kind and tier (admin Insights)."""

    async def to_admin(self, text: str) -> bool:
        """Hand a system notice to the admin instance; False when there is no way to (logged)."""
        if self.system_sink is None:
            log.info("notify: system notice not routed (no messages share point with the admin)")
            return False
        try:
            return await self.system_sink(text)
        except Exception as e:  # never log.exception here: the error tracker would re-announce it
            log.warning("notify: could not hand a system notice to the admin: %s", e)
            return False

    def targets(self) -> list[Target]:
        chats = {k: v for k, v in self.chats().items() if k in self.channels and k != FANOUT}
        return resolve_targets(self.target, chats)

    def install(self) -> None:
        """Register the fan-out channel (jobs and routines may keep ``notify`` as their channel)."""
        self.channels.setdefault(FANOUT, self.fanout)  # type: ignore[arg-type]

    def route(self) -> tuple[str, str] | None:
        """Where services post: a single `direct` target keeps the real channel (same conversations as
        before); otherwise the fan-out channel, which follows pairing and fallbacks at each post."""
        targets = self.targets()
        if not targets:
            if not self.awaits_pairing:
                return None
            self.install()
            return FANOUT, MAIN
        t = targets[0]
        if self.target == t.channel and t.channel in self.direct:
            return t.channel, t.chat_id
        self.install()
        return FANOUT, MAIN

    async def send(
        self,
        text: str,
        actions: dict[str, Callable[[], Awaitable[None]]] | None = None,
        *,
        card: Card | None = None,
        files: list[Path] | None = None,
        importance: Importance | None = None,
        once: bool = False,
        notice: Notice | None = None,
        kind: str | None = None,
        tier: str | None = None,
        open: str = "",  # noqa: A002
        title: str = "",
        audience: str = USER_AUDIENCE,
        user_text: str = "",
        must_deliver: bool = False,
    ) -> list[str]:
        """Post now to the current targets. `kind` / `tier` / `open` / `title` (or a ready `notice`) say what
        the message is; without them it goes out as before. Quiet hours and digests (`gate`) may take it.
        ``audience="system"`` on a user instance: the text goes to the admin, and only `user_text` (if any)
        is posted here as a plain status line. `must_deliver`: raise `NotDelivered` when every channel
        failed or there is none, so that a caller that remembers "sent" can try again."""
        if audience == SYSTEM_AUDIENCE and self.role == "user":
            await self.to_admin(text)
            if not user_text:
                return []
            text, actions, card, files, once = user_text, None, None, None, False
            notice, importance = make_notice("report", "for_you", open or "chat"), None
        if not self.targets():
            if must_deliver:
                raise NotDelivered("no channel to post to")
            log.warning("notify: no channel to post to")
            return []
        if notice is None:
            notice = make_notice(kind, tier, open, title)
        if importance is None:
            importance = importance_of(notice)
        if self.gate is not None and self.gate.consider(text, notice, card, bool(actions)):
            self._count(notice, "held")
            return []
        await self.fanout.wait_ready()
        self._count(notice, "sent")
        ids = await send_with_actions(
            self.fanout,  # type: ignore[arg-type]
            MAIN,
            text,
            actions,
            card=card,
            files=files,
            importance=importance,
            once=once,
            notice=notice,
        )
        if must_deliver and not ids:
            raise NotDelivered("no channel took the message")
        return ids

    def _count(self, notice: Notice | None, outcome: str) -> None:
        if self.counter is None:
            return
        try:
            self.counter.add(notice.kind if notice else None, notice.tier if notice else None, outcome)
        except Exception as e:  # noqa: BLE001 - a count never blocks a message
            log.warning("notify: count not stored: %s", e)
