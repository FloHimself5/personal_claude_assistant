"""Live refresh (`data.changed`): a change by the other instance on the shared files reaches this app."""

import asyncio
from datetime import UTC, datetime

import pytest

from personal_claude_assistant.app_api.api import event_stream
from personal_claude_assistant.channels.app_ch import AppChannel, AppLog
from personal_claude_assistant.household.live import (
    KITCHEN_AREAS,
    MEALPLAN_AREAS,
    US_AREAS,
    DbWatch,
    LiveRefresh,
)
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.mealplan.planner import Day
from personal_claude_assistant.mealplan.store import MealPlanStore, Plan
from personal_claude_assistant.us.store import UsStore


class FakeApp:
    def __init__(self) -> None:
        self.listening, self.sent = True, []

    def has_listeners(self) -> bool:
        return self.listening

    def broadcast(self, type_, data) -> None:
        self.sent.append((type_, data))


@pytest.fixture
def shared(tmp_path):
    k, m = tmp_path / "shared" / "kitchen.db", tmp_path / "shared" / "mealplan.db"
    stores = {n: KitchenStore(k, instance=n) for n in ("alex", "sam")}
    plans = {"alex": MealPlanStore(m, "alex", "sam"), "sam": MealPlanStore(m, "sam", "alex")}
    apps = {n: FakeApp() for n in stores}
    live = {
        n: LiveRefresh([DbWatch(k, KITCHEN_AREAS), DbWatch(m, MEALPLAN_AREAS)], lambda n=n: apps[n], 0.02)
        for n in stores
    }
    for x in live.values():
        assert x.poll() == []  # the first look
    yield stores, plans, apps, live
    for x in (*live.values(), *stores.values(), *plans.values()):
        x.close()


def test_the_partners_change_is_seen_once(shared):
    stores, plans, apps, live = shared
    item = stores["sam"].shopping_add("Milk")
    assert live["alex"].poll() == ["shopping"] and live["alex"].poll() == []
    assert apps["alex"].sent == [("data.changed", {"areas": ["shopping"]})]
    stores["sam"].shopping_check(item.id)
    assert "shopping" in live["alex"].poll()
    plans["sam"].save(Plan("2026-12-14", "proposed", [Day("2026-12-14", "out", cook="out")]))
    assert live["alex"].poll() == ["mealplan"]
    assert "mealplan" in live["sam"].poll()  # her own server tells her other devices too


def test_changes_the_app_does_not_show_send_nothing(shared):
    stores, plans, _apps, live = shared
    stores["sam"].recipe_add("Soup", [{"name": "Leek", "qty": 1}])
    plans["sam"].mark_posted("2026-12-14")
    assert live["alex"].poll() == []


def test_the_partners_presence_reaches_the_app(tmp_path):
    now = datetime(2026, 12, 14, 18, tzinfo=UTC)
    alex, sam = (UsStore(tmp_path / "us.db", n) for n in ("alex", "sam"))
    app = FakeApp()
    live = LiveRefresh([DbWatch(alex.path, US_AREAS)], lambda: app)
    live.poll()
    sam.put_presence("home", None, now)
    assert live.poll() == ["presence"]
    sam.put_presence("home", None, now)  # heartbeat: nothing new to show
    sam.add_note("alex", "private", now)
    assert live.poll() == []
    sam.clear_presence()
    assert live.poll() == ["presence"]
    live.close(), alex.close(), sam.close()


def test_nothing_runs_without_an_open_app_and_a_missing_file_is_fine(shared, tmp_path):
    stores, _plans, apps, live = shared
    apps["alex"].listening = False
    stores["sam"].shopping_add("Bread")
    assert live["alex"].poll() == [] and not apps["alex"].sent
    later = DbWatch(tmp_path / "later.db", MEALPLAN_AREAS)
    assert later.changed() == set()
    assert not (tmp_path / "later.db").exists()
    st = MealPlanStore(tmp_path / "later.db", "sam", "alex")
    st.save(Plan("2026-12-14", "proposed", [Day("2026-12-14", "out", cook="out")]))
    assert later.changed() == {"mealplan"}  # made after the start: news too
    later.close(), st.close()


async def test_a_change_before_the_first_look_with_an_app_is_news(tmp_path):
    k = tmp_path / "kitchen.db"
    sam, app = KitchenStore(k, instance="sam"), FakeApp()
    app.listening = False
    live = LiveRefresh([DbWatch(k, KITCHEN_AREAS)], lambda: app, 0.01)
    stop = asyncio.Event()
    run = asyncio.create_task(live.run(stop))
    await asyncio.sleep(0.03)
    sam.shopping_add("Milk")
    app.listening = True
    for _ in range(100):
        if app.sent:
            break
        await asyncio.sleep(0.01)
    assert app.sent == [("data.changed", {"areas": ["shopping"]})]
    stop.set()
    await run
    live.close(), sam.close()


async def test_reaches_the_open_event_stream(shared, tmp_path):
    stores, _plans, _apps, live = shared
    ch = AppChannel(AppLog(tmp_path / "app.db"), "owner1")
    live["alex"].channel = lambda: ch

    async def connected() -> bool:
        return False

    gen = event_stream(ch, 0, lambda e: e, connected, 5.0)
    assert "connected" in await anext(gen)
    nxt = asyncio.ensure_future(anext(gen))
    stop = asyncio.Event()
    run = asyncio.create_task(live["alex"].run(stop))
    await asyncio.sleep(0.05)
    stores["sam"].shopping_add("Eggs")
    got = await asyncio.wait_for(nxt, 3)
    assert got.startswith("event: data.changed\n") and '"shopping"' in got and "id:" not in got
    stop.set()
    await run
    await gen.aclose()
