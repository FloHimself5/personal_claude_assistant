import asyncio
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
import pytest
from fakes import DtClock as Clock
from fakes import FakeSDKClient, sdk_result

import personal_claude_assistant.core.agent as agent_mod
from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import AgentConfig, RoutinesConfig, WebConfig
from personal_claude_assistant.core.agent import AgentReply, MasterAgent
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.routines import collectors
from personal_claude_assistant.routines.collectors import CollectCtx, collect
from personal_claude_assistant.routines.compose import compose, render_template
from personal_claude_assistant.routines.schedule import parse_schedule
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore
from personal_claude_assistant.routines.tools import add_routine, list_routines, remove_routine
from personal_claude_assistant.todos.store import TodoStore


def dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


# --- schedule ---------------------------------------------------------------------------------


def test_schedule_weekdays_weekends():
    s = parse_schedule("weekdays 08:00; weekends 10:00")
    assert s.next_run(dt("2026-03-06 07:00")) == dt("2026-03-06 08:00")  # Friday
    assert s.next_run(dt("2026-03-06 08:00")) == dt("2026-03-07 10:00")  # strictly after; Saturday
    assert s.next_run(dt("2026-03-08 10:00")) == dt("2026-03-09 08:00")  # Sunday -> Monday
    assert s.last_slot(dt("2026-03-08 09:00")) == dt("2026-03-07 10:00")


def test_schedule_days_once_and_errors():
    s = parse_schedule("mon,wed,fri 7:30")
    assert s.next_run(dt("2026-03-03 12:00")) == dt("2026-03-04 07:30")
    once = parse_schedule("once 2026-05-01 09:00")
    assert once.next_run(dt("2026-04-01 00:00")) == dt("2026-05-01 09:00")
    assert once.next_run(dt("2026-05-02 00:00")) is None
    assert once.last_slot(dt("2026-05-02 00:00")) == dt("2026-05-01 09:00")
    for bad in ("", "daily", "daily 25:00", "funday 08:00", "once tomorrow"):
        with pytest.raises(ValueError):
            parse_schedule(bad)


def test_schedule_keeps_wall_clock_across_dst():
    s = parse_schedule("daily 08:00")
    # EU spring-forward night: the wall-clock slot stays 08:00 on both sides
    assert s.next_run(dt("2026-03-28 09:00")) == dt("2026-03-29 08:00")
    assert s.next_run(dt("2026-03-29 09:00")) == dt("2026-03-30 08:00")
    assert s.shifted(10).next_run(dt("2026-03-29 00:00")) == dt("2026-03-29 07:50")


# --- fakes ------------------------------------------------------------------------------------


class Chan:
    name = "fake"

    def __init__(self, found=True):
        self.sent: list[tuple[str, str]] = []
        self.cards: list[object] = []
        self.found = found

    async def wait_ready(self):
        return None

    async def find_text_channel(self, chat_id, name):
        return "B" if self.found and name == "briefing" else None

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))
        self.cards.append(msg.card)
        return [f"m{len(self.sent)}"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class FakeAgent:
    def __init__(self, fail=False, text="phrased"):
        self.fail, self.prompts, self.runs, self.resets = fail, [], [], []
        self.text = text

    async def oneshot(self, prompt, *, source, ref, model=None, **kw):
        if self.fail:
            raise RuntimeError("down")
        self.prompts.append((prompt, source, ref, model))
        return self.text

    async def run(self, key, prompt, **kw):
        self.runs.append((key, prompt))
        return AgentReply("chat reply")

    def reset(self, key):
        self.resets.append(key)


def weather_transport(calls=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url.host))
        if "geocoding" in req.url.host:
            return httpx.Response(200, json={"results": [{"latitude": 52.5, "longitude": 13.4}]})
        return httpx.Response(
            200,
            json={
                "daily": {
                    "temperature_2m_max": [14.4],
                    "temperature_2m_min": [6.6],
                    "precipitation_probability_max": [70],
                    "weather_code": [63],
                }
            },
        )

    return httpx.MockTransport(handler)


def make_ctx(tmp_path, cfg=None, **kw) -> CollectCtx:
    db = tmp_path / "state.db"
    return CollectCtx(
        now=dt("2026-03-10 08:00"),
        todos=TodoStore(db),
        jobs=JobStore(db),
        usage=None,
        rate_limits=None,
        plan_file=None,
        web=WebConfig(enabled=False),
        cfg=cfg or RoutinesConfig(),
        kv=KvStore(db),
        **kw,
    )


# --- collectors -------------------------------------------------------------------------------


async def test_weather_collector_maps_code_and_caches_geocode(tmp_path):
    calls: list[str] = []
    cfg = RoutinesConfig(weather={"city": "Testville"})
    ctx = make_ctx(tmp_path, cfg, transport=weather_transport(calls))
    facts = await collectors.weather(ctx, "briefing")
    assert facts == {"city": "Testville", "min": 7, "max": 14, "rain_pct": 70, "sky": "rain"}
    await collectors.weather(ctx, "briefing")
    assert calls.count("geocoding-api.open-meteo.com") == 1  # cached in kv


async def test_weather_sends_only_a_coarse_position(tmp_path):
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return weather_transport().handler(req)

    cfg = RoutinesConfig(weather={"lat": 52.123456, "lon": 13.987654})
    ctx = make_ctx(tmp_path, cfg, transport=httpx.MockTransport(handler))
    assert (await collectors.weather(ctx, "briefing"))["max"] == 14
    assert (seen[0].url.params["latitude"], seen[0].url.params["longitude"]) == ("52.12", "13.99")


async def test_hourly_sends_only_a_coarse_position(tmp_path):
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        hours = {"temperature_2m": [5, 6], "precipitation_probability": [10, None], "wind_speed_10m": [3, 4]}
        return httpx.Response(200, json={"hourly": hours})

    cfg = RoutinesConfig(weather={"lat": 52.123456, "lon": 13.987654})
    ctx = make_ctx(tmp_path, cfg, transport=httpx.MockTransport(handler))
    assert await collectors.hourly(ctx, "briefing") == [
        {"h": 0, "temp": 5.0, "rain": 10, "wind": 3},
        {"h": 1, "temp": 6.0, "rain": 0, "wind": 4},
    ]
    assert (seen[0].url.params["latitude"], seen[0].url.params["longitude"]) == ("52.12", "13.99")


async def test_weather_failure_and_no_city_return_none(tmp_path):
    def boom(req):
        raise httpx.ConnectError("offline")

    cfg = RoutinesConfig(weather={"city": "X"})
    ctx = make_ctx(tmp_path, cfg, transport=httpx.MockTransport(boom))
    assert await collectors.weather(ctx, "briefing") is None
    assert await collectors.weather(make_ctx(tmp_path), "briefing") is None  # no city configured


async def test_todo_collectors(tmp_path):
    ctx = make_ctx(tmp_path)
    t = ctx.todos
    t.add("late", due="2026-03-09")
    t.add("today", due="2026-03-10 17:00")
    t.add("tomorrow", due="2026-03-11")
    t.add("someday", horizon="long")
    finished = t.add("finished")
    t.update(finished.id, status="done")
    ctx.now = datetime.now()  # done_at is stamped with the real clock
    w = await collectors.todos(ctx, "weekly")
    assert w["done_this_week"] == ["finished"] and w["long_term"] == ["someday"] and w["open"] == 4
    e = await collectors.todos(ctx, "evening")
    assert e["done_today"] == ["finished"]


async def test_briefing_todo_buckets_and_empty_sections_dropped(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.todos.add("late", due="2026-03-09")
    ctx.todos.add("today", due="2026-03-10 17:00")
    facts = await collect("briefing", ctx)
    assert facts["todos"]["overdue"] == ["late"] and facts["todos"]["today"] == ["today (17:00)"]
    assert [x["id"] for x in facts["todos"]["focus"]] == [1, 2] and facts["todos"]["focus"][0]["overdue"]
    assert set(facts) == {"todos"}  # weather/calendar/plan/tasks/news/mail all empty -> omitted


async def test_tasks_waiting_and_calendar_hook(tmp_path):
    ctx = make_ctx(tmp_path)
    job = ctx.jobs.create("a", "needs input", "fake", "1")
    ctx.jobs.update(job.id, status="waiting")
    quiet = ctx.jobs.create("a", "routine", "fake", "1", quiet=True)
    ctx.jobs.update(quiet.id, status="waiting")
    facts = await collect("briefing", ctx)
    assert [t["id"] for t in facts["tasks"]["waiting_for_you"]] == [job.id]
    assert "calendar" not in facts

    async def fake_calendar(c, kind):
        return ["10:00 Dentist"]

    old = collectors.REGISTRY["calendar"]
    collectors.collector("calendar")(fake_calendar)
    try:
        assert (await collect("briefing", ctx))["calendar"] == ["10:00 Dentist"]
    finally:
        collectors.REGISTRY["calendar"] = old


# --- compose ----------------------------------------------------------------------------------


FACTS = {
    "weather": {"city": "Testville", "min": 7, "max": 14, "rain_pct": 70, "sky": "rain"},
    "todos": {"overdue": ["late"], "today": ["today (17:00)"]},
    "plan": {"windows": [{"window": "5h", "percent": 40, "resets_in_min": 90}]},
    "news": ["Headline one"],
    "mail": {"note": "mail summary not ready"},
}


async def test_compose_uses_model_then_falls_back():
    agent = FakeAgent()
    assert await compose("briefing", FACTS, dt("2026-03-10 08:00"), agent, "haiku-x") == "phrased"
    prompt, source, ref, model = agent.prompts[0]
    assert (source, ref, model) == ("routine", "briefing", "haiku-x") and "Testville" in prompt
    text = await compose("briefing", FACTS, dt("2026-03-10 08:00"), FakeAgent(fail=True), None)
    assert "rain, 7–14°C" in text and "• late" in text and "Mail: mail summary not ready" in text
    assert "Plan usage: 5h 40%" in text and "Headline one" in text


def test_template_other_kinds():
    now = dt("2026-03-10 21:00")
    evening = render_template("evening", {"todos": {"done_today": ["a"], "tomorrow": ["b"]}}, now)
    assert "Done today" in evening and "Tomorrow" in evening
    weekly = render_template(
        "weekly",
        {
            "todos": {"open": 3},
            "tasks": {"runs": 2, "failed": 1, "by_agent": {"x": 2}},
            "usage": [{"source": "jarvis", "runs": 5, "cost_usd": 0.5}],
        },
        now,
    )
    assert (
        "Open todos: 3" in weekly and "Tasks this week: 2 (1 failed): x 2" in weekly and "jarvis 5×" in weekly
    )


# --- service ----------------------------------------------------------------------------------


def make_service(tmp_path, clock, agent=None, chan=None, manager=None, cfg=None, store=None):
    cfg = cfg or RoutinesConfig(news={"enabled": False})
    store = store or RoutineStore(tmp_path / "state.db")
    chan = chan or Chan()
    svc = RoutineService(
        cfg, store, chan, "MAIN", make_ctx(tmp_path, cfg), agent or FakeAgent(), manager,
        compose_model="haiku-x", now_fn=clock, poll_seconds=0.01,
    )  # fmt: skip
    return svc, chan, store


async def test_runs_once_per_slot_and_in_briefing_channel(tmp_path):
    clock = Clock(dt("2026-03-10 07:59"))  # Tuesday
    svc, chan, _ = make_service(tmp_path, clock)
    svc.tick(clock.now)
    await svc.drain()
    assert chan.sent == []
    clock.now = dt("2026-03-10 08:00")
    for _ in range(3):
        svc.tick(clock.now)
        await svc.drain()
    assert chan.sent == [("B", "phrased")]
    clock.now = dt("2026-03-11 08:00")
    svc.tick(clock.now)
    await svc.drain()
    assert len(chan.sent) == 2


async def test_falls_back_to_main_channel(tmp_path):
    clock = Clock(dt("2026-03-10 08:00"))
    svc, chan, _ = make_service(tmp_path, clock, chan=Chan(found=False))
    await svc.run_now("evening")
    assert chan.sent[0][0] == "MAIN"


async def test_missed_slot_rule_and_no_double_run_after_restart(tmp_path):
    clock = Clock(dt("2026-03-10 09:30"))  # 1.5 h late: runs
    svc, chan, store = make_service(tmp_path, clock)
    svc.tick(clock.now)
    await svc.drain()
    assert len(chan.sent) == 1
    restarted, chan2, _ = make_service(tmp_path, clock, store=store)  # same db, new process
    restarted.tick(clock.now)
    await restarted.drain()
    assert chan2.sent == []
    late = Clock(dt("2026-03-11 10:30"))  # 2.5 h late: skipped
    svc3, chan3, _ = make_service(tmp_path, late, store=store)
    svc3.tick(late.now)
    await svc3.drain()
    assert chan3.sent == []


async def test_chat_routine_runs_fresh_turn_and_once_is_removed(tmp_path):
    clock = Clock(dt("2026-03-10 12:00"))
    agent = FakeAgent()
    svc, chan, store = make_service(tmp_path, clock, agent=agent)
    r = store.add("water", "daily 12:30", "remind me to drink", now=clock.now)
    o = store.add("one", "once 2026-03-10 12:10", "single", now=clock.now)
    clock.now = dt("2026-03-10 12:30")
    svc.tick(clock.now)
    await svc.drain()
    assert (f"routine:{r.id}", 'Scheduled routine "water": remind me to drink') in agent.runs
    assert agent.resets.count(f"routine:{r.id}") == 1
    assert ("B", "chat reply") in chan.sent
    assert store.get(o.id) is None  # once routine ran and was removed
    svc.tick(clock.now)
    await svc.drain()
    assert len(agent.runs) == 2


async def test_new_chat_routine_does_not_fire_for_past_slot(tmp_path):
    clock = Clock(dt("2026-03-10 12:40"))
    agent = FakeAgent()
    svc, _, store = make_service(tmp_path, clock, agent=agent)
    store.add("late", "daily 12:30", "x", now=clock.now)  # today's slot already passed
    svc.tick(clock.now)
    await svc.drain()
    assert agent.runs == []


def make_manager(tmp_path, chan, runner):
    reg = {"email": AgentSpec(name="email", path=tmp_path, description="mail")}
    bridge = ChatBridge({"fake": chan})
    mgr = JobManager(reg, JobStore(tmp_path / "state.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    return mgr


async def test_briefing_waits_for_quiet_mail_job(tmp_path):
    chan = Chan()
    seen: list[str] = []

    async def runner(job, spec, prompt, hooks):
        seen.append(prompt)
        await asyncio.sleep(0.05)
        return RunOutcome("s", 1, 0.0, summary="3 personal, 12 newsletters")

    mgr = make_manager(tmp_path, chan, runner)
    cfg = RoutinesConfig(news={"enabled": False}, mail_summary={"agent": "email", "lead_minutes": 10})
    clock = Clock(dt("2026-03-10 07:50"))
    agent = FakeAgent()
    svc, _, _ = make_service(tmp_path, clock, agent=agent, chan=chan, manager=mgr, cfg=cfg)
    svc.tick(clock.now)  # prefetch slot
    await svc.drain()
    job = mgr.store.list()[0]
    assert job.quiet and "since 2026-03-09 20:00" in job.task
    clock.now = dt("2026-03-10 08:00")
    svc.tick(clock.now)
    await svc.drain()
    assert "3 personal, 12 newsletters" in agent.prompts[0][0]
    card = chan.cards[-1]
    assert card.title.startswith("Good morning") and "Mail" in [s.heading for s in card.sections]
    assert all("started" not in t and "[email" not in t for _, t in chan.sent)
    assert len(mgr.store.list()) == 1  # reused, not started twice


async def test_briefing_mail_timeout_note(tmp_path):
    chan = Chan()
    release = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        await release.wait()
        return RunOutcome("s", 1, 0.0, summary="late")

    mgr = make_manager(tmp_path, chan, runner)
    cfg = RoutinesConfig(news={"enabled": False}, mail_summary={"agent": "email", "wait_minutes": 0})
    clock = Clock(dt("2026-03-10 08:00"))
    agent = FakeAgent(fail=True)  # template path shows the note
    svc, _, _ = make_service(tmp_path, clock, agent=agent, chan=chan, manager=mgr, cfg=cfg)
    await svc._report("briefing")
    release.set()
    await asyncio.sleep(0.05)
    assert "Mail: mail summary not ready" in chan.sent[-1][1]


async def test_trash_review_is_a_friday_job_with_items(tmp_path):
    chan = Chan()

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary="rescued 1")

    mgr = make_manager(tmp_path, chan, runner)
    svc, _, _ = make_service(tmp_path, Clock(dt("2026-03-13 18:00")), chan=chan, manager=mgr)
    svc.tick(dt("2026-03-14 10:00"))  # Saturday 10:00: the old weekly sort slot is gone
    await svc.drain()
    assert not any("Trash review" in j.task for j in mgr.store.list())
    svc.tick(dt("2026-03-13 18:00"))  # Friday
    await svc.drain()
    job = next(j for j in mgr.store.list() if "Trash review" in j.task)
    await mgr.wait(job.id)
    assert not job.quiet and job.origin_chat_id == "B"
    assert "Trash" in job.task and "items:" in job.task and "id=" in job.task
    assert "ask_user" not in job.task and "style.md" in job.task
    texts = [t for _, t in chan.sent]
    assert any("rescued 1" in t for t in texts)
    assert await svc.run_now("mailreview") == "Done."


# --- quiet jobs / store -----------------------------------------------------------------------


async def test_quiet_jobs_post_no_started_or_finished(tmp_path):
    chan = Chan()

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary="done!")

    mgr = make_manager(tmp_path, chan, runner)
    bridge: ChatBridge = mgr.events  # type: ignore[assignment]
    quiet = await mgr.start("email", "t", "fake", "1", quiet=True)
    await bridge.on_started(quiet)
    await mgr.wait(quiet.id)
    assert chan.sent == [] and mgr.store.get(quiet.id).quiet is True
    loud = await mgr.start("email", "t", "fake", "1")
    await bridge.on_started(loud)
    await mgr.wait(loud.id)
    assert len(chan.sent) == 1 and mgr.store.get(loud.id).quiet is False


def test_job_store_adds_quiet_column_to_old_db(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, agent TEXT NOT NULL, task TEXT NOT NULL,"
        " status TEXT NOT NULL,"
        " sdk_session_id TEXT, origin_channel TEXT NOT NULL, origin_chat_id TEXT NOT NULL,"
        " thread_chat_id TEXT,"
        " summary TEXT, error TEXT, cost_usd REAL NOT NULL DEFAULT 0, turns INTEGER NOT NULL DEFAULT 0,"
        " input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,"
        " created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    con.commit()
    con.close()
    store = JobStore(db)
    assert store.create("a", "t", "c", "1", quiet=True).quiet is True


# --- chat tools -------------------------------------------------------------------------------


def test_routine_tools_add_list_remove(tmp_path):
    store = RoutineStore(tmp_path / "state.db")
    assert list_routines(store) == "No routines."
    out = add_routine(store, {"name": "stretch", "schedule": "daily 10:00", "instruction": "say hi"})
    assert out.startswith("Added routine #1.")
    assert add_routine(store, {"name": "x", "schedule": "sometimes", "instruction": "y"}).startswith("Error")
    assert add_routine(
        store, {"name": "x", "schedule": "once 2001-01-01 10:00", "instruction": "y"}
    ).startswith("Error")
    assert "#1 stretch — daily 10:00 — next" in list_routines(store)
    assert remove_routine(store, {"id": 1}) == "Removed #1."
    assert remove_routine(store, {"id": 1}).startswith("Error")


# --- commands ---------------------------------------------------------------------------------


async def test_routines_commands(tmp_path):
    clock = Clock(dt("2026-03-10 12:00"))
    svc, chan, store = make_service(tmp_path, clock)
    store.add("water", "daily 12:30", "x", now=clock.now)
    router = Router(FakeAgent(), {"fake": chan}, {"fake": {"u"}}, routines=svc)

    async def say(text):
        before = len(chan.sent)
        await router.handle(IncomingMessage("fake", "C", "u", text))
        return chan.sent[before:]

    out = (await say("/routines"))[0][1]
    assert "briefing: Morning briefing" in out and "next Wed 11.03. 08:00" in out and "#1 water" in out
    assert "briefing_mail" not in out
    assert (await say("/routine run evening"))[-1] == ("C", "Done.") and chan.sent[-2] == ("B", "phrased")
    assert "Usage" in (await say("/routine run nope"))[0][1]
    assert "Usage" in (await say("/routine"))[0][1]


# --- model call -------------------------------------------------------------------------------


async def test_master_oneshot_is_stateless_toolless_and_records_usage(tmp_path, monkeypatch):
    class Client(FakeSDKClient):
        messages = [
            sdk_result(
                " hi ", session_id="s", total_cost_usd=0.001, usage={"input_tokens": 3, "output_tokens": 4}
            )
        ]

    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", Client)
    from personal_claude_assistant.usage.events import UsageStore

    db = tmp_path / "state.db"
    usage = UsageStore(db)
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), SessionStore(db), usage_store=usage)
    assert await agent.oneshot("p", source="routine", ref="briefing", model="haiku-x") == "hi"
    o = Client.instances[-1].options
    assert o.max_turns == 1 and o.allowed_tools == [] and o.mcp_servers == {} and o.resume is None
    assert o.model == "haiku-x" and "personal assistant" in o.system_prompt
    row = usage.recent(1)[0]
    assert row["source"] == "routine" and row["ref"] == "briefing"


# --- news (ddgs) and manual briefing mail ----------------------------------------------------


def _news_ctx(tmp_path, **news):
    cfg = RoutinesConfig(news={"enabled": True, "count": 3, **news})
    ctx = make_ctx(tmp_path, cfg)
    ctx.web = WebConfig(enabled=True)
    return ctx


def _fake_ddgs(monkeypatch, results):
    """results: list of per-call outcomes (list of rows or an Exception)."""
    calls = []

    class FakeDDGS:
        def news(self, keywords, **kw):
            calls.append((keywords, kw))
            r = results[min(len(calls) - 1, len(results) - 1)]
            if isinstance(r, Exception):
                raise r
            return r

    monkeypatch.setattr(collectors, "_ddgs_class", lambda: FakeDDGS)
    return calls


def _row(title, hours_ago, source="Src"):
    from datetime import UTC, timedelta
    from datetime import datetime as D

    d = D.now(UTC) - timedelta(hours=hours_ago, minutes=5)
    return {"title": title, "source": source, "date": d.isoformat()}


async def test_news_dedupes_orders_newest_first_and_formats_age(tmp_path, monkeypatch):
    calls = _fake_ddgs(
        monkeypatch,
        [
            [
                _row("Older story", 5),
                _row("Big event happens today", 3, "A"),
                _row("Big event happens today!", 2, "B"),
                _row("Newest", 1),
                _row("Fourth", 9),
            ]
        ],
    )
    items = await collectors.news(_news_ctx(tmp_path), "briefing")
    assert [i["title"] for i in items] == ["Newest", "Big event happens today!", "Older story"]
    assert items[0]["age"] == "1h" and items[0]["source"] == "Src"
    assert calls[0][0] == "Deutschland"
    assert calls[0][1]["region"] == "de-de" and calls[0][1]["timelimit"] == "d"


async def test_news_retries_once_on_empty_or_error_then_none(tmp_path, monkeypatch):
    calls = _fake_ddgs(monkeypatch, [[], [_row("Second try", 1)]])
    assert [i["title"] for i in await collectors.news(_news_ctx(tmp_path), "briefing")] == ["Second try"]
    assert len(calls) == 2
    calls = _fake_ddgs(monkeypatch, [RuntimeError("flaky"), RuntimeError("flaky")])
    assert await collectors.news(_news_ctx(tmp_path), "briefing") is None
    assert len(calls) == 2


async def test_news_query_is_deprecated_alias_for_keywords(tmp_path, monkeypatch):
    calls = _fake_ddgs(monkeypatch, [[_row("x", 1)]])
    await collectors.news(_news_ctx(tmp_path, query="Wetter Berlin", region="us-en"), "briefing")
    assert calls[0][0] == "Wetter Berlin" and calls[0][1]["region"] == "us-en"


def test_template_renders_headline_dicts():
    facts = {"news": [{"title": "T", "source": "S", "age": "2h"}]}
    text = render_template("briefing", facts, dt("2026-03-10 08:00"))
    assert "• T (S, 2h)" in text


async def test_manual_briefing_starts_and_waits_for_mail_job(tmp_path):
    chan = Chan()

    async def runner(job, spec, prompt, hooks):
        await asyncio.sleep(0.05)
        return RunOutcome("s", 1, 0.0, summary="2 personal")

    mgr = make_manager(tmp_path, chan, runner)
    cfg = RoutinesConfig(news={"enabled": False}, mail_summary={"agent": "email"})
    agent = FakeAgent()
    clock = Clock(dt("2026-03-10 09:00"))
    svc, _, _ = make_service(tmp_path, clock, agent=agent, chan=chan, manager=mgr, cfg=cfg)
    await svc.run_now("briefing")
    job = mgr.store.list()[0]
    assert job.quiet and "since 2026-03-09 20:00" in job.task
    assert "2 personal" in agent.prompts[0][0]


async def test_manual_briefing_without_mail_agent_notes_unavailable(tmp_path):
    agent = FakeAgent(fail=True)
    svc, chan, _ = make_service(tmp_path, Clock(dt("2026-03-10 09:00")), agent=agent)
    await svc.run_now("briefing")
    assert "Mail: mail summary unavailable" in chan.sent[-1][1]


# --- stocks -----------------------------------------------------------------------------------


def stock_transport(calls):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, req.headers.get("user-agent", "")))
        if "BAD" in req.url.path:
            return httpx.Response(404)
        meta = {"longName": "World ETF", "currency": "EUR", "regularMarketPrice": 68.01}
        meta["chartPreviousClose"] = 50
        closes = [66.0, None, 70.0, 69.44, 68.01]
        return httpx.Response(
            200, json={"chart": {"result": [{"meta": meta, "indicators": {"quote": [{"close": closes}]}}]}}
        )

    return httpx.MockTransport(handler)


async def test_stocks_collector_daily_weekly_and_failures(tmp_path):
    calls: list = []
    cfg = RoutinesConfig(stocks=[{"symbol": "VWRL.AS"}, {"symbol": "BAD", "name": "Broken", "wkn": "X1"}])
    ctx = make_ctx(tmp_path, cfg, transport=stock_transport(calls))
    daily = await collectors.stocks(ctx, "briefing")
    assert daily == {"positions": [{"name": "World ETF", "day_pct": -2.1, "held": False}]}
    assert calls[0][0].endswith("/VWRL.AS") and "Mozilla" in calls[0][1]
    weekly = await collectors.stocks(ctx, "weekly")
    assert weekly == ["▲ World ETF: 68.01 EUR (+3.05 % over 5 days)", "Broken: unavailable"]
    text = render_template("briefing", {"stocks": daily}, dt("2026-03-10 08:00"))
    assert "**Markets**\nWorld ETF lost about 2 % today." in text and "68.01" not in text
    only_bad = make_ctx(tmp_path, RoutinesConfig(stocks=[{"symbol": "BAD"}]), transport=stock_transport([]))
    assert await collectors.stocks(only_bad, "briefing") is None
    assert await collectors.stocks(only_bad, "weekly") is None
    assert await collectors.stocks(make_ctx(tmp_path), "briefing") is None  # none configured


async def test_context_and_selfcheck_facts(tmp_path):
    import json

    from personal_claude_assistant.routines.collectors import context, selfcheck

    class Ctx:
        async def remark(self, now):
            return "busy_day 4 appts"

    ctx = make_ctx(tmp_path, context=Ctx())
    assert await context(ctx, "briefing") == "busy_day 4 appts"
    assert await context(make_ctx(tmp_path), "briefing") is None
    assert await selfcheck(ctx, "briefing") is None
    ctx.kv.set("doctor:last", json.dumps({"at": "x", "checks": [{"ok": True}, {"ok": False}, {"ok": True}]}))
    assert await selfcheck(ctx, "briefing") == {"ok": 2, "total": 3}


# --- mail / markets prose ----------------------------------------------------------------------


def test_split_prose_parses_marked_paragraphs_and_tolerates_missing():
    from personal_claude_assistant.routines.compose import join_prose, split_prose

    text = (
        "Good morning! Dentist at 15:00.\n\n**[MAIL]**\nAlex wrote about the flat —\n- needs a reply.\n"
        "[MARKETS]\nYour ETF edged up today.\n[END]\nHave a nice day."
    )
    body, prose = split_prose(text)
    assert body == "Good morning! Dentist at 15:00.\nHave a nice day."
    assert prose == {
        "mail": "Alex wrote about the flat — needs a reply.",
        "markets": "Your ETF edged up today.",
    }
    assert join_prose(body, prose).endswith("**Markets**\nYour ETF edged up today.")
    assert split_prose("No markers here.") == ("No markers here.", {})
    assert split_prose("Hi\n[MAIL]\n\n[MARKETS]\n") == ("Hi", {})  # empty paragraphs dropped


def test_mail_prose_important_junk_and_legacy():
    from personal_claude_assistant.routines.compose import mail_prose

    m = {
        "summary": "x",
        "important": [{"from": "Alex", "subject": "Flat viewing", "why": "wants a date."}],
        "needs_reply": [{"from": "Alex", "subject": "Flat viewing"}, {"from": "Kim", "subject": "Lunch"}],
        "junk_count": 12,
    }
    assert mail_prose(m) == (
        "Alex wrote about “Flat viewing” — wants a date. Kim wrote about “Lunch”. "
        "Besides that just 12 newsletters/ads — safe to delete."
    )
    assert mail_prose({"summary": "x", "junk_count": 5}) == (
        "Nothing important overnight — just 5 newsletters/ads, safe to delete."
    )
    assert (
        mail_prose({"summary": "x", "important": []} | {"junk_count": 0})
        == "Nothing important came in overnight."
    )
    assert mail_prose({"summary": "3 personal\n- 5 newsletters"}) == "3 personal 5 newsletters"


def test_markets_prose_rounded_relative():
    from personal_claude_assistant.routines.compose import markets_prose

    one = {"positions": [{"name": "S&P 500 ETF", "day_pct": 0.4, "held": True, "pl_pct": 4.2}]}
    one["total"] = {"day_pct": 0.4, "pl_pct": 4.2}
    assert markets_prose(one) == "Your S&P 500 ETF edged up today and you're about 4 % in the green overall."
    mixed = {
        "positions": [
            {"name": "A", "day_pct": -3.0, "held": True, "pl_pct": -0.2},
            {"name": "B", "day_pct": 1.0, "held": True, "pl_pct": 1},
            {"name": "W", "day_pct": 0.1, "held": False},
        ],
        "total": {"day_pct": -1.4, "pl_pct": 0.3},
    }
    assert markets_prose(mixed) == (
        "Your portfolio lost about 1 % today and you're about break-even overall. "
        "On your watchlist, W barely moved."
    )


def test_report_important_and_junk_count_parsed_backward_compatible():
    from personal_claude_assistant.delegation.report import Report, parse_report
    from personal_claude_assistant.routines.service import MAIL_TASK, mail_facts

    assert "important:" in MAIL_TASK and "junk_count" in MAIL_TASK
    r = parse_report(
        "Overnight mail.\n```\nREPORT\nstatus: done\nheadline: 2 important\n"
        "counts: personal=2, junk_count=12\n"
        "actions:\n- none\nneeds_reply:\n- uid=7 | from=Kim | subject=Lunch | why=asks for a time\n"
        "important:\n- from=Bank | subject=Statement | why=card expires\n- Parcel arrives today\n"
        "next:\n- none\n```"
    )
    assert r.important == [{"from": "Bank", "subject": "Statement", "why": "card expires"},
                           {"subject": "Parcel arrives today"}]  # fmt: skip
    facts = mail_facts("summary", r)
    assert facts["junk_count"] == 12 and facts["needs_reply"] == [
        {"from": "Kim", "subject": "Lunch", "why": "asks for a time"}
    ]
    old = Report.from_json('{"status": "done", "headline": "h", "structured": true}')
    assert old is not None and old.important == []
    assert mail_facts("s", old) == {"summary": "s"}
    assert mail_facts("s", parse_report("plain text")) == {"summary": "s"}


def test_news_off_by_default_and_not_in_card_or_prompt():
    from personal_claude_assistant.routines.compose import INSTRUCTIONS, build_card

    assert RoutinesConfig().news.enabled is False
    assert "headline" not in INSTRUCTIONS["briefing"].lower()
    card = build_card(
        "briefing", {"news": [{"title": "T"}], "todos": {"today": ["x"]}}, dt("2026-03-10 08:00")
    )
    assert [s.heading for s in card.sections] == ["Todos"]


async def test_briefing_card_uses_model_prose_and_falls_back(tmp_path):
    from personal_claude_assistant.routines.compose import build_card

    facts = {
        "mail": {"summary": "s", "junk_count": 3},
        "stocks": {"positions": [{"name": "ETF", "day_pct": 0.5, "held": False}]},
        "football": ["FC Test 2–1"],
    }
    now = dt("2026-03-10 08:00")
    card = build_card("briefing", facts, now, prose={"mail": "Only ads today."})
    lines = {s.heading: s.lines for s in card.sections}
    assert lines["Mail"] == ["Only ads today."]
    assert lines["Markets & Football"] == ["ETF edged up today.", "FC Test 2–1"]
    agent = FakeAgent(text="Calm morning ahead.\n[MAIL]\nJust 3 ads.\n[MARKETS]\nETF up a bit.\n[END]")
    svc, chan, _ = make_service(tmp_path, Clock(dt("2026-03-10 09:00")), agent=agent)
    await svc.run_now("briefing")
    card = chan.cards[-1]
    assert card.subtitle.startswith("Calm morning ahead.")
    assert "[MAIL]" not in chan.sent[-1][1] and "**Mail**\nJust 3 ads." in chan.sent[-1][1]


def test_nightly_mail_task_sorts_without_approval_and_ages_out_trash():
    from personal_claude_assistant.routines.service import MAIL_TASK

    task = MAIL_TASK.format(since="2026-03-09 20:00")
    assert "since 2026-03-09 20:00" in task and "Trash" in task and "Gelöscht" in task
    assert "14 days" in task and "aged_out" in task and "junk_count" in task
    assert "ask_user" not in task and "Read-only" not in task and "do not ask for approval" in task
    assert "{since}" not in task and "uid=<INBOX uid>" in task


async def test_briefing_gets_junk_count_from_nightly_sort(tmp_path):
    chan = Chan()
    seen: list[str] = []
    text = (
        "Sorted overnight mail.\n```\nREPORT\nstatus: done\nheadline: 9 to Trash\n"
        "counts: junk_count=9, aged_out=4\nactions:\n- moved 9 to Trash\n"
        "important:\n- from=Bank | subject=Statement | why=card expires\nnext:\n- none\n```"
    )

    async def runner(job, spec, prompt, hooks):
        seen.append(prompt)
        return RunOutcome("s", 1, 0.0, summary=text)

    mgr = make_manager(tmp_path, chan, runner)
    cfg = RoutinesConfig(news={"enabled": False}, mail_summary={"agent": "email", "lead_minutes": 10})
    clock = Clock(dt("2026-03-10 07:50"))
    agent = FakeAgent()
    svc, _, _ = make_service(tmp_path, clock, agent=agent, chan=chan, manager=mgr, cfg=cfg)
    svc.tick(clock.now)
    await svc.drain()
    job = mgr.store.list()[0]
    await mgr.wait(job.id)
    assert job.quiet and "Gelöscht" in job.task and "ask_user" not in job.task
    clock.now = dt("2026-03-10 08:00")
    svc.tick(clock.now)
    await svc.drain()
    facts = await svc._mail_facts(manual=False)
    assert facts is not None and facts["junk_count"] == 9
    assert facts["important"] == [{"from": "Bank", "subject": "Statement", "why": "card expires"}]


class _Budget:
    def __init__(self):
        self.days: set[str] = set()

    def reached(self):
        return True

    def once(self, key):
        new = key not in self.days
        self.days.add(key)
        return new

    def notice(self):
        return "Daily budget reached."


async def test_budget_reached_skips_model_runs_with_one_notice(tmp_path):
    clock = Clock(dt("2026-03-10 12:00"))
    agent = FakeAgent()
    svc, chan, store = make_service(tmp_path, clock, agent=agent)
    svc.budget = _Budget()
    store.add("water", "daily 12:30", "remind me to drink", now=clock.now)
    o = store.add("one", "once 2026-03-10 12:30", "single", now=clock.now)
    clock.now = dt("2026-03-10 12:30")
    svc.tick(clock.now)
    await svc.drain()
    await svc.run_now("evening")
    assert agent.runs == [] and agent.prompts == []  # no model: chat routines skipped, report = template
    notices = [t for _, t in chan.sent if t == "Daily budget reached."]
    assert len(notices) == 1
    assert len(chan.sent) == 2  # the notice + the template evening report
    assert store.get(o.id) is None


async def test_chief_briefing_prompt_has_facts_and_priority_instruction(tmp_path):
    ws = tmp_path / "ws"
    (ws / "memory").mkdir(parents=True)
    (ws / "memory" / "open.md").write_text("- send the invoice\n")
    agent = FakeAgent()
    cfg = RoutinesConfig(news={"enabled": False})
    ctx = make_ctx(tmp_path, cfg, workspace=ws)
    ctx.extra["messages"] = lambda: ["Anna: call me"]
    svc = RoutineService(cfg, RoutineStore(tmp_path / "s.db"), Chan(), "MAIN", ctx, agent,
                         now_fn=lambda: dt("2026-03-10 08:00"))  # fmt: skip
    await svc.run_now("briefing")
    prompt = agent.prompts[0][0]
    assert "at most 3 numbered" in prompt and "What matters today" in prompt
    assert "send the invoice" in prompt and "Anna: call me" in prompt
    await svc.run_now("evening")
    assert "Tomorrow: what to prepare" in agent.prompts[1][0]


async def test_classic_briefing_prompt_unchanged(tmp_path):
    ws = tmp_path / "ws"
    (ws / "memory").mkdir(parents=True)
    (ws / "memory" / "open.md").write_text("- send the invoice\n")
    agent = FakeAgent()
    cfg = RoutinesConfig(news={"enabled": False}, briefing={"style": "classic"})
    ctx = make_ctx(tmp_path, cfg, workspace=ws)
    svc = RoutineService(cfg, RoutineStore(tmp_path / "s.db"), Chan(), "MAIN", ctx, agent,
                         now_fn=lambda: dt("2026-03-10 08:00"))  # fmt: skip
    await svc.run_now("briefing")
    prompt = agent.prompts[0][0]
    assert "chief of staff" not in prompt and "send the invoice" not in prompt
    assert prompt.startswith("Morning briefing for Discord")


async def test_transit_line_is_looked_up_once_per_collect_run(tmp_path):
    """`transit` and `leave` need the same leave-by line: one lookup per run, a new one on the next run."""

    class Transit:
        calls = 0

        async def briefing(self):
            self.calls += 1
            await asyncio.sleep(0)
            return "Dentist 10:00: leave by 09:12 (S1)"

    svc = Transit()
    ctx = make_ctx(tmp_path, extra={"transit": svc})
    facts = await collect("briefing", ctx, extra=("leave",), only=("transit", "leave"))
    assert facts == {
        "transit": "Dentist 10:00: leave by 09:12 (S1)",
        "leave": {"time": "09:12", "via": "train"},
    }
    assert svc.calls == 1 and ctx.shared is None
    await collect("briefing", ctx, extra=("leave",), only=("transit", "leave"))
    assert svc.calls == 2  # nothing is kept between runs
    assert await collectors.transit(ctx, "briefing") and svc.calls == 3  # on its own: a plain call


async def test_missed_one_time_routine_is_told_once_and_not_run(tmp_path):
    clock = Clock(dt("2026-03-10 12:00"))
    agent = FakeAgent()
    svc, chan, store = make_service(tmp_path, clock, agent=agent)
    r = store.add("call the bank", "once 2026-03-10 13:00", "x", now=clock.now)
    edge = store.add("edge", "once 2026-03-10 13:05", "x", now=clock.now)
    clock.now = dt("2026-03-10 15:05")  # down until now: 13:00 is over the limit, 13:05 just within
    quiet = [True]
    svc.quiet_now = lambda: quiet[0]
    svc.tick(clock.now)
    await svc.drain()
    assert [key for key, _ in agent.runs] == [f"routine:{edge.id}"]
    assert not any("call the bank" in text for _, text in chan.sent)  # waits until quiet hours are over

    quiet[0] = False
    for _ in range(3):
        svc.tick(clock.now)
    await svc.drain()
    told = [text for _, text in chan.sent if "call the bank" in text]
    assert told == [
        "Routine „call the bank“ verpasst: geplant war 10.03.2026, 13:00 Uhr. Ich hole sie nicht nach."
    ]
    assert len(agent.runs) == 1 and store.get(r.id) is None

    again, chan2, _ = make_service(tmp_path, clock, agent=agent, store=store)  # same db, new process
    again.tick(clock.now)
    await again.drain()
    assert not any("call the bank" in text for _, text in chan2.sent) and len(agent.runs) == 1


async def test_missed_message_that_no_channel_took_is_tried_again(tmp_path):
    class Down(Chan):
        mode = "raise"

        async def send(self, msg):
            if self.mode == "raise":
                raise RuntimeError("down")
            return [] if self.mode == "nobody" else await super().send(msg)

    clock = Clock(dt("2026-03-10 19:00"))
    cfg = RoutinesConfig(briefing={"enabled": False}, evening={"enabled": False})
    svc, chan, store = make_service(tmp_path, clock, chan=Down(), cfg=cfg)
    svc.language = "en"
    store.add("tickets", "once 2026-03-10 13:00", "x", now=dt("2026-03-10 12:00"))
    for mode, minute in (("raise", 0), ("nobody", 10), ("up", 15), ("up", 20), ("up", 40)):
        chan.mode, clock.now = mode, dt(f"2026-03-10 19:{minute:02d}")
        svc.tick(clock.now)
        await svc.drain()
        assert len(chan.sent) == (minute >= 20)
    assert chan.sent[0][1] == (
        "Missed routine “tickets”: it was planned for 2026-03-10 13:00. I will not run it late."
    )


async def test_one_time_routine_that_started_is_not_called_missed(tmp_path):
    class Broken(FakeAgent):
        async def run(self, key, prompt, **kw):
            raise RuntimeError("model down")

    clock = Clock(dt("2026-03-10 13:00"))
    svc, chan, store = make_service(tmp_path, clock, agent=Broken())
    store.add("tickets", "once 2026-03-10 13:00", "x", now=dt("2026-03-10 12:00"))
    for at in ("13:00", "16:00"):
        clock.now = dt(f"2026-03-10 {at}")
        svc.tick(clock.now)
        await svc.drain()
    assert not any("tickets" in text for _, text in chan.sent)
