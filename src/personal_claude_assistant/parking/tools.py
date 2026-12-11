"""In-process MCP server "parking": where_did_i_park (+ a walking route card, destination only)."""

from __future__ import annotations

import logging
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel, OutgoingMessage
from ..core.notice import make_notice
from ..driving.card import destination_card
from .service import ParkingService

log = logging.getLogger(__name__)

NAMES = ["mcp__parking__where_did_i_park"]
PARKING_PROMPT = (
    'Parking: the user\'s car Bluetooth is tracked; for "where did I park?" call where_did_i_park '
    "(it also posts a walking-route map card, so don't add a link)."
)


def create_parking_server(
    svc: ParkingService, channel: Channel | None = None, chat_id: str = ""
) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "where_did_i_park",
        "Where the user last parked the car (remembered when the phone disconnects from the car's Bluetooth "
        "away from home/saved places): address or coordinates and how long ago. Posts a map card with a "
        "walking-directions link to the chat.",
        {"type": "object", "properties": {}},
    )
    async def where_did_i_park(args: dict[str, Any]) -> dict[str, Any]:
        text, spot = svc.where_did_i_park()
        if spot is not None and channel is not None and chat_id:
            card_text, card = destination_card("🅿️ Parked car", text, (spot.lat, spot.lon), "Walk to the car")
            try:
                await channel.send(
                    OutgoingMessage(
                        chat_id,
                        card_text,
                        card=card,
                        importance="low",
                        notice=make_notice("nudge", open="chat"),
                    )
                )
            except Exception:  # a card is a bonus
                log.exception("could not post the parking card")
        return {"content": [{"type": "text", "text": text}]}

    return create_sdk_mcp_server(name="parking", tools=[where_did_i_park]), list(NAMES)
