"""ChatBridge: connects delegated jobs to chat (questions, approvals, summaries, follow-ups)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import TYPE_CHECKING, Any

from ..core.interfaces import Channel, IncomingMessage, OutgoingMessage
from .store import Job

if TYPE_CHECKING:
    from .manager import JobManager

log = logging.getLogger(__name__)

NO_ANSWER = "No answer from the user. Stop, don't change anything, and finish with a summary."
Loc = tuple[str, str]  # (channel name, chat_id)


def short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def format_jobs(jobs: list[Job]) -> str:
    if not jobs:
        return "No tasks."
    return "\n".join(f"{j.id} {j.agent} {j.status} ${j.cost_usd:.2f} — {short(j.task, 50)}" for j in jobs)


class ChatBridge:
    """Implements JobEvents. Set `manager` after creating the JobManager."""

    def __init__(
        self,
        channels: dict[str, Channel],
        ask_timeout: float = 1800,
        approval_timeout: float = 600,
    ) -> None:
        self.channels = channels
        self.manager: JobManager | None = None
        self.ask_timeout = ask_timeout
        self.approval_timeout = approval_timeout
        self._threads: dict[str, Loc] = {}  # job_id -> thread
        self._by_chat: dict[Loc, str] = {}  # real job threads only (not the DM fallback)
        self._asks: dict[Loc, asyncio.Future[str]] = {}
        self._locks: dict[Loc, asyncio.Lock] = {}

    # ---- registration -------------------------------------------------------

    def register(self, job: Job) -> None:
        loc = self._loc(job)
        self._threads[job.id] = loc
        if loc != (job.origin_channel, job.origin_chat_id):
            self._by_chat[loc] = job.id

    def _loc(self, job: Job) -> Loc:
        return self._threads.get(job.id) or (job.origin_channel, job.thread_chat_id or job.origin_chat_id)

    def _is_fallback(self, job: Job) -> bool:
        return self._loc(job) == (job.origin_channel, job.origin_chat_id)

    async def post(self, loc: Loc, text: str) -> None:
        try:
            await self.channels[loc[0]].send(OutgoingMessage(chat_id=loc[1], text=text))
        except Exception:
            log.exception("could not post to %s", loc)

    # ---- JobEvents ----------------------------------------------------------

    async def ask_user(self, job: Job, question: str) -> str:
        loc = self._loc(job)
        prefix = f"[{job.id}] " if self._is_fallback(job) else ""
        lock = self._locks.setdefault(loc, asyncio.Lock())
        async with lock:
            fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            self._asks[loc] = fut
            try:
                await self.post(loc, f"❓ {prefix}{question}")
                return await asyncio.wait_for(fut, self.ask_timeout)
            except TimeoutError:
                return NO_ANSWER
            finally:
                self._asks.pop(loc, None)

    async def request_approval(self, job: Job, tool_name: str, tool_input: dict[str, Any]) -> bool:
        loc = self._loc(job)
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        async def on_choice(label: str) -> None:
            if not fut.done():
                fut.set_result(label)

        try:
            detail = short(json.dumps(tool_input, ensure_ascii=False, default=str), 200)
            await self.channels[loc[0]].ask_buttons(
                loc[1],
                f"Allow {tool_name}? {detail}",
                ["Allow", "Deny"],
                on_choice,
                timeout=self.approval_timeout,
            )
            return await asyncio.wait_for(fut, self.approval_timeout) == "Allow"
        except TimeoutError:
            return False
        except Exception:
            log.exception("approval request failed for job %s", job.id)
            return False

    async def on_finished(self, job: Job) -> None:
        loc = self._loc(job)
        origin: Loc = (job.origin_channel, job.origin_chat_id)
        tag = f"Task {job.id} ({job.agent})"
        if job.status == "done":
            body, line = job.summary or "(no summary)", f"✅ {tag} done — see thread."
        elif job.status == "cancelled":
            body, line = "Cancelled.", f"⏹️ {tag} cancelled"
        else:
            err = short(job.error or "unknown error", 150)
            body, line = f"Failed: {err}", f"⚠️ {tag} failed: {err}"
        if loc == origin:
            await self.post(origin, f"{line.split(' —')[0]}\n{body}" if job.status == "done" else line)
            return
        await self.post(loc, body)
        await self.post(origin, line)

    # ---- routing --------------------------------------------------------------

    async def try_route(self, msg: IncomingMessage) -> bool:
        loc = (msg.channel, msg.chat_id)
        fut = self._asks.get(loc)
        if fut is not None and not fut.done():
            fut.set_result(msg.text)
            return True
        job_id = self._by_chat.get(loc)
        if job_id is None or self.manager is None:
            return False
        reply = await self.manager.send(job_id, msg.text)
        await self.post(loc, reply)
        return True

    def shutdown_futures(self) -> None:
        for fut in self._asks.values():
            if not fut.done():
                with contextlib.suppress(Exception):
                    fut.set_result(NO_ANSWER)
