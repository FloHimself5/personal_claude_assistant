"""ChatBridge: connects delegated jobs to chat (questions, approvals, summaries, follow-ups).

No threads: job messages go to the origin chat as "<Agent>: ..." notifications; the user answers or
follows up by replying to one of them. Progress is not a message: one progress entry per job is updated
in place (never a ping, not posted to Discord). Approvals, questions and results read like normal
notifications (see phrasing.py): a title, one short line, no brackets, no JSON."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.actions import durable_choices, durable_ids, register_action
from ..core.actions import registry as action_registry
from ..core.interfaces import (
    ActionCallback,
    Card,
    CardButton,
    CardRow,
    Channel,
    Importance,
    IncomingMessage,
    Notice,
    send_with_actions,
    takes_kwarg,
)
from ..core.notice import DEFAULT_LANGUAGE, make_notice, t
from ..core.quiet import QuietHours
from ..util.text import short
from .exports import with_context
from .hold import ResultHold
from .items import (
    Selection,
    ack_text,
    auto_actions,
    available,
    button_for,
    goal_for,
    item_card,
    item_row,
    items_note,
    select_all,
)
from .manager import DelegationError
from .phrasing import (
    approval_detail,
    approval_options,
    approval_text,
    clean,
    decision_for,
    progress_state,
    question_text,
    result_title,
)
from .preapprove import TrashDraft
from .registry import AgentSpec, ItemAction, ItemActions, item_action_sets
from .report import (
    CHIP_DONE,
    CHIP_FAILED,
    Report,
    agent_icon,
    agent_label,
    draft_preview,
    duration_text,
    fallback_body,
    is_quiet,
    items_footer,
    needs_rows,
    quiet_card,
    relay_note,
    report_card,
    report_stats,
    report_title,
    summary_text,
)
from .reports import ATTACH_CHARS, report_of, report_text, report_url
from .results import Picked, actions_for, pick_files, report_fields, result_actions_card, usable
from .store import ACTIVE, INTERRUPTED_ERROR, Job

if TYPE_CHECKING:
    from .manager import JobManager, Progress

Relay = Callable[[str, str, str, dict[str, ActionCallback], Card | None], Awaitable[None]]
"""(channel, chat_id, note, actions, card): run a master-agent turn in that chat with `note`; the reply
is shown inside `card` where the channel renders cards."""
AutoAnswer = Callable[[Job, str, list[str] | None], Awaitable[str | None]]

log = logging.getLogger(__name__)

NO_ANSWER = "No answer from the user. Stop, don't change anything, and finish with a summary."
DRAFT_KINDS = ("draft", "revise")
"""Message kinds whose replies are revision requests for the job's saved draft."""
REVISE_TEXT = (
    "Revise the draft {ref}: {changes}\nSave the new version with save_draft (same reply_to_uid), then "
    "move the old draft from the Drafts folder to the Trash folder with one move_messages call. Report the "
    "new draft in the REPORT draft: section."
)
DISCARD_TEXT = (
    "The user discarded the draft {ref}. Move it from the Drafts folder to the Trash folder with one "
    "move_messages call; change nothing else. Short REPORT."
)


def draft_ref(d: dict[str, str]) -> str:
    uid = f"uid {d['uid']}, " if d.get("uid") else ""
    return f"({uid}subject {d.get('subject', '?')!r})"


def _notice_dict(n: Notice) -> dict[str, Any]:
    d: dict[str, Any] = {"kind": n.kind, "tier": n.tier, "open": n.open, "title": n.title, "body": n.body}
    if n.inbox_id:
        d["inbox_id"] = n.inbox_id
    if n.inbox_ask is not None:
        d["inbox_ask"] = n.inbox_ask
    return d


def elapsed(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


BUFFER_HINT = "file too large to read at once; read it in parts (e.g. a few PDF pages or its .txt copy)"


def failure_text(error: str | None) -> str:
    """`failed: <short error>` plus a hint for errors we know; never a traceback."""
    lines = (error or "").strip().splitlines()
    err = lines[0] if lines else "unknown error"
    text = f"failed: {short(err, 150)}"
    if "buffer size" in (error or "").lower():
        text += f" — hint: {BUFFER_HINT}"
    return text


@dataclass
class _Line:
    """The live progress message of a job."""

    message_id: str
    started: float
    last_edit: float = float("-inf")  # monotonic() can be tiny on a fresh host
    closed: bool = False


@dataclass
class _Posted:
    """A posted report card (as shown, incl. Jarvis' paragraph) and its message ids, for row edits."""

    card: Card
    ids: list[str] = field(default_factory=list)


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
        progress_interval: float = 10.0,
    ) -> None:
        self.notifier = notifier
        self.lang = DEFAULT_LANGUAGE
        """Language of titles and buttons (`notifications.language`)."""
        self.progress_interval = progress_interval
        self.relay: Relay | None = None
        """Set by the app: lets the master agent tell the user about finished jobs."""
        self.auto_answer: AutoAnswer | None = None
        self.report_base_url = ""
        """Reachable dashboard base URL: result cards link to `<base>/tasks/<id>` ("" = no link)."""
        self.report_file: Callable[[Job], Path] | None = None
        """Writes a job's full report as a file (library); long reports are attached to the result."""
        self.file_actions: (
            Callable[[list[Path], Callable[[str], Awaitable[None]]], dict[str, ActionCallback]] | None
        ) = None
        """Buttons for posted files (e.g. "Open on Mac"): (paths, notify-on-error) -> label -> callback."""
        self.finish_hooks: list[Callable[[Job], Awaitable[None]]] = []
        """Called after a (non-quiet) job's normal result handling, e.g. by the debugger."""
        self.hold: ResultHold | None = None
        """Scheduled results finishing inside `quiet` are stored here until `release_held`."""
        self.quiet: QuietHours | None = None
        self.now_fn: Callable[[], datetime] = datetime.now
        self.released: set[str] = set()
        """Job ids posted at the end of quiet hours (no instant ping for them: it is the card now)."""
        self._lines: dict[str, _Line] = {}
        self._overrides: dict[str, list[str]] = {}
        self.channels = channels
        self.manager: JobManager | None = None
        self.ask_timeout = ask_timeout
        self.approval_timeout = approval_timeout
        self._asks: dict[str, asyncio.Future[str]] = {}  # job_id -> pending question
        self.notify_route: Callable[[], tuple[str, str] | None] | None = None
        """Where proactive posts go now (notify target); re-posted prompts go there."""
        self._cards: dict[str, _Posted] = {}
        """job id -> its report card (decision rows edit it)."""
        self._item_choices: dict[tuple[str, int], str] = {}
        """(job_id, item index) -> chosen label (guards double clicks; in memory like the buttons)."""
        register_action("delegation.answer", self._answer_stored, alive=self._answer_alive)
        register_action("delegation.interrupted_retry", self._retry_stored)
        register_action("delegation.interrupted_drop", self._drop_stored)

    # ---- durable prompt buttons (core/actions.py) ----------------------------------------------

    def _waiting(self, p: dict[str, Any]) -> Any:
        """The job's live pending prompt the stored button belongs to, or None (e.g. after a restart)."""
        if self.manager is None:
            return None
        pending = self.manager.live.pending(str(p.get("job", "")))
        if pending is None or pending.resolve is None or getattr(pending, "answered", False):
            return None
        return pending if str(p.get("label", "")) in pending.options else None

    def _answer_alive(self, p: dict[str, Any]) -> bool:
        return self._waiting(p) is not None

    async def _answer_stored(self, p: dict[str, Any]) -> None:
        pending = self._waiting(p)
        if pending is not None:
            await pending.resolve(str(p["label"]))

    @staticmethod
    def _prompt_actions(
        job_id: str, options: list[str], on_choice: Callable[[str], Awaitable[None]], timeout: float
    ) -> dict[str, Any]:
        """One durable button per option (one group: the first answer closes them all)."""

        def live(o: str) -> Callable[[], Awaitable[None]]:
            return lambda: on_choice(o)

        return durable_choices(
            {o: ("delegation.answer", {"job": job_id, "label": o}, live(o)) for o in options}, ttl=timeout
        )

    @staticmethod
    def prefix(job: Job) -> str:
        return f"{agent_label(job.agent)}: "

    async def post(
        self,
        job: Job,
        text: str,
        kind: str = "info",
        chat_id: str | None = None,
        actions: dict[str, ActionCallback] | None = None,
        card: Card | None = None,
        files: list[Path] | None = None,
        importance: Importance | None = None,
        notice: Notice | None = None,
        plain: bool = False,
    ) -> list[str]:
        """Post `text` ("<Agent>: " prefixed unless `plain`) to the job's origin chat and remember the
        message ids for reply routing."""
        try:
            extra: dict[str, Any] = {"files": files} if files else {}
            if importance is not None:
                extra["importance"] = importance
            extra["notice"] = notice or make_notice("report", open=f"task:{job.id}")
            ids = await send_with_actions(
                self.channels[job.origin_channel],
                chat_id or job.origin_chat_id,
                text if plain else self.prefix(job) + text,
                actions,
                card=card,
                **extra,
            )
            if self.manager is not None:
                for mid in ids or []:
                    self.manager.store.add_message(mid, job.id, kind)
            return list(ids or [])
        except Exception:
            log.exception("could not post for job %s", job.id)
            return []

    async def on_started(self, job: Job) -> None:
        if job.quiet:
            return
        self._lines[job.id] = _Line("", time.monotonic())
        await self._progress(job, self._lines[job.id], t(self.lang, "state_start"))

    # ---- progress entry (one per job, updated in place, never a message of its own) -------------

    async def _progress(self, job: Job, line: _Line, state: str, done: bool = False) -> None:
        """Update the job's progress entry on the channel (the app); channels without one show nothing."""
        fn = getattr(self.channels.get(job.origin_channel), "progress", None)
        if fn is None:
            return
        try:
            await fn(
                job.origin_chat_id,
                job.id,
                agent_label(job.agent),
                state,
                int(time.monotonic() - line.started),
                done,
            )
        except Exception:
            log.exception("could not update the progress entry of job %s", job.id)

    async def on_progress(self, job: Job, p: Progress) -> None:
        if job.quiet:
            return
        line = self._lines.get(job.id)
        now = time.monotonic()
        if line is None:  # follow-up or resumed run: start a fresh entry
            line = self._lines[job.id] = _Line("", p.started)
        if line.closed or now - line.last_edit < self.progress_interval:
            return
        line.last_edit = now
        state = progress_state(p.step, self.lang)
        await self._progress(job, line, f"{state} · {p.note}" if p.note else state)

    async def _close_line(self, job: Job) -> None:
        line = self._lines.pop(job.id, None)
        if line is None or line.closed:
            return
        line.closed = True
        state = {
            "done": t(self.lang, "state_done"),
            "cancelled": t(self.lang, "state_cancelled"),
        }.get(job.status, t(self.lang, "state_failed"))
        await self._progress(job, line, state, done=True)

    # ---- JobEvents ----------------------------------------------------------

    async def ask_user(self, job: Job, question: str, options: list[str] | None = None) -> str:
        if self.auto_answer is not None and not self._overrides.get(job.id):
            answer = await self.auto_answer(job, question, options)
            if answer:
                await self.post(
                    job, f"Jarvis answered for you: {short(answer, 150)}. Reply to override.", "auto"
                )
                return answer
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._asks[job.id] = fut

        async def on_choice(label: str) -> None:
            if not fut.done():
                fut.set_result(label)

        actions = self._prompt_actions(job.id, list(options or []), on_choice, self.ask_timeout)
        title, body = question_text(agent_label(job.agent), question, self.lang)
        notice = make_notice(
            "needs_you",
            open=f"task:{job.id}",
            title=title,
            body=body,
            inbox="question",
            inbox_id=f"job:{job.id}",
        )
        try:
            ids = await self._post_prompt(job, title, body, actions, notice)
            text = f"{title}\n{body}"
            self._record(job, ids, text, options or [], self.ask_timeout, on_choice)
            await self._push("task_question", title, body, "/#tasks")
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
            title, body = approval_text(agent_label(job.agent), tool_name, tool_input, self.lang)
            await self._push("approval", title, body, "/#tasks")
            text = f"{title}\n{approval_detail(tool_name, tool_input, self.lang)}"  # all of it
            options = list(approval_options(self.lang))
            notice = make_notice(
                "needs_you",
                open=f"task:{job.id}",
                title=title,
                body=body,
                inbox="question",
                inbox_id=f"job:{job.id}",
            )
            ids = await self._post_buttons(
                job.origin_channel,
                job.origin_chat_id,
                text,
                options,
                on_choice,
                self.approval_timeout,
                notice,
                job.id,
            )
            self._record(job, ids, text, options, self.approval_timeout, on_choice)
            label = await asyncio.wait_for(fut, self.approval_timeout)
            return decision_for(label, self.lang)
        except TimeoutError:
            return "timeout"
        except Exception:
            log.exception("approval request failed for job %s", job.id)
            return "deny"

    # ---- pending prompts (record, re-post) -------------------------------------------------

    async def _post_buttons(
        self,
        channel: str,
        chat_id: str,
        text: str,
        options: list[str],
        on_choice: Callable[[str], Awaitable[None]],
        timeout: float,
        notice: Notice | None = None,
        job_id: str = "",
    ) -> list[str]:
        """One-shot buttons; message ids when the channel returns them (`send_actions`). With `job_id` the
        buttons are durable: answered once across channels, a clear "expired" after a restart."""
        ch = self.channels[channel]
        send_actions = getattr(ch, "send_actions", None)
        if send_actions is not None:
            extra: dict[str, Any] = {}
            if notice is not None and takes_kwarg(send_actions, "notice"):
                extra["notice"] = notice
            acts = self._prompt_actions(job_id, options, on_choice, timeout) if job_id else {}
            if acts and takes_kwarg(send_actions, "durable"):
                extra["durable"] = durable_ids(acts)

            async def choice(label: str) -> None:
                a = acts.get(label)
                if a is None:
                    await on_choice(label)
                else:
                    await action_registry().run(a.action_id, a.live)

            ids = await send_actions(chat_id, text, options, choice, timeout=timeout, once=True, **extra)
            return list(ids or [])
        await ch.ask_buttons(chat_id, text, options, on_choice, timeout=timeout)
        return []

    def _record(
        self,
        job: Job,
        ids: list[str],
        text: str,
        options: list[str],
        timeout: float,
        resolve: Callable[[str], Awaitable[None]],
        channel: str | None = None,
        chat_id: str | None = None,
    ) -> None:
        """Note where the pending prompt was posted (live state; task_status / repost read it)."""
        if self.manager is None:
            return
        pending = self.manager.live.pending(job.id)

        async def answer(label: str) -> None:
            if pending is not None:
                pending.answered = True
            await resolve(label)

        self.manager.live.posted(
            job.id,
            channel or job.origin_channel,
            chat_id or job.origin_chat_id,
            ids[-1] if ids else "",
            text=text,
            options=options,
            timeout=timeout,
            resolve=answer,
        )

    async def _close_prompt(self, channel: str, chat_id: str, message_id: str, text: str) -> None:
        """Close an old prompt's buttons (or mark its text where buttons can't be closed)."""
        ch = self.channels.get(channel)
        if ch is None or not message_id:
            return
        try:
            close = getattr(ch, "close_actions", None)
            if close is not None:
                await close(chat_id, message_id)
            edit = getattr(ch, "edit", None)
            if edit is not None:
                await edit(chat_id, message_id, f"{text}\n→ re-posted; answer the new prompt")
        except Exception:
            log.exception("could not close the old prompt %s", message_id)

    async def repost(self, job_id: str) -> str:
        """Re-post a waiting job's approval/question card to the notify target; the old card is closed."""
        if self.manager is None:
            return "No manager."
        job = self.manager.store.get(job_id)
        if job is None:
            return "Unknown task."
        live = self.manager.live
        p = live.pending(job_id)
        if job.status != "waiting" or p is None:
            return f"Task {job_id} is not waiting for an answer (status {job.status})."
        if p.resolve is None:
            return "This prompt can't be re-posted; answer it where it was posted, or retry the task."
        route = self.notify_route() if self.notify_route is not None else None
        channel, chat_id = route or (job.origin_channel, job.origin_chat_id)
        if channel not in self.channels:
            return f"Channel {channel} is not available."
        now = live.clock()
        default = self.approval_timeout if p.kind == "approval" else self.ask_timeout
        timeout = max(60.0, p.expires_at - now) if p.expires_at is not None else default
        old = (p.channel, p.chat_id, p.message_id)
        agent = agent_label(job.agent)
        title = (
            t(self.lang, "approval_title", agent=agent, action=p.tool)
            if p.kind == "approval"
            else t(self.lang, "question_title", agent=agent)
        )
        text = p.text or f"{title}\n{p.summary}"
        notice = make_notice(
            "needs_you", open=f"task:{job.id}", title=text.split("\n", 1)[0], body=p.summary, inbox="approval"
        )
        try:
            if p.options:
                ids = await self._post_buttons(
                    channel, chat_id, text, p.options, p.resolve, timeout, notice, job.id
                )
            else:
                ids = list(
                    await send_with_actions(self.channels[channel], chat_id, text, notice=notice) or []
                )
        except Exception as e:
            log.exception("could not re-post the prompt of job %s", job_id)
            return f"Could not re-post: {e}"
        for mid in ids:
            self.manager.store.add_message(mid, job.id, "question" if p.kind == "question" else "info")
        if old[2] and old != (channel, chat_id, ids[-1] if ids else ""):
            await self._close_prompt(*old, p.text)
        p.channel, p.chat_id, p.message_id = channel, chat_id, ids[-1] if ids else ""
        p.expires_at = now + timeout
        p.reposts += 1
        return f"Re-posted the {p.kind} prompt of {job_id} to {channel}."

    async def _post_prompt(
        self, job: Job, title: str, body: str, actions: dict[str, ActionCallback], notice: Notice
    ) -> list[str]:
        """A question as a notification: the title, then the question itself."""
        return await self.post(
            job, f"{title}\n{body}".strip(), "question", actions=actions, notice=notice, plain=True
        )

    async def on_resumed(self, job: Job) -> None:
        text = "started again after restart" if job.recovery == "rerun" else "resumed after restart"
        ids = await self.post(job, text)
        if ids:
            self._lines[job.id] = _Line(ids[-1], time.monotonic())

    # ---- interrupted by a restart: Retry / Drop (durable, so they work after another restart) ----

    async def on_interrupted(self, job: Job) -> None:
        """A restart stopped the job and it can't safely continue on its own: offer Retry / Drop."""
        await self._close_line(job)
        where = f" (last step: {short(job.checkpoint, 80)})" if job.checkpoint else ""
        title = f"{agent_label(job.agent)}: stopped by a restart"
        body = f"{short(job.task, 120)}{where}. Run it again or drop it?"
        notice = make_notice(
            "needs_you",
            open=f"task:{job.id}",
            title=title,
            body=body,
            inbox="question",
            inbox_id=f"job:{job.id}",
        )

        def live(fn: Callable[[str], Awaitable[str]]) -> Callable[[], Awaitable[None]]:
            return lambda: self._interrupted_choice(job.id, fn)

        assert self.manager is not None
        actions = durable_choices(
            {
                "Retry": (
                    "delegation.interrupted_retry",
                    {"job": job.id},
                    live(self.manager.retry_interrupted),
                ),
                "Drop": ("delegation.interrupted_drop", {"job": job.id}, live(self.manager.drop_interrupted)),
            }
        )
        await self.post(job, f"{title}\n{body}", "info", actions=actions, notice=notice, plain=True)

    async def _interrupted_choice(self, job_id: str, fn: Callable[[str], Awaitable[str]]) -> None:
        if self.manager is None:
            return
        reply = await fn(job_id)
        job = self.manager.store.get(job_id)
        if job is not None and reply != "Started again.":  # a started run reports itself
            await self.post(job, reply)

    async def _retry_stored(self, p: dict[str, Any]) -> None:
        if self.manager is not None:
            await self._interrupted_choice(str(p.get("job", "")), self.manager.retry_interrupted)

    async def _drop_stored(self, p: dict[str, Any]) -> None:
        if self.manager is not None:
            await self._interrupted_choice(str(p.get("job", "")), self.manager.drop_interrupted)

    report_of = staticmethod(report_of)

    async def post_details(self, job_id: str) -> None:
        """The full raw report (split by the channel)."""
        job = self.manager.store.get(job_id) if self.manager is not None else None
        if job is not None:
            await self.post(job, "\n" + (job.report or job.summary or "(no report)"))

    def mark_scheduled(self, job: Job) -> None:
        if self.hold is not None:
            self.hold.mark_scheduled(job.id)

    def quiet_now(self) -> bool:
        return self.quiet is not None and self.quiet.active(self.now_fn())

    async def release_held(self, force: bool = False) -> int:
        """Post the held results (when quiet hours are over, or `force`); returns how many."""
        if self.hold is None or not self.hold.held or (self.quiet_now() and not force):
            return 0
        n = 0
        for job_id in self.hold.take_all():
            job = self.manager.store.get(job_id) if self.manager is not None else None
            if job is not None:
                self.released.add(job.id)
                await self.on_finished(job, held=False)
                n += 1
        return n

    async def _hold_back(self, job: Job) -> bool:
        """True when a scheduled job's result waits for quiet hours to end (or is dropped)."""
        if self.hold is None or job.quiet or not self.quiet_now() or not self.hold.is_scheduled(job.id):
            return False
        await self._close_line(job)
        if job.status == "done":
            report = self.report_of(job)
            if is_quiet(report, bool(report.items)):
                return True  # nothing new: the briefing line says so, no card
        self.hold.hold(job.id)
        return True

    async def on_finished(self, job: Job, held: bool = True) -> None:
        if held and await self._hold_back(job):
            return
        await self._on_finished(job)
        if job.quiet:
            return
        for hook in list(self.finish_hooks):
            try:
                await hook(job)
            except Exception:
                log.exception("finish hook failed for job %s", job.id)

    async def _on_finished(self, job: Job) -> None:
        await self._close_line(job)
        if job.quiet:
            await self._quiet_items(job)  # routines read the result themselves; typed items still get cards
            return
        if job.status == "failed" and job.error == INTERRUPTED_ERROR:
            await self.post(job, "stopped by a restart and could not be resumed; please ask again.")
            return
        if job.recovery == "dropped":
            await self.post(job, "stopped by a restart and dropped (this agent's on_restart: drop).")
            return
        if job.status == "failed":
            await self._report_failure(job)
            return
        if job.status != "done":
            title = result_title(agent_label(job.agent), "", self.lang, "cancelled")
            await self.post(
                job, "cancelled", notice=make_notice("report", "whenever", f"task:{job.id}", title)
            )
            await self._push("task_finished", title, "", "/#tasks")
            return
        report = self.report_of(job)
        groups = select_all(self._item_actions(job), report.items) if report.items else []
        shown = [g for g in groups if g[1].shown]
        spec = self.manager.registry.get(job.agent) if self.manager is not None else None
        picked, res_actions = self._result_extras(spec, job, report)
        url = report_url(self.report_base_url, job.id)
        full = self._full_report_file(job)
        actions: dict[str, ActionCallback] = {}
        if job.report and not url:
            actions[f"Details · {job.id}"] = lambda: self.post_details(job.id)
        extras = bool(shown or res_actions or picked.files or picked.skipped)
        if is_quiet(report, extras):
            await self._post_quiet(job, spec, report, url, actions, full)
        else:
            await self._post_full(job, spec, report, shown, url, actions, full, (picked, res_actions))
        if overrides := self._overrides.pop(job.id, None):
            await self._send_followup(job, "\n".join(overrides))

    async def _post_quiet(
        self,
        job: Job,
        spec: AgentSpec | None,
        report: Report,
        url: str,
        actions: dict[str, ActionCallback],
        full: Path | None,
    ) -> None:
        """Routine result: one muted line (no notification, no Jarvis turn); tap opens the full report."""
        card = quiet_card(agent_icon(job.agent, spec.icon if spec else ""), report, url)
        notice = self._result_notice(job, report, "whenever")
        await self.post(job, card.title, actions=actions or None, card=card, importance="low", notice=notice)
        if full is not None and not url:
            await self.post_files(job, f"📎 full report: {full.name}", [full])

    async def _post_full(
        self,
        job: Job,
        spec: AgentSpec | None,
        report: Report,
        shown: list[tuple[ItemActions, Selection]],
        url: str,
        actions: dict[str, ActionCallback],
        full: Path | None,
        extras: tuple[Picked, list[ItemAction]],
    ) -> None:
        """Full card through Jarvis (his reply is its one paragraph), with decision rows."""
        picked, res_actions = extras
        res_note = ""
        if res_actions or picked.files:
            res_note = (
                f"\nA result card with {len(picked.files)} attached file(s) and buttons "
                f"({', '.join(a.label for a in res_actions) or 'none'}) is shown below your reply; "
                "replying to it requests changes. Do not list the files."
            )
        if full is not None:
            res_note += f"\nThe full report is attached below your reply as {full.name}; be brief."
        item_rows, row_acts, new_jobs = await self._decision_rows(job, shown)
        actions = {**row_acts, **actions}
        card = report_card(
            self._header(job, spec),
            report,
            item_rows + needs_rows(report),
            report_stats(report, *self._labels(spec)),
            url=url,
        )
        card = replace(card, footer=items_footer(report, sum(len(s.shown) for _, s in shown)))
        body = fallback_body(report)
        notice = self._result_notice(job, report, "for_you", body)
        card = replace(card, data={**card.data, "notice": _notice_dict(notice)})
        posted = self._cards[job.id] = _Posted(card)

        async def on_sent(ids: list[str] | None, sent: Card | None) -> None:
            if ids is None or sent is None:  # batched with other notes: post the card ourselves
                sent = replace(card, subtitle=body)
                ids = await self.post(job, report_title(report), actions=actions, card=sent, notice=notice)
            posted.ids, posted.card = list(ids), sent

        await self._push("task_finished", notice.title, notice.body, "/#tasks")
        relayed = False
        if self.relay is not None:
            note = (
                relay_note(job.id, job.agent, report) + (f"\n{items_note(shown)}" if shown else "") + res_note
            )
            extra: dict[str, Any] = {"on_sent": on_sent} if takes_kwarg(self.relay, "on_sent") else {}
            try:
                await self.relay(job.origin_channel, job.origin_chat_id, note, actions, card, **extra)
                relayed = True
            except Exception:
                log.exception("relay failed for job %s", job.id)
        if not relayed:
            text = summary_text(report) or "(no summary)"
            posted.card = replace(card, subtitle=body)
            posted.ids = await self.post(job, text, actions=actions, card=posted.card, notice=notice)
        for new in new_jobs:
            await self.on_started(new)
        if res_actions or picked.files or picked.skipped:
            if full is not None:
                picked.files.append(full)
            await self.post_result_actions(job, report, res_actions, picked)
        elif full is not None:
            await self.post_files(job, f"📎 full report: {full.name}", [full])
        if report.draft:
            await self.post_draft(job, report.draft)

    def _result_notice(self, job: Job, report: Report, tier: str, body: str = "") -> Notice:
        """The one clean notification of a finished job: "<Agent>: <what is done>" and 1-2 short sentences."""
        title = result_title(agent_label(job.agent), report.headline or "", self.lang, "done")
        text = clean(body or fallback_body(report) or report.headline or "")
        # a report is information, not an ask: it stays in the chat (buttons work), not in the action inbox
        return make_notice(  # type: ignore[return-value]
            "report", tier, f"task:{job.id}", title, text, inbox_ask=False
        )

    @staticmethod
    def _header(job: Job, spec: AgentSpec | None) -> str:
        icon = agent_icon(job.agent, spec.icon if spec else "")
        head = f"{icon} {agent_label(job.agent, spec.label if spec else '')}"
        try:
            end, start = datetime.fromisoformat(job.updated_at), datetime.fromisoformat(job.created_at)
            secs = (end - start).total_seconds()
        except (TypeError, ValueError):
            return head
        return f"{head} · {duration_text(secs)}"

    @staticmethod
    def _labels(spec: AgentSpec | None) -> tuple[list[str], dict[str, str]]:
        if spec is None or spec.card is None:
            return [], {}
        return spec.card.report_keys, spec.card.report_labels

    async def _decision_rows(
        self, job: Job, groups: list[tuple[ItemActions, Selection]]
    ) -> tuple[list[CardRow], dict[str, ActionCallback], list[Job]]:
        """One row per shown item (auto actions start now; the others become its buttons)."""
        rows: list[CardRow] = []
        acts: dict[str, ActionCallback] = {}
        new_jobs: list[Job] = []
        entries = [(cfg, item) for cfg, sel in groups for item in sel.shown]
        for idx, (cfg, item) in enumerate(entries):
            started, jobs = await self._run_auto(job, cfg, item)
            new_jobs += jobs
            buttons = []
            for a in available(cfg, item):
                if a.auto:
                    continue
                b = button_for(a, item)
                if not b.action:  # a callback: unique key per row
                    b = CardButton(a.label, f"{a.label} · {idx + 1}")
                    acts[b.action] = lambda a=a, i=idx, c=cfg, it=item: self._row_choice(job, c, i, it, a)
                buttons.append(b)
            rows.append(item_row(cfg, item, buttons, started))
        return rows, acts, new_jobs

    async def _row_choice(
        self, job: Job, cfg: ItemActions, idx: int, item: dict[str, str], action: ItemAction
    ) -> None:
        key = (job.id, idx)
        if key in self._item_choices:
            return
        self._item_choices[key] = action.label
        chosen = ack_text(action)
        goal = goal_for(action, item)
        new: Job | None = None
        if goal is not None and self.manager is not None:
            try:
                new = await self._start_action(job, action, goal)
            except DelegationError as e:
                del self._item_choices[key]
                await self.post(job, f"could not start: {e}")
                return
            chosen += f" — task {new.id} started"
        await self._mark_row(job, idx, chosen)
        if new is not None:
            await self.on_started(new)

    async def _mark_row(self, job: Job, idx: int, chosen: str) -> None:
        """Grey out the answered row; the card's other rows stay usable."""
        posted = self._cards.get(job.id)
        if posted is None or not posted.ids or idx >= len(posted.card.rows):
            await self.post(job, chosen)
            return
        rows = list(posted.card.rows)
        rows[idx] = replace(rows[idx], done=chosen, buttons=[])
        open_rows = any(r.buttons for r in rows if not r.done)
        chip = posted.card.chip if open_rows or posted.card.chip == CHIP_FAILED else CHIP_DONE
        posted.card = replace(posted.card, rows=rows, chip=chip)
        await self._edit_card(job, posted.ids, posted.card, keep_open=open_rows)

    def _full_report_file(self, job: Job) -> Path | None:
        """The report as a file when it is long (> ATTACH_CHARS) and a writer is set; errors are logged."""
        if self.report_file is None or len(report_text(job)) <= ATTACH_CHARS:
            return None
        try:
            return self.report_file(job)
        except Exception:
            log.exception("could not save the full report of job %s", job.id)
            return None

    async def _report_failure(self, job: Job) -> None:
        """Template failure note posted directly (no master-agent turn, so it arrives even if that fails)."""
        text = failure_text(job.error)
        title = result_title(agent_label(job.agent), "", self.lang, "failed")
        notice = make_notice("report", "for_you", f"task:{job.id}", title, clean(job.error or "", 140))
        await self.post(job, text, notice=notice)
        await self._push("task_finished", title, notice.body if notice else "", "/#tasks")

    # ---- result attachments and result actions -------------------------------------

    @staticmethod
    def _result_extras(spec: AgentSpec | None, job: Job, report: Report) -> tuple[Picked, list[ItemAction]]:
        if spec is None or spec.card is None:
            return Picked(), []
        picked = pick_files(report.items, spec.path, spec.card.attach) if report.items else Picked()
        if report.status == "failed":
            return picked, []
        acts = usable(actions_for(spec.card.result_actions, job.mode), report_fields(report))
        return picked, acts

    async def post_result_actions(
        self, job: Job, report: Report, actions: list[ItemAction], picked: Picked
    ) -> None:
        """Result card with the mode's buttons (replying to it = follow-up with changes), then the files."""
        footer = f"{job.agent} · {job.id} · result"
        card = result_actions_card(report, actions, footer, picked)
        ids: list[str] = []
        acts: dict[str, ActionCallback] = {
            a.label: (lambda a=a: self._result_choice(job, report, a, picked, footer, ids)) for a in actions
        }
        text = "\n".join(x for x in (card.title, card.subtitle) if x)
        ids += await self.post(job, text, "result", actions=acts, card=card)
        if picked.files:
            names = ", ".join(p.name for p in picked.files)
            await self.post_files(job, f"📎 {names}", picked.files)

    async def post_files(self, job: Job, text: str, files: list[Path]) -> list[str]:
        """Upload `files` with `text`, plus the file buttons (`file_actions`) when set."""
        acts = None
        if self.file_actions is not None:

            async def notify(msg: str) -> None:
                await self.post(job, msg)

            try:
                acts = self.file_actions(files, notify) or None
            except Exception:
                log.exception("file buttons failed for job %s", job.id)
        return await self.post(job, text, "result", actions=acts, files=files)

    async def _result_choice(
        self, job: Job, report: Report, action: ItemAction, picked: Picked, footer: str, ids: list[str]
    ) -> None:
        key = (job.id, -1)
        if key in self._item_choices:
            return
        self._item_choices[key] = action.label
        chosen = ack_text(action) if action.goal or action.ack else f"✓ {action.label}"
        goal = goal_for(action, report_fields(report))
        if goal is not None and self.manager is not None:
            try:
                new = await self._start_action(job, action, goal)
            except DelegationError as e:
                del self._item_choices[key]
                await self.post(job, f"could not start: {e}")
                return
            chosen += f" — task {new.id} started"
            await self._edit_item(job, ids, result_actions_card(report, [], footer, picked, chosen))
            await self.on_started(new)
            return
        await self._edit_item(job, ids, result_actions_card(report, [], footer, picked, chosen))

    # ---- report items with decision buttons ----------------------------------------

    def _item_actions(self, job: Job) -> list[ItemActions]:
        return item_action_sets(self.manager.registry.get(job.agent) if self.manager is not None else None)

    async def _start_action(self, job: Job, action: ItemAction, goal: str) -> Job:
        """Delegate an action's goal (to `action.agent` or the job's agent) with its context exports."""
        assert self.manager is not None
        target = action.agent or job.agent
        spec = self.manager.registry.get(target)
        mode = action.mode if spec is not None and action.mode in spec.models else None
        task = with_context(goal, self.manager.registry, action.context_exports)
        return await self.manager.start(target, task, job.origin_channel, job.origin_chat_id, mode=mode)

    async def _quiet_items(self, job: Job) -> None:
        """Quiet (routine) jobs: item cards only for items picked by a typed set (one with a filter)."""
        if job.status != "done":
            return
        report = self.report_of(job)
        sets = [c for c in self._item_actions(job) if c.item_filter]
        groups = select_all(sets, report.items) if sets and report.items else []
        groups = [(c, s) for c, s in groups if s.shown]
        if groups:
            await self.post_item_groups(job, groups)

    async def post_item_groups(self, job: Job, groups: list[tuple[ItemActions, Selection]]) -> None:
        """One card per shown item; `auto` actions start right away, a click starts the action's
        delegation, sends its say-text, or just acknowledges."""
        entries = [(cfg, item) for cfg, sel in groups for item in sel.shown]
        for idx, (cfg, item) in enumerate(entries):
            footer = f"{job.agent} · {job.id} · {idx + 1}/{len(entries)}"
            started, new_jobs = await self._run_auto(job, cfg, item)
            card = item_card(cfg, item, footer, started=started)
            ids: list[str] = []
            acts: dict[str, ActionCallback] = {
                a.label: (lambda a=a, i=idx, c=cfg, it=item, f=footer, ids=ids, st=started: self._item_choice(
                    job, c, i, it, a, f, ids, st
                ))
                for a in available(cfg, item)
                if not a.auto and not a.say
            }  # fmt: skip
            text = "\n".join(x for x in (card.title, card.subtitle) if x)
            ids += await self.post(job, text, "item", actions=acts, card=card)
            for new in new_jobs:
                await self.on_started(new)

    async def _run_auto(
        self, job: Job, cfg: ItemActions, item: dict[str, str]
    ) -> tuple[list[str], list[Job]]:
        started: list[str] = []
        jobs: list[Job] = []
        if self.manager is None:
            return started, jobs
        for a in auto_actions(cfg, item):
            goal = goal_for(a, item)
            assert goal is not None
            try:
                new = await self._start_action(job, a, goal)
            except DelegationError as e:
                started.append(f"{a.label} — could not start: {short(str(e), 80)}")
                continue
            started.append(f"{a.label} — task {new.id}")
            jobs.append(new)
        return started, jobs

    async def _item_choice(
        self,
        job: Job,
        cfg: ItemActions,
        idx: int,
        item: dict[str, str],
        action: ItemAction,
        footer: str,
        ids: list[str],
        started: list[str] | None = None,
    ) -> None:
        key = (job.id, idx)
        if key in self._item_choices:
            return
        self._item_choices[key] = action.label
        chosen = ack_text(action)
        goal = goal_for(action, item)
        if goal is not None and self.manager is not None:
            try:
                new = await self._start_action(job, action, goal)
                chosen += f" — task {new.id} started"
            except DelegationError as e:
                del self._item_choices[key]
                await self.post(job, f"could not start: {e}")
                return
            await self._edit_item(job, ids, item_card(cfg, item, footer, chosen, started))
            await self.on_started(new)
            return
        await self._edit_item(job, ids, item_card(cfg, item, footer, chosen, started))

    async def _edit_item(self, job: Job, ids: list[str], card: Card) -> None:
        await self._edit_card(job, ids, card)

    async def _edit_card(self, job: Job, ids: list[str], card: Card, keep_open: bool = False) -> None:
        """Show the choice on the card (buttons gone, or with `keep_open` only the answered row's);
        plain-text edit for channels without cards."""
        if not ids:
            return
        channel = self.channels.get(job.origin_channel)
        try:
            edit_card = getattr(channel, "edit_card", None)
            if edit_card is not None:
                extra = {"keep_open": True} if keep_open and takes_kwarg(edit_card, "keep_open") else {}
                await edit_card(job.origin_chat_id, ids[-1], card, **extra)
                return
            edit = getattr(channel, "edit", None)
            if edit is not None:
                await edit(job.origin_chat_id, ids[-1], f"{self.prefix(job)}{card.title}\n{card.subtitle}")
        except Exception:
            log.exception("could not update item card of job %s", job.id)

    # ---- email drafts ------------------------------------------------------------

    async def post_draft(self, job: Job, draft: dict[str, str]) -> None:
        """Draft preview with Done / Revise / Discard; replying to it asks for a revision."""
        jid = job.id
        actions: dict[str, ActionCallback] = {
            "Done": lambda: self.post(job, "👍 kept in Drafts."),
            "Revise": lambda: self._ask_revision(jid),
            "Discard": lambda: self.draft_followup(jid, DISCARD_TEXT.format(ref=draft_ref(draft)), draft),
        }
        await self.post(job, draft_preview(draft), "draft", actions=actions)

    async def _ask_revision(self, job_id: str) -> None:
        job = self.manager.store.get(job_id) if self.manager is not None else None
        if job is not None:
            await self.post(job, "✏️ Reply to this message with your changes.", "revise")

    async def draft_followup(self, job_id: str, text: str, draft: dict[str, str]) -> str:
        """Send a Revise/Discard follow-up; the one Drafts->Trash move it needs is pre-approved."""
        if self.manager is None:
            return "No manager."
        try:
            reply = await self.manager.send(job_id, text, preapprove=TrashDraft(uid=draft.get("uid") or None))
        except Exception as e:
            log.exception("draft follow-up failed for job %s", job_id)
            reply = f"could not send: {e}"
        job = self.manager.store.get(job_id)
        if job is not None and reply != "Sent.":
            await self.post(job, reply)
        return reply

    async def _send_followup(self, job: Job, text: str) -> None:
        if self.manager is None:
            return
        try:
            await self.manager.send(job.id, text)
        except Exception:
            log.exception("could not send follow-up to job %s", job.id)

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
        job_id, kind = hit
        fut = self._asks.get(job_id)
        if fut is not None and not fut.done():
            fut.set_result(msg.text)
            return True
        text = msg.text
        if kind in DRAFT_KINDS:
            job = self.manager.store.get(job_id)
            draft = self.report_of(job).draft if job is not None else None
            if draft:
                await self.draft_followup(
                    job_id, REVISE_TEXT.format(ref=draft_ref(draft), changes=msg.text), draft
                )
                return True
        if kind == "auto":
            text = f"The user overrides the answer Jarvis gave to your question: {msg.text}"
            job = self.manager.store.get(job_id)
            if job is not None and job.status in ACTIVE:
                self._overrides.setdefault(job_id, []).append(text)
                await self.post(job, "noted; passed to the agent when this run ends.", chat_id=msg.chat_id)
                return True
        reply = await self.manager.send(job_id, text)
        job = self.manager.store.get(job_id)
        if job is not None:
            await self.post(job, reply, chat_id=msg.chat_id)
        return True

    def shutdown_futures(self) -> None:
        for fut in self._asks.values():
            if not fut.done():
                with contextlib.suppress(Exception):
                    fut.set_result(NO_ANSWER)
