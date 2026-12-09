"""JobManager: runs delegated tasks as separate Claude SDK sessions in a project folder."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    SystemMessage,
    ToolPermissionContext,
    create_sdk_mcp_server,
    tool,
)

from ..usage.credits import CreditStore, record_credit_state
from ..usage.events import UsageStore
from ..usage.plan import RateLimitStore
from .registry import Action, AgentSpec, decide, resolve_mcp_servers
from .store import INTERRUPTED_ERROR, Job, JobStore

log = logging.getLogger(__name__)

SUMMARY_MAX = 1500
ERROR_MAX = 300
ASK_TOOL = "mcp__assistant__ask_user"

TASK_PROMPT = (
    "You were started by the user's personal assistant (no terminal; the user reads your questions in a "
    "chat). Follow this folder's CLAUDE.md and session notes as in a normal session. Ask questions "
    "only via the ask_user tool. Don't create artifact pages or open browsers unless the task says so. "
    "When done, update your notes/logs as your rules require and end with a summary for the user: "
    "max 10 short lines.\n\nTask: {task}"
)


RESUME_PROMPT = (
    "The run was interrupted by a restart. Check what was already done and continue the task; "
    "don't repeat finished moves."
)
MAX_RESUMES = 1
RESUME_MAX_AGE = timedelta(hours=6)


@dataclass
class DelegationLimits:
    max_concurrent: int = 2
    default_max_turns: int = 40
    default_max_budget_usd: float = 1.0
    daily_budget_usd: float = 5.0


class JobEvents(Protocol):
    async def ask_user(self, job: Job, question: str) -> str: ...
    async def request_approval(self, job: Job, tool_name: str, tool_input: dict[str, Any]) -> str:
        """Returns "allow", "allow_rest" or "deny"."""
        ...

    async def on_finished(self, job: Job) -> None: ...
    async def on_resumed(self, job: Job) -> None:
        """A job interrupted by a restart is being resumed."""
        ...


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


@dataclass
class RunHooks:
    """What a session runner may call; they handle the waiting/running status around user interaction."""

    ask_user: Callable[[str], Awaitable[str]]
    request_approval: Callable[[str, dict[str, Any]], Awaitable[str]]
    on_session: Callable[[str], None] | None = None
    """Report the SDK session id as soon as it is known (so an interrupted run can be resumed)."""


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
    return text[:ERROR_MAX]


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
    ) -> None:
        self.credit_store = credit_store
        self.rate_limit_store = rate_limit_store
        self.usage_store = usage_store
        self.default_action = default_action
        self._allow_rest: dict[str, set[str]] = {}
        self.registry = registry
        self.store = store
        self.limits = limits
        self.events = events
        self._runner = session_runner or self._sdk_runner
        self._sem = asyncio.Semaphore(max(1, limits.max_concurrent))
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._clients: dict[str, ClaudeSDKClient] = {}
        self._stopping = False

    # ---- public API -------------------------------------------------------

    async def start(
        self,
        agent_name: str,
        task: str,
        origin_channel: str,
        origin_chat_id: str,
        quiet: bool = False,
    ) -> Job:
        if agent_name not in self.registry:
            known = ", ".join(self.registry) or "none"
            raise DelegationError(f"Unknown agent '{agent_name}'. Known: {known}.")
        self._check_budget()
        job = self.store.create(agent_name, task, origin_channel, origin_chat_id, quiet=quiet)
        self._spawn(job.id, TASK_PROMPT.format(task=task))
        return job

    async def send(self, job_id: str, message: str) -> str:
        job = self.store.get(job_id)
        if job is None:
            return "Unknown job."
        if job.status in ("queued", "running", "waiting"):
            return "Job is busy; wait until it finishes or answers a question."
        if not job.sdk_session_id:
            return "Job has no session to resume."
        self._check_budget()
        self.store.update(job_id, status="queued", error=None)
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
            try:
                await self.events.on_finished(job)
            except Exception:
                log.exception("on_finished failed for job %s", job_id)
        return True

    async def shutdown(self) -> None:
        """Process stop: active jobs become `interrupted` (silently) so the next start can resume them."""
        self._stopping = True
        for job in self.store.list_status("queued", "running", "waiting"):
            client = self._clients.get(job.id)
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.interrupt()
            task = self._tasks.get(job.id)
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            self.store.update(job.id, status="interrupted")

    def mark_stale_interrupted(self) -> int:
        """At startup (before any new job): jobs left active by a crashed process count as interrupted."""
        stale = self.store.list_status("queued", "running", "waiting")
        for job in stale:
            self.store.update(job.id, status="interrupted")
        return len(stale)

    async def resume_interrupted(self, max_age: timedelta = RESUME_MAX_AGE) -> list[str]:
        """Resume interrupted jobs via their SDK session (once each); fail the rest. Returns resumed ids."""
        resumed: list[str] = []
        now = datetime.now(UTC)
        for job in self.store.list_status("interrupted"):
            try:
                age = now - datetime.fromisoformat(job.updated_at)
            except ValueError:
                age = max_age
            ok = (
                job.agent in self.registry
                and bool(job.sdk_session_id)
                and job.resumes < MAX_RESUMES
                and age < max_age
            )
            if ok:
                try:
                    self._check_budget()
                except DelegationError:
                    ok = False
            if not ok:
                failed = self.store.update(job.id, status="failed", error=INTERRUPTED_ERROR)
                if failed is not None:
                    await self._notify(self.events.on_finished, failed)
                continue
            job = self.store.update(job.id, status="queued", error=None, resumes=job.resumes + 1)
            assert job is not None
            if not job.quiet:
                await self._notify(self.events.on_resumed, job)
            self._spawn(job.id, RESUME_PROMPT)
            resumed.append(job.id)
        return resumed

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

    def _check_budget(self) -> None:
        spent = self.store.cost_since(_local_midnight())
        if spent >= self.limits.daily_budget_usd:
            raise DelegationError(
                f"Daily delegation budget reached (${spent:.2f} of ${self.limits.daily_budget_usd:.2f})."
            )

    def _spawn(self, job_id: str, prompt: str) -> None:
        self._tasks[job_id] = asyncio.create_task(self._run_job(job_id, prompt))

    def _set_status(self, job_id: str, status: str) -> Job:
        job = self.store.update(job_id, status=status)
        assert job is not None
        return job

    async def _run_job(self, job_id: str, prompt: str) -> None:
        job = self.store.get(job_id)
        assert job is not None
        spec = self.registry[job.agent]
        hooks = RunHooks(
            ask_user=lambda q: self._interact(job_id, lambda j: self.events.ask_user(j, q)),
            request_approval=lambda t, i: self._interact(
                job_id, lambda j: self.events.request_approval(j, t, i)
            ),
            on_session=lambda sid: self._remember_session(job_id, sid),
        )
        try:
            async with self._sem:
                job = self._set_status(job_id, "running")
                out = await self._runner(job, spec, prompt, hooks)
            job = self.store.get(job_id)
            assert job is not None
            failed = out.is_error
            if self.usage_store is not None:
                try:
                    self.usage_store.record(
                        "agent", job_id, spec.model, out.usage, out.cost_usd, agent=job.agent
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
                summary=out.summary[:SUMMARY_MAX] if out.summary else None,
                error=(out.error or "error")[:ERROR_MAX] if failed else None,
            )
        except asyncio.CancelledError:
            # A restart is not the user's /cancel: keep the job resumable.
            self.store.update(job_id, status="interrupted" if self._stopping else "cancelled")
            return  # cancel() reports; the caller is not notified twice
        except Exception as e:
            log.exception("job %s failed", job_id)
            job = self.store.update(job_id, status="failed", error=describe_error(e))
        finally:
            self._clients.pop(job_id, None)
            self._allow_rest.pop(job_id, None)
        assert job is not None
        try:
            await self.events.on_finished(job)
        except Exception:
            log.exception("on_finished failed for job %s", job_id)

    def _remember_session(self, job_id: str, sid: str) -> None:
        job = self.store.get(job_id)
        if sid and job is not None and job.sdk_session_id != sid:
            self.store.update(job_id, sdk_session_id=sid)

    async def _interact(self, job_id: str, call: Callable[[Job], Awaitable[Any]]) -> Any:
        job = self._set_status(job_id, "waiting")
        try:
            return await call(job)
        finally:
            self._set_status(job_id, "running")

    # ---- real SDK runner ----------------------------------------------------

    def _build_options(self, job: Job, spec: AgentSpec, hooks: RunHooks) -> ClaudeAgentOptions:
        @tool(
            "ask_user",
            "Ask the user a question and wait for the answer.",
            {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        )
        async def ask_user(args: dict[str, Any]) -> dict[str, Any]:
            answer = await hooks.ask_user(str(args.get("question", "")))
            return {"content": [{"type": "text", "text": answer}]}

        async def can_use_tool(
            tool_name: str, tool_input: dict[str, Any], _ctx: ToolPermissionContext
        ) -> PermissionResultAllow | PermissionResultDeny:
            action = decide(spec, tool_name, tool_input, self.default_action)
            if action == "deny":
                return PermissionResultDeny(message="Blocked by the user's rules.")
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
            if r.action == "deny" and not r.inside_folder and not any(c in r.tool for c in "*?[")
        ]

        servers: dict[str, Any] = dict(resolve_mcp_servers(spec))
        servers["assistant"] = create_sdk_mcp_server(name="assistant", tools=[ask_user])
        return ClaudeAgentOptions(
            cwd=str(spec.path),
            model=spec.model,
            tools=list(spec.tools),
            allowed_tools=[ASK_TOOL],  # everything else reaches can_use_tool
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
            stderr=lambda line: log.debug("claude[%s]: %s", job.id, line),
        )

    async def _sdk_runner(self, job: Job, spec: AgentSpec, prompt: str, hooks: RunHooks) -> RunOutcome:
        options = self._build_options(job, spec, hooks)
        result: ResultMessage | None = None
        async with ClaudeSDKClient(options=options) as client:
            self._clients[job.id] = client
            await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, ResultMessage):
                    result = msg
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
        )
