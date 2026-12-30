"""Proactive target (notify.target): resolver, fan-out, and app delivery of briefing, reminders, job
results with buttons and confirm prompts."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import ExpensesConfig, JokesConfig, RoutinesConfig, Settings, WebConfig
from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.interfaces import AppContext, Card, CardButton
from personal_claude_assistant.core.notify import FANOUT, MAIN, NotDelivered, Target, resolve_targets
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.expenses.feature import ExpensesFeature
from personal_claude_assistant.instances import registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.jokes.feature import JokesFeature
from personal_claude_assistant.main import _alert_sender, _make_notify
from personal_claude_assistant.routines.collectors import CollectCtx
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.tools.calendar import button_confirm

USER = "owner"


class FakeDiscord:
    name = "discord"
    message_limit = 2000

    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.handlers: dict[str, object] = {}
        self.n = 0

    def _id(self) -> str:
        self.n += 1
        return f"d{self.n}"

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))
        return [self._id()]

    async def send_actions(self, chat_id, text, actions, on_action, timeout=86400, once=False, **kw):
        self.sent.append((chat_id, text))
        mid = self._id()
        self.handlers[mid] = on_action
        return [mid]

    async def ask_buttons(self, chat_id, text, options, on_choice, timeout=600):
        self.sent.append((chat_id, text))
        self.handlers[self._id()] = on_choice

    async def find_text_channel(self, chat_id, name):
        return "D-routines" if name == "routines" else None

    async def wait_ready(self):
        return None

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


@pytest.fixture
def app(tmp_path):
    log = AppLog(tmp_path / "app.db")
    ch = AppChannel(log, USER)
    devices = DeviceStore(tmp_path / "app.db")
    yield ch, devices
    log.close()
    devices.close()


def pair(devices: DeviceStore) -> None:
    code, _ = devices.new_code(USER)
    assert devices.redeem(code, "Phone") is not None


def app_messages(ch: AppChannel) -> list[dict]:
    return [ch.present(m) for m in ch.log.history(ch.chat_id) if m["role"] == "assistant"]


def make_notify(target, app, discord=None, paired=True):
    ch, devices = app
    if paired:
        pair(devices)
    channels = {"app": ch} | ({"discord": discord} if discord is not None else {})
    settings = Settings(notify={"target": target})
    settings.channels.discord.main_channel = 42
    ctx = AppContext(settings=settings, channels=channels)
    return _make_notify(settings, ctx, app), ctx


# --- resolver ---------------------------------------------------------------------------------


def test_resolve_targets():
    chats = {"discord": "D", "app": "A"}
    assert resolve_targets("discord", chats) == [Target("discord", "D")]
    assert resolve_targets("app", chats) == [Target("app", "A")]
    assert resolve_targets("both", chats) == [Target("discord", "D"), Target("app", "A")]
    assert resolve_targets("app", {"discord": "D", "app": ""}) == [Target("discord", "D")]  # not paired
    assert resolve_targets("discord", {"discord": None, "app": "A"}) == [Target("app", "A")]
    assert resolve_targets("both", {"discord": "", "app": ""}) == []


async def test_route_follows_target_and_pairing(app):
    discord = FakeDiscord()
    n, ctx = make_notify("discord", app, discord, paired=False)
    assert n.route() == ("discord", "42")  # default: unchanged, the real channel

    n.target = "app"
    assert n.route() == (FANOUT, MAIN) and ctx.channels[FANOUT] is n.fanout
    await n.send("not paired yet")
    assert discord.sent == [("42", "not paired yet")] and app_messages(app[0]) == []
    pair(app[1])
    await n.send("now to the phone", importance="alert")
    msgs = app_messages(app[0])
    assert [m["text"] for m in msgs] == ["now to the phone"] and msgs[0]["importance"] == "alert"
    assert len(discord.sent) == 1


async def test_app_only_routes_before_the_first_phone_is_paired(app):
    """First start without Discord: reminders and routines must not need a restart after pairing."""
    n, _ = make_notify("app", app, paired=False)
    assert n.route() == (FANOUT, MAIN) and n.targets() == []
    pair(app[1])
    await n.send("hello")
    assert [m["text"] for m in app_messages(app[0])] == ["hello"]


def test_no_route_without_app_and_discord_chat():
    settings = Settings(notify={"target": "app"})
    assert _make_notify(settings, AppContext(settings=settings, channels={}), None).route() is None


# --- briefing ---------------------------------------------------------------------------------


async def test_briefing_goes_to_the_app(app, tmp_path):
    n, ctx = make_notify("app", app)
    channel, chat = n.route()
    cfg = RoutinesConfig(news={"enabled": False})
    db = tmp_path / "state.db"
    base = CollectCtx(
        now=datetime(2026, 3, 10, 8), todos=TodoStore(db), jobs=JobStore(db), usage=None,
        rate_limits=None, plan_file=None, web=WebConfig(enabled=False), cfg=cfg, kv=KvStore(db),
    )  # fmt: skip

    class Agent:
        async def oneshot(self, prompt, *, source, ref, model=None):
            return "Good morning."

    svc = RoutineService(
        cfg, RoutineStore(db), ctx.channels[channel], chat, base, Agent(),
        now_fn=lambda: datetime(2026, 3, 10, 8),
    )  # fmt: skip
    await svc.run_now("briefing")
    msgs = app_messages(app[0])
    assert len(msgs) == 1 and msgs[0]["card"] is not None
    assert msgs[0]["importance"] == "normal"


# --- reminders / alerts -----------------------------------------------------------------------


async def test_reminder_alert_goes_to_the_app(app):
    discord = FakeDiscord()
    n, ctx = make_notify("app", app, discord)
    send = _alert_sender(ctx.settings, ctx, n)
    await send("Dentist in 60 min")
    msgs = app_messages(app[0])
    assert [m["text"] for m in msgs] == ["Dentist in 60 min"] and msgs[0]["importance"] == "alert"
    assert discord.sent == []

    ctx.settings.reminders.chat_id = 7  # an explicit reminders chat still wins
    await _alert_sender(ctx.settings, ctx, n)("Call back")
    assert discord.sent == [("7", "Call back")]


async def test_both_posts_twice(app):
    discord = FakeDiscord()
    n, _ = make_notify("both", app, discord)
    await n.send("⚠ storm warning")
    assert discord.sent == [("42", "⚠ storm warning")]
    assert [m["text"] for m in app_messages(app[0])] == ["⚠ storm warning"]


# --- job results ------------------------------------------------------------------------------


async def test_job_result_with_buttons_in_the_app(app, tmp_path):
    n, ctx = make_notify("app", app)
    channel, chat = n.route()
    bridge = ChatBridge(ctx.channels)
    folder = tmp_path / "p"
    folder.mkdir()
    reg = {"a": AgentSpec(name="a", path=folder, description="d")}

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.1, summary="found 3 flats")

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    job = await mgr.start("a", "search flats", channel, chat)
    await mgr.wait(job.id)
    ch = app[0]
    result = next(m for m in app_messages(ch) if "found 3 flats" in m["text"])
    assert result["text"].startswith("A: ")
    assert result["kind"] == "report" and result["open"] == f"task:{job.id}"
    assert result["title"].startswith("A: ") and "[" not in result["title"] and "{" not in result["body"]
    details = next(a["action_id"] for a in result["actions"] if a["action_id"].startswith("Details"))

    assert await ch.click(USER, result["id"], details) == "ok"  # what POST /actions does
    await ch.drain()
    assert any("found 3 flats" in m["text"] and m["id"] != result["id"] for m in app_messages(ch))

    # an item decision card: the choice replaces the card and closes its buttons
    clicked: list[str] = []

    async def keep() -> None:
        clicked.append("Keep")

    card = Card("Flat 1", buttons=[CardButton("Keep"), CardButton("Trash")])
    ids = await bridge.post(job, "Flat 1", actions={"Keep": keep}, card=card)
    assert await ch.click(USER, ids[-1], "Keep") == "ok"
    await ch.drain()
    await bridge._edit_item(job, ids, Card("Flat 1", subtitle="→ Keep"))
    m = ch.present(ch.log.message(ch.chat_id, ids[-1]))
    assert clicked == ["Keep"] and m["card"]["subtitle"] == "→ Keep" and not m["actions_open"]


async def test_job_files_arrive_as_app_attachments(app, tmp_path):
    n, ctx = make_notify("app", app)
    pdf = tmp_path / "result.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    await n.send("📎 result.pdf", files=[pdf])
    (m,) = app_messages(app[0])
    assert [f["name"] for f in m["files"]] == ["result.pdf"]


# --- confirm prompts --------------------------------------------------------------------------


async def test_tool_confirm_in_the_app(app):
    n, ctx = make_notify("app", app)
    channel, chat = n.route()
    ask = button_confirm(ctx.channels[channel], chat, timeout=5)
    task = asyncio.create_task(ask("Dentist Fri 10:00"))
    await asyncio.sleep(0.01)
    ch = app[0]
    (m,) = app_messages(ch)
    assert m["text"].startswith("Calendar: Dentist") and [a["label"] for a in m["actions"]] == ["Yes", "No"]
    assert await ch.click(USER, m["id"], "Yes") == "ok"
    assert await task is True
    assert await ch.click(USER, m["id"], "No") == "used"  # one-shot (durable: "already done")


async def test_both_one_shot_answer_closes_the_other(app):
    discord = FakeDiscord()
    n, ctx = make_notify("both", app, discord)
    fan = ctx.channels[FANOUT]
    got: list[str] = []

    async def choice(label: str) -> None:
        got.append(label)

    await fan.ask_buttons(MAIN, "Allow Bash?", ["Approve", "Deny"], choice)
    ch = app[0]
    (m,) = app_messages(ch)
    assert m["actions_open"]
    (handler,) = discord.handlers.values()
    await handler("Approve")  # answered in Discord
    assert got == ["Approve"]
    assert not ch.present(ch.log.message(ch.chat_id, m["id"]))["actions_open"]
    assert await ch.click(USER, m["id"], "Deny") == "expired"
    await handler("Deny")
    assert got == ["Approve"]


async def test_relay_turn_uses_the_app_conversation(app):
    n, ctx = make_notify("app", app)
    channel, chat = n.route()
    keys: list[str] = []

    class Agent:
        async def run(self, key, prompt, **kw):
            keys.append(key)
            return AgentReply("Your task finished.")

        def needs_daily_reset(self, key, now):
            return False

    router = Router(Agent(), ctx.channels, {"app": {USER}}, stream_replies=False)
    await router.system_turn(channel, chat, "task done")
    assert keys == [f"app:{USER}"]
    assert [m["text"] for m in app_messages(app[0])] == ["Your task finished."]


async def test_chat_routine_in_the_app_is_prefixed(app, tmp_path):
    n, ctx = make_notify("app", app)
    channel, chat = n.route()
    db = tmp_path / "state.db"
    cfg = RoutinesConfig(news={"enabled": False})
    base = CollectCtx(
        now=datetime(2026, 3, 10, 8), todos=TodoStore(db), jobs=JobStore(db), usage=None,
        rate_limits=None, plan_file=None, web=WebConfig(enabled=False), cfg=cfg, kv=KvStore(db),
    )  # fmt: skip

    class Agent:
        async def run(self, key, prompt, **kw):
            return AgentReply("3 new listings")

        def reset(self, key):
            pass

    store = RoutineStore(db)
    store.add("Flats", "daily 09:00", "check flats", channel_name="flats", now=datetime(2026, 3, 1))
    svc = RoutineService(cfg, store, ctx.channels[channel], chat, base, Agent())
    assert await svc.run_now(str(store.list()[0].id)) == "Done."
    assert [m["text"] for m in app_messages(app[0])] == ["**Flats**\n3 new listings"]


# --- a channel that is down ---------------------------------------------------------------------


async def test_a_channel_that_never_connects_does_not_hold_back_the_other(app, monkeypatch):
    monkeypatch.setattr("personal_claude_assistant.core.notify.READY_GRACE", 0.01)
    discord = FakeDiscord()

    async def never():
        await asyncio.Event().wait()

    async def down(msg):
        raise RuntimeError("not connected")

    discord.wait_ready, discord.send = never, down
    notify, _ = make_notify("both", app, discord)
    await asyncio.wait_for(notify.send("Take the bins out"), 2)
    assert [m["text"] for m in app_messages(app[0])] == ["Take the bins out"]


async def test_the_only_channel_is_waited_for(app):
    discord, ready = FakeDiscord(), asyncio.Event()
    discord.wait_ready = ready.wait
    notify, _ = make_notify("discord", app, discord, paired=False)
    task = asyncio.create_task(notify.send("hi"))
    await asyncio.sleep(0.02)
    assert discord.sent == []
    ready.set()
    await task
    assert discord.sent == [("42", "hi")]


async def test_reminder_that_reached_no_channel_is_sent_again(app, tmp_path, monkeypatch):
    from personal_claude_assistant.config import RemindersConfig
    from personal_claude_assistant.reminders.service import ReminderService, ReminderStore

    notify, ctx = make_notify("app", app)
    todos = TodoStore(tmp_path / "t.db")
    todos.add("Call the doctor", due="2026-12-24")
    svc = ReminderService(
        todos, ReminderStore(tmp_path / "t.db"), _alert_sender(Settings(), ctx, notify), RemindersConfig()
    )
    with monkeypatch.context() as m:
        m.setattr(AppChannel, "_post", lambda *a, **k: 1 / 0)  # e.g. the disk is full
        await svc.tick(datetime(2026, 12, 24, 9, 0))
        with pytest.raises(NotDelivered):
            await notify.send("x", must_deliver=True)
    assert app_messages(app[0]) == []
    await svc.tick(datetime(2026, 12, 24, 9, 1))
    await svc.tick(datetime(2026, 12, 24, 9, 2))
    assert ["Call the doctor" in m["text"] for m in app_messages(app[0])] == [True]


@pytest.mark.parametrize("kind", ["expenses", "jokes"])
async def test_shared_notice_that_reached_no_channel_is_sent_again(app, tmp_path, monkeypatch, kind):
    """A new expense or joke of another member: the note stays pending until a channel took it."""
    notify, ctx = make_notify("app", app)
    alert = _alert_sender(Settings(), ctx, notify)
    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path))
    me = tmp_path / "instances" / "sam"
    (me / "data").mkdir(parents=True)
    settings = SimpleNamespace(
        instance=SimpleNamespace(managed=True),
        base_dir=me,
        data_dir=me / "data",
        library=SimpleNamespace(dir=me / "lib"),
    )
    registry.save([Instance("alex", 8787), Instance("sam", 8788)], tmp_path, shared={kind: ["alex", "sam"]})
    fctx = SimpleNamespace(settings=settings, notify=notify, alert=alert, channels=ctx.channels, tz=None)
    if kind == "expenses":
        svc = ExpensesFeature().build(fctx, ExpensesConfig())
    else:
        svc = JokesFeature().build(fctx, JokesConfig())
    svc.store.add_notice("sam", "Alex added something")
    with monkeypatch.context() as m:
        m.setattr(AppChannel, "_post", lambda *a, **k: 1 / 0)  # e.g. the disk is full
        assert await svc.deliver_notices() == 0
    with monkeypatch.context() as m:
        m.setattr(type(app[1]), "list", lambda self: [])  # no phone paired (any more): no channel at all
        assert await svc.deliver_notices() == 0
    assert app_messages(app[0]) == []
    assert await svc.deliver_notices() == 1
    assert await svc.deliver_notices() == 0
    assert ["Alex added something" in m["text"] for m in app_messages(app[0])] == [True]


async def test_must_deliver_without_any_channel(app):
    notify, _ = make_notify("app", app, paired=False)
    assert await notify.send("x") == []
    with pytest.raises(NotDelivered):
        await notify.send("x", must_deliver=True)
