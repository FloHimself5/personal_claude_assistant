"""Companion-app channel: messages live in SQLite (`AppLog`) and reach the phone as server-sent events.

The HTTP layer (`app_api/api.py`) calls `incoming` / `click`; the router talks to this like any channel
(send, edit for streaming, delete, typing, buttons, cards, files)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.actions import registry as action_registry
from ..core.interfaces import (
    SAY_PREFIX,
    Attachment,
    Card,
    CardButton,
    IncomingMessage,
    MessageHandler,
    Notice,
    OutgoingMessage,
)
from ..core.kiosk import is_kiosk_chat
from ..core.notice import importance_of
from .app_log import AppLog

log = logging.getLogger(__name__)

NAME = "app"


@dataclass
class _Pending:
    on_action: Callable[[str], Awaitable[None]]
    keys: set[str]
    once: bool
    expires: float


_ALERT_START = ("⚠", "❌", "🚨", "⏱", "🚆 leave by")
_ALERT_WORDS = re.compile(r"\bleave[- ]by\b|something went wrong|\bfailed\b", re.I)
_JOB_FOOTER = re.compile(r"^\S.* · [\w-]+ · \S")


def importance(role: str, text: str, card: dict[str, Any] | None) -> str:
    """Notification hint for the app: alert (errors, warnings, leave-by) | job (task cards) | normal |
    low (quiet task lines: never notify)."""
    if role != "assistant":
        return "normal"
    card = card or {}
    if card.get("kind") == "quiet":
        return "low"
    if card.get("accent") in ("error", "attention"):
        return "alert"
    first = (text or "").lstrip().split("\n", 1)[0]
    if first.lower().startswith(_ALERT_START) or _ALERT_WORDS.search(first):
        return "alert"
    if _JOB_FOOTER.match(card.get("footer") or ""):
        return "job"
    return "normal"


def _notice_json(n: Notice) -> dict[str, Any]:
    d = {"kind": n.kind, "tier": n.tier, "open": n.open, "title": n.title, "body": n.body}
    if n.job:
        d["job"] = n.job
    if n.live:
        d["live"] = n.live
    if n.inbox:
        d["inbox"] = n.inbox
    if n.inbox_id:
        d["inbox_id"] = n.inbox_id
    if n.inbox_ask is not None:
        d["inbox_ask"] = n.inbox_ask
    return d


def _notice_fields(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The v2 notification fields of a message: always present (empty for older messages)."""
    raw = raw or {}
    return {
        "kind": raw.get("kind", ""),
        "tier": raw.get("tier", ""),
        "open": raw.get("open", ""),
        "title": raw.get("title", ""),
        "body": raw.get("body", ""),
        "job": raw.get("job"),
        "live": raw.get("live"),
        "inbox_id": raw.get("inbox_id", ""),
    }


def _card_notice(card: Card | None) -> Notice | None:
    """A notice carried inside a card (results relayed through the master agent keep their kind/title)."""
    raw = (card.data or {}).get("notice") if card is not None else None
    if not isinstance(raw, dict):
        return None
    return Notice(
        kind=str(raw.get("kind", "")),
        tier=str(raw.get("tier", "")),
        open=str(raw.get("open", "")),
        title=str(raw.get("title", "")),
        body=str(raw.get("body", "")),
        inbox_ask=raw["inbox_ask"] if isinstance(raw.get("inbox_ask"), bool) else None,
    )


def card_json(card: Card | None) -> dict[str, Any] | None:
    if card is None:
        return None
    d = asdict(card)
    d["buttons"] = [_button_json(b) for b in card.buttons]
    for row, raw in zip(card.rows, d["rows"], strict=True):
        raw["buttons"] = [_button_json(b) for b in row.buttons]
    return d


def _button_json(b: CardButton) -> dict[str, str]:
    return {"label": b.label, "action_id": b.key if not b.url else "", "url": b.url}


class AppChannel:
    name = NAME
    message_limit = 16000
    """Long enough that a streamed reply stays one message."""

    def __init__(
        self,
        log_: AppLog,
        user_id: str,
        *,
        session: str | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.log = log_
        self.user_id = user_id
        self.chat_id = user_id
        """One chat per user, shared by all of the user's devices."""
        self.session = session
        self.clock = clock
        self._handler: MessageHandler | None = None
        self._stopped = asyncio.Event()
        self._subs: defaultdict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._pending: dict[tuple[str, int], _Pending] = {}
        self._tasks: set[asyncio.Task] = set()
        self._turn_chats: dict[asyncio.Task, str] = {}
        self._turn_tasks: set[asyncio.Task] = set()  # chat turns, cancellable by stop_turn()
        self._progress: dict[tuple[str, str], int] = {}
        self._live_ids: dict[tuple[str, str], int] = {}

    # ---- Channel protocol --------------------------------------------------------------------

    async def start(self, on_message: MessageHandler) -> None:
        self._handler = on_message
        self._stopped.clear()
        await self._stopped.wait()

    async def stop(self) -> None:
        self._stopped.set()
        for queues in self._subs.values():
            for q in queues:
                q.put_nowait({"type": "_closed"})

    @property
    def ready(self) -> bool:
        return self._handler is not None and not self._stopped.is_set()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    async def send(self, msg: OutgoingMessage) -> list[str]:
        if msg.notice is not None and msg.notice.live:
            return [self._live(msg.chat_id, msg.text, msg.notice)]
        return [
            self._post(
                msg.chat_id, msg.text, msg.card, [], msg.files, msg.reply_to, msg.importance, msg.notice
            )
        ]

    async def progress(
        self, chat_id: str, job_id: str, agent: str, state: str, elapsed: int = 0, done: bool = False
    ) -> str:
        """One progress entry per job, updated in place (kind progress: never a notification). The first
        call stores the message, later calls edit it; the app collapses them per job."""
        job = {"id": job_id, "agent": agent, "state": state, "elapsed": int(elapsed), "done": done}
        notice = Notice(
            kind="progress", tier="whenever", open=f"task:{job_id}", title=agent, body=state, job=job
        )
        mid = self._progress.get((chat_id, job_id))
        text = f"{agent}: {state}"
        if mid is not None and (m := self.log.message(chat_id, mid)) is not None:
            self.log.update_message(
                chat_id, mid, text=text, body={**m["body"], "notice": _notice_json(notice)}
            )
            self._event(chat_id, "message.edited", self._present(self.log.message(chat_id, mid)))
            return str(mid)
        new = self._post(chat_id, text, None, [], [], None, "low", notice)
        self._progress[(chat_id, job_id)] = int(new)
        return new

    def _live(self, chat_id: str, text: str, notice: Notice) -> str:
        """One message per live id (leave-by), updated in place: the first update posts it, later ones
        edit it, so the app updates one notification (an update with an unknown id posts anew)."""
        assert notice.live is not None
        key = (chat_id, str(notice.live.get("id", "")))
        mid = self._live_ids.get(key)
        if mid is not None and (m := self.log.message(chat_id, mid)) is not None:
            self.log.update_message(
                chat_id, mid, text=text, body={**m["body"], "notice": _notice_json(notice)}
            )
            self._event(chat_id, "message.edited", self._present(self.log.message(chat_id, mid)))
            return str(mid)
        new = self._post(chat_id, text, None, [], [], None, None, notice)
        self._live_ids[key] = int(new)
        return new

    async def edit(self, chat_id: str, message_id: str, text: str) -> bool:
        m = self.log.message(chat_id, message_id)
        if m is None:
            return False
        self.log.update_message(chat_id, m["id"], text=text)
        self._event(chat_id, "message.edited", self._present(self.log.message(chat_id, m["id"])))
        return True

    async def attach_audio(self, chat_id: str, message_id: str, path: Path) -> bool:
        """Attach a spoken version (`audio`) to an assistant message; the app plays it."""
        m = self.log.message(chat_id, message_id)
        if m is None or not path.is_file():
            return False
        ref = self.log.add_file(path)
        self.log.update_message(chat_id, m["id"], body={**m["body"], "audio": ref})
        self._event(chat_id, "message.edited", self._present(self.log.message(chat_id, m["id"])))
        return True

    async def delete_message(self, chat_id: str, message_id: str) -> None:
        try:
            mid = int(message_id)
        except ValueError:
            return
        if self.log.delete_message(chat_id, mid):
            self._pending.pop((chat_id, mid), None)
            self._event(chat_id, "message.deleted", {"id": str(mid)})

    @asynccontextmanager
    async def typing(self, chat_id: str) -> AsyncIterator[None]:
        self._publish(chat_id, {"type": "typing", "data": {"active": True}})
        try:
            yield
        finally:
            self._publish(chat_id, {"type": "typing", "data": {"active": False}})

    async def ask_buttons(
        self,
        chat_id: str,
        text: str,
        options: list[str],
        on_choice: Callable[[str], Awaitable[None]],
        timeout: float = 600,
    ) -> None:
        await self.send_actions(chat_id, text, options, on_choice, timeout=timeout, once=True)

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
        importance: str | None = None,
        notice: Notice | None = None,
        durable: dict[str, str] | None = None,
    ) -> list[str]:
        placed = {b.key for b in card.all_buttons()} if card else set()
        extra = [a for a in actions if a not in placed]
        mid = self._post(chat_id, text, card, extra, files or [], reply_to, importance, notice, durable)
        keys = set(actions) | {k for k in placed if not k.startswith(SAY_PREFIX)}
        self._pending[(chat_id, int(mid))] = _Pending(on_action, keys, once, self.clock() + timeout)
        return [mid]

    async def edit_card(self, chat_id: str, message_id: str, card: Card, keep_open: bool = False) -> bool:
        """Replace a message's card (e.g. to show the choice made); its buttons close unless
        `keep_open` (decision rows: the other rows stay usable)."""
        m = self.log.message(chat_id, message_id)
        if m is None:
            return False
        if keep_open and (chat_id, m["id"]) in self._pending:
            body = {**m["body"], "card": card_json(card)}
        else:
            self._pending.pop((chat_id, m["id"]), None)
            body = {**m["body"], "card": card_json(card), "actions_open": False}
        self.log.update_message(chat_id, m["id"], body=body)
        self._event(chat_id, "message.edited", self._present(self.log.message(chat_id, m["id"])))
        return True

    async def close_actions(self, chat_id: str, message_id: str) -> None:
        """Close a message's buttons (e.g. answered in another channel)."""
        m = self.log.message(chat_id, message_id)
        if m is not None:
            self._close_actions(chat_id, m["id"])

    def session_key(self, chat_id: str) -> str:
        """Conversation of this chat (the shared one with ``app.session: shared``)."""
        if is_kiosk_chat(chat_id):  # a kiosk never shares the owner's conversation
            return f"{NAME}:{chat_id}"
        return self.session or f"{NAME}:{chat_id}"

    # ---- called by the HTTP API --------------------------------------------------------------

    async def incoming(
        self,
        user_id: str,
        text: str,
        client_msg_id: str | None = None,
        attachments: list[Attachment] | None = None,
        reply_to: str | None = None,
        chat_id: str | None = None,
        written: datetime | None = None,
    ) -> dict[str, Any]:
        """Store the user's message, broadcast it, and hand it to the router in the background.
        A repeated `client_msg_id` returns the stored message without routing it again.
        `chat_id`: a kiosk's own chat (default: the owner's chat). `written`: when it was typed, for a
        message that waited on the phone."""
        chat_id = chat_id or self.chat_id
        kiosk = is_kiosk_chat(chat_id)
        if client_msg_id and (old := self.log.by_client_id(chat_id, client_msg_id)) is not None:
            return self._present(old)
        atts = list(attachments or [])
        files = [{"name": a.filename, "size": a.size, "content_type": a.content_type} for a in atts]
        mid = self.log.add_message(chat_id, "user", text, {"files": files}, client_msg_id)
        stored = self._present(self.log.message(chat_id, mid))
        self._event(chat_id, "message.created", stored)
        self._dispatch(
            IncomingMessage(
                channel=NAME,
                chat_id=chat_id,
                user_id=user_id,
                text=text,
                message_id=str(mid),
                is_dm=True,
                attachments=atts,
                session=None if kiosk else self.session,
                reply_to_id=reply_to or None,
                written=written,
            )
        )
        return stored

    async def click(self, user_id: str, message_id: str, action_id: str) -> str:
        """A button press: "ok", "unknown" (no such message/button), "used" (a one-shot durable button
        already answered, maybe in another channel) or "expired"."""
        chat_id = self.chat_id
        m = self.log.message(chat_id, message_id)
        if m is None:
            return "unknown"
        mid = m["id"]
        if action_id not in _button_keys(m["body"]):
            return "unknown"
        if action_id.startswith(SAY_PREFIX):
            await self.incoming(user_id, action_id[len(SAY_PREFIX) :])
            return "ok"
        p = self._pending.get((chat_id, mid))
        live = p is not None and action_id in p.keys and self.clock() <= p.expires
        stored = (m["body"].get("durable") or {}).get(action_id)
        if stored:
            reg = action_registry()
            state = reg.state(stored, check_alive=not live)
            if state != "ok" or not m["body"].get("actions_open"):
                self._close_actions(chat_id, mid)
                return "used" if state == "used" else "expired"
            if not live:  # the in-memory callback is gone (restart): rebuild from the stored action
                if reg.once(stored):
                    self._close_actions(chat_id, mid)
                self._spawn(self._run_stored(stored))
                return "ok"
        if p is None or not live:
            self._close_actions(chat_id, mid)
            return "expired"
        if p.once:
            self._close_actions(chat_id, mid)
        self._spawn(p.on_action(action_id))
        return "ok"

    def present(self, message: dict[str, Any]) -> dict[str, Any]:
        return self._present(message)

    def actionable(self, message_id: int | str) -> bool:
        """The message's buttons still do something (a callback is waiting and has not expired, or a
        stored durable action is still open)."""
        p = self._pending.get((self.chat_id, int(message_id)))
        if p is not None and self.clock() <= p.expires:
            return True
        m = self.log.message(self.chat_id, message_id)
        stored = (m["body"].get("durable") or {}).values() if m is not None else ()
        reg = action_registry()
        return any(reg.state(a) == "ok" for a in stored)

    async def _run_stored(self, action_id: str) -> None:
        state = await action_registry().run(action_id)
        if state != "ok":
            log.info("app: stored action %s was %s", action_id, state)

    def subscribe(self, chat_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)
        self._subs[chat_id].add(q)
        return q

    def unsubscribe(self, chat_id: str, q: asyncio.Queue) -> None:
        self._subs[chat_id].discard(q)

    def has_listeners(self) -> bool:
        """True while at least one app event stream is open (the phone is online)."""
        return any(self._subs.get(self.chat_id, ()))

    def broadcast(self, type_: str, data: dict[str, Any]) -> None:
        """Ephemeral live event (no id, not replayed) to every open stream of the user's chat."""
        self._publish(self.chat_id, {"type": type_, "data": data})

    def broadcast_kiosk(self, type_: str, data: dict[str, Any]) -> int:
        """Ephemeral live event to the open streams of kiosk devices ONLY (never the owner's chat);
        returns how many streams got it."""
        n = 0
        for chat_id in [c for c in self._subs if is_kiosk_chat(c)]:
            n += len(self._subs[chat_id])
            self._publish(chat_id, {"type": type_, "data": data})
        return n

    def send_kiosk(self, chat_id: str, type_: str, data: dict[str, Any]) -> int:
        """Like `broadcast_kiosk`, but to one kiosk device's chat only."""
        n = len(self._subs.get(chat_id, ())) if is_kiosk_chat(chat_id) else 0
        if n:
            self._publish(chat_id, {"type": type_, "data": data})
        return n

    async def drain(self) -> None:
        """Wait for background work (routed messages, clicks); for tests and shutdown."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---- internals ---------------------------------------------------------------------------

    def _post(
        self,
        chat_id: str,
        text: str,
        card: Card | None,
        extra_actions: list[str],
        files: list[Path],
        reply_to: str | None,
        importance_: str | None = None,
        notice: Notice | None = None,
        durable: dict[str, str] | None = None,
    ) -> str:
        notice = notice or _card_notice(card)
        if importance_ is None:
            importance_ = importance_of(notice)
        refs = [self.log.add_file(Path(f)) for f in files]
        if notice is not None and notice.auto_open is not None:
            refs = [{**r, "auto_open": True, "auto_open_max_mb": notice.auto_open} for r in refs]
        body: dict[str, Any] = {
            "card": card_json(card),
            "actions": [{"label": a, "action_id": a} for a in extra_actions],
            "actions_open": True,
            "files": refs,
            "reply_to": reply_to,
        }
        if importance_ in ("alert", "job", "normal", "low"):
            body["importance"] = importance_
        if notice is not None:
            body["notice"] = _notice_json(notice)
        if durable:
            body["durable"] = dict(durable)
        mid = self.log.add_message(chat_id, "assistant", text, body)
        self._event(chat_id, "message.created", self._present(self.log.message(chat_id, mid)))
        return str(mid)

    def _close_actions(self, chat_id: str, mid: int) -> None:
        self._pending.pop((chat_id, mid), None)
        m = self.log.message(chat_id, mid)
        if m is None or not m["body"].get("actions_open"):
            return
        self.log.update_message(chat_id, mid, body={**m["body"], "actions_open": False})
        self._event(chat_id, "message.edited", self._present(self.log.message(chat_id, mid)))

    def _present(self, m: dict[str, Any] | None) -> dict[str, Any]:
        assert m is not None
        b = m["body"]
        return {
            "id": str(m["id"]),
            "role": m["role"],
            "text": m["text"],
            "created": m["created"],
            "edited": m["edited"],
            "client_msg_id": m["client_msg_id"],
            "reply_to": b.get("reply_to"),
            "card": b.get("card"),
            "actions": b.get("actions", []),
            "actions_open": bool(b.get("actions_open", False)),
            "files": b.get("files", []),
            "audio": b.get("audio"),
            "rating": self.log.rating(m["id"]) if m["role"] == "assistant" else 0,
            "importance": b.get("importance") or importance(m["role"], m["text"], b.get("card")),
            **_notice_fields(b.get("notice")),
        }

    def _event(self, chat_id: str, type_: str, data: dict[str, Any]) -> None:
        eid = self.log.add_event(chat_id, type_, data)
        self._publish(chat_id, {"id": eid, "type": type_, "data": data})

    def _publish(self, chat_id: str, event: dict[str, Any]) -> None:
        for q in list(self._subs.get(chat_id, ())):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # a stuck client: close its stream, it resumes via Last-Event-ID
                self._subs[chat_id].discard(q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait({"type": "_closed"})
                log.warning("app: dropping a slow event subscriber")

    def _dispatch(self, msg: IncomingMessage) -> None:
        if self._handler is None:
            log.warning("app: message before the channel started; not routed")
            return
        task = self._spawn(self._handler(msg))
        self._turn_tasks.add(task)
        self._turn_chats[task] = msg.chat_id
        task.add_done_callback(self._turn_tasks.discard)
        task.add_done_callback(lambda t: self._turn_chats.pop(t, None))

    def stop_turn(self, chat_id: str | None = None) -> int:
        """Cancel the chat turns running now (the app's Stop button); returns how many were cancelled.
        With `chat_id` only that chat's turns (a kiosk's Stop never touches the owner's)."""
        running = [
            t
            for t in self._turn_tasks
            if not t.done() and (chat_id is None or self._turn_chats.get(t) == chat_id)
        ]
        for t in running:
            t.cancel()
        return len(running)

    def _spawn(self, coro: Awaitable[None]) -> asyncio.Task:
        async def run() -> None:
            try:
                await coro
            except Exception:
                log.exception("app: background handler failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task


def _button_keys(body: dict[str, Any]) -> set[str]:
    keys = {a["action_id"] for a in body.get("actions", [])}
    card = body.get("card") or {}
    keys |= {b["action_id"] for b in card.get("buttons", []) if b.get("action_id")}
    rows = [r for r in card.get("rows") or [] if not r.get("done")]
    keys |= {b["action_id"] for r in rows for b in r.get("buttons", []) if b.get("action_id")}
    return keys
