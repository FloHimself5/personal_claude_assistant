"""In-process MCP server "plugs": plug_status, plug_set (Shelly)."""

from __future__ import annotations

from datetime import tzinfo
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from .energy import energy_report, energy_text
from .readings import ReadingsStore
from .rules import PlugRules
from .service import ALL_NAMES, PlugService
from .shelly import PlugError

TOOLS = ("plug_status", "plug_set", "plug_rule_pause", "plug_energy")
NAMES = [f"mcp__plugs__{n}" for n in TOOLS]

PLUGS_PROMPT = (
    "## Smart plugs\nShelly plugs: `plug_status` (on/off, power now, energy total) and `plug_set` "
    "(on/off/toggle). Plugs marked critical (fridge...) are only switched off with confirm=true, and only "
    'after the user explicitly said so. "Turn off all lights" via `light_set` target "all" '
    "also switches the plugs flagged as lights (a lamp or decoration; never critical ones). "
    '`plug_set` with name "all" switches every plug (critical ones stay on).'
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def plug_tools(
    svc: PlugService,
    rules: PlugRules | None = None,
    store: ReadingsStore | None = None,
    tz: tzinfo | None = None,
) -> list[SdkMcpTool[Any]]:
    @tool(
        "plug_status",
        "Shelly plug state: on/off, power now (W), energy total. Without name: all plugs.",
        {"type": "object", "properties": {"name": {"type": "string"}}},
    )
    async def plug_status(args: dict[str, Any]) -> dict[str, Any]:
        try:
            name = str(args.get("name") or "")
            rows = [await svc.status(name)] if name else await svc.list()
        except LookupError as e:
            return _text(str(e))
        return _text("\n".join(svc.line(r) for r in rows) or "no plugs configured")

    @tool(
        "plug_set",
        "Switch a Shelly plug on/off; omit `on` to toggle. confirm=true only when the user explicitly "
        "confirmed switching off a critical plug.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "on": {"type": "boolean"},
                "confirm": {"type": "boolean"},
            },
            "required": ["name"],
        },
    )
    async def plug_set(args: dict[str, Any]) -> dict[str, Any]:
        on = args.get("on")
        name = str(args.get("name") or "")
        if name.strip().lower() in ALL_NAMES and on is not None:
            return _text("\n".join(svc.line(r) for r in await svc.set_all(bool(on))))
        try:
            r = await svc.set(name, None if on is None else bool(on), bool(args.get("confirm")))
        except (LookupError, PermissionError, PlugError) as e:
            return _text(str(e))
        return _text(svc.line(r))

    @tool(
        "plug_rule_pause",
        "Pause (hours > 0) or resume (hours = 0) a plug-drives-lights rule, e.g. 'pause the TV lights "
        "rule for 2h'. Held in memory only (lost on restart). `rule` = the rule's lights or plug name.",
        {
            "type": "object",
            "properties": {"rule": {"type": "string"}, "hours": {"type": "number"}},
            "required": ["rule", "hours"],
        },
    )
    async def plug_rule_pause(args: dict[str, Any]) -> dict[str, Any]:
        if rules is None:
            return _text("no plug rules configured")
        return _text(rules.pause(str(args.get("rule") or ""), float(args.get("hours") or 0) * 3600))

    @tool(
        "plug_energy",
        "Energy per plug in kWh per day and per week from the stored readings, plus standby (lowest "
        "sustained power while on). Optional name and days (default 7). No prices.",
        {"type": "object", "properties": {"name": {"type": "string"}, "days": {"type": "integer"}}},
    )
    async def plug_energy(args: dict[str, Any]) -> dict[str, Any]:
        if store is None:
            return _text("no plug readings stored")
        try:
            name = svc.resolve(str(args["name"])).name if args.get("name") else ""
        except LookupError as e:
            return _text(str(e))
        days = min(366, max(1, int(args.get("days") or 7)))
        return _text(energy_text(energy_report(store, name, days, tz)))

    return [plug_status, plug_set, *([plug_rule_pause] if rules else []), *([plug_energy] if store else [])]


def create_plugs_server(
    svc: PlugService,
    rules: PlugRules | None = None,
    store: ReadingsStore | None = None,
    tz: tzinfo | None = None,
) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="plugs", tools=plug_tools(svc, rules, store, tz)), list(NAMES)
