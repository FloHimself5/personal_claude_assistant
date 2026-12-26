"""The meal plan feature: Sunday proposal card, Kitchen → Week in the app (``/api/v1/kitchen/mealplan``),
tonight's dinner on Today and in the briefing, the cook's afternoon nudge, `/mealplan`. Needs the kitchen.

No `from __future__ import annotations`: FastAPI reads the (runtime) ``Authed`` annotation."""

import logging
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import MealPlanConfig
from ..core.autonomy_service import autonomy_blocks
from ..core.feature import ApiDeps, BackgroundTask, Collector, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from .automations import FILL_KIND, auto_fill
from .automations import register as register_automations
from .planner import COOKS, monday_of, weekday_name

log = logging.getLogger("assistant")

DB_NAME = "mealplan.db"
ACTIONS = (
    "mealplan.accept", "mealplan.add_missing", "mealplan.noop", "mealplan.regenerate", "mealplan.swap_menu",
    "mealplan.swap", "mealplan.set_recipe", "mealplan.ask",
)  # fmt: skip


def shared_members(settings: Any) -> tuple[str, dict[str, str]]:
    """(this instance, {member: person}) of the ``mealplan`` share point; ("", {}) when the plan is not
    shared. A shared plan names the recipes of the shared kitchen, so all its members must share that too."""
    from ..instances.registry import load
    from ..instances.shared import members, shared_dir

    if not getattr(getattr(settings, "instance", None), "managed", False):
        return "", {}
    me = settings.base_dir.name
    if shared_dir("mealplan", me) is None:
        return "", {}
    names = members("mealplan")
    if not set(names) <= set(members("kitchen")):
        log.warning(
            "mealplan: shared, but not every member shares the kitchen; using this instance's own plan"
        )
        return "", {}
    try:
        people = {i.name: i.display_name for i in load()}
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        people = {}
    return me, {n: people.get(n) or n.capitalize() for n in names}


def open_store(data_dir: Any, me: str, people: dict[str, str], partner: str = "") -> Any:
    from ..instances.shared import feature_dir
    from .store import MealPlanStore

    if not me:
        return MealPlanStore(data_dir / DB_NAME)
    others = [n for n in people if n != me]
    want = partner.strip().casefold()
    named = [n for n in others if want and want in (n.casefold(), people[n].casefold())]
    other = named[0] if named else others[0] if len(others) == 1 else ""
    return MealPlanStore(feature_dir("mealplan") / DB_NAME, me, other)


class MealPlanFeature(Feature):
    name = "mealplan"
    config_model = MealPlanConfig
    config_section = "mealplan"
    after = ("kitchen",)
    app_capability = "mealplan"
    share_point = "mealplan"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: MealPlanConfig) -> Any:
        kitchen = ctx.get("kitchen")
        if kitchen is None:
            return None
        from ..core.quiet import QuietHours
        from .service import MealPlanService

        notify = ctx.notify

        async def post(text, actions=None, *, card=None, kind=None, tier=None, open=""):  # noqa: A002
            if notify is None:
                return []
            return await notify.send(text, actions, card=card, kind=kind, tier=tier, open=open)

        q = getattr(getattr(ctx.settings, "notify", None), "quiet_hours", None)
        inst = getattr(ctx.settings, "instance", None)
        me, people = shared_members(ctx.settings)
        self.svc = MealPlanService(
            cfg,
            kitchen,
            open_store(ctx.data_dir, me, people, cfg.partner),
            calendar=ctx.get("calendar"),
            messages=ctx.get("messages"),
            post=post,
            tz=ctx.tz,
            quiet=QuietHours(q.start, q.end) if q is not None else None,
            names={"admin": getattr(inst, "person", "") or "You"},
            members=people,
        )
        register(self.svc)
        register_automations(self.svc)
        return self.svc

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        d = self.svc.tonight(now.date()) if self.svc else None
        if d is None or d["kind"] == "free":
            return []
        h, m = (int(x) for x in self.svc.cfg.dinner_start.split(":"))
        when = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return [
            {
                "time": when.isoformat(),
                "kind": "meal",
                "title": f"Dinner: {self.svc.tonight_text(d)}",
                "detail": self.svc.tonight_detail(d),
                "done": bool(d["cooked"]),
            }
        ]

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        if self.svc is None:
            return []
        out = []
        for n in range(days):
            day = start + timedelta(n)
            d = self.svc.tonight(day)
            if d is None or d["kind"] == "free":
                continue
            out.append(
                {
                    "date": day.isoformat(),
                    "time": self.svc.cfg.dinner_start,
                    "kind": "meal",
                    "title": f"Dinner: {self.svc.tonight_text(d)}",
                    "detail": self.svc.tonight_detail(d),
                }
            )
        return out

    def collectors(self) -> dict[str, Collector]:
        from ..routines.collectors import KINDS

        if "mealplan" not in KINDS["briefing"]:
            KINDS["briefing"].append("mealplan")

        async def mealplan(ctx: Any, kind: str) -> Any:
            if self.svc is None or kind != "briefing":
                return None
            line = self.svc.briefing_line(ctx.now.date() if getattr(ctx, "now", None) else None)
            return [line] if line else None

        return {"mealplan": mealplan}

    def commands(self) -> dict[str, CommandHandler]:
        return {"mealplan": self._command}

    async def _command(self, msg: Any, arg: str) -> str:
        """`/mealplan` shows the plan card, `/mealplan new` proposes one."""
        return await command(self.svc, arg)

    def mcp_servers(self) -> dict[str, McpServer]:
        from claude_agent_sdk import create_sdk_mcp_server, tool

        svc = self.svc

        async def meal_plan(args: dict[str, Any]) -> dict[str, Any]:
            out = await command(svc, "new" if args.get("action") == "propose" else "")
            out = (
                out
                or "The plan card is posted in the chat (Accept / Swap day / Regenerate); do not repeat it."
            )
            return {"content": [{"type": "text", "text": out}]}

        t = tool(
            "meal_plan",
            "Show the week's dinner plan as a card (action 'show'), or propose a new one from the user's own "
            "recipes (action 'propose'). Never invent recipes: if there are too few, the result says so.",
            {"type": "object", "properties": {"action": {"type": "string", "enum": ["show", "propose"]}}},
        )(meal_plan)
        return {"mealplan": (create_sdk_mcp_server(name="mealplan", tools=[t]), ["mcp__mealplan__meal_plan"])}

    def prompt(self) -> str:
        return (
            "Meal plan: the `meal_plan` tool shows or proposes the week's dinners (card with Accept / "
            "Swap day / Regenerate). The app has Kitchen → Week."
        )

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        add_routes(router, self.svc, deps.auth)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()


async def command(svc: Any, arg: str) -> str:
    arg = (arg or "").strip().lower()
    if arg in ("new", "propose", "regenerate"):
        res = await svc.propose(regenerate=arg == "regenerate")
        if isinstance(res, str):
            return res
        await svc.post_plan(res)
        return ""
    plan = svc.current()
    if plan is None:
        return "No meal plan yet. `/mealplan new` proposes one."
    text, *_ = svc.card(plan)
    await svc.post_plan(plan)
    return "" if svc.post is not None else text


def register(svc: Any) -> None:
    """The durable card actions (they survive a restart)."""
    from ..core.actions import durable_choices, register_action

    async def accept(p: dict[str, Any]) -> None:
        plan = svc.store.get(str(p.get("week")))
        if plan is None:
            return
        svc.accept(plan)
        if autonomy_blocks(FILL_KIND):  # autonomy is off for this: no confirm card either
            await svc._post("Meal plan accepted.", quiet=True)
        elif not await auto_fill(svc, plan) and not await svc.post_missing_confirm(plan):
            await svc._post("Meal plan accepted. Everything is at home or on the list.", quiet=True)

    async def add_missing(p: dict[str, Any]) -> None:
        plan = svc.store.get(str(p.get("week")))
        if plan is None:
            return
        added = svc.add_missing(plan)
        text = (
            f"Added to the shopping list: {', '.join(added)}."
            if added
            else "Everything is on the list already."
        )
        await svc._post(text, quiet=True)

    async def noop(p: dict[str, Any]) -> None:
        return None

    async def regenerate(p: dict[str, Any]) -> None:
        res = await svc.propose(date.fromisoformat(str(p.get("week"))), regenerate=True)
        if isinstance(res, str):
            await svc._post(res)
        else:
            await svc.post_plan(res)

    async def swap_menu(p: dict[str, Any]) -> None:
        plan = svc.store.get(str(p.get("week")))
        if plan is None:
            return
        today = svc.today().isoformat()
        days = [d for d in plan.days if d.date >= today and d.kind in ("recipe", "free", "leftovers")]
        if not days:
            await svc._post("No day left to swap this week.", quiet=True)
            return
        choices = {weekday_name(d.date)[:3]: ("mealplan.swap", {"date": d.date}) for d in days}
        await svc._post("Which day should get another recipe?", durable_choices(choices))

    async def swap(p: dict[str, Any]) -> None:
        plan, line = svc.swap(str(p.get("date")))
        await svc._post(line, quiet=True)
        await svc.post_plan(plan)

    async def set_recipe(p: dict[str, Any]) -> None:
        iso = str(p.get("date"))
        plan = svc.set_recipe(iso, int(p.get("recipe_id") or 0))
        title = svc.view(plan)["days"][[d.date for d in plan.days].index(iso)]["recipe"]["title"]
        await svc._post(f"{weekday_name(iso)}: {title}.", quiet=True)

    async def ask(p: dict[str, Any]) -> None:
        plan = svc.store.get(str(p.get("week")))
        if plan is None:
            return
        asked = []
        for iso in svc.ask_days(plan):
            try:
                svc.ask(iso)
                asked.append(weekday_name(iso))
            except (LookupError, ValueError) as e:
                log.warning("mealplan: ask failed: %s", e)
        who = svc.cook_name("partner")
        await svc._post(
            f"Asked {who} about {' and '.join(asked)}." if asked else "Nothing to ask.", quiet=True
        )

    handlers = {
        "mealplan.accept": accept, "mealplan.add_missing": add_missing, "mealplan.noop": noop,
        "mealplan.regenerate": regenerate, "mealplan.swap_menu": swap_menu, "mealplan.swap": swap,
        "mealplan.set_recipe": set_recipe, "mealplan.ask": ask,
    }  # fmt: skip
    for kind, fn in handlers.items():
        register_action(kind, _logged(kind, fn))


def _logged(kind: str, fn: Any) -> Any:
    async def run(p: dict[str, Any]) -> None:
        try:
            await fn(p)
        except (LookupError, ValueError) as e:
            log.warning("mealplan: %s: %s", kind, e)

    return run


def _day(value: Any) -> date:
    """The `week` field of a request body; the error does not repeat what was sent."""
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("week must be a date (YYYY-MM-DD)") from None


def _err(fn: Any) -> Any:
    try:
        return fn()
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


def add_routes(router: APIRouter, svc: Any, auth: Any) -> None:
    Authed = Annotated[Any, Depends(auth)]

    async def body(request: Request) -> dict[str, Any]:
        raw = await request.body()
        if len(raw) > 16_384:
            raise HTTPException(413, "body too large")
        if not raw:
            return {}
        import json

        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPException(400, "invalid JSON") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "expected a JSON object")
        return data

    def out(plan: Any, **extra: Any) -> dict[str, Any]:
        return {"plan": svc.view(plan) if plan is not None else None, "cooks": list(COOKS), **extra}

    def week_of(data: dict[str, Any]) -> Any:
        w = data.get("week")
        plan = _err(lambda: svc.store.get(monday_of(_day(w)).isoformat())) if w else svc.current()
        if plan is None:
            raise HTTPException(404, "no meal plan")
        return plan

    @router.get("/kitchen/mealplan")
    async def get_plan(device: Authed, week: str | None = None) -> dict[str, Any]:
        """{plan: {...} | null, cooks}: this week's plan, else the next one (`week`: any date of a week)."""
        plan = (
            _err(lambda: svc.store.get(monday_of(date.fromisoformat(week)).isoformat()))
            if week
            else svc.current()
        )
        return out(plan)

    @router.post("/kitchen/mealplan/propose")
    async def post_propose(request: Request, device: Authed) -> dict[str, Any]:
        """{week?, regenerate?}: a new proposal; {plan: null, hint} when there are too few recipes."""
        data = await body(request)
        w = _err(lambda: date.fromisoformat(str(data["week"]))) if data.get("week") else None
        res = await svc.propose(w, regenerate=bool(data.get("regenerate")))
        if isinstance(res, str):
            return out(None, hint=res)
        svc.store.mark_posted(res.week)  # seen in the app: the Sunday loop does not post it again
        return out(res)

    @router.post("/kitchen/mealplan/accept")
    async def post_accept(request: Request, device: Authed) -> dict[str, Any]:
        """{week?, add_missing?}: accept; with add_missing the missing items go on the shopping list
        (items already on it are skipped)."""
        data = await body(request)
        plan, added = svc.accept(week_of(data), bool(data.get("add_missing")))
        if not data.get("add_missing"):
            await auto_fill(svc, plan)  # the autonomy policy decides: add, ask or leave it
        return out(plan, added=added)

    @router.post("/kitchen/mealplan/add-missing")
    async def post_add_missing(request: Request, device: Authed) -> dict[str, Any]:
        data = await body(request)
        plan = week_of(data)
        return out(plan, added=svc.add_missing(plan))

    @router.get("/kitchen/mealplan/days/{day}/alternatives")
    async def get_alternatives(day: str, device: Authed) -> dict[str, Any]:
        """{alternatives: [{recipe, missing_count, reasons}]} (top 3 for that day)."""
        return {"alternatives": _err(lambda: svc.alternatives(_iso(day)))}

    @router.post("/kitchen/mealplan/days/{day}")
    async def post_day(day: str, request: Request, device: Authed) -> dict[str, Any]:
        """{action: swap | recipe (recipe_id) | swap_with (with) | cook (cook) | kind (kind) | cooked
        | ask | choose (option: one of the day's `options`, "" keeps the dinner shown)}."""
        data = await body(request)
        iso, action = _iso(day), str(data.get("action") or "")
        text = ""
        if action == "swap":
            plan, text = _err(lambda: svc.swap(iso))
        elif action == "recipe":
            plan = _err(lambda: svc.set_recipe(iso, int(data.get("recipe_id") or 0)))
        elif action == "swap_with":
            plan = _err(lambda: svc.swap_days(iso, _iso(str(data.get("with") or ""))))
        elif action == "cook":
            plan = _err(lambda: svc.set_cook(iso, str(data.get("cook") or "")))
        elif action == "kind":
            plan = _err(lambda: svc.set_kind(iso, str(data.get("kind") or "")))
        elif action == "cooked":
            plan, used = _err(lambda: svc.mark_cooked(iso))
            text = f"Cooked: {len(used)} ingredient(s) taken from stock."
        elif action == "ask":
            plan, text = _err(lambda: svc.ask(iso))
        elif action == "choose":
            plan = _err(lambda: svc.choose(iso, str(data.get("option") or "")))
        else:
            raise HTTPException(400, "unknown action")
        return out(plan, text=text)


def _iso(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise HTTPException(400, "bad date") from None
