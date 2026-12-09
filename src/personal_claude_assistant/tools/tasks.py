"""In-process MCP server "tasks": delegate work to registered project agents."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel
from ..delegation.bridge import ChatBridge, format_jobs
from ..delegation.manager import DelegationError, JobManager
from ..delegation.registry import AgentSpec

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
    @tool(
        "delegate",
        "Start a task with a registered agent (starts at once).",
        {
            "type": "object",
            "properties": {"agent": {"type": "string"}, "task": {"type": "string"}},
            "required": ["agent", "task"],
        },
    )
    async def delegate(args: dict[str, Any]) -> dict[str, Any]:
        name, task = str(args.get("agent", "")), str(args.get("task", "")).strip()
        if name not in registry:
            return _text(f"Unknown agent '{name}'. Known: {', '.join(registry) or 'none'}.")
        if not task:
            return _text("Empty task.")
        try:
            job = await manager.start(name, task, origin_channel, origin_chat_id)
        except DelegationError as e:
            return _text(str(e))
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

    server = create_sdk_mcp_server(name="tasks", tools=[delegate, list_tasks, cancel_task, send_to_task])
    return server, list(NAMES)
