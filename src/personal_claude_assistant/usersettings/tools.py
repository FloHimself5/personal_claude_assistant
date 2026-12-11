"""In-process MCP server "settings": settings_get / settings_set / settings_where (catalog.py allow-list)."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel
from . import catalog
from .reply import failure_text, is_app, post_ask, post_change, post_where
from .service import SettingsService

NAMES = ["mcp__settings__settings_get", "mcp__settings__settings_set", "mcp__settings__settings_where"]
PROMPT = (
    "Settings: you CAN change the user's settings (app and server) with settings_set (spoken replies / "
    "text-to-speech, auto-play, theme, accent, map style, language, quiet hours, digests, briefing times, "
    "journal prompt, weekly cards, fast-path intents, ...); settings_get lists keys and values. Never say "
    "you can't: for permissions, pairing, accounts, location sharing and admin settings call "
    "settings_where, which posts where to change it. The card already says what changed: reply in one line."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def resolve(name: str) -> tuple[catalog.Setting | None, str]:
    """One setting for a key or free-text name; else (None, the candidates or a hint)."""
    scored = catalog.find_scored(name)
    if not scored:
        return None, f"Unknown setting {name!r}. Call settings_get without a key for the list."
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None, "Which one? " + ", ".join(f"{s.key} ({s.en})" for _, s in scored[:6])
    return scored[0][1], ""


def settings_tools(
    svc: SettingsService,
    channel: Channel | None = None,
    chat_id: str = "",
    chat_key: str = "",
    lang: str = "en",
) -> list[Any]:
    @tool(
        "settings_get",
        "List the user's settings (no key: every key with tier change|ask|refer and side app|server) or read "
        "one (key or plain name, e.g. 'voice.replies', 'dark mode').",
        {"type": "object", "properties": {"key": {"type": "string"}}},
    )
    async def settings_get(args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("key") or "").strip()
        if not key:
            lines = []
            for s in catalog.CATALOG.values():
                if not svc.available(s):
                    continue
                kind = f"{s.kind}:{'|'.join(s.choices)}" if s.choices else s.kind
                lines.append(f"{s.key} [{s.side}, {svc.effective_tier(s)}, {kind}] {s.en}")
            return _text("\n".join(lines))
        s, err = resolve(key)
        if s is None:
            return _text(err)
        if s.kind == "none":
            return _text(f"{s.key}: refer-only. Where: {s.path('en')}")
        ch = await svc.get(s, chat_key)
        if not ch.ok:
            return _text(failure_text(ch, "en", svc, is_app(channel)))
        return _text(f"{s.key} = {catalog.show(ch.new)} (tier {svc.effective_tier(s)}, {s.side})")

    @tool(
        "settings_set",
        "Change one setting (key or plain name; value like on/off, dark, 22:00-07:00, 07:30). Tier change: "
        "done at once with an Undo card; ask: posts a Yes/No card; refer: refused with where to change it.",
        {
            "type": "object",
            "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
            "required": ["key", "value"],
        },
    )
    async def settings_set(args: dict[str, Any]) -> dict[str, Any]:
        s, err = resolve(str(args.get("key") or ""))
        if s is None:
            return _text(err)
        value = args.get("value")
        tier = svc.effective_tier(s)
        if tier == "refer":
            text = await post_where(channel, chat_id, s, lang, svc.why_refer(s, lang))
            return _text(f"Refer-only, not changed. Pointer posted: {text}")
        if tier == "ask":
            try:
                clean = catalog.check(s, value)
            except ValueError as e:
                return _text(f"Error: {e}")
            if not svc.available(s):
                return _text(f"{s.key} is not available on this instance.")
            await post_ask(channel, chat_id, s, clean, lang, chat_key)
            return _text("Asked the user to confirm (Yes/No card); nothing changed yet.")
        ch = await svc.set(s, value, chat_key)
        if not ch.ok:
            return _text(failure_text(ch, "en", svc, is_app(channel)))
        text = await post_change(svc, channel, chat_id, ch, lang, chat_key)
        return _text(f"Done. Card posted: {text}")

    @tool(
        "settings_where",
        "Post where the user changes a setting by hand (deep link in the app, path on Discord). Use for "
        "refer-only settings (permissions, pairing, accounts, location sharing, admin settings).",
        {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]},
    )
    async def settings_where(args: dict[str, Any]) -> dict[str, Any]:
        s, err = resolve(str(args.get("key") or ""))
        if s is None:
            return _text(err)
        why = svc.why_refer(s, lang) if svc.effective_tier(s) == "refer" else ""
        text = await post_where(channel, chat_id, s, lang, why)
        return _text(f"Posted: {text}")

    return [settings_get, settings_set, settings_where]


def create_settings_server(
    svc: SettingsService,
    channel: Channel | None = None,
    chat_id: str = "",
    chat_key: str = "",
    lang: str = "en",
) -> tuple[McpSdkServerConfig, list[str]]:
    tools = settings_tools(svc, channel, chat_id, chat_key, lang)
    return create_sdk_mcp_server(name="settings", tools=tools), list(NAMES)
