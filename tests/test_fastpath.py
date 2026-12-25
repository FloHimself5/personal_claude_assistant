"""Local fast path: template matcher (EN/DE positives, near-misses), per-intent execution, router bypass,
the reminders' at-due delivery, the regression cases. Fakes only, no network."""

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fakes import FakeAgent, FakeChannel

from personal_claude_assistant.config import FastpathConfig, RemindersConfig, Settings
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.fastpath.feature import FastPathFeature
from personal_claude_assistant.fastpath.matcher import candidates, clean, minutes
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.reminders.service import ReminderService, ReminderStore
from personal_claude_assistant.smarthome.model import Group, Home, Light
from personal_claude_assistant.todos.store import TodoStore

NOW = datetime(2026, 3, 10, 14, 0)
ALL = {"lights", "shopping", "timers", "reminders", "stock"}


class FakeHome:
    """HomeService stand-in: a fixed Home, records set_by_id."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple] = []
        self.fail = fail
        self.snapshot = Home(
            lights={
                "l1": Light("l1", "Desk Lamp", True, 80),
                "l2": Light("l2", "Ceiling", False, 0),
                "l3": Light("l3", "Ceiling", False, 0),  # two lights with the same name
            },
            groups=[
                Group("r1", "room", "Kitchen", "gl1"),
                Group("r2", "room", "Living Room", "gl2"),
                Group("r3", "room", "Küche Oben", "gl3"),
                Group("z1", "zone", "Upstairs", "gl4"),
                Group("r4", "room", "Arbeitszimmer", "gl5"),
            ],
            all=Group("h", "all", "all", "gl0"),
        )

    async def home(self, force: bool = False) -> Home:
        if self.fail:
            raise RuntimeError("bridge down")
        return self.snapshot

    async def set_by_id(self, rtype, rid, on=None, brightness=None, color=None, ct=None) -> str:
        self.calls.append((rtype, rid, on, brightness))
        return "ok"


@pytest.fixture
def kitchen(tmp_path):
    store = KitchenStore(tmp_path / "kitchen.db")
    store.stock_add("Milk", 2, "l", "fridge")
    store.stock_add("Rice", 500, "g", "storage")
    store.ensure_product("Eggs", None, None)
    store.ensure_product("Eier", None, None)
    return KitchenService(store)


@pytest.fixture
def todos(tmp_path):
    return TodoStore(tmp_path / "state.db")


@pytest.fixture
def fp(kitchen, todos):
    return FastPath(ALL, home=FakeHome(), kitchen=kitchen, todos=todos, timers_on_phone=True, now=lambda: NOW)


def msg(text: str, channel: str = "fake") -> IncomingMessage:
    return IncomingMessage(channel, "c1", "u", text, message_id="m1")


# ---- matcher ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "intent", "lang"),
    [
        ("Turn off the kitchen light", "lights", "en"),
        ("switch the living room lights on", "lights", "en"),
        ("dim the kitchen to 40%", "lights", "en"),
        ("Jarvis, turn on all lights please", "lights", "en"),
        ("Licht im Arbeitszimmer aus", "lights", "de"),
        ("Mach das Licht in der Küche an", "lights", "de"),
        ("Dimme das Licht im Arbeitszimmer auf 30 Prozent", "lights", "de"),
        ("add milk", "shopping", "en"),
        ("milk and eggs on the list", "shopping", "en"),
        ("Milch auf die Einkaufsliste", "shopping", "de"),
        ("Füge Milch zur Einkaufsliste hinzu", "shopping", "de"),
        ("timer 10 minutes", "timers", "en"),
        ("Stell einen Timer für 5 Minuten", "timers", "de"),
        ("set a timer for half an hour", "timers", "en"),
        ("remind me in 20 minutes to call back", "reminders", "en"),
        ("Erinnere mich in 20 Minuten an den Ofen", "reminders", "de"),
        ("where is the rice in stock?", "stock", "en"),
        ("Haben wir noch Eier?", "stock", "de"),
    ],
)
def test_matcher_positives(text, intent, lang):
    found = candidates(text)
    assert found and {c.intent for c in found} == {intent}
    assert lang in {c.lang for c in found}


@pytest.mark.parametrize(
    "text",
    [
        "what's the weather tomorrow?",
        "turn the music off and then tell me a joke please now ok",
        "Can you turn off the light in the kitchen?",
        "remind me tomorrow to call back",
        "timer",
        "line one\nline two",
    ],
)
def test_matcher_near_misses(text):
    assert candidates(text) == []


def test_clean_and_minutes():
    assert clean("Hey Jarvis, timer 5 minutes, please!") == "timer 5 minutes"
    assert minutes("einer halben", "Stunde") == 30
    assert minutes("90", "Sekunden") == 1.5
    assert minutes("zwei", "hours") == 120
    assert minutes("lots", "minutes") is None


# ---- lights ---------------------------------------------------------------------------------------


async def test_lights_on_off_dim_en_de(fp):
    assert await fp.handle(msg("Turn off the kitchen light")) == "⚡ Kitchen off."
    assert await fp.handle(msg("Licht im Arbeitszimmer an")) == "⚡ Arbeitszimmer an."
    assert await fp.handle(msg("dim the living room to 40%")) == "⚡ Living Room at 40%."
    assert await fp.handle(msg("Mach alle Lichter aus")) == "⚡ Alle Lichter aus."
    assert await fp.handle(msg("Licht in der Küche oben aus")) == "⚡ Küche Oben aus."
    assert fp.home.calls == [
        ("grouped_light", "gl1", False, None),
        ("grouped_light", "gl5", True, None),
        ("grouped_light", "gl2", None, 40.0),
        ("grouped_light", "gl0", False, None),
        ("grouped_light", "gl3", False, None),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "turn off the garage light",  # unknown room
        "turn off the ceiling",  # two lights with that name
        "dim the kitchen to 140%",
        "turn off the kitchen light and then the hall",
    ],
)
async def test_lights_fall_through(fp, text):
    assert await fp.handle(msg(text)) is None
    assert fp.home.calls == []


async def test_lights_bridge_down_falls_through(kitchen, todos):
    fp = FastPath({"lights"}, home=FakeHome(fail=True))
    assert await fp.handle(msg("turn off the kitchen light")) is None


# ---- shopping -------------------------------------------------------------------------------------


async def test_shopping_add_en_de(fp, kitchen):
    assert await fp.handle(msg("milk and eggs on the list")) == "⚡ On the shopping list: Milk, Eggs."
    out = await fp.handle(msg("Kaffee und 2 l Hafermilch auf die Einkaufsliste"))
    assert out == "⚡ Auf der Einkaufsliste: Kaffee, Hafermilch."
    assert {i.text for i in kitchen.store.shopping()} == {"Milk", "Eggs", "Kaffee", "Hafermilch"}


@pytest.mark.parametrize(
    "text",
    [
        "add a meeting with the team",  # bare "add": known products only
        "add bob to the list",
        "coffee on the list",  # generic list + unknown item
        "add milk to the shopping list and then call mom",
    ],
)
async def test_shopping_fall_through(fp, kitchen, text):
    assert await fp.handle(msg(text)) is None
    assert kitchen.store.shopping() == []


# ---- timers + reminders ---------------------------------------------------------------------------


async def test_timer_on_app_posts_phone_action(fp):
    out = await fp.handle(msg("timer 10 minutes", channel="app"))
    assert out.text == "⚡ Timer 10 min (ends 14:10)."
    assert out.card.kind == "action" and out.card.data["actions"][0]["seconds"] == 600


async def test_timer_elsewhere_becomes_a_reminder(fp, todos):
    out = await fp.handle(msg("Stell einen Timer für 5 Minuten"))
    assert out.startswith("⚡ Erinnerung um 14:05: ⏱ Timer (5 min)")
    assert todos.list("open")[0].due == "2026-03-10 14:05"


async def test_reminder_en_de(fp, todos):
    assert await fp.handle(msg("remind me in 20 minutes to call back")) == (
        "⚡ Reminder at 14:20: call back (#1)."
    )
    assert await fp.handle(msg("Erinnere mich in einer Stunde an den Ofen")) == (
        "⚡ Erinnerung um 15:00: den Ofen (#2)."
    )
    assert [t.due for t in todos.list("open")] == ["2026-03-10 14:20", "2026-03-10 15:00"]


@pytest.mark.parametrize(
    "text",
    ["remind me in 20 minutes to call back and then water the plants", "remind me in 3000 minutes to x"],
)
async def test_reminder_fall_through(fp, todos, text):
    assert await fp.handle(msg(text)) is None
    assert todos.list("open") == []


async def test_short_notice_todo_fires_at_due_not_overdue(tmp_path):
    db = tmp_path / "state.db"
    todos = TodoStore(db)
    sent: list[str] = []

    async def sink(text: str) -> None:
        sent.append(text)

    svc = ReminderService(todos, ReminderStore(db), sink, RemindersConfig())
    due = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=2)
    todos.add("call back", due=f"{due:%Y-%m-%d %H:%M}")  # created inside its lead window
    await svc.tick(due - timedelta(minutes=1))
    assert sent == []  # no "In 1 min" lead line
    await svc.tick(due)
    assert sent == [f"⏰ call back (#1, {due:%H:%M})"]
    await svc.tick(due + timedelta(days=1, hours=1))
    assert len(sent) == 1  # never listed as overdue


# ---- stock -----------------------------------------------------------------------------------------


async def test_stock_lookup(fp):
    assert await fp.handle(msg("where is the rice in stock?")) == "⚡ Rice: Pantry 500 g"
    assert await fp.handle(msg("Haben wir noch Milk?")) == "⚡ Milk: Kühlschrank 2 l"
    assert await fp.handle(msg("do we have eggs?")) == "⚡ No Eggs in stock."
    assert await fp.handle(msg("where is my phone")) is None  # unknown product -> Claude


# ---- logging, config, feature ------------------------------------------------------------------


async def test_logs_intent_and_result_only(fp, caplog):
    caplog.set_level("INFO")
    await fp.handle(msg("remind me in 5 minutes to check the secret oven"))
    text = caplog.text
    assert "fastpath reminders: ok" in text and "secret" not in text


async def test_disabled_intent_and_missing_backend():
    fp = FastPath({"lights", "stock"}, home=None, kitchen=None, todos=None)
    assert fp.intents == set()
    assert await fp.handle(msg("turn off the kitchen light")) is None


def test_feature_build_respects_toggles(kitchen, todos):
    settings = Settings()
    cfg = FastpathConfig.model_validate({"intents": {"stock": False}})
    ctx = FeatureContext(settings, {}, Path("."), services={"kitchen": kitchen, "todos": todos})
    f = FastPathFeature()
    svc = f.build(ctx, cfg)
    assert svc.intents == {"shopping", "reminders", "timers"}
    assert f.enabled(cfg) and not f.enabled(FastpathConfig(enabled=False))
    assert "fast" in f.commands() and f.intercepts()
    assert f.build(FeatureContext(settings, {}, Path(".")), FastpathConfig()) is None


# ---- router -----------------------------------------------------------------------------------------


async def test_router_bypasses_agent_only_on_match(fp):
    ch, agent = FakeChannel(), FakeAgent(reply="claude")
    router = Router(agent, {"fake": ch}, {"fake": {"u"}})
    router.intercepts.append(fp.handle)
    spoken: list[str] = []

    async def hook(channel, chat_id, text, ids, user_turn):
        spoken.append(text)

    router.reply_hooks.append(hook)
    await router.handle(msg("turn off the kitchen light"))
    assert agent.prompts == [] and ch.sent[-1].text == "⚡ Kitchen off." and ch.sent[-1].reply_to == "m1"
    assert spoken == ["⚡ Kitchen off."]  # reply hooks (e.g. a spoken reply) see it too
    await router.handle(msg("turn off the garage light"))
    assert len(agent.prompts) == 1  # unknown room -> Claude, unchanged
    await router.handle(msg("/help"))
    assert "/fast" in ch.sent[-1].text


async def test_router_intercept_error_falls_through():
    ch, agent = FakeChannel(), FakeAgent(reply="claude")
    router = Router(agent, {"fake": ch}, {"fake": {"u"}})

    async def boom(m):
        raise RuntimeError("x")

    router.intercepts.append(boom)
    await router.handle(msg("anything"))
    assert len(agent.prompts) == 1


# ---- regression set ---------------------------------------------------------------------------------


async def test_regression_fastpath_cases_match(fp):
    path = Path(__file__).resolve().parents[1] / "regression" / "requests.yaml"
    cases = [r for r in yaml.safe_load(path.read_text())["requests"] if r.get("fastpath")]
    assert len(cases) >= 3
    for case in cases:
        p = await fp.plan(case["text"], "fake", "c1")
        assert p is not None and p.intent == case["fastpath"], case["text"]


async def test_a_late_message_goes_to_claude(fp):
    """A fast path counts from now and acts at once; Claude is told when the message was written."""
    late = replace(msg("Turn off the kitchen light"), written=datetime(2026, 1, 1, 8))
    assert await fp.handle(late) is None and fp.home.calls == []
