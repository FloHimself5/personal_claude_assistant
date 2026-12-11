"""The learned feature: weekly "What Jarvis learned" card, `/learned`, the `learned_review` chat tool."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import LearnedConfig
from ..core.feature import ApiDeps, BackgroundTask, ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import Card, CommandHandler, IncomingMessage, send_with_actions

log = logging.getLogger("assistant")

USAGE = "Usage: /learned  ·  /learned keep <#id>  ·  /learned edit <#id> <new text>  ·  /learned forget <#id>"
PROMPT = (
    "- What Jarvis learned: `learned_review` opens the card of new or changed long-term facts (Keep / Edit / "
    "Forget buttons) in this chat. Use it when the user asks what you have learned or remembered about them "
    "lately."
)


async def run_command(svc: Any, arg: str) -> str:
    """The text part of `/learned`: keep | edit | forget by id; "" = nothing to answer in text."""
    parts = arg.split(None, 2)
    if not parts:
        return ""
    verb = parts[0].lower()
    if verb not in ("keep", "edit", "forget") or len(parts) < 2 or (verb == "edit" and len(parts) < 3):
        return USAGE
    item = svc.find(parts[1])
    if item is None:
        return f"No such fact: {parts[1]}. Open /learned to see the current ids."
    if verb == "keep":
        svc.keep(item.key)
        return f"Kept: {item.text}"
    if verb == "forget":
        svc.forget(item.key)
        return f"Forgotten: {item.text}"
    return f"Changed to: {parts[2]}" if svc.edit(item.key, parts[2]) else "Could not change that fact."


class LearnedFeature(Feature):
    name = "learned"
    config_model = LearnedConfig
    config_section = "learned"
    app_capability = "learned"

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}

    def build(self, ctx: FeatureContext, cfg: LearnedConfig) -> Any:
        from .service import Learned

        notify = ctx.notify
        self.channels = ctx.channels

        async def post(text: str, card: Card, actions: dict[str, Any]) -> None:
            if notify is None:
                return
            await notify.send(text, actions, card=card, kind="report", tier="for_you", open="chat")

        async def say(text: str) -> None:
            if notify is not None:
                await notify.send(text, None, kind="nudge", open="chat")

        def quiet() -> bool:
            gate = getattr(notify, "gate", None)
            return bool(gate is not None and (gate.quiet_now() or gate.driving_now()))

        self.svc = Learned(
            cfg,
            ctx.settings.agent.workspace,
            ctx.data_dir / "learned.json",
            post,
            say,
            quiet,
        )
        log.info("learned review on (%s %s)", cfg.day, cfg.time)
        return self.svc

    def prompt(self) -> str:
        return PROMPT

    async def _open_here(self, channel: str, chat_id: str) -> str:
        """Post the card into one chat (a command or the tool); the text when there are no buttons."""
        items = self.svc.pending()
        if not items:
            return "Nothing new learned since the last review."
        ch = self.channels.get(channel)
        if ch is None or getattr(ch, "send_actions", None) is None:
            return self.svc.text(items)
        text, card, actions = self.svc.build(items)
        await send_with_actions(ch, chat_id, text, actions, card=card)
        return ""

    def commands(self) -> dict[str, CommandHandler]:
        async def learned(msg: IncomingMessage, arg: str) -> str:
            return await run_command(self.svc, arg) or await self._open_here(msg.channel, msg.chat_id)

        return {"learned": learned}

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from claude_agent_sdk import create_sdk_mcp_server, tool

        @tool(
            "learned_review",
            "Show what Jarvis has learned about the user lately: the new or changed long-term facts, as a "
            "card with Keep / Edit / Forget buttons in this chat. Only this instance's own facts. Call it "
            "for 'what have you learned about me?', 'was hast du dir gemerkt?'.",
            {"type": "object", "properties": {}},
        )
        async def review(args: dict[str, Any]) -> dict[str, Any]:
            out = await self._open_here(chat.channel, chat.chat_id)
            return {"content": [{"type": "text", "text": out or "Posted the card in this chat."}]}

        return {
            "learned": (
                create_sdk_mcp_server(name="learned", tools=[review]),
                ["mcp__learned__learned_review"],
            )
        }

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json

        Authed = Annotated[Any, Depends(deps.auth)]

        def item(ident: str) -> Any:
            it = self.svc.find(ident)
            if it is None:
                raise HTTPException(404, "no such fact")
            return it

        @router.get("/learned")
        async def learned_list(device: Authed) -> dict[str, Any]:
            """New or changed facts not yet answered (this instance's own fact store)."""
            items = self.svc.pending()
            return {
                "items": [{"id": i.id, "text": i.text, "date": i.date} for i in items],
                "count": len(items),
            }

        @router.patch("/learned/{ident}")
        async def learned_edit(ident: str, request: Request, device: Authed) -> dict[str, Any]:
            it = item(ident)
            data = await read_json(request, 16 * 1024)
            text = data.get("text")
            if not isinstance(text, str) or not " ".join(text.split()):
                raise HTTPException(400, "text required")
            if not self.svc.edit(it.key, text):
                raise HTTPException(404, "no such fact")
            from ..memory import topics
            from .service import fact_id

            new = " ".join(text.split())[:500]
            return {"ok": True, "id": fact_id(topics.norm(new)), "text": new}

        @router.delete("/learned/{ident}")
        async def learned_forget(ident: str, device: Authed) -> dict[str, Any]:
            self.svc.forget(item(ident).key)
            return {"ok": True}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []
