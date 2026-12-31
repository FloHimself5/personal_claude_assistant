"""MealPlanService: propose, view, change and accept a week of dinners; partner questions; cook nudges.

Local only: the planner runs on kitchen.db (recipes, stock), the admin's own calendar and, if synced,
receipt prices. The partner's calendar is never read: she gets one question through the messages share
point ("Pasta on Tuesday?") and her one-tap answer updates the day."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta, tzinfo
from functools import wraps
from typing import Any

from ..config import MealPlanConfig
from ..kitchen.store import Recipe
from ..kitchen.units import fmt_qty, name_key
from ..kitchen.useitup import expiring_items
from .planner import (
    COOKS,
    EXPIRY_WINDOW,
    KINDS,
    WEEKDAYS,
    Day,
    Evening,
    Ranker,
    classify_evening,
    monday_of,
    plan_week,
    week_dates,
    weekday_name,
)
from .store import MealPlanStore, Plan, day_from_shared

log = logging.getLogger("assistant")

Post = Callable[..., Awaitable[list[str]]]
"""``post(text, actions=None, *, card=, kind=, tier=, open=, importance=)`` (core/notify ``Notify.send``)."""
ANSWER = {"Yes": "yes", "Something else": "no", "Not home": "away"}
"""Partner answer button (messages.ASK_REPLIES) -> day state."""
PRICE_UNIT = {"g": ("kg", 1000.0), "ml": ("l", 1000.0), "pcs": ("Stk", 1.0)}
OPEN = "mealplan"
"""Deep link of the plan's notifications (the app opens Kitchen → Week)."""


def _atomic(fn: Callable[..., Any]) -> Callable[..., Any]:
    """The whole method is one transaction: the plan it reads cannot change under it (shared plan)."""

    @wraps(fn)
    def run(self: Any, *args: Any, **kw: Any) -> Any:
        with self.store.transaction():
            return fn(self, *args, **kw)

    return run


def _short_day(iso: str) -> str:
    return weekday_name(iso)[:3]


def similar_text(x: dict[str, str]) -> str:
    """'Hafermilch ≈ you have Milch' (a similar product in stock stands in)."""
    return f"{x['want']} ≈ you have {x['have']}"


def similar_merged(per_day: dict[str, list[dict[str, str]]]) -> list[dict[str, Any]]:
    """Plan-wide stand-ins merged by wanted name: [{want, have, days}]."""
    out: dict[str, dict[str, Any]] = {}
    for iso in sorted(per_day):
        for x in per_day[iso]:
            cur = out.setdefault(name_key(x["want"]), {"want": x["want"], "have": x["have"], "days": []})
            cur["days"].append(iso)
    return list(out.values())


class MealPlanService:
    def __init__(
        self,
        cfg: MealPlanConfig,
        kitchen: Any,
        store: MealPlanStore,
        *,
        calendar: Any = None,
        messages: Any = None,
        prices: Callable[[], Any] | None = None,
        post: Post | None = None,
        tz: tzinfo | None = None,
        quiet: Any = None,
        names: dict[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
        members: dict[str, str] | None = None,
    ) -> None:
        """`members`: instance -> person of the ``mealplan`` share point (a shared plan)."""
        self.members = dict(members or {})
        self.cfg, self.kitchen, self.store = cfg, kitchen, store
        self.calendar, self.messages, self.post, self.tz, self.quiet = calendar, messages, post, tz, quiet
        self._prices = prices or (lambda: getattr(kitchen, "prices", None))
        self.names = {"admin": "You", "partner": "Partner", "together": "Together", "out": "Eating out"}
        self.names.update(names or {})
        self.clock = clock or (lambda: datetime.now(tz).astimezone(tz))

    # ---- basics ------------------------------------------------------------------------------
    @property
    def kstore(self) -> Any:
        return self.kitchen.store

    def now(self) -> datetime:
        return self.clock()

    def today(self) -> date:
        return self.now().date()

    @property
    def partner(self) -> str | None:
        """The partner's instance name (messages share point), None without one."""
        m = self.messages
        if m is None:
            return None
        if self.cfg.partner:
            try:
                return str(m.resolve(self.cfg.partner))
            except LookupError:
                return None
        others = list(m.others)
        return others[0] if len(others) == 1 else None

    def cook_name(self, cook: str, who: str = "") -> str:
        """`who`: the cook's instance name in a shared plan."""
        if cook == "partner" and self.store.shared:
            name = who if who and who != self.store.me else self.store.partner
            return self.members.get(name) or name.capitalize() or self.names["partner"]
        if cook == "partner" and self.partner and self.messages is not None:
            return str(self.messages.person(self.partner))
        return self.names.get(cook, cook)

    def target_week(self, today: date | None = None) -> date:
        """This week's Monday from Monday to Thursday, else next week's (Sunday proposes next week)."""
        today = today or self.today()
        mon = monday_of(today)
        return mon if today.weekday() <= 3 else mon + timedelta(days=7)

    def plan_for(self, iso: str) -> Plan:
        """The plan whose week contains the date `iso`."""
        week = monday_of(date.fromisoformat(iso)).isoformat()
        plan = self.store.get(week)
        if plan is None:
            raise LookupError(f"no meal plan for the week of {week}")
        return plan

    def current(self) -> Plan | None:
        """The plan of this week, else the next one."""
        this = monday_of(self.today()).isoformat()
        for w in self.store.weeks():
            if w >= this:
                return self.store.get(w)
        return None

    # ---- proposing ---------------------------------------------------------------------------
    async def evenings(self, dates: list[date]) -> dict[date, Evening]:
        if self.calendar is None or not dates:
            return {}
        start = datetime.combine(dates[0], time(0), self.tz)
        end = datetime.combine(dates[-1] + timedelta(days=1), time(0), self.tz)
        try:
            events = await self.calendar.events(start, end)
        except Exception:  # noqa: BLE001 - a calendar outage plans every evening as free
            log.warning("mealplan: calendar unavailable, planning without it")
            return {}
        c = self.cfg
        return {
            d: classify_evening(events, d, self.tz, c.dinner_start, c.dinner_end, c.busy_after) for d in dates
        }

    def ranker(self, avoid: list[int] | None = None) -> Ranker:
        st = self.kstore
        recipes = [r for r in st.recipes() if r.ingredients]
        today = self.today()
        exp = expiring_items(st.expiring(EXPIRY_WINDOW), today, EXPIRY_WINDOW)
        share = {r.id: st.coverage(r.id).known_share for r in recipes}
        return Ranker(recipes, exp, share, today, avoid or [])

    def too_few_text(self, have: int) -> str:
        need = self.cfg.min_recipes
        return (
            f"Not enough recipes for a week plan yet ({have} saved, at least {need} needed). Add a few "
            "recipes (send a link, a photo or type one) and I will plan the week from them."
        )

    async def propose(self, week: date | None = None, *, regenerate: bool = False) -> Plan | str:
        """A new proposal for the week of Monday `week` (default `target_week`); a text when the recipe
        collection is too small (nothing is invented)."""
        monday = monday_of(week) if week else self.target_week()
        old = self.store.get(monday.isoformat())
        if self.store.shared and old is not None and not regenerate:
            return old  # the household has a plan for that week: never replace it unasked
        avoid = [d.recipe_id for d in old.days if d.recipe_id] if old is not None and regenerate else []
        ranker = self.ranker(avoid)
        if len(ranker.recipes) < self.cfg.min_recipes:
            return self.too_few_text(len(ranker.recipes))
        dates = week_dates(monday, self.cfg.days)
        evenings = await self.evenings([d for d in dates if d >= self.today()])
        days, short = plan_week(
            dates, evenings, ranker, today=self.today(), leftovers=self.cfg.leftovers,
            quick_max=self.cfg.quick_max_min, cooks=dict(self.cfg.cooks), default_cook=self.cfg.default_cook,
        )  # fmt: skip
        new = Plan(monday.isoformat(), "proposed", days, short)
        with self.store.transaction():
            now = self.store.get(new.week) if self.store.shared else None
            if now is not None:
                if not regenerate:
                    return now  # the partner was faster while this one was being planned
                self._keep_from(new, now)
            return self.store.save(new)

    def _keep_from(self, new: Plan, old: Plan) -> None:
        """A regenerated shared week keeps what is over, what was cooked and the open choices."""
        before = {d.date: d for d in old.days}
        today = self.today().isoformat()
        for i, d in enumerate(new.days):
            was = before.get(d.date)
            if was is None:
                continue
            if was.cooked or was.date < today:
                new.days[i] = was
            else:
                d.options = was.options

    # ---- derived view ------------------------------------------------------------------------
    def _recipe(self, rid: int | None) -> Recipe | None:
        return self.kstore.recipe(rid) if rid else None

    def day_missing(
        self, plan: Plan, similar: dict[str, list[dict[str, str]]] | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        """Missing ingredients per day (date -> [{name, qty, unit, product_id}]), walking the open days in
        order and using the stock up as they go (two recipes on the same spinach both count). Same rules as
        the kitchen's recipe coverage: staples are there, household stock does not count, and an ingredient
        a similar product stands in for (``KitchenStore.coverage(...).similar``) is not missing; those go to
        ``similar`` (date -> [{want, have}]) when given. Items nobody keeps in stock carry ``untracked``."""
        st, today = self.kstore, self.today()
        staples = st.staple_ids()
        rows: dict[int, list[Any]] = {}
        left: dict[tuple[int, str], float] = {}
        out: dict[str, list[dict[str, Any]]] = {}
        for d in sorted(plan.days, key=lambda x: x.date):
            r = self._recipe(d.recipe_id) if d.kind == "recipe" else None
            if r is None or d.cooked or d.date < today.isoformat():
                continue
            scale = (d.servings or r.servings) / max(r.servings, 1)
            cov = st.coverage(r.id, d.servings or r.servings)
            subs = {name_key(x["want"]): x["have"] for x in cov.similar}
            unknown = {name_key(m.name) for m in cov.untracked}
            miss: list[dict[str, Any]] = []
            day_subs: list[dict[str, str]] = []

            def stands_in(
                name: str, subs: dict[str, str] = subs, out: list[dict[str, str]] = day_subs
            ) -> bool:
                have = subs.get(name_key(name))
                if have is not None:
                    out.append({"want": name, "have": have})
                return have is not None

            for ing in r.ingredients:
                if ing.optional or ing.product_id in staples:
                    continue
                if name_key(ing.name) in unknown:  # for the shopping list, but not "missing"
                    qty = None if ing.qty is None else round(ing.qty * scale, 2)
                    miss.append({"name": ing.name, "qty": qty, "unit": ing.unit,
                                 "product_id": ing.product_id, "untracked": True})  # fmt: skip
                    continue
                have_rows = rows.setdefault(ing.product_id, st.food_stock_of(ing.product_id))
                if ing.qty is None:
                    if not have_rows and not stands_in(ing.name):
                        miss.append(
                            {"name": ing.name, "qty": None, "unit": ing.unit, "product_id": ing.product_id}
                        )
                    continue
                same = [x for x in have_rows if x.unit == ing.unit]
                if have_rows and not same:
                    continue  # stocked in another unit: counts as there (like the kitchen's coverage)
                key = (ing.product_id, ing.unit)
                have = left.setdefault(key, sum(x.qty for x in same))
                need = ing.qty * scale
                if have >= need - 1e-9:
                    left[key] = have - need
                elif stands_in(ing.name):
                    continue
                else:
                    left[key] = 0.0
                    miss.append({"name": ing.name, "qty": round(need - have, 2), "unit": ing.unit,
                                 "product_id": ing.product_id})  # fmt: skip
            out[d.date] = miss
            if similar is not None and day_subs:
                similar[d.date] = day_subs
        return out

    def missing(
        self, plan: Plan, per_day: dict[str, list[dict[str, Any]]] | None = None
    ) -> list[dict[str, Any]]:
        """Missing items across the plan, merged by product: {name, qty, unit, days, on_list}."""
        per_day = self.day_missing(plan) if per_day is None else per_day
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for iso in sorted(per_day):
            for m in per_day[iso]:
                key = (name_key(m["name"]), m["unit"])
                cur = merged.setdefault(
                    key,
                    {
                        "name": m["name"],
                        "qty": None,
                        "unit": m["unit"],
                        "days": [],
                        "product_id": m["product_id"],
                    },
                )
                if m["qty"] is not None:
                    cur["qty"] = round((cur["qty"] or 0) + m["qty"], 2)
                cur["days"].append(iso)
        for m in merged.values():
            m["on_list"] = self.kstore.open_entry(m["product_id"], m["name"]) is not None
        return list(merged.values())

    def budget(self, missing: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Rough cost of the missing items from receipt prices; None without price history."""
        book = self._prices()
        if book is None:
            return None
        total, priced, unpriced = 0.0, 0, 0
        for m in missing:
            if m["on_list"]:
                continue
            want = PRICE_UNIT.get(m["unit"])
            series = book.history(m["name"], 1) if want and m["qty"] else []
            hit = next((s for s in series if s.get("unit") == want[0]), None) if want else None
            if hit is None:
                unpriced += 1
                continue
            total += float(hit["latest"]) * float(m["qty"]) / want[1]
            priced += 1
        if not priced:
            return None
        return {"estimate_eur": round(total, 2), "priced": priced, "unpriced": unpriced,
                "limit_eur": self.cfg.budget_eur}  # fmt: skip

    def view(self, plan: Plan) -> dict[str, Any]:
        """The plan as the app and the card see it (recipes, cooks, missing counts, budget)."""
        subs: dict[str, list[dict[str, str]]] = {}
        per_day = self.day_missing(plan, subs)
        missing = self.missing(plan, per_day)
        days = []
        for d in plan.days:
            r = self._recipe(d.recipe_id)
            miss = [m for m in per_day.get(d.date, []) if not m.get("untracked")]
            row = d.json()
            for k in ("cook_who", "asked_by"):
                row.pop(k)
            if d.asked_by and d.asked_by != self.store.me:
                row["partner"] = None  # the partner's own question to me, not one of mine
            days.append(
                {
                    **row,
                    "options": [self._option_view(o) for o in d.options],
                    "weekday": WEEKDAYS[d.weekday],
                    "recipe": None if r is None else {
                        "id": r.id, "title": r.title, "time_min": r.time_min, "servings": r.servings,
                    },
                    "cook_name": self.cook_name(d.cook, d.cook_who),
                    "missing": [{k: m[k] for k in ("name", "qty", "unit")} for m in miss],
                    "missing_count": len(miss),
                    "similar": subs.get(d.date, []),
                }
            )  # fmt: skip
        open_missing = [m for m in missing if not m["on_list"]]
        hint = None
        if plan.short_by:
            hint = f"{plan.short_by} evening(s) without a fitting recipe: add recipes to fill them."
        return {
            "week": plan.week,
            "end": (date.fromisoformat(plan.week) + timedelta(days=len(plan.days) - 1)).isoformat(),
            "status": plan.status,
            "days": days,
            "missing": [{k: m[k] for k in ("name", "qty", "unit", "days", "on_list")} for m in missing],
            "missing_open": len(open_missing),
            "similar": similar_merged(subs),
            "budget": self.budget(missing),
            "short_by": plan.short_by,
            "hint": hint,
            "partner": self.cook_name("partner") if self.partner or self.store.partner else None,
            "shared": self.store.shared,
            "can_ask": self.can_ask(plan),
            "asks_left": max(0, self.cfg.ask_max - self.store.asks_in(plan.week)),
        }

    def _option_view(self, o: dict[str, Any]) -> dict[str, Any]:
        d = Day.from_json(o["day"])
        r = self._recipe(d.recipe_id)
        by = str(o.get("by") or "")
        title = r.title if r is not None else (d.reasons[0] if d.kind == "free" and d.reasons else "")
        return {"id": o["id"], "kind": d.kind, "title": title, "by": self.members.get(by) or by.capitalize()}

    # ---- changes -----------------------------------------------------------------------------
    @_atomic
    def choose(self, iso: str, option: str) -> Plan:
        """Two dinners were planned for one evening: take `option` ("" keeps the one shown). The others go."""
        plan = self.plan_for(iso)
        day = plan.day(iso)
        if not option:
            day.options = []
            return self.store.save(plan)
        hit = next((o for o in day.options if o["id"] == option), None)
        if hit is None:
            raise LookupError("that choice is no longer there")
        raw = {**hit["day"], "date": iso, "options": []}
        picked = Day.from_json(day_from_shared(raw, self.store.me) if self.store.shared else raw)
        plan.days = [picked if d.date == iso else d for d in plan.days]
        return self.store.save(plan)

    @_atomic
    def accept(self, plan: Plan, add_missing: bool = False) -> tuple[Plan, list[str]]:
        plan = self.store.get(plan.week) or plan
        plan.status = "accepted"
        self.store.save(plan)
        return plan, (self.add_missing(plan) if add_missing else [])

    @_atomic
    def add_missing(self, plan: Plan) -> list[str]:
        """Put the plan's missing items on the shopping list, skipping what is already on it."""
        added = []
        for m in self.missing(plan):
            if m["on_list"]:
                continue
            unit = m["unit"] if m["qty"] is not None else None
            self.kstore.shopping_add(m["name"], m["qty"], unit, "recipe")
            added.append(m["name"])
        return added

    def alternatives(self, iso: str, n: int = 3) -> list[dict[str, Any]]:
        plan = self.plan_for(iso)
        day = plan.day(iso)
        ranker = self.ranker()
        used = [d.recipe_id for d in plan.days if d.recipe_id and d.date != iso]
        if day.recipe_id:
            used.append(day.recipe_id)
        quick = self.cfg.quick_max_min if day.quick else None
        picks = ranker.best(used, quick, n) or ranker.best(used, None, n)
        st = self.kstore
        return [
            {
                "recipe": {"id": r.id, "title": r.title, "time_min": r.time_min, "servings": r.servings},
                "missing_count": len(c.missing),
                "untracked_count": len(c.untracked),
                "reasons": ranker.reasons(r),
            }
            for r, c in ((r, st.coverage(r.id)) for r in picks)
        ]

    @_atomic
    def set_recipe(self, iso: str, recipe_id: int) -> Plan:
        plan = self.plan_for(iso)
        r = self.kstore.recipe(int(recipe_id))
        if r is None:
            raise LookupError(f"no recipe #{recipe_id}")
        day = plan.day(iso)
        day.kind, day.recipe_id, day.leftovers_of, day.cooked = "recipe", r.id, None, False
        day.reasons = ["your pick"]
        if day.cook == "out":
            day.cook = self._usual_cook(iso)
        day.partner = None if day.partner in ("yes", "no") else day.partner
        return self.store.save(plan)

    @_atomic
    def swap(self, iso: str) -> tuple[Plan, str]:
        """The next best recipe for the day; returns the plan and a line saying what changed."""
        alts = self.alternatives(iso, 1)
        if not alts:
            return self.plan_for(iso), "No other recipe fits that day: add more recipes."
        plan = self.set_recipe(iso, alts[0]["recipe"]["id"])
        return plan, f"{weekday_name(iso)}: {alts[0]['recipe']['title']}."

    @_atomic
    def swap_days(self, a: str, b: str) -> Plan:
        plan = self.plan_for(a)
        da, db = plan.day(a), plan.day(b)
        keep = ("kind", "recipe_id", "quick", "reasons", "leftovers_of", "servings", "cooked")
        for k in keep:
            va, vb = getattr(da, k), getattr(db, k)
            setattr(da, k, vb)
            setattr(db, k, va)
        return self.store.save(plan)

    def _usual_cook(self, iso: str) -> str:
        wd = WEEKDAYS[date.fromisoformat(iso).weekday()]
        return dict(self.cfg.cooks).get(wd, self.cfg.default_cook)  # type: ignore[call-overload]

    @_atomic
    def set_cook(self, iso: str, cook: str) -> Plan:
        if cook not in COOKS:
            raise ValueError(f"cook must be one of {', '.join(COOKS)}")
        plan = self.plan_for(iso)
        day = plan.day(iso)
        day.cook = cook
        if cook == "out":
            day.kind, day.reasons = "out", ["eating out"]
        elif day.kind == "out":
            day.kind, day.reasons = "free", []
        return self.store.save(plan)

    @_atomic
    def set_kind(self, iso: str, kind: str) -> Plan:
        """Mark a day as out / leftovers / free (a recipe day comes from `set_recipe`)."""
        if kind not in KINDS or kind == "recipe":
            raise ValueError("kind must be out, leftovers or free (pick a recipe for a recipe day)")
        plan = self.plan_for(iso)
        day = plan.day(iso)
        day.kind, day.recipe_id, day.quick = kind, None, False
        day.reasons = {"out": ["eating out"], "leftovers": ["leftovers"], "free": []}[kind]
        if kind == "leftovers":
            prev = (date.fromisoformat(iso) - timedelta(days=1)).isoformat()
            day.leftovers_of = prev if any(d.date == prev and d.kind == "recipe" for d in plan.days) else None
        if kind == "out":
            day.cook = "out"
        elif day.cook == "out":
            day.cook = self._usual_cook(iso)
        return self.store.save(plan)

    @_atomic
    def mark_cooked(self, iso: str) -> tuple[Plan, list[tuple[str, float, str]]]:
        """The day's recipe was cooked: stock goes down like `/kitchen/recipes/{id}/cooked`."""
        plan = self.plan_for(iso)
        day = plan.day(iso)
        if day.kind != "recipe" or not day.recipe_id:
            raise ValueError("that day has no recipe to cook")
        if day.cooked:
            return plan, []
        _, used = self.kstore.cooked(day.recipe_id, day.servings)
        day.cooked = True
        return self.store.save(plan), used

    # ---- partner -----------------------------------------------------------------------------
    def can_ask(self, plan: Plan) -> bool:
        return bool(
            self.cfg.ask_partner and self.partner and self.store.asks_in(plan.week) < self.cfg.ask_max
        )

    def ask_text(self, plan: Plan, day: Day) -> str:
        r = self._recipe(day.recipe_id)
        what = (
            r.title if r is not None else {"leftovers": "Leftovers", "out": "Eating out"}.get(day.kind, "?")
        )
        return f"{what} on {weekday_name(day.date)}?"

    @_atomic
    def ask(self, iso: str) -> tuple[Plan, str]:
        """One tap: the partner's Jarvis shows "<recipe> on <weekday>?" (Yes / Something else / Not home)."""
        plan = self.plan_for(iso)
        if not self.cfg.ask_partner or self.partner is None:
            raise ValueError("there is no partner to ask (messages share point)")
        day = plan.day(iso)
        if day.partner == "asked":
            return plan, "Already asked."
        if not self.can_ask(plan):
            raise ValueError(f"at most {self.cfg.ask_max} questions per week")
        msg = self.messages.ask(self.partner, self.ask_text(plan, day))
        self.store.add_ask(msg.id, plan.week, iso)
        day.partner, day.ask_id = "asked", msg.id
        self.store.save(plan)
        return plan, f"Asked {self.cook_name('partner')}."

    def ask_days(self, plan: Plan) -> list[str]:
        """The days worth asking about (max `ask_max`): recipe days not asked yet, the ones the partner
        cooks or shares first, then the ones with the most missing."""
        per_day = self.day_missing(plan)
        cand = [
            d
            for d in plan.days
            if d.kind == "recipe" and d.partner is None and d.date >= self.today().isoformat()
        ]
        cand.sort(
            key=lambda d: (d.cook not in ("partner", "together"), -len(per_day.get(d.date, [])), d.date)
        )
        left = max(0, self.cfg.ask_max - self.store.asks_in(plan.week))
        return [d.date for d in cand[:left]]

    async def poll_replies(self) -> int:
        """Apply the partner's answers; returns how many were applied."""
        if self.messages is None:
            return 0
        n = 0
        for mid, week, iso in self.store.open_asks():
            replies = [m for m in self.messages.store.replies(mid) if m.from_instance != self.messages.me]
            if not replies:
                continue
            state = ANSWER.get(replies[0].text.strip(), "yes")
            hit = self._apply_answer(mid, week, iso, state)
            if hit is None:
                continue
            n += 1
            await self._after_answer(*hit, state)
        return n

    @_atomic
    def _apply_answer(self, mid: int, week: str, iso: str, state: str) -> tuple[Plan, Day] | None:
        self.store.answer(mid, state)
        plan = self.store.get(week)
        if plan is None:
            return None
        try:
            day = plan.day(iso)
        except LookupError:
            return None
        if self.store.shared and day.ask_id != mid:
            return None  # the evening was changed since: the answer is about another dinner
        day.partner = state
        if state == "away":
            day.servings = 1 if day.kind == "recipe" else day.servings
            if day.cook in ("partner", "together"):
                day.cook = "admin"
        return self.store.save(plan), day

    async def _after_answer(self, plan: Plan, day: Day, state: str) -> None:
        if self.post is None or state == "yes":
            return
        who, wd = self.cook_name("partner"), weekday_name(day.date)
        if state == "away":
            await self._post(f"{who} is not home on {wd}: cooking for one.", kind="nudge", quiet=True)
            return
        alts = self.alternatives(day.date, 2)
        if not alts:
            await self._post(f"{who} would rather have something else on {wd}, but no other recipe fits.")
            return
        from ..core.actions import durable_choices
        from ..core.interfaces import Card

        choices = {
            a["recipe"]["title"][:60]: (
                "mealplan.set_recipe",
                {"date": day.date, "recipe_id": a["recipe"]["id"]},
            )
            for a in alts
        }
        choices["Keep"] = ("mealplan.noop", {})
        text = f"{who} would rather have something else on {wd}. Two ideas from your recipes:"
        card = Card(title=f"{wd}: something else?", subtitle=text, accent="attention")
        await self._post(text, durable_choices(choices), card=card, kind="conversation")

    # ---- cards -------------------------------------------------------------------------------
    def day_line(self, d: dict[str, Any]) -> str:
        wd = d["weekday"].capitalize()
        if d["kind"] == "recipe" and d["recipe"]:
            parts = [d["recipe"]["title"]]
            if d["recipe"].get("time_min"):
                parts.append(f"{d['recipe']['time_min']} min")
        else:
            parts = [{"leftovers": "Leftovers", "out": "Eating out", "free": "Free"}[d["kind"]]]
        if d["reasons"]:
            parts.append(d["reasons"][0])
        if d["missing_count"]:
            parts.append(f"{d['missing_count']} missing")
        parts.extend(similar_text(x) for x in d.get("similar", [])[:2])
        if d["kind"] != "out":
            parts.append(d["cook_name"])
        if d.get("partner") in ("yes", "no", "away", "asked"):
            parts.append({"yes": "✓", "no": "✗", "away": "not home", "asked": "?"}[d["partner"]])
        return f"{wd} · " + " · ".join(parts)

    def card(self, plan: Plan) -> tuple[str, Any, dict[str, Any]]:
        """(text, card, actions) of the plan in chat: Accept / Swap day / Regenerate (+ Ask partner)."""
        from ..core.actions import durable
        from ..core.interfaces import Card, CardSection

        v = self.view(plan)
        start, end = date.fromisoformat(v["week"]), date.fromisoformat(v["end"])
        title = f"Dinner plan {start:%d.%m.}–{end:%d.%m.}"
        lines = [self.day_line(d) for d in v["days"]]
        sub = [f"{sum(d['kind'] == 'recipe' for d in v['days'])} dinners from your recipes"]
        if v["missing_open"]:
            sub.append(f"{v['missing_open']} item(s) to buy")
        if (b := v["budget"]) is not None:
            est = f"about {b['estimate_eur']:.0f} EUR"
            if b["limit_eur"] is not None:
                est += " (within your hint)" if b["estimate_eur"] <= b["limit_eur"] else " (over your hint)"
            sub.append(est)
        footer = v["hint"] or (
            "Accepted." if plan.status == "accepted" else "Accept, swap a day or regenerate."
        )
        card = Card(
            title=title, subtitle=" · ".join(sub), sections=[CardSection("Week", lines)], footer=footer
        )
        payload = {"week": plan.week}
        actions: dict[str, Any] = {}
        if plan.status != "accepted":
            actions["Accept"] = durable("mealplan.accept", payload)
        actions["Swap day"] = durable("mealplan.swap_menu", payload, once=False)
        actions["Regenerate"] = durable("mealplan.regenerate", payload)
        if v["can_ask"] and self.ask_days(plan):
            actions[f"Ask {v['partner']}"] = durable("mealplan.ask", payload)
        text = f"{title}\n" + "\n".join(lines) + (f"\n{v['hint']}" if v["hint"] else "")
        return text, card, actions

    async def _post(
        self, text: str, actions: dict[str, Any] | None = None, *, card: Any = None, kind: str | None = None,
        quiet: bool = False, tier: str | None = None,
    ) -> list[str]:  # fmt: skip
        if self.post is None:
            return []
        if quiet and card is None:
            from ..core.interfaces import Card

            card = Card(title=text, accent="ok", kind="quiet")
        return await self.post(text, actions, card=card, kind=kind, tier=tier, open=OPEN)

    async def post_plan(self, plan: Plan, kind: str | None = None, tier: str | None = None) -> list[str]:
        text, card, actions = self.card(plan)
        ids = await self._post(text, actions, card=card, kind=kind, tier=tier)
        plan.posted = True
        self.store.mark_posted(plan.week)
        return ids

    async def post_missing_confirm(self, plan: Plan) -> bool:
        """After Accept: one confirm for the missing items (already-listed ones are left out)."""
        from ..core.actions import durable_choices
        from ..core.interfaces import Card, CardSection

        todo = [m for m in self.missing(plan) if not m["on_list"]]
        if not todo or self.post is None:
            return False
        lines = [
            f"{m['name']} {fmt_qty(m['qty'], m['unit']) if m['qty'] is not None else ''}".strip()
            + f" ({', '.join(_short_day(x) for x in m['days'])})"
            for m in todo
        ]
        n = len(todo)
        card = Card(
            title=f"Add {n} missing item(s) to the shopping list?",
            sections=[CardSection("Missing", lines)],
            footer="Items already on the list are left out.",
        )
        choices = {f"Add {n}": ("mealplan.add_missing", {"week": plan.week}), "Skip": ("mealplan.noop", {})}
        text = card.title + "\n" + "\n".join(f"• {x}" for x in lines)
        await self._post(text, durable_choices(choices), card=card)
        return True

    # ---- today, briefing, nudges -------------------------------------------------------------
    def tonight(self, today: date | None = None) -> dict[str, Any] | None:
        """Tonight's dinner of an accepted plan (view row), None without one."""
        today = today or self.today()
        plan = self.store.get(monday_of(today).isoformat())
        if plan is None or plan.status != "accepted":
            return None
        v = self.view(plan)
        return next((d for d in v["days"] if d["date"] == today.isoformat()), None)

    def tonight_text(self, d: dict[str, Any]) -> str:
        if d["kind"] == "recipe" and d["recipe"]:
            text = d["recipe"]["title"]
        else:
            text = {"leftovers": "Leftovers", "out": "Eating out", "free": "Nothing planned"}[d["kind"]]
        return text

    def tonight_detail(self, d: dict[str, Any]) -> str:
        parts = []
        if d["kind"] != "out":
            parts.append(f"{d['cook_name']} cooks" if d["cook"] != "together" else "cooking together")
        if d["missing_count"]:
            parts.append(f"{d['missing_count']} missing")
        if d["cooked"]:
            parts.append("cooked")
        return " · ".join(parts)

    def briefing_line(self, today: date | None = None) -> str | None:
        d = self.tonight(today)
        if d is None or d["kind"] == "free":
            return None
        detail = self.tonight_detail(d)
        return f"🍽 Tonight: {self.tonight_text(d)}" + (f" ({detail})" if detail else "")

    def _nudge_text(self, d: dict[str, Any]) -> str | None:
        if d["kind"] != "recipe" or d["cooked"] or not d["recipe"]:
            return None
        parts = []
        if d["missing"]:
            items = ", ".join(
                f"{m['name']} {fmt_qty(m['qty'], m['unit']) if m['qty'] is not None else ''}".strip()
                for m in d["missing"][:6]
            )
            parts.append(f"still missing: {items}")
        if d.get("similar"):
            parts.append(", ".join(similar_text(x) for x in d["similar"][:3]))
        t = d["recipe"].get("time_min")
        if t and t >= self.cfg.prep_min:
            parts.append(f"takes {t} min, start in good time")
        if not parts:
            return None
        return f"Tonight: {d['recipe']['title']} — " + "; ".join(parts) + "."

    async def nudge(self, now: datetime | None = None) -> bool:
        """The day's cook gets one nudge after `nudge_time` when shopping or prep is needed."""
        now = now or self.now()
        h, m = (int(x) for x in self.cfg.nudge_time.split(":"))
        if (now.hour, now.minute) < (h, m) or now.hour >= 21:
            return False
        plan = self.store.get(monday_of(now.date()).isoformat())
        if plan is None or plan.status != "accepted":
            return False
        try:
            day = plan.day(now.date().isoformat())
        except LookupError:
            return False
        if self.store.shared:
            return await self._nudge_me(plan, day)
        if day.nudged:
            return False
        d = next(x for x in self.view(plan)["days"] if x["date"] == day.date)
        text = self._nudge_text(d)
        day.nudged = True
        self.store.save(plan)
        if text is None:
            return False
        if day.cook in ("admin", "together"):
            await self._post(text, kind="nudge", tier="for_you")
        if day.cook in ("partner", "together") and self.partner is not None:
            try:
                self.messages.send(self.partner, text)
            except (LookupError, ValueError):
                log.warning("mealplan: could not nudge the partner")
        return True

    async def _nudge_me(self, plan: Plan, day: Day) -> bool:
        """Shared plan: every member's own Jarvis nudges its own person, so nobody gets it twice."""
        if day.cook not in ("admin", "together") or not self.store.claim(f"nudged:{self.store.me}", day.date):
            return False
        text = self._nudge_text(next(x for x in self.view(plan)["days"] if x["date"] == day.date))
        if text is None:
            return False
        await self._post(text, kind="nudge", tier="for_you")
        return True

    # ---- the loop ----------------------------------------------------------------------------
    def proposal_due(self, now: datetime) -> bool:
        h, m = (int(x) for x in self.cfg.propose_time.split(":"))
        if WEEKDAYS[now.weekday()] != self.cfg.propose_day or (now.hour, now.minute) < (h, m):
            return False
        return self.store.meta("proposed_on") != now.date().isoformat()

    async def tick(self, now: datetime | None = None) -> None:
        now = now or self.now()
        if self.proposal_due(now) and self.store.claim("proposed_on", now.date().isoformat()):
            monday = monday_of(now.date()) + timedelta(days=7)
            existing = self.store.get(monday.isoformat())
            if existing is None:
                res = await self.propose(monday)
                if isinstance(res, str):
                    await self._post(res, kind="nudge", tier="for_you")
        quiet = self.quiet is not None and self.quiet.active(now)
        if not quiet:
            nxt = self.store.get((monday_of(now.date()) + timedelta(days=7)).isoformat())
            if nxt is not None and not nxt.posted and nxt.status == "proposed":
                await self.post_plan(nxt, kind="report", tier="for_you")
        await self.poll_replies()
        await self.use_it_up(now)
        await self.nudge(now)

    async def use_it_up(self, now: datetime) -> bool:
        from .automations import use_it_up_check

        try:
            return await use_it_up_check(self, now)
        except Exception:
            log.exception("mealplan: use-it-up check failed")
            return False

    async def run(self, stop: asyncio.Event, every: float = 60.0) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("mealplan: tick failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass
