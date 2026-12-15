from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from personal_claude_assistant.board.alerts import plan_alerts
from personal_claude_assistant.board.chart import make_chart
from personal_claude_assistant.board.render import BoardData, TaskLine, bar, render_board
from personal_claude_assistant.board.service import BoardService
from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import DiscordBoardConfig
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore
from personal_claude_assistant.usage.plan import PlanView, RateLimit, RateLimitStore, WindowView

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 3, 10, 10, 12, tzinfo=TZ)


def ts(h: int, m: int = 0, day: int = 10) -> int:
    return int(datetime(2026, 3, day, h, m, tzinfo=TZ).timestamp())


def view(p5: float | None = 31, p7: float | None = 12) -> PlanView:
    return PlanView(
        [
            WindowView("five_hour", "5-hour", p5, ts(14), ts(10, 5), "status line"),
            WindowView("seven_day", "7-day", p7, ts(2, 0, 13), ts(10, 5), "status line"),
        ]
    )


def test_bar():
    assert bar(31) == "▰▰▰▱▱▱▱▱▱▱ 31%"
    assert bar(0) == "▱▱▱▱▱▱▱▱▱▱ 0%"
    assert bar(100) == "▰" * 10 + " 100%"
    assert bar(150).endswith("100%")
    assert bar(1).startswith("▰▱")
    assert bar(None) == "▱▱▱▱▱▱▱▱▱▱ —"


def test_render_empty():
    data = BoardData(now=NOW, started_at=NOW - timedelta(minutes=5), plan=PlanView([]))
    assert render_board(data) == (
        "**📊 Plan usage**\nno data yet\n\n"
        "**💸 Today**\n$0.00 API-equiv\n\n"
        "**🤖 Tasks**\nnone\n\n"
        "**✅ Todos**\nnothing due\n\n"
        "-# updated 10:12 · bot up 5m"
    )


def test_render_typical(tmp_path):
    todos = TodoStore(tmp_path / "s.db")
    todos.add("old thing", due="2026-03-09")
    todos.add("today thing", due="2026-03-10 15:00")
    for i in range(5):
        todos.add(f"later {i}", due=f"2026-03-1{i + 1} 09:00")
    data = BoardData(
        now=NOW,
        started_at=NOW - timedelta(hours=3, minutes=10),
        plan=view(),
        cost_today=1.5,
        budget=5.0,
        cache_share=0.87,
        active=[TaskLine("ab12", "coder", "fix the thing", "running")],
        last_finished=TaskLine("cd34", "coder", "older job", "done"),
        todos=todos.list(),
    )
    text = render_board(data)
    assert text == (
        "**📊 Plan usage**\n"
        "`5h` ▰▰▰▱▱▱▱▱▱▱ 31% · resets 14:00\n"
        "`7d` ▰▱▱▱▱▱▱▱▱▱ 12% · resets Fri 02:00\n"
        "-# as of 10:05\n\n"
        "**💸 Today**\n$1.50 API-equiv / $5.00 budget · cache 87%\n\n"
        "**🤖 Tasks**\n▶️ `ab12` coder: fix the thing\n✅ last: `cd34` coder: older job\n\n"
        "**✅ Todos**\n🔴 old thing (Mon 09.03.)\n🟡 today thing (Tue 10.03. 15:00)\n"
        "• later 0 (Wed 11.03. 09:00)\n• later 1 (Thu 12.03. 09:00)\n• later 2 (Fri 13.03. 09:00)\n\n"
        "-# updated 10:12 · bot up 3h"
    )
    assert len(text) <= 1800


def test_render_truncates():
    data = BoardData(
        now=NOW,
        started_at=NOW,
        plan=view(),
        active=[TaskLine("x", "a", "t" * 500, "running")] * 5,
    )
    assert len(render_board(data)) <= 1800


def test_alert_dedupe_keys_and_threshold():
    a = plan_alerts(view(84, 50), [], 80, NOW)
    assert a == [(f"five_hour:{ts(14)}", "⚠️ Claude plan: 5-hour window at 84% (resets 14:00)")]
    assert plan_alerts(view(79, 50), [], 80, NOW) == []
    # stale / elapsed windows do not alert
    assert plan_alerts(view(95, None), [], 80, NOW + timedelta(hours=5)) == []


def test_rate_limit_alerts():
    rl = [
        RateLimit("five_hour", "allowed_warning", 0.9, ts(14), "x"),
        RateLimit("seven_day_opus", "rejected", None, ts(2, 0, 13), "x"),
        RateLimit("seven_day", "allowed", 0.1, ts(2, 0, 13), "x"),
    ]
    alerts = plan_alerts(view(50, 50), rl, 80, NOW)
    assert [k for k, _ in alerts] == [
        f"rl:five_hour:allowed_warning:{ts(14)}",
        f"rl:seven_day_opus:rejected:{ts(2, 0, 13)}",
    ]
    assert "limit reached" in alerts[1][1]
    # already covered by the percent alert -> no duplicate
    assert len(plan_alerts(view(85, 50), rl[:1], 80, NOW)) == 1


def test_chart_font_tries_every_os_then_the_built_in_one(monkeypatch):
    from personal_claude_assistant.board import chart

    tried, real = [], chart.ImageFont.truetype

    def missing(path, size, **kw):
        if not isinstance(path, str):  # the built-in font is loaded from memory through truetype, too
            return real(path, size, **kw)
        tried.append(path)
        raise OSError("cannot open resource")

    monkeypatch.setattr(chart.ImageFont, "truetype", missing)
    assert chart._font(22) is not None  # Pillow's built-in font
    assert tried[0].startswith("/System/Library/Fonts/")  # macOS
    assert any(p.startswith("/usr/share/fonts/") for p in tried)  # Debian/Ubuntu, Docker image
    assert {"segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"} <= set(tried)  # Windows, other Linux layouts
    monkeypatch.setattr(chart.ImageFont, "truetype", lambda path, size: (path, size))
    assert chart._font(22) == (tried[0], 22)


@pytest.mark.parametrize("with_data", [False, True])
def test_chart_png(tmp_path, with_data):
    store = UsageStore(tmp_path / "s.db")
    if with_data:
        store.record("jarvis", "k", "m", {"input_tokens": 10}, 1.2)
        store.record("agent", "j", "m", {"input_tokens": 10}, 3.0, agent="coder")
        store.record("summary", "k", "m", {"input_tokens": 10}, 0.1)
    png = make_chart(store.daily(14, TZ), view() if with_data else PlanView([]), NOW.date())
    path = tmp_path / "c.png"
    path.write_bytes(png)
    with Image.open(path) as im:
        im.load()
        assert im.size == (1000, 600)


def test_chart_font_falls_back_to_os_font_names(monkeypatch):
    from personal_claude_assistant.board import chart

    tried: list[str] = []

    def truetype(path, size):
        tried.append(path)
        if "/" in path:  # none of the absolute macOS/Debian paths exist (other Linux layout, Windows)
            raise OSError(path)
        return (path, size)

    monkeypatch.setattr(chart.ImageFont, "truetype", truetype)
    assert chart._font(12) == ("DejaVuSans.ttf", 12)  # found by name in the OS font folders
    assert tried[-1] == "DejaVuSans.ttf" and len(tried) > 1


class BoardChannel:
    def __init__(self):
        self.found: str | None = "99"
        self.next_id = 100
        self.sent: list[tuple[str, str]] = []
        self.edits: list[tuple[str, str]] = []
        self.files: list[str] = []
        self.deleted: list[str] = []
        self.alive: set[str] = set()
        self.lookups = 0

    async def wait_ready(self):
        pass

    async def send(self, msg):
        self.next_id += 1
        self.sent.append((msg.chat_id, msg.text))
        self.alive.add(str(self.next_id))
        return [str(self.next_id)]

    async def find_text_channel(self, chat_id, name):
        self.lookups += 1
        return self.found

    async def edit_message(self, chat_id, message_id, text):
        if message_id not in self.alive:
            return False
        self.edits.append((message_id, text))
        return True

    async def send_file(self, chat_id, data, filename, text=""):
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        self.next_id += 1
        self.files.append(filename)
        self.alive.add(str(self.next_id))
        return str(self.next_id)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)
        self.alive.discard(message_id)


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "state.db"
    clock = {"now": NOW}
    ch = BoardChannel()
    svc = BoardService(
        ch, "1", DiscordBoardConfig(), KvStore(db), UsageStore(db), RateLimitStore(db),
        JobStore(db), TodoStore(db), tmp_path / "missing.json", 5.0, NOW, lambda: clock["now"],
    )  # fmt: skip
    return svc, ch, clock, db


async def test_loop_edits_only_on_change(env):
    svc, ch, clock, _ = env
    await svc.tick()
    assert len(ch.sent) == 1 and ch.sent[0][0] == "99"
    clock["now"] = NOW + timedelta(seconds=60)
    await svc.tick()
    assert len(ch.edits) == 1  # minute in footer changed
    await svc.tick()
    assert len(ch.edits) == 1  # same text -> no edit
    svc.todos.add("new")  # unchanged board (no due) -> still no edit
    await svc.tick()
    assert len(ch.edits) == 1


async def test_restart_edits_same_message_and_reposts_when_deleted(env):
    svc, ch, clock, db = env
    await svc.tick()
    msg_id = svc.kv.get("board_msg_id")
    clock["now"] = NOW + timedelta(minutes=1)
    svc2 = BoardService(
        ch, "1", DiscordBoardConfig(), KvStore(db), svc.usage, svc.rate_limits, svc.jobs, svc.todos,
        svc.plan_file, 5.0, NOW, lambda: clock["now"],
    )  # fmt: skip
    await svc2.tick()
    assert ch.edits[-1][0] == msg_id
    ch.alive.discard(msg_id)
    clock["now"] = NOW + timedelta(minutes=2)
    await svc2.tick()
    assert svc2.kv.get("board_msg_id") != msg_id
    assert len([s for s in ch.sent if s[0] == "99"]) == 2


async def test_network_outage_logs_one_warning_no_error(env, caplog):
    import asyncio
    import logging

    svc, ch, clock, _ = env
    await svc.tick()  # board message exists
    svc.cfg.update_seconds = 0
    stop = asyncio.Event()
    calls = {"n": 0}

    async def edit(chat_id, message_id, text):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise OSError(8, "nodename nor servname provided, or not known")
        stop.set()
        return True

    async def tick():
        clock["now"] += timedelta(minutes=1)
        await BoardService.tick(svc)

    ch.edit_message = edit
    svc.tick = tick
    caplog.set_level(logging.INFO)
    await asyncio.wait_for(svc.run(stop), 5)
    assert calls["n"] == 4  # kept ticking through the outage
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert sum("skipped (network)" in r.message for r in caplog.records) == 1
    assert sum("recovered" in r.message for r in caplog.records) == 1


async def test_missing_channel_retries_every_10_min(env, caplog):
    svc, ch, _, _ = env
    ch.found = None
    await svc.tick()
    await svc.tick()
    assert ch.lookups == 1 and ch.sent == []
    assert sum("not found" in r.message for r in caplog.records) == 1
    svc._next_lookup = 0
    await svc.tick()
    assert ch.lookups == 2
    assert sum("not found" in r.message for r in caplog.records) == 1  # warned once
    ch.found = "99"
    svc._next_lookup = 0
    await svc.tick()
    assert ch.sent


async def test_chart_once_per_day_and_deletes_previous(env):
    svc, ch, clock, _ = env
    await svc.tick()  # first start, before 08:05? NOW is 10:12 -> due anyway
    assert len(ch.files) == 1
    await svc.tick()
    assert len(ch.files) == 1
    first = svc.kv.get("chart_msg_id")
    clock["now"] = NOW + timedelta(days=1, hours=-3)  # next day 07:12: before chart_time
    await svc.tick()
    assert len(ch.files) == 1
    clock["now"] = NOW + timedelta(days=1)  # 10:12
    await svc.tick()
    assert len(ch.files) == 2
    assert ch.deleted == [first]


async def test_chart_on_first_start_even_before_chart_time(env):
    svc, ch, clock, _ = env
    clock["now"] = NOW.replace(hour=6)
    await svc.tick()
    assert len(ch.files) == 1
    svc._first_tick = True  # simulated restart the same day
    await svc.tick()
    assert len(ch.files) == 1


async def test_alert_sent_once_to_main_channel(env, tmp_path):
    svc, ch, _, _ = env
    plan = tmp_path / "missing.json"
    import json

    plan.write_text(
        json.dumps({"updated_at": ts(10, 5), "five_hour": {"used_percentage": 84, "resets_at": ts(14)}})
    )
    svc.plan_file = plan
    await svc.tick()
    await svc.tick()
    alerts = [t for c, t in ch.sent if c == "1"]
    assert alerts == ["⚠️ Claude plan: 5-hour window at 84% (resets 14:00)"]


def test_limit_reached_alert_mentions_night_shift_only_when_active():
    rl = [RateLimit("five_hour", "rejected", None, ts(14), "x")]
    assert "night shift" not in plan_alerts(view(50, 50), rl, 80, NOW, night_active=False)[0][1]
    assert plan_alerts(view(50, 50), rl, 80, NOW, night_active=True)[0][1].endswith(
        " — night shift resumes after reset"
    )
