"""LiveJobs: in-memory live state of delegated jobs (activity, counters) for the app's agents strip.

Fed by JobManager from the SDK stream (zero model tokens). Listeners get ``job.updated`` (throttled per
job) and ``job.finished`` events; finished jobs stay listed for ``RECENT_SECONDS``."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..diagnostics.redact import hide_home, redact
from .store import ACTIVE, Job

log = logging.getLogger(__name__)

THROTTLE = 2.0
"""Seconds between `job.updated` events of one job (the latest state is always flushed)."""
RECENT_SECONDS = 2 * 3600
TEXT_MAX = 120
TITLE_MAX = 80
LOG_MAX = 15
WAIT_APPROVAL = "waiting for your approval"
WAIT_ANSWER = "waiting for your answer"

Listener = Callable[[str, dict[str, Any]], None]
Resolve = Callable[[str], Awaitable[None]]
"""(event type, data)."""


def short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def scrub(text: str) -> str:
    """No secrets in the live view: masked tokens/emails, home paths shown as ~."""
    return hide_home(redact(text or ""))


def _name(path: Any) -> str:
    return Path(str(path or "")).name or str(path or "")


def input_summary(tool_input: dict[str, Any] | None, n: int = 160) -> str:
    """Short one-line summary of a tool call's input ("command=ls -la; description=list")."""
    parts = []
    for k, v in (tool_input or {}).items():
        val = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
        parts.append(f"{k}={' '.join(str(val).split())[:80]}")
    return short(scrub("; ".join(parts)), n)


def describe_tool(name: str, tool_input: dict[str, Any] | None) -> str:
    """Human-readable activity for a tool call ("reading search.md", "fetching example.com")."""
    i = tool_input or {}
    base = name.rsplit("__", 1)[-1] if name.startswith("mcp__") else name
    path = i.get("file_path") or i.get("path") or i.get("notebook_path")
    match base:
        case "Read":
            text = f"reading {_name(path)}"
        case "Write":
            text = f"writing {_name(path)}"
        case "Edit" | "MultiEdit" | "NotebookEdit":
            text = f"editing {_name(path)}"
        case "Glob":
            text = f"finding files: {i.get('pattern', '')}"
        case "Grep":
            text = f"searching for {i.get('pattern', '')!s}"
        case "Bash":
            text = f"running {short(str(i.get('description') or i.get('command') or ''), 50)}"
        case "WebSearch":
            text = f"web search: {short(str(i.get('query', '')), 50)}"
        case "WebFetch":
            host = urlparse(str(i.get("url", ""))).hostname or "a page"
            text = f"fetching {host.removeprefix('www.')}"
        case "TodoWrite":
            text = "planning"
        case "Task" | "Agent":
            text = f"sub-task: {short(str(i.get('description', '')), 50)}"
        case "Skill":
            text = f"using skill {i.get('skill', '')}"
        case _:
            if name.startswith("mcp__"):
                server = name.split("__")[1] if name.count("__") >= 2 else ""
                text = f"{server}: {base.replace('_', ' ')}" if server else base.replace("_", " ")
            else:
                text = base
    return short(scrub(text.strip()), 80)


@dataclass
class Pending:
    """What a waiting job waits for and where the prompt was posted (set by the approval/question layer)."""

    kind: str
    """"approval" or "question"."""
    since: float
    tool: str = ""
    summary: str = ""
    """Short tool input summary (approval) or the question text."""
    text: str = ""
    """The full prompt text as posted (for re-posting)."""
    options: list[str] = field(default_factory=list)
    channel: str = ""
    chat_id: str = ""
    message_id: str = ""
    expires_at: float | None = None
    """When the posted buttons time out (None = unknown / no buttons)."""
    answered: bool = False
    reposts: int = 0
    reminded: bool = False
    resolve: Resolve | None = None
    """Answers the pending prompt (button label or text); lets the prompt be re-posted elsewhere."""

    def is_open(self, now: float) -> bool:
        """Buttons/prompt still answerable (posted somewhere, not answered, not timed out)."""
        expired = self.expires_at is not None and now >= self.expires_at
        return bool(self.channel) and not self.answered and not expired

    def to_json(self, now: float) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "tool": self.tool,
            "summary": self.summary,
            "options": list(self.options),
            "channel": self.channel,
            "chat_id": self.chat_id,
            "message_id": self.message_id,
            "buttons_open": self.is_open(now),
            "waiting_s": int(max(0.0, now - self.since)),
            "reposts": self.reposts,
        }


@dataclass
class LiveJob:
    id: str
    agent: str
    mode: str | None
    title: str
    status: str
    started: float
    """Wall clock (epoch seconds) of the current run."""
    turns: int = 0
    tools: int = 0
    activity: str = ""
    text: str = ""
    note: str = ""
    finished_at: float | None = None
    last_activity: float = 0.0
    """Clock of the last SDK activity (status change, tool call, message, note)."""
    status_since: float = 0.0
    pending: Pending | None = None
    recovery: str = ""
    """After a restart: "resumed", "rerun", "requeued", "interrupted" (Retry / Drop offered), "dropped"."""
    log: deque[tuple[float, str]] = field(default_factory=lambda: deque(maxlen=LOG_MAX))

    def to_json(self, now: float) -> dict[str, Any]:
        end = self.finished_at or now
        return {
            "id": self.id,
            "agent": self.agent,
            "mode": self.mode,
            "title": self.title,
            "status": self.status,
            "active": self.status in ACTIVE,
            "needs_you": self.status == "waiting",
            "started_at": self.started,
            "elapsed": int(max(0.0, end - self.started)),
            "turns": self.turns,
            "tool_calls": self.tools,
            "activity": self.activity,
            "text": self.text,
            "note": self.note,
            "finished_at": self.finished_at,
            "idle": int(max(0.0, now - (self.last_activity or self.started))),
            "pending": self.pending.to_json(now) if self.pending else None,
            "recovery": self.recovery,
            "log": [{"at": t, "text": a} for t, a in self.log],
        }


class LiveJobs:
    def __init__(self, clock: Callable[[], float] = time.time, throttle: float = THROTTLE) -> None:
        self.clock = clock
        self.throttle = throttle
        self.listeners: list[Listener] = []
        self._jobs: dict[str, LiveJob] = {}
        self._last_emit: dict[str, float] = {}
        self._pending: dict[str, asyncio.TimerHandle] = {}

    # ---- feed (from JobManager) ---------------------------------------------------------------

    def queued(self, job: Job) -> None:
        now = self.clock()
        self._jobs[job.id] = LiveJob(
            job.id,
            job.agent,
            job.mode,
            short(scrub(job.task), TITLE_MAX),
            "queued",
            now,
            last_activity=now,
            status_since=now,
            recovery=job.recovery or "",
        )
        self._emit(job.id)

    def status(self, job_id: str, status: str, waiting_for: str | None = None) -> None:
        j = self._jobs.get(job_id)
        if j is None:
            return
        j.status = status
        j.status_since = j.last_activity = self.clock()
        if status != "waiting":
            j.pending = None
        if status == "waiting":
            self._activity(j, waiting_for or WAIT_ANSWER)
        elif j.activity in (WAIT_APPROVAL, WAIT_ANSWER):
            prev = [a for _, a in j.log if a not in (WAIT_APPROVAL, WAIT_ANSWER)]
            j.activity = prev[-1] if prev else ""
        self._emit(job_id)

    def tool(self, job_id: str, name: str, tool_input: dict[str, Any] | None = None) -> None:
        j = self._jobs.get(job_id)
        if j is None:
            return
        j.tools += 1
        j.last_activity = self.clock()
        self._activity(j, describe_tool(name, tool_input))
        self._emit(job_id)

    def message(self, job_id: str, text: str = "") -> None:
        """One assistant message (= one turn); `text` is its visible text, if any."""
        j = self._jobs.get(job_id)
        if j is None:
            return
        j.turns += 1
        j.last_activity = self.clock()
        if text.strip():
            j.text = short(scrub(text), TEXT_MAX)
        self._emit(job_id)

    def note(self, job_id: str, text: str) -> None:
        j = self._jobs.get(job_id)
        if j is None:
            return
        j.note = short(scrub(text), 80)
        j.last_activity = self.clock()
        self._emit(job_id)

    def finished(self, job: Job) -> None:
        j = self._jobs.get(job.id)
        if j is None:
            j = self._jobs[job.id] = LiveJob(
                job.id, job.agent, job.mode, short(scrub(job.task), TITLE_MAX), job.status, self.clock()
            )
        j.status = job.status
        j.recovery = job.recovery or ""
        j.finished_at = self.clock()
        j.pending = None
        if j.activity in (WAIT_APPROVAL, WAIT_ANSWER):
            j.activity = ""
        handle = self._pending.pop(job.id, None)
        if handle is not None:
            handle.cancel()
        self._send("job.finished", j.to_json(self.clock()))
        self._prune()

    # ---- pending interaction (approval / question) ---------------------------------------------

    def set_pending(self, job_id: str, pending: Pending) -> None:
        """Record what the job waits for (the manager, as the job starts waiting)."""
        j = self._jobs.get(job_id)
        if j is not None:
            j.pending = pending

    def posted(
        self,
        job_id: str,
        channel: str,
        chat_id: str,
        message_id: str,
        *,
        text: str = "",
        options: list[str] | None = None,
        timeout: float | None = None,
        resolve: Resolve | None = None,
    ) -> Pending | None:
        """Where the prompt of the pending interaction was posted (the approval/question layer)."""
        j = self._jobs.get(job_id)
        p = j.pending if j is not None else None
        if p is None:
            return None
        p.channel, p.chat_id, p.message_id = channel, chat_id, message_id
        p.expires_at = self.clock() + timeout if timeout is not None else None
        if text:
            p.text = text
        if options is not None:
            p.options = list(options)
        if resolve is not None:
            p.resolve = resolve
        return p

    def pending(self, job_id: str) -> Pending | None:
        j = self._jobs.get(job_id)
        return j.pending if j is not None else None

    def jobs(self) -> list[LiveJob]:
        """Active live jobs (for the watchdog)."""
        return [j for j in self._jobs.values() if j.finished_at is None]

    # ---- read ---------------------------------------------------------------------------------

    def get(self, job_id: str) -> dict[str, Any] | None:
        j = self._jobs.get(job_id)
        return j.to_json(self.clock()) if j else None

    def snapshot(self, active_only: bool = False) -> list[dict[str, Any]]:
        """Active jobs first (oldest first), then recently finished (newest first)."""
        self._prune()
        now = self.clock()
        active = sorted((j for j in self._jobs.values() if j.finished_at is None), key=lambda j: j.started)
        done = sorted(
            (j for j in self._jobs.values() if j.finished_at is not None),
            key=lambda j: j.finished_at or 0,
            reverse=True,
        )
        return [j.to_json(now) for j in active + ([] if active_only else done)]

    # ---- internals ----------------------------------------------------------------------------

    def _activity(self, j: LiveJob, text: str) -> None:
        j.activity = text
        j.log.append((self.clock(), text))

    def _prune(self) -> None:
        cutoff = self.clock() - RECENT_SECONDS
        for jid in [k for k, j in self._jobs.items() if j.finished_at and j.finished_at < cutoff]:
            self._jobs.pop(jid, None)
            self._last_emit.pop(jid, None)

    def _emit(self, job_id: str) -> None:
        now = self.clock()
        wait = self.throttle - (now - self._last_emit.get(job_id, -1e9))
        if wait <= 0:
            self._flush(job_id)
            return
        if job_id in self._pending:
            return  # a trailing flush is already scheduled; it sends the latest state
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._pending[job_id] = loop.call_later(wait, self._flush, job_id)

    def _flush(self, job_id: str) -> None:
        handle = self._pending.pop(job_id, None)
        if handle is not None:
            handle.cancel()
        j = self._jobs.get(job_id)
        if j is None or j.finished_at is not None:
            return
        self._last_emit[job_id] = self.clock()
        self._send("job.updated", j.to_json(self.clock()))

    def _send(self, type_: str, data: dict[str, Any]) -> None:
        for listener in list(self.listeners):
            try:
                listener(type_, data)
            except Exception:
                log.exception("live job listener failed")
