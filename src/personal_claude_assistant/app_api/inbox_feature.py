"""Chat side of the action inbox: `/inbox` and the `inbox` tool list what waits for a decision and can snooze,
dismiss or restore an item (the same state as the app's swipes, kept server-side per instance)."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from ..core.feature import Feature, FeatureContext, McpServer, overrides
from ..core.interfaces import IncomingMessage
from .inbox import build_inbox
from .inbox_rules import DEFAULT_RULES, InboxRules
from .inbox_state import PRESETS, InboxState, parse_when

log = logging.getLogger("assistant")

USAGE = (
    "Usage: /inbox · /inbox snooze <n> <later_today|tomorrow|next_week|YYYY-MM-DD> · /inbox dismiss <n> · "
    "/inbox restore <n>  (n = the number in the list; restore numbers count the snoozed list)"
)
TOOL = "inbox"


class InboxChat:
    def __init__(
        self, channel: Any, active: list[Any], clock: Any = time.time, rules: InboxRules = DEFAULT_RULES
    ) -> None:
        self.channel = channel
        self.active = active
        self.state = InboxState(channel.log.connection(), clock)
        self.clock = clock
        self.rules = rules

    def sources(self) -> list[Any]:
        return [a.feature.inbox_items for a in self.active if overrides(a.feature, "inbox_items")]

    def view(self) -> dict[str, Any]:
        return build_inbox(self.channel, self.sources(), self.state, self.rules)

    def text(self) -> str:
        v = self.view()
        lines = [f"{n}. [{i['kind']}] {i['title']}" for n, i in enumerate(v["items"], 1)]
        if v["snoozed"]:
            lines.append("Snoozed:")
            for n, i in enumerate(v["snoozed"], 1):
                until = datetime.fromtimestamp(i["until"]).astimezone().strftime("%a %d %b %H:%M")
                lines.append(f"{n}. {i['title']} (until {until})")
        return "\n".join(lines) if lines else "Nothing waiting."

    def _pick(self, ref: str, pool: list[dict[str, Any]]) -> dict[str, Any] | None:
        ref = ref.strip()
        if ref.isdigit() and 0 < int(ref) <= len(pool):
            return pool[int(ref) - 1]
        return next((i for i in pool if i["id"] == ref), None)

    def run(self, action: str, ref: str = "", when: str = "") -> str:
        action = action.lower().strip()
        if action in ("", "list", "show"):
            return self.text()
        v = self.view()
        if action == "restore":
            item = self._pick(ref, v["snoozed"])
            if item is None:
                return "No such snoozed item."
            self.state.restore(item["id"])
            return f"Back in the inbox: {item['title']}"
        item = self._pick(ref, v["items"])
        if item is None:
            return "No such inbox item."
        if action == "dismiss":
            self.state.dismiss(item)
            return f"Dismissed: {item['title']} (it comes back only if it changes)."
        if action == "snooze":
            until = parse_when(when or "tomorrow", self.clock())
            if until is None:
                return "When? One of " + ", ".join(PRESETS) + ", or a date YYYY-MM-DD."
            self.state.snooze(item, until)
            stamp = datetime.fromtimestamp(until).astimezone().strftime("%a %d %b %H:%M")
            return f"Snoozed until {stamp}: {item['title']}"
        return USAGE

    def command(self, arg: str) -> str:
        words = arg.split()
        if not words:
            return self.text()
        verb = words[0].lower()
        if verb not in ("list", "snooze", "dismiss", "restore", "undo"):
            return USAGE
        if verb == "list":
            return self.text()
        if len(words) < 2:
            return USAGE
        return self.run("restore" if verb == "undo" else verb, words[1], " ".join(words[2:]))


class InboxFeature(Feature):
    name = "inbox"

    def __init__(self) -> None:
        self.chat: InboxChat | None = None

    def enabled(self, cfg: Any) -> bool:
        return True

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        channel = ctx.channels.get("app")
        if channel is None or not hasattr(channel, "log"):
            return None
        app_cfg = getattr(getattr(ctx, "settings", None), "app", None)
        rules = InboxRules.from_config(getattr(app_cfg, "inbox", None))
        self.chat = InboxChat(channel, ctx.active, rules=rules)
        return self.chat

    def commands(self) -> dict[str, Any]:
        async def inbox(msg: IncomingMessage, arg: str) -> str:
            return self.chat.command(arg) if self.chat else "The app inbox is not available."

        return {"inbox": inbox}

    def mcp_servers(self) -> dict[str, McpServer]:
        if self.chat is None:
            return {}
        from claude_agent_sdk import create_sdk_mcp_server, tool

        chat = self.chat

        async def run(args: dict[str, Any]) -> dict[str, Any]:
            try:
                out = chat.run(
                    str(args.get("action") or "list"),
                    str(args.get("item") or ""),
                    str(args.get("when") or ""),
                )
            except Exception as e:  # noqa: BLE001 - tell the model, don't crash the turn
                log.exception("inbox tool failed")
                out = f"Error: {e}"
            return {"content": [{"type": "text", "text": out}]}

        t = tool(
            TOOL,
            "The user's action inbox (things waiting for a decision). action=list shows it (numbered); "
            "snooze (item=<number|id>, when=later_today|tomorrow|next_week|YYYY-MM-DD) hides it until then; "
            "dismiss hides it until it changes; restore (number in the snoozed list) undoes either.",
            {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "snooze", "dismiss", "restore"]},
                    "item": {"type": "string"},
                    "when": {"type": "string"},
                },
                "required": ["action"],
            },
        )(run)
        return {"inbox": (create_sdk_mcp_server(name="inbox", tools=[t]), [f"mcp__inbox__{TOOL}"])}


__all__ = ["InboxChat", "InboxFeature"]
