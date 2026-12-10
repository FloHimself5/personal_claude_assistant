"""Direct kitchen commands (no LLM):

/shop                          open shopping list
/shop add 2 l Milch, Eier      add items (comma-separated, optional qty + unit)
/shop done <#id|name>[, ...]   bought: tick off + into stock
/shop remove <#id|name>        delete an entry · /shop clear   drop ticked-off entries
/stock [location|query]        stock by location
/cook [servings]               top cookable recipes
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from .service import KitchenService, shop_line
from .units import parse_item

SHOP_USAGE = "Usage: /shop · /shop add 2 l Milch, Eier · /shop done <name|#id> · /shop remove <name|#id>"
Handler = Callable[[Any, str], Awaitable[str]]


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
                out.append(f"{item.text} → {stock.location}" if stock else f"{item.text} (already done)")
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
