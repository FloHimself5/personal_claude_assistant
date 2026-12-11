"""MCP tools "interests": add (posts the confirm card in this chat), list, mute, forget, why."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from ..core.feature import ChatRef, McpServer
from .model import KINDS
from .service import InterestsService

NAMES = [
    f"mcp__interests__{n}" for n in ("interest_add", "interests_list", "interest_mute", "interest_forget")
]
PROMPT = (
    "Interests: when the user says they like, follow or are a fan of something (a club, band, show, game, "
    "author, tech topic, stock, hobby, public figure), call interest_add: it posts one confirm card "
    "(nothing is saved without their tap). interests_list shows them; interest_mute / interest_forget on "
    'request. What matters about them lands in the morning brief\'s "For you" block; never push about it.'
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_interests_server(svc: InterestsService, chat: ChatRef | None) -> McpServer:
    S = {"type": "string"}

    @tool(
        "interest_add",
        "Offer to follow something the user likes: posts a confirm card (Add / Not now, kind and strength "
        f"editable) in this chat. kind one of {', '.join(KINDS)} (guessed when omitted); strength 1 casual, "
        "2 fan, 3 big fan. Public figures only for kind person.",
        {"type": "object", "properties": {"name": S, "kind": S, "strength": {"type": "integer"}},
         "required": ["name"]},
    )  # fmt: skip
    async def interest_add(a: dict[str, Any]) -> dict[str, Any]:
        name = str(a.get("name") or "").strip()
        if not name:
            return _text("Error: name required")
        ch = svc.channels.get(chat.channel) if chat else None
        draft = svc.draft(name, a.get("kind"), int(a.get("strength") or 2))
        if ch is None or chat is None:
            return _text(f"Error: no chat to post the card in. Suggest `/interests add {name}`.")
        await svc.propose(ch, chat.chat_id, draft)
        return _text("Posted the confirm card; it is saved only when the user taps Add.")

    @tool(
        "interests_list",
        "The user's interests (name, kind, strength, muted).",
        {"type": "object", "properties": {}},
    )
    async def interests_list(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.list_text())

    @tool(
        "interest_mute",
        "Mute an interest for some days (default 7): nothing about it in the brief until then.",
        {"type": "object", "properties": {"name": S, "days": {"type": "integer"}}, "required": ["name"]},
    )
    async def interest_mute(a: dict[str, Any]) -> dict[str, Any]:
        it = svc.resolve(str(a.get("name") or ""))
        if it is None:
            return _text("Error: no such interest")
        it = svc.mute(it.id, int(a.get("days") or 7))
        return _text(f"Muted {it.name} until {it.muted_until}." if it else "Error: no such interest")

    @tool(
        "interest_forget",
        "Forget an interest the user asked to drop: deletes it and its saved events at once.",
        {"type": "object", "properties": {"name": S}, "required": ["name"]},
    )
    async def interest_forget(a: dict[str, Any]) -> dict[str, Any]:
        it = svc.resolve(str(a.get("name") or ""))
        if it is None:
            return _text("Error: no such interest")
        svc.forget(it.id)
        return _text(f"Forgot {it.name}.")

    server = create_sdk_mcp_server(
        name="interests", tools=[interest_add, interests_list, interest_mute, interest_forget]
    )
    return server, list(NAMES)
