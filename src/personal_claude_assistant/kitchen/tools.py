"""In-process MCP server "kitchen": stock, shopping list, recipes, cooking, purchases, barcode lookup."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from .off import LookupFailed
from .service import KitchenService, loc_label, shop_line, stock_line
from .stocktake import duplicates, for_service, tidy_duplicate
from .store import norm_location
from .units import fmt_qty

TOOLS = (
    "stock_add",
    "stock_remove",
    "stock_query",
    "shopping_add",
    "shopping_list",
    "shopping_check",
    "recipe_add",
    "recipe_find",
    "cookable",
    "cooked",
    "purchases_add",
    "barcode_lookup",
    "import_recipe",
    "confirm_recipe",
    "tidy_recipe",
    "stock_take",
    "stock_duplicates",
    "stock_move",
    "use_it_up",
    "price_history",
)
NAMES = [f"mcp__kitchen__{n}" for n in TOOLS]

KITCHEN_PROMPT = (
    "## Kitchen\nStock (storage/fridge/freezer), shopping list and recipes: tools `stock_*`, `shopping_*`, "
    "`recipe_*`, `cookable`, `cooked`, `purchases_add`, `import_recipe`, `stock_take`, "
    "`use_it_up`, `price_history`, `barcode_lookup` "
    "(search them when needed; their descriptions say how). Receipt photo: parse it, let the user confirm "
    "the list, only then "
    "`purchases_add`. Recipe photo/PDF/card/link, or 'save the recipe we just talked about': "
    "`import_recipe` (a draft), then `show_recipe_draft` for the Save/Discard card; never free text. "
    "Eating without a recipe ('hatte 2 Eier und einen Skyr', 'had some ham for breakfast', 'Käse ist "
    "alle'): one `stock_remove` call with all items (how=ate; 'alle'/'leer'/'used up' = used_up), "
    "no asking back when it is clear; 'some'/'etwas' = no qty. Spoiled or thrown away ('Schinken ist "
    "schlecht, weggeworfen'): how=thrown (logged as waste). Reply with the tool's short confirmation. "
    "Commands: `/shop`, "
    "`/stock`, `/cook`.\n"
)

_ITEM = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "barcode": {"type": "string"},
        "qty": {"type": "number"},
        "unit": {"type": "string", "description": "g, kg, ml, l, Stk, EL, TL or a custom unit"},
        "location": {"type": "string", "description": "storage | fridge | freezer | custom"},
        "best_before": {"type": "string", "description": "YYYY-MM-DD"},
    },
}


_BY_HAND = (
    "The stock is ONLY the storage room and the user keeps it by hand: no fridge, no freezer. Buying "
    "something, a receipt or a ticked-off shopping entry never changes the stock; call `stock_add` only when "
    "the user says something is in, or goes into, the storage room (or its amount). Recipe ingredients that "
    "are never kept there are 'not tracked': say you do not know whether they are at home, not that they are "
    "missing.\n"
)


def kitchen_prompt(storage_only: bool = False) -> str:
    if not storage_only:
        return KITCHEN_PROMPT
    return KITCHEN_PROMPT.replace("Stock (storage/fridge/freezer)", "Stock (storage room)") + _BY_HAND


_BY_HAND_TOOLS = {
    "stock_add": "Put something into the storage room (adds up); exact qty + unit (g, kg, ml, l, Stk, EL, "
    "TL). set=true replaces the amount instead. Only when the user says it is or goes in there; never after "
    "shopping or a receipt. min_qty: keep at least this much (falls below → onto the shopping list).",
    "shopping_check": "Mark a shopping entry (#id or name) as bought. The stock does not change.",
    "purchases_add": "Tick a batch of bought items off the shopping list (receipt photo, 'I bought ...'). "
    "The stock does not change. Receipt (Kassenbon): read the bought items, ignore deposit (Pfand), bags, "
    "discounts and totals; show the parsed list, let the user confirm, then call this once with all items.",
    "stock_take": "Guided stock take of the storage room (location pantry, or household for cleaning "
    "things). With text='rice, 2 tomato cans' it returns a proposal (nothing is saved). After the user "
    "confirms, call again with location + rows to SET the quantities (never adds; unseen stock is kept).",
}
"""Other descriptions when the stock is only the storage room, kept by hand (config ``storage_only``)."""


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


Handler = Callable[[dict[str, Any]], Awaitable[str]]


def _safe(fn: Handler) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
    async def run(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(await fn(args))
        except (ValueError, LookupError, LookupFailed) as e:
            return _text(f"Error: {e}")

    return run


def _str(args: dict[str, Any], key: str) -> str | None:
    v = args.get(key)
    return str(v).strip() or None if v is not None else None


def _list(v: Any) -> list[Any]:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return [v]
    return v if isinstance(v, list) else []


def kitchen_tools(svc: KitchenService) -> list[SdkMcpTool[Any]]:
    st = svc.store

    async def _stock_add(args: dict[str, Any]) -> str:
        name = str(args.get("name") or "")
        if args.get("always") is not None:
            p = st.set_always(name, bool(args["always"]))
            return f"{p.name}: always there, no amount is kept." if p.always else f"{p.name}: counted again."
        if (known := st.find_product(name)) is not None and known.always and not args.get("set"):
            return f"{known.name} is marked as always there; nothing to add."
        if args.get("set"):
            item = st.stock_set(name, args.get("qty") or 0, _str(args, "unit"), _str(args, "location"))
            msg = (
                f"Set: {stock_line(item, st.today(), st.instance)} ({loc_label(item.location)})."
                if item
                else f"{name}: none left."
            )
        else:
            item = st.stock_add(
                name,
                args.get("qty"),
                _str(args, "unit"),
                _str(args, "location"),
                _str(args, "best_before"),
                _str(args, "category"),
            )
            msg = f"Added: {stock_line(item, st.today(), st.instance)} ({loc_label(item.location)})."
        if args.get("min_qty") is not None:
            p = st.set_min(name, args.get("min_qty"), _str(args, "unit"))
            msg += f" Minimum {fmt_qty(p.min_qty, p.default_unit) or 'cleared'}."
        return msg

    async def _stock_remove(args: dict[str, Any]) -> str:
        items = [i for i in _list(args.get("items")) if isinstance(i, dict)]
        if not items:
            items = [{k: args.get(k) for k in ("name", "qty", "unit", "location", "how")}]
        how_all = _str(args, "how")
        done, missing = [], []
        for i in items:
            how = str(i.get("how") or how_all or ("used_up" if len(items) == 1 else "ate")).strip()
            if how not in ("ate", "used_up", "thrown"):
                how = "used_up"
            name = str(i.get("name") or "").strip()
            unit_in = str(i.get("unit") or "").strip() or None
            loc_in = str(i.get("location") or "").strip() or None
            try:
                hit = st.find_stocked(name)
                name = hit.name if hit is not None else name
                if how == "used_up":
                    p, took, unit = st.stock_remove(name, i.get("qty"), unit_in, loc_in)
                    st.track(p.id)  # used up, not a mistake: missing from now on
                else:
                    p, took, unit = st.consume(name, i.get("qty"), unit_in, loc_in, thrown=how == "thrown")
            except LookupError as e:
                missing.append(f"{name or '?'} ({e})" if "No " in str(e) else name or "?")
                continue
            except ValueError as e:
                missing.append(f"{name}: {e}")
                continue
            have = st.total(p.id, unit) if unit else 0.0
            left = fmt_qty(have, unit) if have > 1e-9 else ""
            tag = " (thrown away, logged)" if how == "thrown" else ""
            done.append(f"{fmt_qty(took, unit)} {p.name}{tag}; {left or 'none'} left")
        out = ("Removed " + " · ".join(done) + ".") if done else ""
        if missing:
            out += (" " if out else "") + "Not in stock: " + ", ".join(missing) + "."
        return out or "Nothing removed."

    async def _stock_move(args: dict[str, Any]) -> str:
        p, moved, unit = st.stock_move(
            str(args.get("name") or ""),
            str(args.get("to_location") or ""),
            _str(args, "from_location"),
            args.get("qty"),
            _str(args, "unit"),
        )
        dest = loc_label(norm_location(str(args.get("to_location") or "")) or "")
        return f"Moved {fmt_qty(moved, unit)} {p.name} to {dest}.".replace("  ", " ")

    async def _stock_query(args: dict[str, Any]) -> str:
        if args.get("expiring_days") is not None:
            items = st.expiring(int(args["expiring_days"]))
            if not items:
                return "Nothing expires in that window."
            return "\n".join(
                f"• {stock_line(i, st.today(), st.instance)} ({loc_label(i.location)})" for i in items
            )
        return svc.stock_text(str(args.get("location") or args.get("query") or ""))

    async def _use_it_up(args: dict[str, Any]) -> str:
        return svc.use_it_up_text(max(0, min(int(args.get("days") or 3), 30)))

    async def _price_history(args: dict[str, Any]) -> str:
        if svc.prices is None:
            return "No receipt prices: Lidl receipt sync is off."
        return svc.prices.text(str(args.get("product") or ""))

    async def _shopping_add(args: dict[str, Any]) -> str:
        items = _list(args.get("items")) or [args]
        added = [st.shopping_add(str(i.get("name") or ""), i.get("qty"), i.get("unit")) for i in items]
        return "On the list: " + ", ".join(shop_line(i, st.instance) for i in added)

    async def _shopping_list(args: dict[str, Any]) -> str:
        return svc.shopping_text()

    async def _shopping_check(args: dict[str, Any]) -> str:
        item, stock = st.shopping_check(
            str(args.get("item") or ""),
            _str(args, "location"),
            args.get("qty"),
            _str(args, "unit"),
            _str(args, "best_before"),
        )
        if stock is None:
            return f"{item.text} is ticked off." + (" The stock did not change." if st.storage_only else "")
        line = stock_line(stock, st.today(), st.instance)
        return f"Bought {item.text}: {line} in {loc_label(stock.location)}."

    async def _recipe_add(args: dict[str, Any]) -> str:
        r = st.recipe_add(
            str(args.get("title") or ""),
            _list(args.get("ingredients")),
            [str(s) for s in _list(args.get("steps"))],
            int(args.get("servings") or 2),
            args.get("time_min"),
            [str(t) for t in _list(args.get("tags"))],
            _str(args, "source_url"),
            _str(args, "notes"),
        )
        return f"Saved recipe #{r.id} {r.title} ({len(r.ingredients)} ingredients, {len(r.steps)} steps)."

    def _importer() -> Any:
        if svc.importer is None:
            raise ValueError("Recipe import is not available.")
        return svc.importer

    async def _import_recipe(args: dict[str, Any]) -> str:
        try:
            return await _importer().import_recipe(str(args.get("source") or ""))
        except (ValueError, LookupError, LookupFailed):
            raise
        except Exception as e:  # fetch / model / file problems: report, don't crash the turn
            raise ValueError(f"could not import: {type(e).__name__}: {str(e)[:150]}") from e

    async def _confirm_recipe(args: dict[str, Any]) -> str:
        edits = args.get("edits")
        if isinstance(edits, str):
            try:
                edits = json.loads(edits)
            except ValueError:
                raise ValueError("edits must be a JSON object") from None
        return _importer().confirm(str(args.get("draft_id") or ""), edits, args.get("update"))

    async def _tidy_recipe(args: dict[str, Any]) -> str:
        imp = _importer()
        did = imp.edit_recipe(st.resolve_recipe(str(args.get("recipe") or "")).id)
        try:
            await imp.tidy(did, str(args.get("note") or ""))
        except Exception:
            imp.discard(did)
            raise
        return imp.preview_text(did)

    async def _stock_take(args: dict[str, Any]) -> str:
        stk = for_service(svc)
        loc = str(args.get("location") or "")
        if args.get("rows") is not None:  # confirmed: same apply path as the app
            rows = args["rows"]
            if isinstance(rows, str):
                rows = json.loads(rows)
            s = stk.apply(loc, rows)
            return "Stock take applied: " + ", ".join(f"{v} {k}" for k, v in s.items() if v) + "."
        rows = await stk.analyze_text(loc, str(args.get("text") or ""))
        keep = [
            {k: r[k] for k in ("product_id", "name", "category", "seen_qty", "unit")} | {"qty": r["seen_qty"]}
            for r in rows
            if r["action"] != "not_seen"
        ]
        return (
            f"{stk.proposal_text(loc, rows)}\nShow this to the user. When they confirm, call stock_take "
            f"again with location and rows={json.dumps(keep, ensure_ascii=False)} (drop or edit rows as "
            "they say; add remove=true to a row only if they ask to remove it)."
        )

    async def _stock_duplicates(args: dict[str, Any]) -> str:
        if args.get("product") and args.get("keep"):
            p = st.find_product(str(args["product"]))
            if p is None:
                raise LookupError(f"no product {args['product']}")
            tidy_duplicate(st, p.id, str(args["keep"]))
            return f"{p.name}: kept " + (
                "both places." if args["keep"] == "both" else f"only {args['keep']}."
            )
        rows = duplicates(st)
        if not rows:
            return "Nothing is stocked in two places."
        lines = [
            f"• {r['name']}: "
            + ", ".join(f"{p['qty']:g} {p['unit']} {p['location']}".replace("  ", " ") for p in r["places"])
            for r in rows
        ]
        return (
            "In two places:\n"
            + "\n".join(lines)
            + "\nAsk which place to keep, then call again with product and keep."
        )

    async def _recipe_find(args: dict[str, Any]) -> str:
        if args.get("id") or args.get("full"):
            ref = args.get("id") or args.get("query") or ""
            return svc.recipe_text(st.resolve_recipe(ref))
        found = st.recipe_find(_str(args, "query"))
        if not found:
            return "No matching recipes."
        return "\n".join(
            f"• #{r.id} {r.title} ({r.servings} serv.{f', {r.time_min} min' if r.time_min else ''})"
            + (f" [{', '.join(r.tags)}]" if r.tags else "")
            for r in found[:20]
        )

    async def _cookable(args: dict[str, Any]) -> str:
        servings = int(args["servings"]) if args.get("servings") else None
        if args.get("recipe"):
            if args.get("add_missing"):
                added = st.shop_missing(args["recipe"], servings)
                return "Added to shopping list: " + (", ".join(i.text for i in added) or "nothing missing")
            return svc.cookable_text([st.coverage(args["recipe"], servings)])
        return svc.cookable_text(st.cookable(servings, int(args.get("limit") or 5)))

    async def _cooked(args: dict[str, Any]) -> str:
        servings = int(args["servings"]) if args.get("servings") else None
        r, used = st.cooked(str(args.get("recipe") or ""), servings)
        parts = ", ".join(f"{fmt_qty(q, u)} {n}" for n, q, u in used) or "nothing tracked in stock"
        return f"Logged {r.title}. Used: {parts}."

    async def _purchases_add(args: dict[str, Any]) -> str:
        return (await svc.receipt_add(_list(args.get("items"))))["text"]

    async def _barcode_lookup(args: dict[str, Any]) -> str:
        res = await svc.barcode_lookup(str(args.get("barcode") or ""))
        if not res["found"]:
            return "Unknown barcode — ask the user for the product name."
        p = res["product"]
        bits = [p["name"], p.get("brand"), res.get("quantity"), p.get("category")]
        return " · ".join(str(b) for b in bits if b) + f" (product #{p['id']}, {res['source']})"

    defs: list[tuple[str, str, dict[str, Any], Callable[[dict[str, Any]], Awaitable[str]]]] = [
        (
            "stock_add",
            "Put something into stock (adds up); exact qty + unit (g, kg, ml, l, Stk, EL, TL). set=true "
            "replaces the amount at that location instead. "
            "Location defaults by category (dairy/meat/fresh → fridge, frozen → freezer, else storage). "
            "min_qty: keep at least this much (falls below → auto onto the shopping list).",
            {
                "type": "object",
                "properties": {
                    **_ITEM["properties"],
                    "set": {"type": "boolean"},
                    "category": {"type": "string", "description": "dairy|meat|fresh|frozen|..."},
                    "min_qty": {"type": "number"},
                    "always": {
                        "type": "boolean",
                        "description": "true: always at home (salt, oil), no amount; false: count it again",
                    },
                },
                "required": ["name"],
            },
            _stock_add,
        ),
        (
            "stock_remove",
            "Take things out of stock, several at once via `items`. how: ate (eaten; no qty = one "
            "portion: 1 piece, 150 g, 200 ml), used_up (no qty = all of it gone), thrown (spoiled/thrown "
            "away; no qty = all of it; logged as waste). Default: ate for a list, used_up for one name. "
            "Answers what was removed, what is left and what was not found.",
            {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "qty": {"type": "number"},
                                "unit": {"type": "string"},
                                "location": {"type": "string"},
                                "how": {"type": "string", "enum": ["ate", "used_up", "thrown"]},
                            },
                            "required": ["name"],
                        },
                    },
                    "name": {"type": "string"},
                    "qty": {"type": "number"},
                    "unit": {"type": "string"},
                    "location": {"type": "string"},
                    "how": {"type": "string", "enum": ["ate", "used_up", "thrown"]},
                },
            },
            _stock_remove,
        ),
        (
            "stock_query",
            "What is in stock: by location, by name query, or what expires within expiring_days.",
            {
                "type": "object",
                "properties": {
                    "location": {"type": "string"},
                    "query": {"type": "string"},
                    "expiring_days": {"type": "integer"},
                },
            },
            _stock_query,
        ),
        (
            "shopping_add",
            "Put items on the shopping list (same item again adds up). Give `items` for several.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "qty": {"type": "number"},
                    "unit": {"type": "string"},
                    "items": {"type": "array", "items": _ITEM},
                },
            },
            _shopping_add,
        ),
        ("shopping_list", "The open shopping list.", {"type": "object", "properties": {}}, _shopping_list),
        (
            "shopping_check",
            "Mark a shopping entry (#id or name) as bought and put it into stock.",
            {
                "type": "object",
                "properties": {
                    "item": {"type": "string", "description": "#id or name"},
                    "location": {"type": "string"},
                    "qty": {"type": "number"},
                    "unit": {"type": "string"},
                    "best_before": {"type": "string"},
                },
                "required": ["item"],
            },
            _shopping_check,
        ),
        (
            "recipe_add",
            "Save a recipe the user dictates: each ingredient as name + qty + unit, steps as a list. For a "
            "recipe photo, PDF, card or link use import_recipe instead.",
            {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "servings": {"type": "integer"},
                    "time_min": {"type": "integer"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "source_url": {"type": "string"},
                    "notes": {"type": "string"},
                    "ingredients": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "qty": {"type": "number"},
                                "unit": {"type": "string"},
                                "optional": {"type": "boolean"},
                                "note": {"type": "string"},
                            },
                            "required": ["name"],
                        },
                    },
                    "steps": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "ingredients"],
            },
            _recipe_add,
        ),
        (
            "recipe_find",
            "Search recipes by title, tag or ingredient (empty = all). id or full=true returns one recipe "
            "with ingredients and steps.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "id": {"type": "integer"},
                    "full": {"type": "boolean"},
                },
            },
            _recipe_find,
        ),
        (
            "cookable",
            "What can be cooked with the current stock: recipes ranked by share of ingredients in stock "
            "(scaled to servings, prefers soon-expiring items), with what is missing. With recipe: just that "
            "one; add_missing=true puts its missing items on the shopping list.",
            {
                "type": "object",
                "properties": {
                    "servings": {"type": "integer"},
                    "limit": {"type": "integer"},
                    "recipe": {"type": "string", "description": "#id or title"},
                    "add_missing": {"type": "boolean"},
                },
            },
            _cookable,
        ),
        (
            "cooked",
            "The user cooked a recipe: subtract its ingredients (scaled to servings) from stock and log it.",
            {
                "type": "object",
                "properties": {"recipe": {"type": "string"}, "servings": {"type": "integer"}},
                "required": ["recipe"],
            },
            _cooked,
        ),
        (
            "purchases_add",
            "Put a batch of bought items into stock and tick them off the shopping list (receipt photo or "
            "scan mode). Receipt (Kassenbon): read the bought items with quantities, ignore deposit "
            "(Pfand), bags (Tüte), discounts/coupons and totals; show the parsed list, let the user confirm "
            "or fix it, then call this once with all items. Each item: name or barcode, qty, unit, "
            "location?.",
            {
                "type": "object",
                "properties": {"items": {"type": "array", "items": _ITEM}},
                "required": ["items"],
            },
            _purchases_add,
        ),
        (
            "import_recipe",
            "Import an existing recipe into the kitchen DB. source = recipe URL, pasted recipe text, or the "
            "path/library id of a photo (cookbook page, handwritten card), PDF or text file the user just "
            "sent. For a recipe from this conversation ('save the recipe we just talked about') pass its "
            "full text: title, servings, one ingredient per line with amount, then the steps. Reads it "
            "(schema.org data for links, ingredient lines locally, else the model), keeps units as written, "
            "matches kitchen products and returns a PREVIEW draft (lines marked ? are unsure; duplicates "
            "are flagged). Then call show_recipe_draft (Save/Discard card) when available, else show the "
            "preview, point out lines marked ? and call confirm_recipe once the user agrees. Use "
            "this, not recipe_add or a free-text answer, for any recipe the user sends. `/recipes import` "
            "bulk-imports the library folder recipes/inbox.",
            {"type": "object", "properties": {"source": {"type": "string"}}, "required": ["source"]},
            _import_recipe,
        ),
        (
            "confirm_recipe",
            "Save a draft from import_recipe as a real recipe. edits? = {name, servings, time_min, tags, "
            "steps, ingredients: [{name, qty, unit, note}] (replaces all), remove_ingredients: [names]}. If "
            "a duplicate was flagged, ask the user and pass update=true (replace the existing one) or "
            "false (keep both).",
            {
                "type": "object",
                "properties": {
                    "draft_id": {"type": "string"},
                    "edits": {"type": "object"},
                    "update": {"type": "boolean"},
                },
                "required": ["draft_id"],
            },
            _confirm_recipe,
        ),
        (
            "tidy_recipe",
            "Repair a saved recipe that was read badly (ingredients ended up in the steps, units inside "
            "names, steps glued together). recipe = #id or title; note? = what the user says is wrong. "
            "Returns a draft that changes the recipe in place: show the preview, then confirm_recipe once "
            "they agree.",
            {
                "type": "object",
                "properties": {"recipe": {"type": "string"}, "note": {"type": "string"}},
                "required": ["recipe"],
            },
            _tidy_recipe,
        ),
        (
            "stock_take",
            "Guided stock take for one place (fridge|freezer|pantry|household). With text='milk, 2 yoghurts' "
            "it returns a proposal (what changes vs. current stock; nothing is saved). After the user "
            "confirms, call again with location + rows to SET the quantities (never adds; unseen stock is "
            "kept).",
            {
                "type": "object",
                "properties": {
                    "location": {"type": "string"},
                    "text": {"type": "string"},
                    "rows": {"type": "string", "description": "JSON list from the proposal, once confirmed"},
                },
                "required": ["location"],
            },
            _stock_take,
        ),
        (
            "stock_move",
            "Move stock between places (e.g. pantry to fridge). All of it unless qty is given; keeps unit "
            "and best-before and merges with what is already there.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "to_location": {"type": "string", "description": "storage | fridge | freezer | custom"},
                    "from_location": {"type": "string", "description": "omit to move from wherever it is"},
                    "qty": {"type": "number"},
                    "unit": {"type": "string"},
                },
                "required": ["name", "to_location"],
            },
            _stock_move,
        ),
        (
            "stock_duplicates",
            "Products in stock at more than one place. No args: list them. With product + keep "
            "(a location, or 'both') it tidies one: only that place keeps the stock.",
            {
                "type": "object",
                "properties": {"product": {"type": "string"}, "keep": {"type": "string"}},
            },
            _stock_duplicates,
        ),
        (
            "use_it_up",
            "Stock that expires within `days` (default 3) and the top 3 saved recipes that use it up. Local "
            "ranking, no model. Use for 'what should I cook so nothing spoils?'.",
            {"type": "object", "properties": {"days": {"type": "integer"}}},
            _use_it_up,
        ),
        (
            "price_history",
            "Unit price over time of a product from the user's synced Lidl receipts ('what did butter cost "
            "over time?'): latest, median, range and the recent purchases (EUR per kg / l / piece).",
            {"type": "object", "properties": {"product": {"type": "string"}}, "required": ["product"]},
            _price_history,
        ),
        (
            "barcode_lookup",
            "Product name/brand/pack size/category for an EAN barcode (local, else Open Food Facts).",
            {"type": "object", "properties": {"barcode": {"type": "string"}}, "required": ["barcode"]},
            _barcode_lookup,
        ),
    ]
    other = _BY_HAND_TOOLS if st.storage_only else {}
    return [tool(name, other.get(name, desc), schema)(_safe(fn)) for name, desc, schema, fn in defs]


def create_kitchen_server(svc: KitchenService) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="kitchen", tools=kitchen_tools(svc)), list(NAMES)
