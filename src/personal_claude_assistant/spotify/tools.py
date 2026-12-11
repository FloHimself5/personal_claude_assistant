# ruff: noqa: E501
"""In-process MCP server "music": concise outputs; errors come back as text, never as exceptions."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .auth import AuthError
from .client import SpotifyError
from .service import SpotifyService

log = logging.getLogger(__name__)

NAMES = [
    f"mcp__music__{n}"
    for n in (
        "music_play",
        "music_control",
        "music_now",
        "music_save",
        "music_playlist_create",
        "music_devices",
        "music_play_on_speaker",
        "music_stats",
    )
]
MUSIC_PROMPT = (
    'Music (Spotify): for play/pause/skip/volume/"put on X" use music_play / music_control; music_now says what is '
    "playing; music_save likes the current song or adds it to a playlist; music_playlist_create builds a private "
    "playlist; music_devices lists speakers. For the user's phone pass device \"phone\" (it is woken by opening Spotify).  Never read the user's listening history (music_stats) or favourites "
    "unless they ask for it, and never repeat it unprompted."
)


async def guarded(fn: Callable[[], Awaitable[str]]) -> dict[str, Any]:
    try:
        text = await fn()
    except SpotifyError as e:
        text = e.friendly()
    except (AuthError, ValueError) as e:
        text = str(e)
    except httpx.HTTPError:
        log.warning("spotify request failed", exc_info=True)
        text = "Could not reach Spotify."
    return {"content": [{"type": "text", "text": text}]}


def create_music_server(svc: SpotifyService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "music_play",
        'Play music on Spotify. query: a song, artist, album or playlist name ("my focus playlist" tries the user\'s '
        "own playlists first) or a Spotify link; empty = resume. kind: auto|track|album|artist|playlist. "
        "device: device name (default: configured/active device).",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "kind": {"type": "string"},
                "device": {"type": "string"},
            },
        },
    )
    async def music_play(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(
            lambda: svc.play(args.get("query"), args.get("kind") or "auto", args.get("device"))
        )

    @tool(
        "music_control",
        "Control playback. action: play|pause|next|previous|volume|shuffle|repeat|queue|transfer. value: volume "
        "0-100 or +10/-10; shuffle on|off; repeat off|context|track; queue = a song name; transfer = a device name.",
        {
            "type": "object",
            "properties": {"action": {"type": "string"}, "value": {"type": "string"}},
            "required": ["action"],
        },
    )
    async def music_control(args: dict[str, Any]) -> dict[str, Any]:
        value = args.get("value")
        return await guarded(
            lambda: svc.control(args.get("action", ""), None if value is None else str(value))
        )

    @tool(
        "music_now", "What is playing right now (song, artist, device).", {"type": "object", "properties": {}}
    )
    async def music_now(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(svc.now_text)

    @tool(
        "music_save",
        'Like a song (save to the library), or add it to one of the user\'s playlists. target: "current" (default) '
        "or a song name; playlist: the playlist's name.",
        {"type": "object", "properties": {"target": {"type": "string"}, "playlist": {"type": "string"}}},
    )
    async def music_save(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(lambda: svc.save(args.get("target") or "current", args.get("playlist")))

    @tool(
        "music_playlist_create",
        "Create a private playlist. from: favourites (recently liked songs) | top (most played) | query (search "
        "results for `query`); omit for an empty one.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "from": {"type": "string"},
                "query": {"type": "string"},
                "description": {"type": "string"},
            },
            "required": ["name"],
        },
    )
    async def music_playlist_create(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(
            lambda: svc.create_playlist(
                args["name"], args.get("from"), args.get("query"), args.get("description") or ""
            )
        )

    @tool("music_devices", "List the user's Spotify devices.", {"type": "object", "properties": {}})
    async def music_devices(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(svc.devices)

    @tool(
        "music_play_on_speaker",
        "Start the morning playlist on the user's Bluetooth speakers (tries them in order, wakes/connects them, "
        "falls back to the phone). name: one specific speaker (optional); playlist: optional override.",
        {"type": "object", "properties": {"name": {"type": "string"}, "playlist": {"type": "string"}}},
    )
    async def music_play_on_speaker(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(lambda: svc.play_on_speaker(args.get("name"), args.get("playlist")))

    @tool(
        "music_stats",
        "Top artists/tracks. period: recent | 4weeks | 6months | alltime. Only when the user asks about their listening.",
        {"type": "object", "properties": {"period": {"type": "string"}}},
    )
    async def music_stats(args: dict[str, Any]) -> dict[str, Any]:
        return await guarded(lambda: svc.stats(args.get("period") or "6months"))

    tools = [
        music_play,
        music_control,
        music_now,
        music_save,
        music_playlist_create,
        music_devices,
        music_play_on_speaker,
        music_stats,
    ]
    return create_sdk_mcp_server(name="music", tools=tools), list(NAMES)
