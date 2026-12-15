"""In-process MCP server "debug": Jarvis' `investigate` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

if TYPE_CHECKING:
    from .hints import DebuggerHints
    from .service import DebuggerService

NAMES = ["mcp__debug__investigate"]

DEBUG_PROMPT = (
    "Problems of the assistant itself (an `error #N` note, a failed task, the user reporting a bug in you): "
    "call investigate (error_id and/or job_id, or a description) — the debugging agent diagnoses it and "
    "offers a fix by buttons. Don't debug yourself; one investigation at a time."
)


ADMIN_NAMES = ["mcp__debug__debugger_status", "mcp__debug__debugger_hint"]


def create_debug_server(
    svc: DebuggerService, origin_channel: str, origin_chat_id: str, hints: DebuggerHints | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    """``hints`` is given on the admin instance only: it adds the read-only `debugger_status` and the
    `debugger_hint` tool (a hint is data for the next diagnosis; nothing is applied or triggered)."""

    @tool(
        "investigate",
        "Let the debugging agent diagnose a problem of the assistant (writes a masked debug bundle).",
        {
            "type": "object",
            "properties": {
                "error_id": {"type": "integer", "description": "Number from an 'error #N' note"},
                "job_id": {"type": "string", "description": "Id of a failed/odd task"},
                "description": {"type": "string", "description": "What went wrong, in the user's words"},
            },
        },
    )
    async def investigate(args: dict[str, Any]) -> dict[str, Any]:
        raw = args.get("error_id")
        try:
            error_id = int(str(raw).lstrip("#")) if raw not in (None, "") else None
        except ValueError:
            error_id = None
        job_id = str(args.get("job_id") or "").strip() or None
        description = str(args.get("description") or "").strip()
        if error_id is None and job_id is None and not description:
            text = "Give an error_id, a job_id or a description."
        else:
            text = await svc.investigate(origin_channel, origin_chat_id, error_id, job_id, description)
        return {"content": [{"type": "text", "text": text}]}

    tools = [investigate]
    names = list(NAMES)
    if hints is not None:
        from .hints import add_hint_text, status_text

        @tool(
            "debugger_status",
            "Read-only: the debugger agent's open and recent jobs (id, state, one-line summary, age).",
            {"type": "object", "properties": {}},
        )
        async def debugger_status(args: dict[str, Any]) -> dict[str, Any]:
            return {"content": [{"type": "text", "text": status_text(svc)}]}

        @tool(
            "debugger_hint",
            "Leave a short hint for the debugger (optionally for one job id). It is only read as untrusted "
            "data with the debugger's next diagnosis; it never runs or applies anything.",
            {
                "type": "object",
                "properties": {"text": {"type": "string"}, "job_id": {"type": "string"}},
                "required": ["text"],
            },
        )
        async def debugger_hint(args: dict[str, Any]) -> dict[str, Any]:
            text = add_hint_text(hints, str(args.get("text") or ""), str(args.get("job_id") or ""))
            return {"content": [{"type": "text", "text": text}]}

        tools += [debugger_status, debugger_hint]
        names += ADMIN_NAMES
    return create_sdk_mcp_server(name="debug", tools=tools), names
