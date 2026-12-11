"""Jarvis tools that ask the phone: `contact_lookup` (nothing stored) and music (`media_*`)."""

from __future__ import annotations

import re
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .commands import DONE, FAILED
from .service import ConnectionsService

ACTIONS = ("play", "pause", "next", "previous", "volume_up", "volume_down")
UNREACHABLE = "Phone not reachable."
_SPOTIFY_LINK = re.compile(
    r"^https?://open\.spotify\.com/(?:intl-[a-z]+/)?(playlist|album|track|artist|show|episode)/(\w+)"
)
_SPOTIFY_URI = re.compile(r"^spotify:(playlist|album|track|artist|show|episode):\w+$")
NAMES = [
    f"mcp__connections__{n}"
    for n in ("contact_lookup", "media_control", "media_now_playing", "media_play", "media_alias")
]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def to_uri(link: str) -> str | None:
    link = link.strip()
    if _SPOTIFY_URI.match(link):
        return link
    if m := _SPOTIFY_LINK.match(link):
        return f"spotify:{m.group(1)}:{m.group(2)}"
    return None


def _fmt_contact(c: dict[str, Any]) -> str:
    parts = [str(c.get("name") or "?")]
    for key in ("phones", "emails"):
        vals = c.get(key)
        if isinstance(vals, list) and vals:
            parts.append(f"{key[:-1]}: " + ", ".join(str(v) for v in vals[:5]))
    for key in ("address", "birthday", "organization"):
        if c.get(key):
            parts.append(f"{key}: {c[key]}")
    return "; ".join(parts)


async def contact_lookup(svc: ConnectionsService, name: str) -> str:
    if not svc.enabled("contacts"):
        return "Contacts are not connected (enable them in the app's Connections screen)."
    if not name.strip():
        return "Error: name is required."
    out = await svc.commands.send(
        "contacts.lookup", {"name": name.strip()}, timeout=svc.settings.connections.media_timeout_seconds
    )
    if out.state == FAILED:
        return f"The phone could not look it up: {out.error}"
    if out.state != DONE:
        return UNREACHABLE
    found = (out.result or {}).get("contacts") or []
    if not found:
        return f"No contact matches {name!r}."
    return "\n".join(_fmt_contact(c) for c in found[:5] if isinstance(c, dict))


async def _media(
    svc: ConnectionsService, kind: str, payload: dict[str, Any]
) -> tuple[str | None, dict[str, Any]]:
    """(error text or None, result)."""
    if not svc.enabled("music"):
        return "Music control is not connected (enable it in the app's Connections screen).", {}
    out = await svc.commands.send(kind, payload, timeout=svc.settings.connections.media_timeout_seconds)
    if out.state == FAILED:
        return f"The phone could not do it: {out.error}", {}
    if out.state != DONE:
        return UNREACHABLE, {}
    svc.touch("music", kind.split(".", 1)[1])
    return None, out.result or {}


async def media_control(svc: ConnectionsService, action: str) -> str:
    if action not in ACTIONS:
        return f"Error: action must be one of {', '.join(ACTIONS)}."
    err, _ = await _media(svc, "media.control", {"action": action})
    return err or f"Done: {action}."


async def media_now_playing(svc: ConnectionsService) -> str:
    err, res = await _media(svc, "media.now_playing", {})
    if err:
        return err
    if not res.get("title"):
        return "Nothing is playing."
    by = f" by {res['artist']}" if res.get("artist") else ""
    state = "Playing" if res.get("playing", True) else "Paused"
    app = f" ({res['app']})" if res.get("app") else ""
    return f"{state}: {res['title']}{by}{app}"


async def media_play(svc: ConnectionsService, link_or_alias: str) -> str:
    raw = link_or_alias.strip()
    uri = to_uri(raw) or to_uri(svc.store.aliases().get(raw.lower(), ""))
    if uri is None:
        known = ", ".join(sorted(svc.store.aliases())) or "none"
        return f"Error: not a Spotify link and not a known alias (aliases: {known})."
    err, _ = await _media(svc, "media.open", {"uri": uri})
    return err or "Opened on the phone."


def media_alias(svc: ConnectionsService, name: str, link: str, remove: bool) -> str:
    name = name.strip().lower()
    if not name:
        al = svc.store.aliases()
        return "\n".join(f"{k}: {v}" for k, v in sorted(al.items())) or "No aliases yet."
    if remove:
        svc.store.set_alias(name, None)
        return f"Alias {name!r} removed."
    uri = to_uri(link)
    if uri is None:
        return "Error: link must be an open.spotify.com link or a spotify: URI."
    svc.store.set_alias(name, uri)
    return f"Alias {name!r} saved."


def create_connections_server(svc: ConnectionsService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "contact_lookup",
        "Look up one contact (phone, email, address) on the user's phone by name. The phone answers; "
        "nothing is stored on the server.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    )
    async def lookup(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await contact_lookup(svc, str(args.get("name", ""))))

    @tool(
        "media_control",
        "Control music on the user's phone: " + ", ".join(ACTIONS) + ".",
        {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": list(ACTIONS)}},
            "required": ["action"],
        },
    )
    async def control(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await media_control(svc, str(args.get("action", ""))))

    @tool(
        "media_now_playing",
        "What is playing on the user's phone right now.",
        {"type": "object", "properties": {}},
    )
    async def now(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await media_now_playing(svc))

    @tool(
        "media_play",
        "Open a Spotify playlist/album/track on the phone by link or saved alias.",
        {
            "type": "object",
            "properties": {"link_or_alias": {"type": "string"}},
            "required": ["link_or_alias"],
        },
    )
    async def play(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await media_play(svc, str(args.get("link_or_alias", ""))))

    @tool(
        "media_alias",
        "Save (name + link) or remove (remove=true) a playlist alias; without name: list aliases.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "link": {"type": "string"},
                "remove": {"type": "boolean"},
            },
        },
    )
    async def alias(args: dict[str, Any]) -> dict[str, Any]:
        return _text(
            media_alias(svc, str(args.get("name", "")), str(args.get("link", "")), bool(args.get("remove")))
        )

    return create_sdk_mcp_server(name="connections", tools=[lookup, control, now, play, alias]), list(NAMES)
