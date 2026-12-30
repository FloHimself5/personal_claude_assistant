"""The kiosk model's tool for the party, for words the speech recognition got wrong ("Can't you party?"). It
starts and stops only what `party` in the config names, with the limits of `service.py`."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core import kiosk
from .service import PartyService


def create_party_server(svc: PartyService, session_key: str) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "party",
        'The household\'s "party party": lights dance for a few seconds. start when somebody asks for '
        'a party or the words sound like a misheard "party party"; stop ends it. Say what the tool answers.',
        {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["start", "stop"]}},
            "required": ["action"],
        },
    )
    async def party(args: dict[str, Any]) -> dict[str, Any]:
        said = await svc.act(args["action"], kiosk._langs.get(session_key) or svc.lang())
        return {"content": [{"type": "text", "text": said}]}

    return create_sdk_mcp_server(name="kiosk_party", tools=[party]), ["mcp__kiosk_party__party"]
