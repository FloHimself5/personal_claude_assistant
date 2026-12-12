"""In-process MCP server "briefing": chat control of the sectioned brief's on/off switches."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .brief_prefs import DEFAULT_PERSON, BriefPrefs
from .brief_sections import SWITCHES, TITLES, resolve_switches

NAMES = [f"mcp__briefing__{n}" for n in ("briefing_sections",)]

BRIEFING_PROMPT = (
    "## Briefing sections\nThe morning briefing has 10 sections you can switch on or off with the "
    "`briefing_sections` tool (no arguments = list them; `set` = {key: true|false}). "
    "Keys and what people call them: `money` (Geld, Finanzen), `weather` (Wetter), "
    "`appointments` (Termine, calendar), `todos` "
    "(Aufgaben, tasks), `parcels` (Pakete, deliveries), `mail` (Mail, E-Mails), `health` (Gesundheit), "
    "`foryou` (Interessen, for you), `alerts` (Alarme, warnings), `app` (App, today card). Also `chat` (the "
    "briefing as a chat message). 'Briefing ohne Geld' / 'turn off the money part' -> set money=false; "
    "'show weather again' -> set weather=true. Confirm in one short line."
)


def briefing_sections(prefs: BriefPrefs, cfg: dict[str, bool] | None, args: dict[str, Any]) -> str:
    sets = args.get("set")
    if sets:
        try:
            prefs.put_switches(dict(sets), DEFAULT_PERSON)
        except ValueError as e:
            return f"Error: {e}"
    cur = resolve_switches(cfg, prefs.switches(DEFAULT_PERSON))
    return "\n".join(f"{k} ({TITLES.get(k, 'Chat message')}): {'on' if cur[k] else 'off'}" for k in SWITCHES)


def create_briefing_server(
    prefs: BriefPrefs, cfg: dict[str, bool] | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "briefing_sections",
        "List the morning briefing's sections with on/off, or switch some. set: {key: true|false}, keys: "
        + ", ".join(SWITCHES),
        {
            "type": "object",
            "properties": {"set": {"type": "object", "additionalProperties": {"type": "boolean"}}},
        },
    )
    async def sections(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": briefing_sections(prefs, cfg, args)}]}

    return create_sdk_mcp_server(name="briefing", tools=[sections]), list(NAMES)
