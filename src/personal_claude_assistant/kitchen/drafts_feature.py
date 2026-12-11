"""Recipe drafts in chat: a compact confirm card (Save / Discard, or Update / Keep both for a duplicate) for
a draft from `import_recipe`, and pending drafts in the action inbox. Rides on the kitchen (same config)."""

from __future__ import annotations

import logging
from typing import Any

from ..config import KitchenConfig
from ..core.feature import ChatRef, Feature, FeatureContext, McpServer

log = logging.getLogger("assistant")

SAVE, DISCARD = "kitchen.recipe_draft_save", "kitchen.recipe_draft_discard"
TOOL = "show_recipe_draft"


def draft_card(imp: Any, did: str) -> tuple[str, Any, dict[str, tuple[str, dict[str, Any]]]]:
    """(fallback text, card, {button label: (action kind, payload)}) for one draft."""
    from ..core.interfaces import Card, CardSection

    d = imp.draft(did)
    meta = [f"{d.servings} servings", *([f"{d.time_min} min"] if d.time_min else [])]
    meta.append(f"{len(d.ingredients)} ingredients, {len(d.steps)} steps")
    lines = [
        ("? " if i.unsure else "")
        + (f"{i.qty:g} {i.unit if i.unit != 'pcs' else ''} ".replace("  ", " ") if i.qty is not None else "")
        + i.name
        + ("" if i.product_id is not None else " (new)")
        for i in d.ingredients[:12]
    ]
    if len(d.ingredients) > 12:
        lines.append(f"+{len(d.ingredients) - 12} more")
    base = {"draft_id": did}
    footer = "Save this recipe?"
    if d.duplicate_id:
        old = imp.store.recipe(d.duplicate_id)
        footer = f"Already have #{d.duplicate_id} {old.title if old else ''}: update it or keep both?"
        buttons = {
            "Update": (SAVE, {**base, "update": True}),
            "Keep both": (SAVE, {**base, "update": False}),
            "Discard": (DISCARD, base),
        }
    else:
        buttons = {"Save": (SAVE, base), "Discard": (DISCARD, base)}
    card = Card(
        title=f"Recipe: {d.name}",
        subtitle=" · ".join(meta),
        accent="attention",
        sections=[CardSection("Ingredients", lines, collapsed=len(lines) > 6)],
        footer=footer,
    )
    text = f"Recipe draft: {d.name} ({' · '.join(meta)})\n" + "\n".join(f"• {x}" for x in lines)
    return text + f"\n{footer}", card, buttons


def run_choice(imp: Any, kind: str, p: dict[str, Any]) -> str:
    """What a card button does; returns the reply text."""
    did = str(p.get("draft_id") or "")
    try:
        if kind == DISCARD:
            imp.discard(did)
            return "Recipe draft discarded."
        upd = p.get("update")
        r = imp.commit(did, upd if isinstance(upd, bool) else None)
    except LookupError:
        return "That recipe draft is gone (saved or discarded already)."
    if r is None:
        return "That recipe already exists: open the draft again to choose update or keep both."
    return f"Saved recipe #{r.id} {r.title} ({len(r.ingredients)} ingredients, {len(r.steps)} steps)."


class RecipeDraftsFeature(Feature):
    name = "recipe_drafts"
    config_model = KitchenConfig
    config_section = "kitchen"
    after = ("kitchen",)

    def __init__(self) -> None:
        self.kitchen: Any = None
        self.channels: dict[str, Any] = {}

    def build(self, ctx: FeatureContext, cfg: KitchenConfig) -> Any:
        self.kitchen = ctx.get("kitchen")
        if self.kitchen is None:
            return None
        self.channels = ctx.channels
        from ..core.actions import register_action

        for kind in (SAVE, DISCARD):
            register_action(kind, self._handler(kind))
        return self.kitchen

    def _imp(self) -> Any:
        imp = getattr(self.kitchen, "importer", None)
        if imp is None:
            raise ValueError("Recipe import is not available.")
        return imp

    def _handler(self, kind: str) -> Any:
        async def run(p: dict[str, Any]) -> None:
            text = run_choice(self._imp(), kind, p)
            ch = self.channels.get(str(p.get("channel") or ""))
            if ch is not None and p.get("chat_id"):
                from ..core.interfaces import OutgoingMessage

                await ch.send(OutgoingMessage(str(p["chat_id"]), text))

        return run

    async def show(self, chat: ChatRef, did: str) -> str:
        from ..core.actions import durable_choices
        from ..core.interfaces import send_with_actions
        from ..core.notice import make_notice

        imp = self._imp()
        text, card, buttons = draft_card(imp, did)
        channel = self.channels.get(chat.channel)
        if channel is None or not chat.chat_id:
            return text
        where = {"channel": chat.channel, "chat_id": chat.chat_id}
        actions = durable_choices({label: (kind, {**p, **where}) for label, (kind, p) in buttons.items()})
        await send_with_actions(
            channel, chat.chat_id, text, actions, card=card, once=True,
            notice=make_notice("needs_you", open="recipes"),
        )  # fmt: skip
        return (
            "A confirm card is shown; the recipe is saved only when the user taps Save (or Update/Keep both)."
        )

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from claude_agent_sdk import create_sdk_mcp_server, tool

        async def show_draft(args: dict[str, Any]) -> dict[str, Any]:
            try:
                out = await self.show(chat, str(args.get("draft_id") or "").strip())
            except (LookupError, ValueError) as e:
                out = f"Error: {e}"
            return {"content": [{"type": "text", "text": out}]}

        t = tool(
            TOOL,
            "Post a compact confirm card for a recipe draft from import_recipe (Save / Discard; for a "
            "duplicate Update / Keep both). Use it after import_recipe instead of asking in text.",
            {"type": "object", "properties": {"draft_id": {"type": "string"}}, "required": ["draft_id"]},
        )(show_draft)
        return {
            "recipe_drafts": (
                create_sdk_mcp_server(name="recipe_drafts", tools=[t]),
                [f"mcp__recipe_drafts__{TOOL}"],
            )
        }

    def inbox_items(self) -> list[dict[str, Any]]:
        imp = getattr(self.kitchen, "importer", None)
        if imp is None:
            return []
        return [
            {
                "id": f"recipe_draft:{d['id']}",
                "kind": "recipe",
                "title": f"Recipe draft: {d['title']}",
                "body": f"{d['ingredients']} ingredients, waiting for review",
                "actions": [],
                "open": "recipes",
                "open_action": "review",
            }
            for d in imp.drafts_json()
        ]
