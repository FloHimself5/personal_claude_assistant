"""In-process MCP server "tasks": delegate work to registered project agents."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel
from ..delegation.bridge import ChatBridge, format_jobs
from ..delegation.dynamic import DynamicAgents
from ..delegation.manager import DelegationError, JobManager
from ..delegation.registry import AgentSpec
from ..delegation.report import format_result
from ..delegation.store import Job
from .agents import TOOL_NAMES as AGENT_TOOL_NAMES
from .agents import Choose, create_agent_tools

NAMES = [
    f"mcp__tasks__{n}"
    for n in (
        "delegate",
        "list_tasks",
        "cancel_task",
        "send_to_task",
        "task_result",
        "task_status",
        "task_retry",
        "task_repost_prompt",
    )
]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _agent_line(name: str, spec: AgentSpec) -> str:
    c = spec.card
    line = f"- {name}: {c.does if c and c.does else spec.description}"
    if spec.models:
        line += f" | modes: {', '.join(f'{k}={v}' for k, v in spec.models.items())}"
    if c is None:
        return line
    if c.typical_tasks:
        line += f" | e.g. {'; '.join(c.typical_tasks)}"
    if c.needs:
        line += f" | pass: {', '.join(c.needs)}"
    if c.report_keys:
        line += f" | reports: {', '.join(c.report_keys)}"
    return line


CREATE_HINT = (
    "A specialised one-off helper (e.g. proofreading with a stronger model): create_agent (search it; the "
    "user confirms by button), then delegate to it."
)


TASKS_HINT = (
    "Delegating: use the agent's typical mode/goal (its modes and e.g. list above). Never ask the user for "
    "info the agent keeps in its own files. A task asked about or stuck: task_status first, then act "
    "yourself (it says how). 'retry' after a task note means task_retry on that task."
)


def agents_prompt(registry: dict[str, AgentSpec], can_create: bool = False) -> str:
    lines = "\n".join(_agent_line(n, s) for n, s in registry.items()) or "(none yet)"
    text = (
        "Agents you can delegate work to (use delegate; don't do their work yourself):\n"
        f"{lines}\nPass what they need from memory in `context`. Their results arrive later as "
        f"[task … finished] notes.\n{TASKS_HINT}"
    )
    return f"{text}\n{CREATE_HINT}" if can_create else text


def build_task(args: dict[str, Any], spec: AgentSpec | None = None) -> str:
    """Assemble delegate's structured args into the task text."""
    goal = str(args.get("goal") or args.get("task") or "").strip()
    if not goal:
        return ""
    parts = [goal]
    for key, label in (("scope", "Scope"), ("constraints", "Constraints"), ("context", "Context")):
        val = str(args.get(key) or "").strip()
        if val:
            parts.append(f"{label}: {val}")
    if spec is not None and spec.card is not None and spec.card.report_keys:
        parts.append(f"Report counts: {', '.join(spec.card.report_keys)}")
    return "\n".join(parts)


def _mins(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


def status_text(job: Job, live: dict[str, Any] | None) -> str:
    """One task's state for task_status: counters, activity, and what/where it waits for."""
    if live is None:
        return f"{job.id} {job.agent} {job.status} (no live state) — {job.task.splitlines()[0][:80]}"
    mode = f" [{live['mode']}]" if live.get("mode") else ""
    lines = [
        f"{job.id} {job.agent}{mode} {live['status']} · {_mins(live['elapsed'])} · {live['turns']} turns · "
        f"{live['tool_calls']} tools · idle {_mins(live.get('idle', 0))}",
        f"  goal: {live['title']}",
    ]
    if live.get("activity"):
        lines.append(f"  now: {live['activity']}")
    if recent := [e["text"] for e in live.get("log", [])][-5:]:
        lines.append(f"  recent: {' → '.join(recent)}")
    if p := live.get("pending"):
        if p["kind"] == "approval":
            what = f"approval of {p['tool']} ({p['summary']})"
        else:
            what = f"answer: {p['summary']}"
        full = p.get("text", "").partition("\n")[2] if p["kind"] == "approval" else ""
        where = f"{p['channel'] or '?'}"
        if p["message_id"]:
            where += f" message {p['message_id']}"
        state = "buttons open" if p["buttons_open"] else "buttons closed/expired"
        lines.append(f"  waiting {_mins(p['waiting_s'])} for {what}")
        if full:
            lines.append(full)
        lines.append(f"  prompt posted in {where} ({state}; re-posted {p['reposts']}x)")
    elif live["status"] == "waiting":
        lines.append("  waiting (no prompt record)")
    return "\n".join(lines)


def create_task_tools(
    manager: JobManager,
    bridge: ChatBridge,
    channels: dict[str, Channel],
    registry: dict[str, AgentSpec],
    origin_channel: str,
    origin_chat_id: str,
    dynamic: DynamicAgents | None = None,
    choose: Choose | None = None,
) -> tuple[McpSdkServerConfig, list[str]]:
    props: dict[str, Any] = {
        "agent": {"type": "string"},
        "goal": {"type": "string", "description": "What to achieve"},
        "scope": {"type": "string", "description": "What to cover, e.g. folders, dates"},
        "constraints": {"type": "string", "description": "Limits, what not to do"},
        "context": {"type": "string", "description": "Relevant facts from memory"},
    }
    modes = sorted({m for spec in registry.values() for m in spec.models})
    if modes:
        props["mode"] = {
            "type": "string",
            "enum": modes,
            "description": "Optional task mode (see the agent's modes), e.g. draft for an email draft",
        }

    @tool(
        "delegate",
        "Start a task with a registered agent (starts at once; the result comes back as a note).",
        {"type": "object", "properties": props, "required": ["agent", "goal"]},
    )
    async def delegate(args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("agent", ""))
        if name not in registry:
            return _text(f"Unknown agent '{name}'. Known: {', '.join(registry) or 'none'}.")
        task = build_task(args, registry[name])
        if not task:
            return _text("Empty goal.")
        try:
            mode = str(args.get("mode") or "").strip() or None
            job = await manager.start(name, task, origin_channel, origin_chat_id, mode=mode)
        except DelegationError as e:
            return _text(str(e))
        if dynamic is not None:
            dynamic.touch(name)
        await bridge.on_started(job)
        return _text(f"Started task {job.id}.")

    @tool("list_tasks", "List active and recent tasks.", {"type": "object", "properties": {}})
    async def list_tasks(args: dict[str, Any]) -> dict[str, Any]:
        active = manager.store.list(active_only=True)
        ids = {j.id for j in active}
        recent = [j for j in manager.store.list(limit=5) if j.id not in ids]
        return _text(format_jobs(active + recent))

    @tool(
        "cancel_task",
        "Cancel a running task.",
        {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    )
    async def cancel_task(args: dict[str, Any]) -> dict[str, Any]:
        ok = await manager.cancel(str(args.get("id", "")))
        return _text("Cancelled." if ok else "No such active task.")

    @tool(
        "send_to_task",
        "Send a follow-up message to a finished task (the user can also reply to its messages).",
        {
            "type": "object",
            "properties": {"id": {"type": "string"}, "message": {"type": "string"}},
            "required": ["id", "message"],
        },
    )
    async def send_to_task(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(await manager.send(str(args.get("id", "")), str(args.get("message", ""))))
        except DelegationError as e:
            return _text(str(e))

    @tool(
        "task_result",
        "Parsed result of a finished task; full=true adds the agent's whole report.",
        {
            "type": "object",
            "properties": {"id": {"type": "string"}, "full": {"type": "boolean"}},
            "required": ["id"],
        },
    )
    async def task_result(args: dict[str, Any]) -> dict[str, Any]:
        job = manager.store.get(str(args.get("id", "")).strip())
        if job is None:
            return _text("Unknown task.")
        head = f"{job.id} {job.agent} {job.status}"
        if job.status != "done":
            return _text(head + (f": {job.error}" if job.error else ""))
        text = f"{head}\n{format_result(bridge.report_of(job))}"
        if args.get("full") and job.report:
            text += f"\n--- full report ---\n{job.report}"
        return _text(text)

    @tool(
        "task_status",
        "Live state of active tasks (or one): activity, recent steps, and for waiting tasks what they "
        "wait for and where the prompt was posted. Call this first when a task seems stuck, then act "
        "instead of only reporting: task_repost_prompt when it waits on a prompt the user can't see, "
        "task_retry (right mode/goal) when it failed or stalled, cancel_task when it's pointless.",
        {"type": "object", "properties": {"id": {"type": "string"}}},
    )
    async def task_status(args: dict[str, Any]) -> dict[str, Any]:
        jid = str(args.get("id") or args.get("job_id") or "").strip()
        if jid:
            job = manager.store.get(jid)
            if job is None:
                return _text("Unknown task.")
            jobs = [job]
        else:
            jobs = manager.store.list(active_only=True)
            if not jobs:
                return _text("No active tasks.")
        return _text("\n".join(status_text(j, manager.live.get(j.id)) for j in jobs))

    retry_props: dict[str, Any] = {
        "id": {"type": "string"},
        "goal": {"type": "string", "description": "Corrected goal (replaces the first line of the task)"},
    }
    if modes:
        retry_props["mode"] = {"type": "string", "enum": modes, "description": "Corrected mode"}

    @tool(
        "task_retry",
        "Cancel a task (if active) and start the same agent again with the same task, optionally with a "
        "corrected mode/goal; it reports to the same place.",
        {"type": "object", "properties": retry_props, "required": ["id"]},
    )
    async def task_retry(args: dict[str, Any]) -> dict[str, Any]:
        jid = str(args.get("id") or args.get("job_id") or "").strip()
        try:
            job = await manager.retry(jid, mode=str(args.get("mode") or "") or None, goal=args.get("goal"))
        except DelegationError as e:
            return _text(str(e))
        await bridge.on_started(job)
        return _text(f"Restarted as task {job.id}{f' (mode {job.mode})' if job.mode else ''}.")

    @tool(
        "task_repost_prompt",
        "Re-post a waiting task's approval/question card to the user's current chat (the old one closes).",
        {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    )
    async def task_repost_prompt(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await bridge.repost(str(args.get("id") or args.get("job_id") or "").strip()))

    tools = [
        delegate,
        list_tasks,
        cancel_task,
        send_to_task,
        task_result,
        task_status,
        task_retry,
        task_repost_prompt,
    ]
    names = list(NAMES)
    if dynamic is not None:
        tools += create_agent_tools(dynamic, choose)
        names += [f"mcp__tasks__{n}" for n in AGENT_TOOL_NAMES]
    server = create_sdk_mcp_server(name="tasks", tools=tools)
    return server, names
