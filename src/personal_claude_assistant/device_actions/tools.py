"""In-process MCP server "device": tools that hand an action to the phone (timer, alarm)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.device_actions import action_card, set_alarm, set_timer
from ..core.interfaces import Channel, OutgoingMessage

log = logging.getLogger(__name__)

NAMES = ["mcp__device__set_timer", "mcp__device__set_alarm", "mcp__device__suggest_wake_alarm"]
DEVICE_PROMPT = (
    'Phone actions: for "set a timer for 10 minutes" call set_timer, for "wake me at 6:45" call set_alarm '
    '(24 h time); the phone\'s clock app rings. For "wake me for my first appointment" call '
    "suggest_wake_alarm (it proposes a time from the calendar with a confirm button). The card shows the "
    "result, so keep your own reply to one short line. Timers and alarms only work with the phone app."
)

FirstEvent = Callable[[date], Awaitable[datetime | None]]
"""day -> start of that day's first timed event (None = none)."""


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


async def _post(channel: Channel | None, chat_id: str, actions: list[dict[str, Any]], **kw: Any) -> bool:
    if channel is None or not chat_id:
        return False
    text, card = action_card(actions, **kw)
    try:
        await channel.send(OutgoingMessage(chat_id, text, card=card))
    except Exception:
        log.exception("could not post the device action")
        return False
    return True


async def suggest_alarm(
    first_event: FirstEvent | None, lead_minutes: int, now: datetime
) -> dict[str, Any] | str:
    """Alarm action for the next day's first appointment (`lead_minutes` before it), or an explanation."""
    if first_event is None:
        return "Calendar is not connected."
    day = now.date() if now.hour < 6 else now.date() + timedelta(days=1)
    start = await first_event(day)
    if start is None:
        return f"No timed appointment on {day:%A %d.%m.}."
    wake = start - timedelta(minutes=lead_minutes)
    label = f"First appointment {start:%H:%M}"
    return set_alarm(f"{wake:%H:%M}", label)


def device_tools(
    channel: Channel | None = None,
    chat_id: str = "",
    first_event: FirstEvent | None = None,
    clock: Callable[[], datetime] = datetime.now,
) -> list[Any]:
    @tool(
        "set_timer",
        "Start a countdown timer on the user's phone (its clock app rings).",
        {
            "type": "object",
            "properties": {"minutes": {"type": "number"}, "label": {"type": "string"}},
            "required": ["minutes"],
        },
    )
    async def set_timer_tool(args: dict[str, Any]) -> dict[str, Any]:
        try:
            action = set_timer(args.get("minutes"), args.get("label") or "", clock())  # type: ignore[arg-type]
        except ValueError as e:
            return _text(f"Error: {e}")
        if not await _post(channel, chat_id, [action]):
            return _text("Error: no phone app chat to run it on.")
        return _text(f"Timer sent to the phone: {action['summary']}")

    @tool(
        "set_alarm",
        "Set an alarm on the user's phone. time is 24 h HH:MM; days optional (weekdays, daily, weekend, "
        "mon,tue,...; empty = once).",
        {
            "type": "object",
            "properties": {
                "time": {"type": "string"},
                "label": {"type": "string"},
                "days": {"type": "string"},
            },
            "required": ["time"],
        },
    )
    async def set_alarm_tool(args: dict[str, Any]) -> dict[str, Any]:
        try:
            action = set_alarm(args.get("time", ""), args.get("label") or "", args.get("days"))
        except ValueError as e:
            return _text(f"Error: {e}")
        if not await _post(channel, chat_id, [action]):
            return _text("Error: no phone app chat to run it on.")
        return _text(f"Alarm sent to the phone: {action['summary']}")

    @tool(
        "suggest_wake_alarm",
        "Propose an alarm for the next morning's first calendar appointment (lead_minutes before it, default "
        "90). Posts a card with a confirm button; nothing rings until the user taps it.",
        {"type": "object", "properties": {"lead_minutes": {"type": "integer"}}},
    )
    async def suggest_wake_alarm(args: dict[str, Any]) -> dict[str, Any]:
        lead = args.get("lead_minutes")
        lead = lead if isinstance(lead, int) and 0 <= lead <= 600 else 90
        res = await suggest_alarm(first_event, lead, clock())
        if isinstance(res, str):
            return _text(res)
        if not await _post(
            channel, chat_id, [res], auto=False, confirm_label=f"Set {res['hour']:02d}:{res['minute']:02d}"
        ):
            return _text("Error: no phone app chat to run it on.")
        return _text(f"Proposed {res['summary']}; waiting for the user's tap.")

    return [set_timer_tool, set_alarm_tool, suggest_wake_alarm]


def create_device_server(
    channel: Channel | None = None,
    chat_id: str = "",
    first_event: FirstEvent | None = None,
    clock: Callable[[], datetime] = datetime.now,
) -> tuple[McpSdkServerConfig, list[str]]:
    tools = device_tools(channel, chat_id, first_event, clock)
    return create_sdk_mcp_server(name="device", tools=tools), list(NAMES)
