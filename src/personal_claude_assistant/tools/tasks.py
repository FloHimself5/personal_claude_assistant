"""In-process MCP server "tasks": delegate work to registered project agents."""

from __future__ import annotations

import logging
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel
from ..delegation.bridge import ChatBridge, format_jobs, short
from ..delegation.manager import DelegationError, JobManager
from ..delegation.registry import AgentSpec

log = logging.getLogger(__name__)

NAMES = [f"mcp__tasks__{n}" for n in ("delegate", "list_tasks", "cancel_task", "send_to_task")]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def agents_prompt(registry: dict[str, AgentSpec]) -> str:
    lines = "\n".join(f"- {n}: {s.description}" for n, s in registry.items())
    return (
        "Agents you can delegate work to (use delegate; don't do their work yourself):\n"
        f"{lines}\nKeep the task self-contained: goal, constraints, what to report."
    )


def create_task_tools(
    manager: JobManager,
    bridge: ChatBridge,
    channels: dict[str, Channel],
    registry: dict[str, AgentSpec],
    origin_channel: str,
    origin_chat_id: str,
) -> tuple[McpSdkServerConfig, list[str]]:
    async def launch(agent: str, task: str) -> str:
        """Create the thread, start the job, register it. Returns a short text; never raises."""
        ch = channels[origin_channel]
        try:
            thread = await ch.create_thread(origin_chat_id, short(f"{agent}: {task}", 60))
        except Exception:
            log.exception("thread creation failed")
            thread = origin_chat_id
        try:
            job = await manager.start(agent, task, origin_channel, origin_chat_id, thread_chat_id=thread)
        except DelegationError as e:
            return str(e)
        bridge.register(job)
        await bridge.post((origin_channel, thread), "Started.")
        return f"Started task {job.id} in a thread."

    @tool(
        "delegate",
        "Start a task with a registered agent.",
        {
            "type": "object",
            "properties": {"agent": {"type": "string"}, "task": {"type": "string"}},
            "required": ["agent", "task"],
        },
    )
    async def delegate(args: dict[str, Any]) -> dict[str, Any]:
        name, task = str(args.get("agent", "")), str(args.get("task", "")).strip()
        spec = registry.get(name)
        if spec is None:
            return _text(f"Unknown agent '{name}'. Known: {', '.join(registry) or 'none'}.")
        if not task:
            return _text("Empty task.")
        if not spec.changes_things:
            return _text(await launch(name, task))

        async def on_choice(label: str) -> None:
            if label != "Start":
                return
            result = await launch(name, task)
            if not result.startswith("Started"):
                await bridge.post((origin_channel, origin_chat_id), result)

        try:
            await channels[origin_channel].ask_buttons(
                origin_chat_id,
                f"Start task for {name}?\n> {short(task, 300)}",
                ["Start", "Cancel"],
                on_choice,
            )
        except Exception:
            log.exception("confirmation failed")
            return _text("Could not ask the user for confirmation.")
        return _text("Asked the user to confirm (buttons).")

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
        "Send a follow-up message to a finished task.",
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

    server = create_sdk_mcp_server(name="tasks", tools=[delegate, list_tasks, cancel_task, send_to_task])
    return server, list(NAMES)
