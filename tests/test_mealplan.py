"""Meal plan (R20): evening classification, the planner (calendar fit, expiring first, leftovers day, too few
recipes), missing -> shopping dedupe, plan card + durable actions, partner ask/answer through messages,
cook nudge, tonight (Today + briefing) and /api/v1/kitchen/mealplan. Fakes only."""

from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import MealPlanConfig
from personal_claude_assistant.core.quiet import QuietHours
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.kitchen.useitup import expiring_items
from personal_claude_assistant.mealplan.feature import MealPlanFeature, add_routes, register
from personal_claude_assistant.mealplan.planner import (
    Evening,
    Ranker,
    classify_evening,
    plan_week,
    week_dates,
)
from personal_claude_assistant.mealplan.service import MealPlanService
from personal_claude_assistant.mealplan.store import MealPlanStore
from personal_claude_assistant.messages.service import ASK_REPLIES, MessageService
from personal_claude_assistant.messages.store import MessageStore

TZ = ZoneInfo("Europe/Berlin")
SUNDAY = datetime(2026, 12, 13, 18, 5, tzinfo=TZ)
MONDAY = date(2026, 12, 14)


def at(d: date, h: int, m: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def ev(title: str, start: datetime, end: datetime) -> Event:
    return Event("e", "c", "Main", title, start, end)


class Posts:
    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []

    async def __call__(self, text, actions=None, **kw):
        self.posts.append({"text": text, "actions": actions or {}, **kw})
        return [str(len(self.posts))]

    def texts(self) -> list[str]:
        return [p["text"] for p in self.posts]


class FakeCalendar:
    def __init__(self, events: list[Event]) -> None:
        self.list = events
        self.calls = 0

    async def events(self, start: datetime, end: datetime) -> list[Event]:
        self.calls += 1
        return [e for e in self.list if e.start < end and e.end > start]


class FakePrices:
    def history(self, name: str, limit: int = 3) -> list[dict[str, Any]]:
        table = {"Feta": ("kg", 9.0), "Halloumi": ("kg", 12.0)}
        if name not in table:
            return []
        unit, latest = table[name]
        return [{"product": name, "unit": unit, "latest": latest, "points": []}]


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def add_recipes(st: KitchenStore) -> None:
    st.recipe_add("Lentil dal", [{"name": "Lentils", "qty": 200, "unit": "g"}], time_min=15)
    st.recipe_add(
        "Spinach pasta",
        [
            {"name": "Spaghetti", "qty": 250, "unit": "g"},
            {"name": "Spinach", "qty": 200, "unit": "g"},
            {"name": "Feta", "qty": 150, "unit": "g"},
        ],
        time_min=25,
    )
    st.recipe_add(
        "Oven veg",
        [{"name": "Sweet potato", "qty": 2}, {"name": "Halloumi", "qty": 250, "unit": "g"}],
        time_min=45,
    )
    st.recipe_add("Shakshuka", [{"name": "Eggs", "qty": 4}, {"name": "Tomatoes", "qty": 400, "unit": "g"}])
    st.recipe_add("Curry", [{"name": "Coconut milk", "qty": 400, "unit": "ml"}], time_min=30)
    st.recipe_add("Roast", [{"name": "Beef", "qty": 1000, "unit": "g"}], time_min=120)
    st.recipe_add("Feta salad", [{"name": "Feta", "qty": 200, "unit": "g"}], time_min=10)


@pytest.fixture
def env(tmp_path: Path):
    clock = Clock(SUNDAY)
    st = KitchenStore(tmp_path / "kitchen.db", today=lambda: clock.now.date())
    add_recipes(st)
    st.stock_add("Spinach", 300, "g", "fridge", "2026-12-15")  # expires Tuesday
    st.stock_add("Spaghetti", 500, "g")
    st.stock_add("Lentils", 1000, "g")
    st.stock_add("Eggs", 6)
    st.stock_add("Tomatoes", 400, "g")
    kitchen = KitchenService(st)
    kitchen.prices = FakePrices()
    db = tmp_path / "shared" / "messages" / "messages.db"
    members = {"alex": "Alex", "sam": "Sam"}
    sam_posts = Posts()
    alex_msgs = MessageService(MessageStore(db), "alex", members, Posts())
    sam_msgs = MessageService(MessageStore(db), "sam", members, sam_posts)
    cal = FakeCalendar(
        [
            ev("Meeting", at(MONDAY, 17), at(MONDAY, 19, 30)),  # Monday busy -> quick
            ev("Team dinner", at(date(2026, 12, 17), 19), at(date(2026, 12, 17), 22)),  # Thursday out
        ]
    )
    posts = Posts()
    svc = MealPlanService(
        MealPlanConfig(enabled=True, budget_eur=40),
        kitchen,
        MealPlanStore(tmp_path / "mealplan.db"),
        calendar=cal,
        messages=alex_msgs,
        post=posts,
        tz=TZ,
        names={"admin": "Alex"},
        clock=clock,
    )
    register(svc)
    yield svc, posts, clock, sam_msgs, sam_posts
    svc.store.close()
    st.close()
    alex_msgs.close()
    sam_msgs.close()


# ---- pure planner --------------------------------------------------------------------------------


def test_classify_evening():
    d = MONDAY
    busy = classify_evening([ev("Meeting", at(d, 17), at(d, 19, 30))], d, TZ)
    assert busy.kind == "busy" and busy.note == "Meeting until 19:30"
    out = classify_evening([ev("Team dinner", at(d, 19), at(d, 22))], d, TZ)
    assert out.kind == "out" and "Team dinner" in out.note
    booked = classify_evening([ev("Workshop", at(d, 18), at(d, 21))], d, TZ)
    assert booked.kind == "out"  # covers the dinner window
    assert classify_evening([ev("Work", at(d, 9), at(d, 17))], d, TZ).kind == "free"
    allday = Event("a", "c", "Main", "Holiday", d, date(2026, 12, 15))
    assert classify_evening([allday], d, TZ).kind == "free"


def test_plan_week_fits_calendar_prefers_expiring_and_adds_leftovers(env):
    svc, *_ = env
    st = svc.kstore
    exp = expiring_items(st.expiring(5), SUNDAY.date(), 5)
    share = {r.id: st.coverage(r.id).share for r in st.recipes()}
    ranker = Ranker(st.recipes(), exp, share, SUNDAY.date())
    dates = week_dates(MONDAY, 7)
    evenings = {
        MONDAY: Evening("busy", "Meeting until 19:30"),
        dates[3]: Evening("out", "Calendar: Team dinner"),
    }
    days, short = plan_week(dates, evenings, ranker, today=SUNDAY.date(), quick_max=30)
    by = {d.date: d for d in days}
    mon = by[MONDAY.isoformat()]
    assert mon.kind == "recipe" and mon.quick
    assert st.recipe(mon.recipe_id).time_min <= 30
    assert by[dates[3].isoformat()].kind == "out" and by[dates[3].isoformat()].cook == "out"
    left = [d for d in days if d.kind == "leftovers"]
    assert len(left) == 1
    prev = by[left[0].leftovers_of]
    assert prev.kind == "recipe" and prev.servings == 2 * st.recipe(prev.recipe_id).servings
    # the spinach (expiring Tuesday) recipe wins the first evening over the other quick one (dal)
    assert st.recipe(mon.recipe_id).title == "Spinach pasta"
    assert mon.reasons[0] == "quick: Meeting until 19:30" and any("Spinach" in r for r in mon.reasons)
    recipe_ids = [d.recipe_id for d in days if d.recipe_id]
    assert len(recipe_ids) == len(set(recipe_ids))  # no repeats
    assert short == 0


def test_plan_week_too_few_recipes_leaves_days_free(env):
    svc, *_ = env
    st = svc.kstore
    two = st.recipes()[:2]
    ranker = Ranker(two, [], {}, SUNDAY.date())
    days, short = plan_week(week_dates(MONDAY, 7), {}, ranker, today=SUNDAY.date(), leftovers=False)
    assert sum(d.kind == "recipe" for d in days) == 2
    assert short == 5 and all("not enough recipes" in d.reasons for d in days if d.kind == "free")


async def test_propose_with_too_few_recipes_suggests_adding(tmp_path):
    st = KitchenStore(tmp_path / "k.db", today=lambda: SUNDAY.date())
    st.recipe_add("Only one", [{"name": "Rice", "qty": 100, "unit": "g"}])
    svc = MealPlanService(
        MealPlanConfig(), KitchenService(st), MealPlanStore(tmp_path / "m.db"), clock=Clock(SUNDAY)
    )
    res = await svc.propose()
    assert isinstance(res, str) and "Add a few recipes" in res
    assert svc.store.weeks() == []
    st.close()
    svc.store.close()


async def test_propose_uses_calendar_and_view(env):
    svc, *_ = env
    plan = await svc.propose()
    assert plan.week == MONDAY.isoformat() and len(plan.days) == 7
    v = svc.view(plan)
    days = {d["weekday"]: d for d in v["days"]}
    assert days["mon"]["quick"] and "Meeting until 19:30" in days["mon"]["reasons"][0]
    assert days["thu"]["kind"] == "out"
    assert days["mon"]["cook_name"] == "Alex" and v["partner"] == "Sam"
    assert v["can_ask"] and v["asks_left"] == 2
    # Feta is missing for the spinach pasta (and the salad): counted per day, merged on the plan
    feta = next(m for m in v["missing"] if m["name"] == "Feta")
    assert not feta["on_list"] and feta["unit"] == "g"
    assert v["budget"]["estimate_eur"] > 0 and v["budget"]["limit_eur"] == 40


# ---- missing -> shopping ---------------------------------------------------------------------------


async def test_missing_to_shopping_dedupes(env):
    svc, *_ = env
    st = svc.kstore
    st.shopping_add("Feta", 100, "g")
    plan = await svc.propose()
    v = svc.view(plan)
    assert next(m for m in v["missing"] if m["name"] == "Feta")["on_list"]
    before = {i.text: i.qty for i in st.shopping()}
    added = svc.add_missing(plan)
    assert "Feta" not in added and added
    after = st.shopping()
    assert {i.text: i.qty for i in after}["Feta"] == before["Feta"]  # untouched, no second entry
    assert len({i.text for i in after}) == len(after)
    assert svc.add_missing(plan) == []  # twice: nothing new
    assert svc.view(plan)["missing_open"] == 0


def test_shared_ingredient_counts_once_through_the_week(env):
    svc, *_ = env
    st = svc.kstore
    from personal_claude_assistant.mealplan.planner import Day
    from personal_claude_assistant.mealplan.store import Plan

    pasta = next(r for r in st.recipes() if r.title == "Spinach pasta")
    st.stock_add("Feta", 150, "g")
    days = [Day("2026-12-14", "recipe", pasta.id), Day("2026-12-15", "recipe", pasta.id)]
    per_day = svc.day_missing(Plan("2026-12-14", days=days))
    assert per_day["2026-12-14"] == []  # stock covers Monday
    names = {m["name"] for m in per_day["2026-12-15"]}
    assert names == {"Spinach", "Feta"}  # Tuesday: spinach 300 - 200 = 100 < 200; feta used up


def test_missing_uses_kitchen_coverage_staples_similar_household(env):
    svc, *_ = env
    st = svc.kstore
    from personal_claude_assistant.mealplan.planner import Day
    from personal_claude_assistant.mealplan.store import Plan

    st.recipe_add(
        "Soy noodles",
        [
            {"name": "Salt", "qty": 5, "unit": "g"},
            {"name": "Soy sauce light", "qty": 30, "unit": "ml"},
            {"name": "Noodles", "qty": 200, "unit": "g"},
        ],
    )
    r = next(x for x in st.recipes() if x.title == "Soy noodles")
    st.staples = ["Salt"]
    st.stock_add("Soy sauce dark", 500, "ml")
    st.set_family([st.find_product(n).id for n in ("Soy sauce light", "Soy sauce dark")], "soy sauce")
    st.stock_add("Noodles", 500, "g", "household")  # misfiled: household stock is not food
    plan = Plan("2026-12-14", days=[Day("2026-12-14", "recipe", r.id)])
    subs: dict = {}
    per_day = svc.day_missing(plan, subs)
    assert [m["name"] for m in per_day["2026-12-14"]] == ["Noodles"]
    assert subs["2026-12-14"] == [{"want": "Soy sauce light", "have": "Soy sauce dark"}]
    v = svc.view(plan)
    day = next(d for d in v["days"] if d["date"] == "2026-12-14")
    assert day["similar"] == [{"want": "Soy sauce light", "have": "Soy sauce dark"}]
    assert v["similar"] == [{"want": "Soy sauce light", "have": "Soy sauce dark", "days": ["2026-12-14"]}]
    assert "Soy sauce light ≈ you have Soy sauce dark" in svc.day_line(day)


# ---- cards and durable actions -----------------------------------------------------------------------


async def test_plan_card_accept_add_swap_regenerate(env):
    svc, posts, *_ = env
    plan = await svc.propose()
    await svc.post_plan(plan)
    card_post = posts.posts[-1]
    assert card_post["card"].title.startswith("Dinner plan 14.12.")
    assert set(card_post["actions"]) == {"Accept", "Swap day", "Regenerate", "Ask Sam"}
    assert card_post["open"] == "mealplan"
    assert svc.store.get(plan.week).posted

    await card_post["actions"]["Accept"]()
    assert svc.store.get(plan.week).status == "accepted"
    confirm = posts.posts[-1]
    assert confirm["card"].title.startswith("Add ") and "Skip" in confirm["actions"]
    add_label = next(k for k in confirm["actions"] if k.startswith("Add"))
    await confirm["actions"][add_label]()
    assert "Feta" in {i.text for i in svc.kstore.shopping()}
    assert posts.texts()[-1].startswith("Added to the shopping list")

    await card_post["actions"]["Swap day"]()
    menu = posts.posts[-1]
    assert "Mon" in menu["actions"]
    old = svc.store.get(plan.week).days[0].recipe_id
    await menu["actions"]["Mon"]()
    new = svc.store.get(plan.week).days[0].recipe_id
    assert new != old and posts.posts[-1]["card"].title.startswith("Dinner plan")

    first = [d.recipe_id for d in svc.store.get(plan.week).days]
    await card_post["actions"]["Regenerate"]()
    regen = svc.store.get(plan.week)
    assert regen.status == "proposed"
    assert [d.recipe_id for d in regen.days] != first


async def test_sunday_tick_proposes_once_and_respects_quiet_hours(env):
    svc, posts, clock, *_ = env
    svc.quiet = QuietHours("18:00", "07:00")  # Sunday 18:05 is quiet
    await svc.tick(SUNDAY)
    plan = svc.store.get(MONDAY.isoformat())
    assert plan is not None and not plan.posted and posts.posts == []
    svc.quiet = None
    await svc.tick(SUNDAY)
    assert svc.store.get(MONDAY.isoformat()).posted
    assert posts.posts[-1]["kind"] == "report" and posts.posts[-1]["tier"] == "for_you"
    n = len(posts.posts)
    await svc.tick(SUNDAY)  # once per Sunday
    assert len(posts.posts) == n


async def test_sunday_tick_too_few_recipes_posts_hint(tmp_path):
    st = KitchenStore(tmp_path / "k.db", today=lambda: SUNDAY.date())
    posts = Posts()
    svc = MealPlanService(
        MealPlanConfig(),
        KitchenService(st),
        MealPlanStore(tmp_path / "m.db"),
        post=posts,
        clock=Clock(SUNDAY),
    )
    await svc.tick(SUNDAY)
    assert "Add a few recipes" in posts.texts()[0]
    st.close()
    svc.store.close()


# ---- partner ---------------------------------------------------------------------------------------


async def test_ask_partner_and_answers(env):
    svc, posts, clock, sam, sam_posts = env
    plan = await svc.propose()
    tue = "2026-12-14"  # Monday: the spinach pasta
    _, text = svc.ask(tue)
    assert text == "Asked Sam." and svc.store.get(plan.week).day(tue).partner == "asked"
    await sam.poll_once()
    q = sam_posts.posts[0]
    assert q["text"].endswith("Spinach pasta on Monday?")
    assert [b.label for b in q["card"].buttons] == list(ASK_REPLIES)
    await q["actions"]["Not home"]()
    assert await svc.poll_replies() == 1
    day = svc.store.get(plan.week).day(tue)
    assert day.partner == "away" and day.servings == 1
    assert "not home" in posts.texts()[-1]

    wed = next(d.date for d in svc.store.get(plan.week).days if d.kind == "recipe" and d.date > tue)
    svc.ask(wed)
    await sam.poll_once()
    await sam_posts.posts[-1]["actions"]["Something else"]()
    await svc.poll_replies()
    assert svc.store.get(plan.week).day(wed).partner == "no"
    alt = posts.posts[-1]
    assert "rather have something else" in alt["text"] and "Keep" in alt["actions"]
    pick = next(k for k in alt["actions"] if k != "Keep")
    await alt["actions"][pick]()
    assert svc.kstore.recipe(svc.store.get(plan.week).day(wed).recipe_id).title.startswith(pick[:10])
    with pytest.raises(ValueError, match="at most 2"):
        svc.ask(
            next(d.date for d in svc.store.get(plan.week).days if d.kind == "recipe" and d.partner is None)
        )


async def test_ask_needs_a_partner(tmp_path):
    st = KitchenStore(tmp_path / "k.db", today=lambda: SUNDAY.date())
    add_recipes(st)
    svc = MealPlanService(
        MealPlanConfig(), KitchenService(st), MealPlanStore(tmp_path / "m.db"), clock=Clock(SUNDAY)
    )
    plan = await svc.propose()
    assert not svc.view(plan)["can_ask"]
    with pytest.raises(ValueError, match="no partner"):
        svc.ask(plan.days[0].date)
    st.close()
    svc.store.close()


# ---- tonight, briefing, nudge --------------------------------------------------------------------


async def test_tonight_briefing_today_and_cook_nudge(env):
    svc, posts, clock, sam, sam_posts = env
    plan = await svc.propose()
    svc.accept(plan)
    mon = MONDAY
    clock.now = at(mon, 8)
    line = svc.briefing_line()
    assert line.startswith("🍽 Tonight: Spinach pasta") and "Alex cooks" in line
    feat = MealPlanFeature()
    feat.svc = svc
    (item,) = feat.today_items(clock.now)
    week = feat.week_items(MONDAY, 7)
    assert week[0]["date"] == MONDAY.isoformat() and week[0]["title"] == "Dinner: Spinach pasta"
    assert week[0]["time"] == "18:30" and all(w["kind"] == "meal" for w in week)
    assert item["kind"] == "meal" and item["title"] == "Dinner: Spinach pasta"
    assert item["time"].startswith("2026-12-14T18:30") and item["detail"].startswith("Alex cooks")
    # nudge: not before 16:00, then once to the cook (Alex) because feta is missing
    assert not await svc.nudge(at(mon, 15))
    assert await svc.nudge(at(mon, 16, 5))
    assert "still missing: Feta" in posts.texts()[-1] and posts.posts[-1]["kind"] == "nudge"
    assert not await svc.nudge(at(mon, 17))
    # Sam cooks on Tuesday (oven veg, halloumi missing): her nudge goes through messages, none for Alex
    tue = "2026-12-15"
    svc.set_recipe(tue, next(r.id for r in svc.kstore.recipes() if r.title == "Oven veg"))
    svc.set_cook(tue, "partner")
    n = len(posts.posts)
    assert await svc.nudge(at(date(2026, 12, 15), 16, 1))
    assert len(posts.posts) == n
    await sam.poll_once()
    assert "Tonight: Oven veg" in sam_posts.texts()[-1] and "Halloumi" in sam_posts.texts()[-1]


async def test_mark_cooked_takes_stock(env):
    svc, *_ = env
    plan = await svc.propose()
    mon = plan.days[0]
    before = svc.kstore.total(svc.kstore.recipe(mon.recipe_id).ingredients[0].product_id, "g")
    _, used = svc.mark_cooked(mon.date)
    assert used and svc.store.get(plan.week).day(mon.date).cooked
    after = svc.kstore.total(svc.kstore.recipe(mon.recipe_id).ingredients[0].product_id, "g")
    assert after < before
    assert svc.mark_cooked(mon.date)[1] == []  # twice: no second subtraction


# ---- API -------------------------------------------------------------------------------------------


async def test_api(env):
    svc, *_ = env
    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    add_routes(router, svc, lambda: "device")
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/v1/kitchen/mealplan")
        assert r.status_code == 200 and r.json()["plan"] is None
        r = await c.post("/api/v1/kitchen/mealplan/propose", json={})
        plan = r.json()["plan"]
        assert plan["week"] == "2026-12-14" and len(plan["days"]) == 7 and r.json()["cooks"][0] == "admin"
        assert svc.store.get("2026-12-14").posted  # made in the app: not posted again on Sunday
        r = await c.get("/api/v1/kitchen/mealplan/days/2026-12-15/alternatives")
        alts = r.json()["alternatives"]
        assert alts and all(a["recipe"]["id"] != plan["days"][1]["recipe"]["id"] for a in alts)
        r = await c.post(
            "/api/v1/kitchen/mealplan/days/2026-12-15", json={"action": "cook", "cook": "together"}
        )
        assert r.json()["plan"]["days"][1]["cook"] == "together"
        r = await c.post("/api/v1/kitchen/mealplan/days/2026-12-15", json={"action": "cook", "cook": "chef"})
        assert r.status_code == 400
        r = await c.post(
            "/api/v1/kitchen/mealplan/days/2026-12-15",
            json={"action": "recipe", "recipe_id": alts[0]["recipe"]["id"]},
        )
        assert r.json()["plan"]["days"][1]["recipe"]["id"] == alts[0]["recipe"]["id"]
        r = await c.post("/api/v1/kitchen/mealplan/days/2026-12-16", json={"action": "kind", "kind": "out"})
        assert r.json()["plan"]["days"][2]["kind"] == "out"
        r = await c.post(
            "/api/v1/kitchen/mealplan/days/2026-12-14", json={"action": "swap_with", "with": "2026-12-15"}
        )
        assert r.json()["plan"]["days"][0]["recipe"]["id"] == alts[0]["recipe"]["id"]
        r = await c.post("/api/v1/kitchen/mealplan/days/2026-12-14", json={"action": "ask"})
        assert r.json()["text"] == "Asked Sam." and r.json()["plan"]["days"][0]["partner"] == "asked"
        r = await c.post("/api/v1/kitchen/mealplan/accept", json={"add_missing": True})
        body = r.json()
        assert body["plan"]["status"] == "accepted" and body["added"] and body["plan"]["missing_open"] == 0
        r = await c.post("/api/v1/kitchen/mealplan/days/2026-12-14", json={"action": "cooked"})
        assert r.json()["plan"]["days"][0]["cooked"] is True
        r = await c.post("/api/v1/kitchen/mealplan/days/2027-03-01", json={"action": "swap"})
        assert r.status_code == 404
        r = await c.post("/api/v1/kitchen/mealplan/days/nope", json={"action": "swap"})
        assert r.status_code == 400


async def test_api_propose_too_few(tmp_path):
    st = KitchenStore(tmp_path / "k.db", today=lambda: SUNDAY.date())
    svc = MealPlanService(
        MealPlanConfig(), KitchenService(st), MealPlanStore(tmp_path / "m.db"), clock=Clock(SUNDAY)
    )
    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    add_routes(router, svc, lambda: "device")
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/kitchen/mealplan/propose", json={})
        assert r.json()["plan"] is None and "Add a few recipes" in r.json()["hint"]
    st.close()
    svc.store.close()


def test_feature_needs_kitchen(tmp_path):
    from personal_claude_assistant.config import Settings
    from personal_claude_assistant.core.feature import FeatureContext

    ctx = FeatureContext(Settings(), {}, tmp_path)
    assert MealPlanFeature().build(ctx, MealPlanConfig(enabled=True)) is None
