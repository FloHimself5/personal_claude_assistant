"""JobManager: runs delegated tasks as separate Claude SDK sessions in a project folder."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolUseBlock,
    create_sdk_mcp_server,
    tool,
)

from ..core.limits import DailyBudget, Hold, RunSlots, run_slot
from ..core.models import Answered
from ..usage.credits import CreditStore, record_credit_state
from ..usage.events import UsageStore
from ..usage.plan import RateLimitStore
from ..util.child_env import withheld_env
from .live import (
    WAIT_ANSWER,
    WAIT_APPROVAL,
    LiveJobs,
    Pending,
    describe_tool,
    input_summary,
    scrub,
    short,
)
from .preapprove import TrashDraft
from .registry import (
    Action,
    AgentSpec,
    decide,
    model_for,
    resolve_mcp_servers,
    user_denied,
    user_denied_message,
)
from .report import MODE_NOTES, REPORT_SPEC, parse_report, summary_text
from .store import ACTIVE, Job, JobStore

log = logging.getLogger(__name__)

ERROR_MAX = 300
ASK_TOOL = "mcp__assistant__ask_user"
PROGRESS_TOOL = "mcp__assistant__progress"

TASK_PROMPT = (
    "You were started by the user's personal assistant (no terminal; the user reads your questions in a "
    "chat). Follow this folder's CLAUDE.md and session notes as in a normal session. Ask questions "
    "only via the ask_user tool (pass options when there are clear choices). Optional: call progress "
    'with a few words at milestones (e.g. "3/5 folders"). Don\'t create artifact pages or open browsers '
    "unless the task says so. When done, update your notes/logs as your rules require.\n"
    + REPORT_SPEC.replace("{", "{{").replace("}", "}}")
    + "\n\nTask: {task}"
)


RESUME_PROMPT = (
    "The run was interrupted by a restart. Check what was already done and continue the task; "
    "don't repeat finished moves."
)
MAX_ATTEMPTS = 2
"""Runs of one request (the first run plus automatic recoveries); then a restart asks the user."""
RESUME_MAX_AGE = timedelta(hours=6)
SHUTDOWN_GRACE = 10.0
"""Seconds a stop waits for running jobs to finish before they are interrupted."""
CHECKPOINT_EVERY = 5.0
"""Seconds between persisted tool-step checkpoints of one job (progress notes are always saved)."""
DROPPED_ERROR = "dropped after a restart"


@dataclass
class DelegationLimits:
    max_concurrent: int = 2
    default_max_turns: int = 20
    default_max_budget_usd: float = 1.0
    daily_budget_usd: float = 5.0
    max_buffer_mb: float = 20
    """SDK reader limit for one message; the SDK default (1 MB) breaks on Read of large PDFs."""
    models: dict[str, str] = field(default_factory=dict)
    """Model aliases (`delegation.models`) for agents.yaml and created agents."""


@dataclass
class Progress:
    """Live state of a running job (zero model tokens: fed from the SDK stream)."""

    tools: int = 0
    step: str = ""
    note: str = ""
    started: float = field(default_factory=time.monotonic)


class JobEvents(Protocol):
    async def ask_user(self, job: Job, question: str, options: list[str] | None = None) -> str: ...
    async def request_approval(self, job: Job, tool_name: str, tool_input: dict[str, Any]) -> str:
        """Returns "allow", "allow_rest" or "deny"."""
        ...

    async def on_finished(self, job: Job) -> None: ...
    async def on_resumed(self, job: Job) -> None:
        """A job interrupted by a restart is being resumed (or run again: ``job.recovery``)."""
        ...

    # Optional: ``async def on_interrupted(self, job) -> None`` offers Retry / Drop for a job a restart
    # stopped and that cannot safely continue on its own (without it: ``on_finished``).


@dataclass
class RunOutcome:
    sdk_session_id: str | None = None
    turns: int = 0
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    summary: str = ""
    is_error: bool = False
    error: str | None = None
    usage: dict | None = None
    model: str | None = None
    """The model that really answered."""


@dataclass
class RunHooks:
    """What a session runner may call; they handle the waiting/running status around user interaction."""

    ask_user: Callable[..., Awaitable[str]]
    """(question, options=None) -> answer."""
    request_approval: Callable[[str, dict[str, Any]], Awaitable[str]]
    on_session: Callable[[str], None] | None = None
    """Report the SDK session id as soon as it is known (so an interrupted run can be resumed)."""
    on_tool: Callable[..., Awaitable[None]] | None = None
    """A tool call started: (name, tool_input=None)."""
    on_message: Callable[[str], None] | None = None
    """An assistant message (one turn) arrived: its visible text ("" if none)."""
    on_note: Callable[[str], Awaitable[None]] | None = None
    """The agent called the progress tool."""


SessionRunner = Callable[[Job, AgentSpec, str, RunHooks], Awaitable[RunOutcome]]


class DelegationError(Exception):
    """User-presentable refusal (unknown agent, budget, ...)."""


def describe_error(e: BaseException) -> str:
    """Readable one-liner for an exception (unwraps exception groups, adds process stderr)."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    text = f"{type(e).__name__}: {e}".strip().rstrip(":")
    stderr = getattr(e, "stderr", None)
    if stderr:
        text += f" ({' '.join(str(stderr).split())})"
    return scrub(text)[:ERROR_MAX]  # shown in chat ("failed: …"): no secrets, home folder as ~


def job_spec(spec: AgentSpec, job: Job) -> AgentSpec:
    """The spec a job runs with: its workdir (if any) as path, its mode's limits as caps."""
    update: dict[str, Any] = {}
    if job.workdir:
        update["path"] = Path(job.workdir)
    lim = spec.mode_limits.get(job.mode or "")
    if lim is not None:
        if lim.max_budget_usd is not None:
            update["max_budget_usd"] = lim.max_budget_usd
        if lim.max_turns is not None:
            update["max_turns"] = lim.max_turns
    return spec.model_copy(update=update) if update else spec


def _local_midnight() -> datetime:
    return datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)


class JobManager:
    def __init__(
        self,
        registry: dict[str, AgentSpec],
        store: JobStore,
        limits: DelegationLimits,
        events: JobEvents,
        session_runner: SessionRunner | None = None,
        default_action: Action = "confirm",
        usage_store: UsageStore | None = None,
        rate_limit_store: RateLimitStore | None = None,
        credit_store: CreditStore | None = None,
        run_slots: RunSlots | None = None,
        budget: DailyBudget | None = None,
    ) -> None:
        """run_slots: cross-process cap on Claude runs shared with the other instances (None: none);
        budget: this instance's daily soft cap; once reached no new jobs start."""
        self.run_slots = run_slots
        self.budget = budget
        self._holds: dict[str, Hold] = {}
        self.credit_store = credit_store
        self.rate_limit_store = rate_limit_store
        self.usage_store = usage_store
        self.default_action = default_action
        self.role = "admin"
        """``user``: shell/code/repo/system tools are denied (registry.user_denied) before any rule."""
        self.admin_name = ""
        self.user_enabled_tools: list[str] = []
        self._allow_rest: dict[str, set[str]] = {}
        self._preapproved: dict[str, list[TrashDraft]] = {}
        """job_id -> one-shot approvals from a button click (cleared when the run ends)."""
        self.registry = registry
        self.store = store
        self.limits = limits
        self.events = events
        self._runner = session_runner or self._sdk_runner
        self._sem = asyncio.Semaphore(max(1, limits.max_concurrent))
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._clients: dict[str, ClaudeSDKClient] = {}
        self._stopping = False
        self.shutdown_grace = SHUTDOWN_GRACE
        self._checkpointed: dict[str, float] = {}
        self.progress: dict[str, Progress] = {}
        self.live = LiveJobs()
        """Live activity per job for the app (in memory; see delegation.live)."""
        self.watchdog: Any = None
        """delegation.watchdog.Watchdog, when enabled (set by the app wiring)."""

    # ---- public API -------------------------------------------------------

    async def start(
        self,
        agent_name: str,
        task: str,
        origin_channel: str,
        origin_chat_id: str,
        quiet: bool = False,
        mode: str | None = None,
        workdir: str | None = None,
    ) -> Job:
        """Start a job; `workdir` runs it in that folder instead of the agent path (rules apply there)."""
        if agent_name not in self.registry:
            known = ", ".join(self.registry) or "none"
            raise DelegationError(f"Unknown agent '{agent_name}'. Known: {known}.")
        models = self.registry[agent_name].models
        if mode and mode not in models:
            known = ", ".join(models) or "none"
            raise DelegationError(f"Agent '{agent_name}' has no mode '{mode}'. Modes: {known}.")
        self._check_stopping()
        self._check_budget()
        job = self.store.create(
            agent_name, task, origin_channel, origin_chat_id, quiet=quiet, mode=mode or None, workdir=workdir
        )
        self._spawn(job.id, self._task_prompt(job))
        return job

    def _task_prompt(self, job: Job) -> str:
        """The first prompt of a job (also a fresh re-run after a restart)."""
        note = MODE_NOTES.get(job.mode or "")
        brief = job.task + (f"\n{note}" if note else "")
        spec = self.registry.get(job.agent)
        if spec is not None and (extra := spec.instructions.strip()):
            brief += f"\n\nStanding instructions for this agent:\n{extra}"
        return TASK_PROMPT.format(task=brief)

    async def send(self, job_id: str, message: str, preapprove: TrashDraft | None = None) -> str:
        """Follow-up to a finished job. `preapprove`: one scoped tool call the user already approved."""
        job = self.store.get(job_id)
        if job is None:
            return "Unknown job."
        if job.status in ("queued", "running", "waiting"):
            return "Job is busy; wait until it finishes or answers a question."
        if not job.sdk_session_id:
            return "Job has no session to resume."
        self._check_stopping()
        self._check_budget()
        self.store.update(
            job_id, status="queued", error=None, attempts=0, recovery=None, interrupted_from=None
        )
        if preapprove is not None:
            self._preapproved.setdefault(job_id, []).append(preapprove)
        self._spawn(job_id, message)
        return "Sent."

    async def cancel(self, job_id: str) -> bool:
        job = self.store.get(job_id)
        if job is None or job.status not in ("queued", "running", "waiting"):
            return False
        client = self._clients.get(job_id)
        if client is not None:
            with contextlib.suppress(Exception):
                await client.interrupt()
        task = self._tasks.get(job_id)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        job = self.store.update(job_id, status="cancelled")
        if job is not None:
            self.live.finished(job)
            try:
                await self.events.on_finished(job)
            except Exception:
                log.exception("on_finished failed for job %s", job_id)
        return True

    async def retry(self, job_id: str, mode: str | None = None, goal: str | None = None) -> Job:
        """Cancel the job if active and start its agent again with the same task (optionally a corrected
        mode and/or goal = the task's first line), reporting to the same place."""
        job = self.store.get(job_id)
        if job is None:
            raise DelegationError("Unknown task.")
        if job.agent not in self.registry:
            raise DelegationError(f"Agent '{job.agent}' no longer exists.")
        mode = (mode or "").strip() or job.mode
        models = self.registry[job.agent].models
        if mode and mode not in models:
            known = ", ".join(models) or "none"
            raise DelegationError(f"Agent '{job.agent}' has no mode '{mode}'. Modes: {known}.")
        task = job.task
        if goal and goal.strip():
            task = "\n".join([goal.strip(), *job.task.split("\n")[1:]])
        if job.status in ACTIVE:
            await self.cancel(job_id)
        return await self.start(
            job.agent,
            task,
            job.origin_channel,
            job.origin_chat_id,
            quiet=job.quiet,
            mode=mode,
            workdir=job.workdir,
        )

    async def shutdown(self, grace: float | None = None) -> None:
        """Process stop: no new run starts; running jobs get `grace` seconds (default ``shutdown_grace``)
        to finish, then every active job becomes `interrupted` (silently) with the status it had, so the
        next start can recover it (``resume_interrupted``)."""
        self._stopping = True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (self.shutdown_grace if grace is None else grace)
        while (left := deadline - loop.time()) > 0:
            running = [
                t
                for jid, t in self._tasks.items()
                if not t.done() and (j := self.store.get(jid)) is not None and j.status == "running"
            ]
            if not running:
                break
            await asyncio.wait(running, timeout=min(left, 0.5))
        for job in self.store.list_status(*ACTIVE):
            prev = job.status
            client = self._clients.get(job.id)
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.interrupt()
            task = self._tasks.get(job.id)
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            self.store.update(job.id, status="interrupted", interrupted_from=prev)

    def mark_stale_interrupted(self) -> int:
        """At startup (before any new job): jobs left active by a crashed process count as interrupted."""
        stale = self.store.list_status(*ACTIVE)
        for job in stale:
            self.store.update(job.id, status="interrupted", interrupted_from=job.status)
        return len(stale)

    def _recovery_plan(self, job: Job, now: datetime, max_age: timedelta) -> str:
        """requeue | resume | rerun | ask | drop for a job a restart interrupted."""
        spec = self.registry.get(job.agent)
        if spec is None:
            return "ask"
        try:
            age = now - datetime.fromisoformat(job.updated_at)
        except ValueError:
            age = max_age
        if age >= max_age:
            return "ask"
        try:
            self._check_budget()
        except DelegationError:
            return "ask"
        prev = job.interrupted_from or "running"
        if prev == "queued":
            return "requeue"  # never ran this attempt: safe to start
        if job.attempts >= MAX_ATTEMPTS:
            return "ask"
        if prev == "waiting" and job.sdk_session_id:
            return "resume"  # it waited for the user, the tool did not run: continue, it asks again
        if spec.on_restart == "rerun":
            return "resume" if job.sdk_session_id else "rerun"
        return spec.on_restart

    async def resume_interrupted(self, max_age: timedelta = RESUME_MAX_AGE) -> list[str]:
        """After a restart: run interrupted jobs again where that is safe (queued: start; waiting: continue
        the session; running: the agent's ``on_restart``), drop or offer Retry / Drop for the rest. A job
        already offered to the user is left alone. Returns the ids that run again."""
        started: list[str] = []
        now = datetime.now(UTC)
        for job in self.store.list_status("interrupted"):
            if job.recovery == "interrupted" or self._busy(job.id):
                continue
            plan = self._recovery_plan(job, now, max_age)
            if plan in ("requeue", "resume", "rerun"):
                if await self._relaunch(job.id, plan) is not None:
                    started.append(job.id)
            elif plan == "drop":
                dropped = self.store.update(
                    job.id, status="cancelled", recovery="dropped", error=DROPPED_ERROR, interrupted_from=None
                )
                if dropped is not None:
                    self.live.finished(dropped)
                    await self._notify(self.events.on_finished, dropped)
            else:
                await self._offer(job)
        return started

    def _busy(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        return task is not None and not task.done()

    async def _relaunch(self, job_id: str, plan: str) -> Job | None:
        """Run an interrupted job again: requeue (its stored prompt), resume (its session) or rerun (from
        scratch). Checks the status first, so a job never runs twice."""
        job = self.store.get(job_id)
        if job is None or job.status != "interrupted" or self._busy(job_id):
            return None
        common: dict[str, Any] = {"status": "queued", "error": None, "interrupted_from": None}
        if plan == "requeue":
            prompt = job.prompt or self._task_prompt(job)
            if job.recovery in (None, "interrupted"):
                common["recovery"] = "requeued"  # a queued resume stays "resumed"
            updated = self.store.update(job_id, **common)
        elif plan == "resume":
            prompt = RESUME_PROMPT
            if job.checkpoint:
                prompt += f"\nLast progress before the restart: {job.checkpoint}"
            updated = self.store.update(job_id, **common, recovery="resumed", resumes=job.resumes + 1)
        else:
            prompt = self._task_prompt(job)
            updated = self.store.update(
                job_id,
                **common,
                recovery="rerun",
                sdk_session_id=None,
                checkpoint=None,
                checkpoint_at=None,
                resumes=job.resumes + 1,
            )
        assert updated is not None
        self._spawn(job_id, prompt)
        if plan != "requeue" and not updated.quiet:
            await self._notify(self.events.on_resumed, updated)
        return updated

    async def _offer(self, job: Job) -> None:
        """Leave the job interrupted and offer Retry / Drop (once: ``recovery`` = interrupted)."""
        updated = self.store.update(job.id, recovery="interrupted")
        assert updated is not None
        self.live.finished(updated)
        call = getattr(self.events, "on_interrupted", None) or self.events.on_finished
        await self._notify(call, updated)

    async def retry_interrupted(self, job_id: str) -> str:
        """The user's Retry on an interrupted job: continue its session, else run it again."""
        job = self.store.get(job_id)
        if job is None:
            return "Unknown task."
        if job.status != "interrupted" or self._busy(job_id):
            return "Already handled."
        if job.agent not in self.registry:
            return f"Agent '{job.agent}' no longer exists."
        try:
            self._check_stopping()
            self._check_budget()
        except DelegationError as e:
            return str(e)
        if job.interrupted_from == "queued":
            plan = "requeue"
        else:
            plan = "resume" if job.sdk_session_id else "rerun"
        self.store.update(job_id, attempts=0)  # a deliberate retry starts a new request
        return "Started again." if await self._relaunch(job_id, plan) is not None else "Already handled."

    async def drop_interrupted(self, job_id: str) -> str:
        """The user's Drop on an interrupted job."""
        job = self.store.get(job_id)
        if job is None:
            return "Unknown task."
        if job.status != "interrupted" or self._busy(job_id):
            return "Already handled."
        dropped = self.store.update(
            job_id, status="cancelled", recovery="dropped", error=DROPPED_ERROR, interrupted_from=None
        )
        if dropped is not None:
            self.live.finished(dropped)
        return "Dropped."

    async def _notify(self, call: Callable[[Job], Awaitable[None]], job: Job) -> None:
        try:
            await call(job)
        except Exception:
            log.exception("job event failed for job %s", job.id)

    async def wait(self, job_id: str) -> None:
        """Wait for the current run of a job (mainly for tests)."""
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.shield(task)

    # ---- internals ----------------------------------------------------------

    def _check_stopping(self) -> None:
        if self._stopping:
            raise DelegationError("Jarvis is restarting; ask again in a moment.")

    def _check_budget(self) -> None:
        if self.budget is not None and self.budget.reached():
            raise DelegationError(self.budget.notice())
        spent = self.store.cost_since(_local_midnight())
        if spent >= self.limits.daily_budget_usd:
            raise DelegationError(
                f"Daily delegation budget reached (${spent:.2f} of ${self.limits.daily_budget_usd:.2f})."
            )

    def _spawn(self, job_id: str, prompt: str) -> None:
        if (job := self.store.update(job_id, prompt=prompt)) is not None:
            self.live.queued(job)
        self._tasks[job_id] = asyncio.create_task(self._run_job(job_id, prompt))

    def _set_status(self, job_id: str, status: str, waiting_for: str | None = None) -> Job:
        job = self.store.update(job_id, status=status)
        assert job is not None
        self.live.status(job_id, status, waiting_for)
        return job

    async def _run_job(self, job_id: str, prompt: str) -> None:
        job = self.store.get(job_id)
        assert job is not None
        spec = job_spec(self.registry[job.agent], job)
        hooks = RunHooks(
            ask_user=lambda q, opts=None: self._interact(
                job_id,
                lambda j: self.events.ask_user(j, q, opts) if opts else self.events.ask_user(j, q),
                WAIT_ANSWER,
                Pending("question", 0.0, summary=short(q, 300), options=list(opts or [])),
            ),
            request_approval=lambda t, i: self._interact(
                job_id,
                lambda j: self.events.request_approval(j, t, i),
                WAIT_APPROVAL,
                Pending("approval", 0.0, tool=t, summary=input_summary(i)),
            ),
            on_session=lambda sid: self._remember_session(job_id, sid),
            on_tool=lambda name, tool_input=None: self._progress(job_id, step=name, tool_input=tool_input),
            on_message=lambda text: self.live.message(job_id, text),
            on_note=lambda text: self._progress(job_id, note=text),
        )
        try:
            async with self._sem, run_slot(self.run_slots, label=f"job {job_id}") as hold:
                if hold is not None:
                    self._holds[job_id] = hold
                if self._stopping:  # the stop began while queued: never start a run now
                    raise asyncio.CancelledError
                started = self.store.get(job_id)
                assert started is not None
                self.store.update(job_id, attempts=started.attempts + 1)
                job = self._set_status(job_id, "running")
                self.progress[job_id] = Progress()
                out = await self._runner(job, spec, prompt, hooks)
            job = self.store.get(job_id)
            assert job is not None
            failed = out.is_error
            if self.usage_store is not None:
                try:
                    self.usage_store.record(
                        "agent",
                        job_id,
                        model_for(spec, job.mode, self.limits.models),
                        out.usage,
                        out.cost_usd,
                        agent=job.agent,
                        answered=out.model,
                    )
                except Exception:
                    log.exception("could not record usage")
            if out.cost_usd:
                self.store.add_run(job_id, out.cost_usd)
            job = self.store.update(
                job_id,
                status="failed" if failed else "done",
                sdk_session_id=out.sdk_session_id or job.sdk_session_id,
                turns=job.turns + out.turns,
                cost_usd=job.cost_usd + out.cost_usd,
                input_tokens=job.input_tokens + out.input_tokens,
                output_tokens=job.output_tokens + out.output_tokens,
                error=(out.error or "error")[:ERROR_MAX] if failed else None,
                **self._report_fields(out.summary),
            )
        except asyncio.CancelledError:
            # A restart is not the user's /cancel: keep the job resumable.
            if self._stopping:
                now = self.store.get(job_id)
                prev = now.status if now is not None and now.status in ACTIVE else "running"
                self.store.update(job_id, status="interrupted", interrupted_from=prev)
            else:
                self.store.update(job_id, status="cancelled")
            return  # cancel() reports; the caller is not notified twice
        except Exception as e:
            log.exception("job %s failed", job_id)
            job = self.store.update(job_id, status="failed", error=describe_error(e))
        finally:
            self._holds.pop(job_id, None)
            self._clients.pop(job_id, None)
            self._allow_rest.pop(job_id, None)
            self._preapproved.pop(job_id, None)
            self.progress.pop(job_id, None)
            self._checkpointed.pop(job_id, None)
        assert job is not None
        self.live.finished(job)
        try:
            await self.events.on_finished(job)
        except Exception:
            log.exception("on_finished failed for job %s", job_id)

    @staticmethod
    def _report_fields(text: str) -> dict[str, Any]:
        if not text:
            return {"summary": None, "report": None, "report_json": None}
        report = parse_report(text)
        return {"summary": summary_text(report), "report": text, "report_json": report.to_json()}

    async def _progress(
        self,
        job_id: str,
        step: str | None = None,
        note: str | None = None,
        tool_input: dict[str, Any] | None = None,
    ) -> None:
        p = self.progress.get(job_id)
        if p is None:
            return
        if step is not None:
            p.tools += 1
            p.step = step.rsplit("__", 1)[-1]
            self.live.tool(job_id, step, tool_input)
        if note is not None:
            p.note = " ".join(note.split())[:80]
            self.live.note(job_id, note)
            self._checkpoint(job_id, p.note, force=True)
        elif step is not None:
            self._checkpoint(job_id, describe_tool(step, tool_input))
        call = getattr(self.events, "on_progress", None)
        job = self.store.get(job_id)
        if call is not None and job is not None:
            try:
                await call(job, p)
            except Exception:
                log.exception("on_progress failed for job %s", job_id)

    def _checkpoint(self, job_id: str, text: str, force: bool = False) -> None:
        """Persist the job's last progress (throttled), so a restart knows where it stood."""
        now = time.monotonic()
        if not text or (not force and now - self._checkpointed.get(job_id, -1e9) < CHECKPOINT_EVERY):
            return
        self._checkpointed[job_id] = now
        try:
            self.store.update(
                job_id, checkpoint=short(text, 120), checkpoint_at=datetime.now(UTC).isoformat()
            )
        except Exception:
            log.exception("could not save the checkpoint of job %s", job_id)

    def _remember_session(self, job_id: str, sid: str) -> None:
        job = self.store.get(job_id)
        if sid and job is not None and job.sdk_session_id != sid:
            self.store.update(job_id, sdk_session_id=sid)

    async def _interact(
        self,
        job_id: str,
        call: Callable[[Job], Awaitable[Any]],
        waiting_for: str | None = None,
        pending: Pending | None = None,
    ) -> Any:
        job = self._set_status(job_id, "waiting", waiting_for)
        if pending is not None:
            pending.since = self.live.clock()
            self.live.set_pending(job_id, pending)
        hold = self._holds.get(job_id)
        if hold is not None:
            hold.pause()  # no model call while the user decides: let the other instances run
        try:
            return await call(job)
        finally:
            if hold is not None:
                await hold.resume()
            self._set_status(job_id, "running")

    def use_preapproval(self, job_id: str, tool_name: str, tool_input: dict[str, Any]) -> bool:
        """True (and consumed) when a pending one-shot approval of this job covers the call."""
        pending = self._preapproved.get(job_id, [])
        for p in pending:
            if p.matches(tool_name, tool_input):
                if p.consume(tool_input):
                    pending.remove(p)
                try:
                    self.store.add_approval(job_id, tool_name, "preapproved")
                except Exception:
                    log.exception("could not log approval")
                return True
        return False

    # ---- real SDK runner ----------------------------------------------------

    def _build_options(self, job: Job, spec: AgentSpec, hooks: RunHooks) -> ClaudeAgentOptions:
        @tool(
            "ask_user",
            "Ask the user a question and wait for the answer.",
            {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["question"],
            },
        )
        async def ask_user(args: dict[str, Any]) -> dict[str, Any]:
            opts = [str(o) for o in args.get("options") or [] if str(o).strip()][:5]
            answer = await hooks.ask_user(str(args.get("question", "")), opts or None)
            return {"content": [{"type": "text", "text": answer}]}

        @tool(
            "progress",
            "Optional: a few words of progress for the user's live status line.",
            {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        )
        async def progress(args: dict[str, Any]) -> dict[str, Any]:
            if hooks.on_note is not None:
                await hooks.on_note(str(args.get("text", "")))
            return {"content": [{"type": "text", "text": "ok"}]}

        async def can_use_tool(
            tool_name: str, tool_input: dict[str, Any], _ctx: ToolPermissionContext
        ) -> PermissionResultAllow | PermissionResultDeny:
            if self.role == "user" and user_denied(tool_name, self.user_enabled_tools):
                return PermissionResultDeny(message=user_denied_message(self.admin_name))
            action = decide(spec, tool_name, tool_input, self.default_action, mode=job.mode)
            if action == "deny":
                return PermissionResultDeny(message="Blocked by the user's rules.")
            if action == "confirm" and self.use_preapproval(job.id, tool_name, tool_input):
                return PermissionResultAllow()
            if action == "confirm" and tool_name not in self._allow_rest.get(job.id, ()):
                answer = await hooks.request_approval(tool_name, tool_input)
                try:
                    self.store.add_approval(job.id, tool_name, answer)
                except Exception:
                    log.exception("could not log approval")
                if answer == "allow_rest":
                    self._allow_rest.setdefault(job.id, set()).add(tool_name)
                elif answer != "allow":
                    return PermissionResultDeny(message="The user denied this action.")
            return PermissionResultAllow()

        denied = [
            r.tool
            for r in spec.rules
            if r.action == "deny" and not r.conditional and not any(c in r.tool for c in "*?[")
        ]

        servers: dict[str, Any] = dict(resolve_mcp_servers(spec))
        servers["assistant"] = create_sdk_mcp_server(name="assistant", tools=[ask_user, progress])
        return ClaudeAgentOptions(
            cwd=str(spec.path),
            model=model_for(spec, job.mode, self.limits.models),
            tools=list(spec.tools),
            allowed_tools=[ASK_TOOL, PROGRESS_TOOL],  # everything else reaches can_use_tool
            disallowed_tools=[*spec.disallowed_tools, *denied],
            permission_mode="default",
            setting_sources=["project", "local"],
            strict_mcp_config=True,
            mcp_servers=servers,
            skills=spec.skills,
            max_turns=spec.max_turns or self.limits.default_max_turns,
            max_budget_usd=spec.max_budget_usd or self.limits.default_max_budget_usd,
            resume=job.sdk_session_id,
            can_use_tool=can_use_tool,
            max_buffer_size=int(self.limits.max_buffer_mb * 1024 * 1024),
            stderr=lambda line: log.debug("claude[%s]: %s", job.id, line),
            env=withheld_env(),  # an agent's shell and MCP servers never see the assistant's own keys
        )

    async def _sdk_runner(self, job: Job, spec: AgentSpec, prompt: str, hooks: RunHooks) -> RunOutcome:
        options = self._build_options(job, spec, hooks)
        result: ResultMessage | None = None
        answered = Answered()
        async with ClaudeSDKClient(options=options) as client:
            self._clients[job.id] = client
            await client.query(prompt)
            async for msg in client.receive_response():
                answered.see(msg)
                if isinstance(msg, ResultMessage):
                    result = msg
                elif isinstance(msg, AssistantMessage):
                    if hooks.on_message is not None:
                        text = " ".join(b.text for b in msg.content if isinstance(b, TextBlock))
                        hooks.on_message(text)
                    for block in msg.content:
                        if (
                            hooks.on_tool is not None
                            and isinstance(block, ToolUseBlock)
                            and block.name not in (ASK_TOOL, PROGRESS_TOOL)
                        ):
                            await hooks.on_tool(block.name, block.input)
                elif isinstance(msg, SystemMessage) and msg.subtype == "init":
                    sid = msg.data.get("session_id")
                    if sid and hooks.on_session is not None:
                        hooks.on_session(str(sid))
                elif isinstance(msg, RateLimitEvent):
                    if self.rate_limit_store is not None:
                        try:
                            self.rate_limit_store.record(msg.rate_limit_info)
                        except Exception:
                            log.exception("could not record rate limit")
                    record_credit_state(self.credit_store, msg)
        if result is None:
            return RunOutcome(is_error=True, error="no result from session")
        u = result.usage or {}
        tokens_in = (
            int(u.get("input_tokens") or 0)
            + int(u.get("cache_creation_input_tokens") or 0)
            + int(u.get("cache_read_input_tokens") or 0)
        )
        return RunOutcome(
            sdk_session_id=result.session_id,
            turns=result.num_turns,
            cost_usd=result.total_cost_usd or 0.0,
            input_tokens=tokens_in,
            output_tokens=int(u.get("output_tokens") or 0),
            summary=(result.result or "").strip(),
            is_error=result.is_error,
            error=result.subtype if result.is_error else None,
            usage=dict(u),
            model=answered.model,
        )
