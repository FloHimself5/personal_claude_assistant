"""Meal plan automations on the autonomy framework (core/autonomy.py): local, no model tokens.

- ``mealplan.shopping_fill`` (default "tell"): an accepted plan puts its missing ingredients (the plan's
  needs minus stock, minus what is on the list) on the shopping list: one line, one undo for the batch.
- ``mealplan.use_it_up_swap`` (default "ask"): something expires within ~2 days and tonight's dinner does not
  use it -> offer a recipe that does. Do it swaps the day, Skip keeps it; undo restores the old day.

While autonomy is off or the policy does not allow the action, nothing changes (the plan's own confirm card
stays the fallback for the shopping list)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy, autonomy_blocks
from ..kitchen.useitup import expiring_items, rank_recipes
from .planner import Day, monday_of

log = logging.getLogger("assistant")

FILL_KIND = "mealplan.shopping_fill"
SWAP_KIND = "mealplan.use_it_up_swap"
SWAP_DAYS = 2
SWAP_FROM_HOUR, SWAP_TO_HOUR = 7, 17
MAX_MISSING = 2
"""A swap target may miss at most this many ingredients (no new shopping trip for dinner)."""


def register(svc: Any) -> None:
    def fill(p: dict[str, Any]) -> dict[str, Any]:
        plan = svc.store.get(str(p.get("week")))
        ids: list[int] = []
        if plan is not None:
            for m in svc.missing(plan):
                if m["on_list"]:
                    continue
                unit = m["unit"] if m["qty"] is not None else None
                ids.append(svc.kstore.shopping_add(m["name"], m["qty"], unit, "recipe").id)
        return {"undo": {"ids": ids}}

    def fill_once(p: dict[str, Any]) -> dict[str, Any]:
        with svc.store.transaction():  # both accept at once: the second one sees the first one's items
            return fill(p)

    def unfill(p: dict[str, Any]) -> None:
        for i in p.get("ids") or []:
            item = svc.kstore.shop_item(int(i))
            if item is not None and not item.checked:
                svc.kstore.shopping_remove(item.id)

    register_kind(
        ActionKind(
            FILL_KIND,
            reversible=True,
            max_level="silent",
            default_level="tell",
            title="Accepted meal plan fills the shopping list",
        ),
        do=fill_once,
        undo=unfill,
    )

    def swap(p: dict[str, Any]) -> dict[str, Any]:
        iso = str(p["date"])
        plan = svc.plan_for(iso)
        prev = plan.day(iso).json()
        svc.set_recipe(iso, int(p["recipe_id"]))
        return {"undo": {"date": iso, "day": prev}}

    def unswap(p: dict[str, Any]) -> None:
        iso = str(p["date"])
        with svc.store.transaction():
            plan = svc.plan_for(iso)
            old = Day.from_json(p["day"])
            plan.days = [old if d.date == iso else d for d in plan.days]
            svc.store.save(plan)

    register_kind(
        ActionKind(
            SWAP_KIND,
            reversible=True,
            max_level="tell",
            default_level="ask",
            title="Swap tonight's dinner to use up what expires",
        ),
        do=swap,
        undo=unswap,
    )


async def auto_fill(svc: Any, plan: Any) -> bool:
    """After an accept: hand the missing items to autonomy. True when autonomy took it over (acted or
    asked); False when the caller should do what it did before (the confirm card). Also True when autonomy
    is running but off for this kind: then neither it nor the confirm card acts."""
    if autonomy_blocks(FILL_KIND):
        return True
    auto = autonomy()
    if auto is None or not auto.policy.decide(FILL_KIND).allowed:
        return False
    names = [m["name"] for m in svc.missing(plan) if not m["on_list"]]
    if not names:
        return False
    shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    out = await auto.propose(
        FILL_KIND,
        {"week": plan.week},
        title=f"Meal plan accepted: {len(names)} item(s) added to the shopping list ({shown})",
        source="mealplan",
    )
    return out.state in ("done", "pending")


def _uses(recipe: Any, product_ids: set[int]) -> bool:
    return any(i.product_id in product_ids and not i.optional for i in recipe.ingredients)


async def use_it_up_check(svc: Any, now: datetime | None = None) -> bool:
    """Once a day (daytime): when tonight's planned dinner leaves expiring stock unused, propose a swap to a
    recipe that uses it. True when a proposal was made."""
    now = now or svc.now()
    if not SWAP_FROM_HOUR <= now.hour < SWAP_TO_HOUR:
        return False
    auto = autonomy()
    iso = now.date().isoformat()
    if auto is None or svc.store.meta("useitup_on") == iso or not auto.policy.decide(SWAP_KIND).allowed:
        return False
    plan = svc.store.get(monday_of(now.date()).isoformat())
    if plan is None or plan.status != "accepted":
        return False
    try:
        day = plan.day(iso)
    except LookupError:
        return False
    if day.kind != "recipe" or day.cooked or day.recipe_id is None:
        return False
    if not svc.store.claim("useitup_on", iso):  # one look per day (and household), whatever the answer
        return False
    st = svc.kstore
    soon = expiring_items(st.stock(), now.date(), SWAP_DAYS)
    tonight = st.recipe(day.recipe_id)
    if not soon or tonight is None or _uses(tonight, {e.product_id for e in soon}):
        return False
    used = {d.recipe_id for d in plan.days if d.recipe_id}
    pick = None
    for s in rank_recipes(soon, st.recipes(), SWAP_DAYS, top=None):
        if s.recipe.id in used or len(st.coverage(s.recipe.id).missing) > MAX_MISSING:
            continue
        pick = s
        break
    if pick is None:
        return False
    first = soon[0]
    left = "today" if first.days_left <= 0 else f"in {first.days_left} day(s)"
    out = await auto.propose(
        SWAP_KIND,
        {"date": iso, "recipe_id": pick.recipe.id},
        title=f"{first.name} expires {left}: cook {pick.recipe.title} tonight instead of {tonight.title}?",
        source="mealplan",
    )
    return out.state in ("done", "pending")
