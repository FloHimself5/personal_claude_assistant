"""In-process MCP server "driving": car travel time with live traffic (TomTom). Built per turn so a
checked route can post a map card to the chat the turn came from."""

from __future__ import annotations

import logging
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel, OutgoingMessage
from ..core.notice import make_notice
from .card import route_card, route_key
from .service import DriveResult, DrivingService

log = logging.getLogger(__name__)

NAMES = ["mcp__driving__drive_time"]
MAX_CARDS = 2
"""Route cards per turn (one per distinct route)."""


class RouteCards:
    """Posts at most `MAX_CARDS` route cards per turn, one per distinct start/end."""

    def __init__(self, channel: Channel | None, chat_id: str) -> None:
        self.channel, self.chat_id = channel, chat_id
        self.posted: set[tuple[str, str]] = set()

    async def post(self, res: DriveResult) -> bool:
        key = route_key(res)
        if self.channel is None or not self.chat_id or key in self.posted or len(self.posted) >= MAX_CARDS:
            return False
        self.posted.add(key)
        text, card = route_card(res)
        try:
            await self.channel.send(
                OutgoingMessage(
                    self.chat_id, text, card=card, importance="low", notice=make_notice("nudge", open="route")
                )
            )
        except Exception:  # a card is a bonus; never break the tool answer
            log.exception("could not post the route card")
            return False
        return True


def create_driving_server(
    svc: DrivingService, channel: Channel | None = None, chat_id: str = ""
) -> tuple[McpSdkServerConfig, list[str]]:
    cards = RouteCards(channel, chat_id)

    @tool(
        "drive_time",
        "Car travel time with live traffic (duration, traffic delay, distance) to a place; from the user's "
        "current position when known and away from home, else home, unless origin is given. With arrive_by "
        "('HH:MM' or ISO) also says when to leave. A map card with a Google Maps link is posted to the "
        "chat automatically; no need to add a link. Saved place names (e.g. gym, work) work as destination "
        "and origin.",
        {
            "type": "object",
            "properties": {
                "destination": {"type": "string", "description": "address, or a saved place name (e.g. gym)"},
                "origin": {"type": "string", "description": "optional start address; empty = current/home"},
                "arrive_by": {"type": "string"},
            },
            "required": ["destination"],
        },
    )
    async def drive_time(args: dict[str, Any]) -> dict[str, Any]:
        a = {k: str(args.get(k) or "") for k in ("destination", "origin", "arrive_by")}
        text, res = await svc.drive_time(a["destination"], a["origin"], a["arrive_by"])
        if res is not None:
            await cards.post(res)
        return {"content": [{"type": "text", "text": text}]}

    server = create_sdk_mcp_server(name="driving", tools=[drive_time])
    return server, list(NAMES)
