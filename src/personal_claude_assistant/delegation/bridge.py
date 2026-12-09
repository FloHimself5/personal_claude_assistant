"""ChatBridge: connects delegated jobs to chat (questions, approvals, summaries, follow-ups).

No threads: job messages go to the origin chat with a ``[agent · id]`` prefix; the user answers or
follows up by replying to one of them."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import TYPE_CHECKING, Any

from ..core.interfaces import Channel, IncomingMessage, OutgoingMessage
from .store import INTERRUPTED_ERROR, Job

if TYPE_CHECKING:
    from .manager import JobManager

log = logging.getLogger(__name__)

APPROVAL_OPTIONS = {"Allow": "allow", "Allow rest of this task": "allow_rest", "Deny": "deny"}
NO_ANSWER = "No answer from the user. Stop, don't change anything, and finish with a summary."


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
        notifier: Any | None = None,
    ) -> None:
        self.notifier = notifier
        self.channels = channels
        self.manager: JobManager | None = None
        self.ask_timeout = ask_timeout
        self.approval_timeout = approval_timeout
        self._asks: dict[str, asyncio.Future[str]] = {}  # job_id -> pending question

    @staticmethod
    def prefix(job: Job) -> str:
        return f"[{job.agent} · {job.id}] "

    async def post(self, job: Job, text: str, kind: str = "info", chat_id: str | None = None) -> None:
        """Post `text` (prefixed) to the job's origin chat and remember the message ids for reply routing."""
        try:
            ids = await self.channels[job.origin_channel].send(
                OutgoingMessage(chat_id=chat_id or job.origin_chat_id, text=self.prefix(job) + text)
            )
            if self.manager is not None:
                for mid in ids or []:
                    self.manager.store.add_message(mid, job.id, kind)
        except Exception:
            log.exception("could not post for job %s", job.id)

    async def on_started(self, job: Job) -> None:
        if job.quiet:
            return
        await self.post(job, f"▶️ started: {short(job.task, 80)}")

    # ---- JobEvents ----------------------------------------------------------

    async def ask_user(self, job: Job, question: str) -> str:
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._asks[job.id] = fut
        try:
            await self.post(job, f"❓ {question}", "question")
            await self._push("task_question", f"{job.agent} asks", question, "/#tasks")
            return await asyncio.wait_for(fut, self.ask_timeout)
        except TimeoutError:
            return NO_ANSWER
        finally:
            self._asks.pop(job.id, None)

    async def request_approval(self, job: Job, tool_name: str, tool_input: dict[str, Any]) -> str:
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        async def on_choice(label: str) -> None:
            if not fut.done():
                fut.set_result(label)

        try:
            detail = short(json.dumps(tool_input, ensure_ascii=False, default=str), 200)
            await self._push(
                "approval", f"{job.agent}: approval needed", f"Allow {tool_name}? {detail}", "/#tasks"
            )
            await self.channels[job.origin_channel].ask_buttons(
                job.origin_chat_id,
                f"{self.prefix(job)}Allow {tool_name}? {detail}",
                list(APPROVAL_OPTIONS),
                on_choice,
                timeout=self.approval_timeout,
            )
            label = await asyncio.wait_for(fut, self.approval_timeout)
            return APPROVAL_OPTIONS.get(label, "deny")
        except TimeoutError:
            return "timeout"
        except Exception:
            log.exception("approval request failed for job %s", job.id)
            return "deny"

    async def on_resumed(self, job: Job) -> None:
        await self.post(job, "resumed after restart")

    async def on_finished(self, job: Job) -> None:
        if job.quiet:
            return  # routines read the result themselves
        if job.status == "failed" and job.error == INTERRUPTED_ERROR:
            await self.post(job, "stopped by a restart and could not be resumed; please ask again.")
            return
        if job.status == "done":
            text = job.summary or "(no summary)"
        elif job.status == "cancelled":
            text = "cancelled"
        else:
            text = f"failed: {short(job.error or 'unknown error', 150)}"
        await self.post(job, text)
        await self._push("task_finished", f"{job.agent} {job.status}", short(text, 200), "/#tasks")

    async def _push(self, kind: str, title: str, body: str, url: str) -> None:
        if self.notifier is not None:
            await self.notifier.notify(kind, title, body, url)

    # ---- routing --------------------------------------------------------------

    async def try_route(self, msg: IncomingMessage) -> bool:
        """Handle a reply to a job message (answer or follow-up). False = not ours (goes to the master)."""
        if not msg.reply_to_id or self.manager is None:
            return False
        hit = self.manager.store.job_for_message(msg.reply_to_id)
        if hit is None:
            return False
        job_id = hit[0]
        fut = self._asks.get(job_id)
        if fut is not None and not fut.done():
            fut.set_result(msg.text)
            return True
        reply = await self.manager.send(job_id, msg.text)
        job = self.manager.store.get(job_id)
        if job is not None:
            await self.post(job, reply, chat_id=msg.chat_id)
        return True

    def shutdown_futures(self) -> None:
        for fut in self._asks.values():
            if not fut.done():
                with contextlib.suppress(Exception):
                    fut.set_result(NO_ANSWER)
