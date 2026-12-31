"""Direct kitchen commands (no LLM):

/shop                          open shopping list
/shop add 2 l Milch, Eier      add items (comma-separated, optional qty + unit)
/shop done <#id|name>[, ...]   bought: tick off + into stock
/shop remove <#id|name>        delete an entry · /shop clear   drop ticked-off entries
/stock [location|query]        stock by location
/cook [servings]               top cookable recipes
/recipes import                import everything in <library>/recipes/inbox (photos, PDFs, text, link files)
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from ..core.card_list import shopping_card
from ..core.interfaces import Card, Channel, OutgoingMessage, send_with_actions
from .recipe_import import INBOX
from .service import KitchenService, loc_label, shop_line
from .units import parse_item

SHOP_USAGE = "Usage: /shop · /shop add 2 l Milch, Eier · /shop done <name|#id> · /shop remove <name|#id>"
Handler = Callable[[Any, str], Awaitable[str]]
log = logging.getLogger(__name__)
RECIPES_USAGE = f"Usage: /recipes import (processes the files in the library folder {INBOX})"


def _split(rest: str) -> list[str]:
    return [p.strip() for p in rest.replace(";", ",").split(",") if p.strip()]


def run_shop(svc: KitchenService, arg: str) -> str:
    st = svc.store
    words = arg.strip().split(maxsplit=1)
    if not words:
        return svc.shopping_text()
    verb, rest = words[0].lower(), words[1] if len(words) > 1 else ""
    try:
        if verb in ("add", "+"):
            if not rest.strip():
                return SHOP_USAGE
            added = []
            for part in _split(rest):
                name, qty, unit = parse_item(part)
                added.append(st.shopping_add(name, qty, unit))
            return "On the list: " + ", ".join(shop_line(i, st.instance) for i in added)
        if verb in ("done", "check", "bought", "erledigt"):
            if not rest.strip():
                return SHOP_USAGE
            out = []
            for part in _split(rest):
                item, stock = st.shopping_check(part)
                done = "" if st.storage_only else " (already done)"
                out.append(f"{item.text} → {loc_label(stock.location)}" if stock else f"{item.text}{done}")
            return "Bought: " + ", ".join(out)
        if verb in ("remove", "rm", "delete", "del"):
            return "Removed: " + ", ".join(st.shopping_remove(p).text for p in _split(rest))
        if verb == "clear":
            return f"Cleared {st.shopping_clear_checked()} ticked-off entries."
        if verb == "help":
            return SHOP_USAGE
    except (ValueError, LookupError) as e:
        return str(e)
    return SHOP_USAGE


def shop_command(svc: KitchenService) -> Handler:
    async def handle(msg: Any, arg: str) -> str:
        return run_shop(svc, arg)

    return handle


def shop_list_card(svc: KitchenService) -> Card | None:
    """The open shopping list as a compact list card (Done = tick off in the app)."""
    me = svc.store.instance
    return shopping_card([(i.id, shop_line(i, me), "") for i in svc.store.shopping()])


def shop_command_app(svc: KitchenService, channels: Mapping[str, Any]) -> Handler:
    """`/shop` with no arguments on the app channel: the list card (text stays as fallback)."""
    plain = shop_command(svc)

    async def handle(msg: Any, arg: str) -> str:
        channel = channels.get(getattr(msg, "channel", ""))
        card = shop_list_card(svc) if not arg.strip() and getattr(channel, "name", "") == "app" else None
        if card is None:
            return await plain(msg, arg)
        await send_with_actions(channel, msg.chat_id, svc.shopping_text(), None, msg.message_id, card=card)
        return ""

    return handle


def stock_command(svc: KitchenService) -> Handler:
    async def handle(msg: Any, arg: str) -> str:
        try:
            return svc.stock_text(arg)
        except ValueError as e:
            return str(e)

    return handle


def cook_command(svc: KitchenService) -> Handler:
    async def handle(msg: Any, arg: str) -> str:
        arg = arg.strip()
        servings = int(arg) if arg.isdigit() and 0 < int(arg) < 100 else None
        return svc.cookable_text(svc.store.cookable(servings, limit=5))

    return handle


def recipes_command(svc: KitchenService, channels: Mapping[str, Channel]) -> Handler:
    """`/recipes import`: the inbox runs as a background task (one file at a time); the summary is posted."""
    running: set[asyncio.Task[None]] = set()

    async def handle(msg: Any, arg: str) -> str:
        imp = svc.importer
        if arg.strip().lower() not in ("import", "importieren"):
            return RECIPES_USAGE
        if imp is None or imp.library_root is None:
            return "Recipe import needs the file library (library.enabled)."
        if running:
            return "A recipe import is already running."
        inbox = imp.library_root / INBOX
        inbox.mkdir(parents=True, exist_ok=True)
        n = sum(1 for p in inbox.iterdir() if p.is_file() and not p.name.startswith("."))
        if not n:
            return f"Nothing to import: drop recipe photos, PDFs, text or link files into {INBOX}."

        async def job() -> None:
            try:
                text = (await imp.import_inbox()).text()
            except Exception as e:
                log.exception("recipe inbox import failed")
                text = f"Recipe import failed: {e}"
            await channels[msg.channel].send(OutgoingMessage(msg.chat_id, text, reply_to=msg.message_id))

        task = asyncio.create_task(job())
        running.add(task)
        task.add_done_callback(running.discard)
        return f"Importing {n} file(s) from {INBOX}, one at a time. I will post a summary."

    return handle
