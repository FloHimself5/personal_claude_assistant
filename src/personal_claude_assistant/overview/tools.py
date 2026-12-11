# ruff: noqa: E501
"""In-process MCP server "overview": overview_get (what is on and off) and automation_set_level."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel
from . import service
from .levels_chat import LevelChanger

NAMES = ["mcp__overview__overview_get", "mcp__overview__automation_set_level"]
PROMPT = (
    "Overview: for 'what is on and off?' / 'was ist an und aus?' call overview_get (optional group: features, "
    "automations, settings, sharing) and relay it briefly. To change how much Jarvis does on its own call "
    "automation_set_level (kind or plain name, level off|ask|tell|silent); it posts an Undo card and refuses what "
    "is capped. Feature on/off and other people's instances are admin-app only: the tool says where."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_overview_server(
    src: service.Sources,
    changer: LevelChanger,
    channel: Channel | None,
    chat_id: str,
    lang: str,
) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "overview_get",
        "One short on/off overview of THIS instance: features, automations (level per kind, kill switch, "
        "5-hour deferral), on/off settings, sharing (location, presence). Optional group for the details.",
        {"type": "object", "properties": {"group": {"type": "string"}}},
    )
    async def overview_get(args: dict[str, Any]) -> dict[str, Any]:
        return _text(service.answer(src, lang, str(args.get("group") or "")))

    @tool(
        "automation_set_level",
        "Set how much Jarvis does on its own for one automation: kind (name like 'kitchen.shopping_add' or plain "
        "words) and level off|ask|tell|silent. Posts an Undo card. Refuses levels above the kind's cap. Other "
        "instances and feature on/off: refused with a pointer to the admin app.",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "level": {"type": "string"},
                "instance": {"type": "string"},
            },
            "required": ["kind", "level"],
        },
    )
    async def automation_set_level(args: dict[str, Any]) -> dict[str, Any]:
        text = await changer.set_level(
            str(args.get("kind") or ""),
            str(args.get("level") or ""),
            instance=str(args.get("instance") or ""),
            channel=channel,
            chat_id=chat_id,
            lang=lang,
        )
        return _text(text)

    tools = [overview_get, automation_set_level]
    return create_sdk_mcp_server(name="overview", tools=tools), list(NAMES)
