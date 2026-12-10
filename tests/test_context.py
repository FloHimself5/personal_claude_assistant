"""Day context: fact thresholds, injection rules, mutes, private-only, failures, agent/router wiring."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from claude_agent_sdk import ResultMessage
from test_core import FakeAgent, FakeChannel

import personal_claude_assistant.core.agent as agent_mod
from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.context.facts import compute_facts, hm
from personal_claude_assistant.context.service import ContextService
from personal_claude_assistant.context.tools import context_mute
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.prompt import CONTEXT_PROMPT
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.health.models import DaySummary

TZ = ZoneInfo("Europe/Berlin")
TODAY = date(2026, 3, 10)


def at(hhmm: str, d: date = TODAY) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def history(today_sleep=None, avg_sleep=7 * 60, steps=None, rhr_recent=None, rhr_before=None, n=14):
    days = []
    for back in range(n, 0, -1):
        rhr = rhr_before if back >= 7 else rhr_recent
        days.append(
            DaySummary(date=(TODAY - timedelta(days=back)).isoformat(), sleep_min=avg_sleep, resting_hr=rhr)
        )
    days.append(DaySummary(date=TODAY.isoformat(), sleep_min=today_sleep, steps=steps, resting_hr=rhr_recent))
    return days


def ev(hhmm: str, title="Meeting", i=None) -> Event:
    s = at(hhmm)
    return Event(i or hhmm, "c", "Cal", title, s, s + timedelta(hours=1))


def keys(facts):
    return [f.key for f in facts]


# --- facts -------------------------------------------------------------------------------------


def test_short_night_absolute_and_relative():
    f = compute_facts(at("09:00"), history(today_sleep=310, avg_sleep=425))
    assert [str(x) for x in f] == ["short_night 5h10 (avg 7h05)"]
    assert keys(compute_facts(at("09:00"), history(today_sleep=380, avg_sleep=7 * 60 + 30))) == [
        "short_night"
    ]
    assert keys(compute_facts(at("09:00"), history(today_sleep=400, avg_sleep=7 * 60))) == []


def test_good_night_needs_best_in_14_days():
    assert keys(compute_facts(at("09:00"), history(today_sleep=500, avg_sleep=420))) == ["good_night"]
    assert keys(compute_facts(at("09:00"), history(today_sleep=500, avg_sleep=420, n=3))) == []
    assert keys(compute_facts(at("09:00"), history(today_sleep=420, avg_sleep=420))) == []


def test_late_reply_window():
    assert [str(f) for f in compute_facts(at("02:14"))] == ["late_reply 02:14"]
    assert compute_facts(at("00:59")) == [] and compute_facts(at("05:00")) == []


def test_busy_day_by_count_or_early_start_after_short_night():
    four = [ev("09:00"), ev("11:00"), ev("14:00"), ev("16:00")]
    assert [str(f) for f in compute_facts(at("06:00"), None, four)] == ["busy_day 4 appts, first 09:00"]
    early = [ev("08:00")]
    assert keys(compute_facts(at("05:30"), None, early)) == []
    assert keys(compute_facts(at("05:30"), history(today_sleep=300), early)) == ["short_night", "busy_day"]
    allday = Event("a", "c", "Cal", "Holiday", TODAY, TODAY + timedelta(days=1))
    assert keys(compute_facts(at("06:00"), None, [allday, *four[:3]])) == []


def test_next_event_within_two_hours():
    f = compute_facts(at("09:15"), None, [ev("10:30", "Dentist")])
    assert [str(x) for x in f] == ["next_event Dentist 10:30 (in 1h15)"]
    assert compute_facts(at("08:00"), None, [ev("10:30")]) == []
    assert compute_facts(at("10:31"), None, [ev("10:30")]) == []


def test_rhr_up_threshold():
    assert keys(compute_facts(at("09:00"), history(rhr_recent=58, rhr_before=51))) == ["rhr_up"]
    assert keys(compute_facts(at("09:00"), history(rhr_recent=56, rhr_before=51))) == []


def test_low_steps_evening_needs_evening_and_dry_weather():
    days = history(steps=2140)
    assert [str(f) for f in compute_facts(at("19:30"), days)] == ["low_steps_evening 2,140 steps"]
    assert (
        str(compute_facts(at("19:30"), days, weather={"rain_pct": 10})[0])
        == "low_steps_evening 2,140 steps, dry"
    )
    assert compute_facts(at("19:30"), days, weather={"rain_pct": 80}) == []
    assert compute_facts(at("18:00"), days) == []
    assert compute_facts(at("19:30"), history(steps=5000)) == []


def test_hm():
    assert hm(310) == "5h10" and hm(425.4) == "7h05"


# --- service -----------------------------------------------------------------------------------


class FakeHealth:
    def __init__(self, days=None, fail=False):
        self.data, self.fail, self.calls = days or [], fail, 0

    async def days(self, n):
        self.calls += 1
        if self.fail:
            raise RuntimeError("zepp down")
        return self.data


class FakeCal:
    def __init__(self, events=None, fail=False):
        self.events, self.fail, self.calls = events or [], fail, 0

    async def day(self, d):
        self.calls += 1
        if self.fail:
            raise RuntimeError("calendar down")
        return self.events


def make_svc(tmp_path, health=None, cal=None, **kw):
    t = {"now": 0.0}
    svc = ContextService(
        KvStore(tmp_path / "state.db"),
        health=health,
        calendar=cal,
        tz=TZ,
        private_chats={"discord:main"},
        clock=lambda: t["now"],
        **kw,
    )
    return svc, t


async def test_injects_once_on_first_message_of_the_day(tmp_path):
    cal = FakeCal([ev("08:30"), ev("10:00"), ev("13:00"), ev("15:00")])
    svc, _ = make_svc(tmp_path, FakeHealth(history(today_sleep=310, avg_sleep=425)), cal)
    line = await svc.line("discord:main", at("07:10"))
    assert line == "[context: short_night 5h10 (avg 7h05) · busy_day 4 appts, first 08:30]"
    assert await svc.line("discord:main", at("07:20")) is None
    # next_event later the same day: one injection already given -> nothing
    assert await svc.line("discord:main", at("09:00")) is None
    # a new day starts fresh
    tomorrow = TODAY + timedelta(days=1)
    svc.health.data = [DaySummary(date=tomorrow.isoformat(), sleep_min=300)]
    assert (await svc.line("discord:main", at("08:00", tomorrow))).startswith("[context: short_night 5h00")


async def test_next_event_injected_when_nothing_given_yet(tmp_path):
    svc, t = make_svc(tmp_path, FakeHealth(history(today_sleep=400)), FakeCal([ev("11:00", "Lunch")]))
    assert await svc.line("discord:main", at("07:00")) is None  # nothing notable
    t["now"] = 700  # past the 10-min cache
    assert await svc.line("discord:main", at("09:30")) == "[context: next_event Lunch 11:00 (in 1h30)]"
    t["now"] = 1400
    assert await svc.line("discord:main", at("09:45")) is None  # same event, at most one injection


async def test_late_reply_besides_daily_injection_and_deduped(tmp_path):
    svc, _ = make_svc(tmp_path, FakeHealth(history(today_sleep=300)))
    first = await svc.line("discord:main", at("01:30"))
    assert first == "[context: late_reply 01:30 · short_night 5h00 (avg 7h00)]"
    assert await svc.line("discord:main", at("02:30")) is None  # late_reply already given tonight


async def test_late_reply_after_morning_injection(tmp_path):
    svc, _ = make_svc(tmp_path)
    assert await svc.line("discord:main", at("00:30")) is None  # first message, nothing notable
    assert await svc.line("discord:main", at("01:15")) == "[context: late_reply 01:15]"


async def test_facts_already_given_in_another_chat_are_not_repeated(tmp_path):
    svc, _ = make_svc(tmp_path, FakeHealth(history(today_sleep=300)))
    assert await svc.line("discord:main", at("08:00"))
    assert await svc.line("discord:dm1", at("08:05"), is_dm=True) is None


async def test_rhr_up_once_per_episode(tmp_path):
    svc, _ = make_svc(tmp_path, FakeHealth(history(rhr_recent=60, rhr_before=52)))
    assert "rhr_up" in await svc.line("discord:main", at("08:00"))
    nxt = TODAY + timedelta(days=1)
    svc.health.data = [
        DaySummary(date=d.date, resting_hr=d.resting_hr)
        for d in history(rhr_recent=60, rhr_before=52)
        if d.date != (TODAY - timedelta(days=7)).isoformat()
    ]
    svc._cache.clear()
    assert await svc.line("discord:main", at("08:00", nxt)) is None  # same episode, new day
    assert svc.kv.get("context:rhr_episode") == "1"


async def test_mutes_suppress_topics(tmp_path):
    cal = FakeCal([ev("09:30"), ev("10:00"), ev("11:00"), ev("12:00")])
    svc, _ = make_svc(tmp_path, FakeHealth(history(today_sleep=300)), cal)
    assert context_mute(svc, {"topic": "health", "days": 3}, at("07:00")).startswith("Muted health")
    line = await svc.line("discord:main", at("07:00"))
    assert line == "[context: busy_day 4 appts, first 09:30]"
    assert svc.muted("health", TODAY + timedelta(days=2)) and not svc.muted(
        "health", TODAY + timedelta(days=3)
    )
    context_mute(svc, {"topic": "all", "days": 1}, at("07:00"))
    assert await svc.line("discord:dm", at("01:30", TODAY), is_dm=True) is None
    assert context_mute(svc, {"topic": "all", "days": 0}, at("07:00")) == "Unmuted all."
    assert "bogus" in context_mute(svc, {"topic": "bogus", "days": 1})


async def test_private_only(tmp_path):
    svc, _ = make_svc(tmp_path)
    assert await svc.line("discord:public", at("02:00")) is None
    assert await svc.line("discord:dm", at("02:00"), is_dm=True) == "[context: late_reply 02:00]"
    svc2, _ = make_svc(tmp_path / "b", private_only=False)
    assert await svc2.line("discord:public", at("02:00")) == "[context: late_reply 02:00]"


async def test_disabled_and_toggle(tmp_path):
    svc, _ = make_svc(tmp_path, enabled=False)
    assert await svc.line("discord:main", at("02:00")) is None
    svc.set_enabled(True)
    assert svc.enabled and await svc.line("discord:main", at("02:00"))
    assert "on" in svc.status(at("02:00"))


async def test_failures_never_raise_and_retry_first_message(tmp_path):
    health = FakeHealth(fail=True)
    svc, t = make_svc(tmp_path, health, FakeCal([ev("09:00", "Standup")]))
    assert await svc.line("discord:main", at("08:00")) == "[context: next_event Standup 09:00 (in 1h00)]"
    svc2, t2 = make_svc(tmp_path / "b", FakeHealth(fail=True), FakeCal(fail=True))
    assert await svc2.line("discord:main", at("08:00")) is None
    assert await svc2.line("discord:main", at("08:01")) is None
    assert svc2.health.calls == 1  # failure cached too: no repeated slow lookups
    t2["now"] = 901
    svc2.health.fail = False
    svc2.health.data = history(today_sleep=300)
    assert (await svc2.line("discord:main", at("08:20"))).startswith("[context: short_night")  # still "first"


async def test_broken_kv_never_breaks(tmp_path):
    class BadKv:
        def get(self, k):
            raise RuntimeError("db locked")

    svc = ContextService(BadKv())
    assert await svc.line("discord:x", at("02:00"), is_dm=True) is None


async def test_lookups_are_cached(tmp_path):
    health = FakeHealth(history(today_sleep=430))
    svc, t = make_svc(tmp_path, health, FakeCal([ev("13:00")]))
    await svc.line("discord:main", at("08:00"))
    await svc.line("discord:a", at("08:01"), is_dm=True)
    await svc.line("discord:b", at("08:02"), is_dm=True)
    assert health.calls == 1
    t["now"] = 901  # default TTL 15 min
    await svc.line("discord:c", at("08:12"), is_dm=True)
    assert health.calls == 2


# --- agent + router ----------------------------------------------------------------------------


class FakeClient:
    instances: list = []

    def __init__(self, options=None):
        self.options = options
        FakeClient.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def query(self, prompt):
        self.prompt = prompt

    async def receive_response(self):
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="sid",
            total_cost_usd=0.0,
            usage={},
            result="ok",
        )


class FakeProvider:
    def __init__(self, line="[context: short_night 5h10]", fail=False):
        self.value, self.fail, self.calls = line, fail, []

    async def line(self, key, now, *, is_dm=False):
        self.calls.append((key, is_dm))
        if self.fail:
            raise RuntimeError("boom")
        return self.value


async def test_agent_injects_into_user_message_and_keeps_prompt_frozen(tmp_path, monkeypatch):
    FakeClient.instances = []
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", FakeClient)
    provider = FakeProvider()
    agent = MasterAgent(
        AgentConfig(workspace=tmp_path / "ws"),
        SessionStore(tmp_path / "s.db"),
        [CONTEXT_PROMPT],
        context_provider=provider,
    )
    await agent.run("discord:1", "morning", user_turn=True, is_dm=True)
    first = FakeClient.instances[-1]
    assert first.prompt.endswith("] [context: short_night 5h10]\nmorning")
    assert "[context: short_night" not in first.options.system_prompt
    assert "context_mute" in first.options.system_prompt

    provider.value = "[context: late_reply 02:00]"
    await agent.run("discord:1", "again", user_turn=True)
    second = FakeClient.instances[-1]
    assert second.options.system_prompt == first.options.system_prompt
    assert "late_reply" in second.prompt

    await agent.run("discord:1", "Scheduled routine", user_turn=False)
    assert "[context" not in FakeClient.instances[-1].prompt
    assert provider.calls == [("discord:1", True), ("discord:1", False)]


async def test_agent_survives_failing_provider(tmp_path, monkeypatch):
    FakeClient.instances = []
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", FakeClient)
    agent = MasterAgent(
        AgentConfig(workspace=tmp_path / "ws"),
        SessionStore(tmp_path / "s.db"),
        context_provider=FakeProvider(fail=True),
    )
    reply = await agent.run("discord:1", "hi", user_turn=True)
    assert reply.text == "ok" and "[context" not in FakeClient.instances[-1].prompt


async def test_context_mute_tool_on_memory_server(tmp_path):
    from personal_claude_assistant.context.tools import create_context_tool

    svc, _ = make_svc(tmp_path)
    agent = MasterAgent(
        AgentConfig(workspace=tmp_path / "ws"),
        SessionStore(tmp_path / "s.db"),
        memory_tools=[create_context_tool(svc)],
    )
    assert "mcp__memory__context_mute" in agent._server_tools


class RecordingAgent(FakeAgent):
    def __init__(self):
        super().__init__()
        self.flags = []

    async def run(self, key, prompt, **kw):
        self.flags.append(kw)
        return await super().run(key, prompt)


def _msg(text, **kw):
    return IncomingMessage(channel="fake", chat_id="c1", user_id="1", text=text, message_id="m", **kw)


async def test_router_marks_user_turns_and_context_command(tmp_path):
    svc, _ = make_svc(tmp_path)
    agent, ch = RecordingAgent(), FakeChannel()
    router = Router(agent, {"fake": ch}, {"fake": {"1"}}, context=svc)
    await router.handle(_msg("hi", is_dm=True))
    await router.system_turn("fake", "c1", "task finished")
    assert agent.flags == [{"user_turn": True, "is_dm": True}, {"user_turn": False, "is_dm": False}]

    await router.handle(_msg("/context off"))
    assert ch.sent[-1].text == "Day context off." and not svc.enabled
    await router.handle(_msg("/context status"))
    assert "off" in ch.sent[-1].text
    await router.handle(_msg("/context on"))
    assert svc.enabled
    await router.handle(_msg("/context bogus"))
    assert ch.sent[-1].text.startswith("Usage")


async def test_remark_is_side_effect_free(tmp_path):
    cal = FakeCal([ev("08:30"), ev("10:00"), ev("13:00"), ev("15:00")])
    svc, _ = make_svc(tmp_path, FakeHealth(history(today_sleep=310, avg_sleep=425)), cal)
    remark = await svc.remark(at("07:00"))
    assert remark == "short_night 5h10 (avg 7h05) · busy_day 4 appts, first 08:30"
    # Jarvis still gets its own injection afterwards
    assert (await svc.line("discord:main", at("07:10"))).startswith("[context: short_night")
    svc.set_enabled(False)
    assert await svc.remark(at("07:20")) is None
