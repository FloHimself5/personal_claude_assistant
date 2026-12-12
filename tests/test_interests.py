"""Interests: store, chat capture + confirm card, scorer + dedupe, the "For you" collector, the football
source (seed, fold, /football alias), the poller's backoff and the app API."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from fakes import FakeChannel
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import FootballTeamConfig, InterestsConfig, Settings
from personal_claude_assistant.core.actions import ActionRegistry, set_registry
from personal_claude_assistant.core.feature import ChatRef, FeatureContext
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.interests.capture import parse
from personal_claude_assistant.interests.commands import interests_command
from personal_claude_assistant.interests.feature import InterestsFeature
from personal_claude_assistant.interests.model import Event, guess_kind, split_hint
from personal_claude_assistant.interests.score import freshness, score
from personal_claude_assistant.interests.service import InterestsService
from personal_claude_assistant.interests.sources.base import Poller
from personal_claude_assistant.interests.sources.football import FootballSource
from personal_claude_assistant.interests.store import InterestsStore

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 10, 8, 0, tzinfo=BERLIN)


@pytest.fixture(autouse=True)
def fresh_registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeSource:
    name = "fake"
    kinds = ("artist", "show", "hobby")
    interval = 3600.0

    def __init__(self, events=None, fail: bool = False) -> None:
        self.events = events or {}
        self.fail = fail
        self.calls = 0

    async def poll(self, interest, now):
        self.calls += 1
        if self.fail:
            raise httpx.ConnectError("down")
        return [
            Event(interest.id, t, f"{interest.name}: {title}", ts, ext, self.name)
            for t, title, ts, ext in self.events.get(interest.name, [])
        ]


def make(tmp_path, sources=None, clock=None, **cfg):
    chan = FakeChannel("fake")
    svc = InterestsService(
        InterestsStore(tmp_path / "interests.db"),
        InterestsConfig(**cfg),
        sources=sources or [],
        channels={"fake": chan},
        tz=BERLIN,
        clock=clock or Clock(NOW),
    )
    return svc, chan


def msg(text: str) -> IncomingMessage:
    return IncomingMessage(channel="fake", chat_id="c1", user_id="u", text=text, message_id="m")


# -- store -------------------------------------------------------------------------------------------
def test_store_crud_mute_forget_tombstone(tmp_path):
    svc, _ = make(tmp_path)
    a = svc.add("The Examples", "artist", 3, spoiler=False)
    assert a.watch_for == ["releases", "tours"] and a.origin == "said" and a.status == "active"
    again = svc.add("the examples", "artist", 2)  # same name: updated, no duplicate
    assert again.id == a.id and again.strength == 2 and len(svc.store.all()) == 1
    svc.store.put_events([Event(a.id, "release", "new single", NOW.timestamp(), "x1")])
    m = svc.mute(a.id, 3)
    assert m.status == "muted" and m.muted_until == "2026-12-12"
    assert svc.active() == []
    svc.clock.now = NOW + timedelta(days=3)  # mute expired
    assert [i.id for i in svc.active()] == [a.id]
    assert svc.forget(a.id).name == "The Examples"
    assert svc.store.all() == [] and svc.store.events() == []
    assert svc.store.was_forgotten("THE EXAMPLES")
    svc.add("The Examples", "artist")
    assert not svc.store.was_forgotten("the examples")


def test_store_find_by_part_and_update_validation(tmp_path):
    svc, _ = make(tmp_path)
    svc.add("Example FC", "team", 3)
    svc.add("Other Band", "artist")
    assert svc.resolve("example").name == "Example FC"
    assert svc.resolve("1").name == "Example FC"
    with pytest.raises(ValueError):
        svc.store.update(1, created=0)
    assert svc.store.update(1, strength=9).strength == 3


# -- capture -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "action", "name", "kind", "strength"),
    [
        ("I like The Examples", "add", "The Examples", None, 2),
        ("ich mag Example FC", "add", "Example FC", None, 2),
        ("I'm a big fan of Example FC!", "add", "Example FC", None, 3),
        ("follow Sample Show (series)", "add", "Sample Show", "show", 2),
        ("I love Bouldering", "add", "Bouldering", None, 3),
        ("ich bin ein großer Fan von Example FC", "add", "Example FC", None, 3),
        ("forget Example FC as interest", "forget", "Example FC", None, 2),
        ("vergiss The Examples als Interesse", "forget", "The Examples", None, 2),
        ("unfollow The Examples", "forget", "The Examples", None, 2),
    ],
)
def test_parse_phrases(text, action, name, kind, strength):
    cap = parse(text)
    assert cap is not None
    assert (cap.action, cap.name, cap.kind, cap.strength) == (action, name, kind, strength)


@pytest.mark.parametrize(
    "text",
    [
        "I like that",
        "I love you",
        "I like it, can you find more?",
        "do you follow me?",
        "follow up on the invoice",
        "I like to cook pasta with garlic and lots of cheese tonight",
        "what's the weather",
        "",
    ],
)
def test_parse_ignores(text):
    assert parse(text) is None


def test_kind_guess():
    assert guess_kind("Example FC") == "team"
    assert guess_kind("Bitcoin") == "stock"
    assert guess_kind("Python") == "tech"
    assert guess_kind("hiking") == "hobby"
    assert guess_kind("Some Club", known_teams=["some club"]) == "team"
    assert split_hint("Sample as a band") == ("Sample", "artist")


async def test_capture_posts_one_card_and_saves_only_on_add(tmp_path):
    svc, chan = make(tmp_path)
    feat = InterestsFeature()
    feat.svc = svc
    [intercept] = feat.intercepts()
    assert await intercept(msg("what time is it")) is None
    assert await intercept(msg("I'm a fan of The Examples")) == ""
    assert svc.store.all() == []  # nothing saved before the tap
    text, buttons, card, _ = chan.actions[0]
    assert "The Examples" in text and buttons[0] == "Add" and "Not now" in buttons
    assert any(b.startswith("Kind: ") for b in buttons) and any(b.startswith("Strength: ") for b in buttons)
    await chan.on_action("Add")
    [it] = svc.store.all()
    assert (it.name, it.kind, it.strength, it.origin) == ("The Examples", "artist", 2, "said")
    assert "Following The Examples" in chan.sent[-1].text
    assert await intercept(msg("I like The Examples")) is None  # already followed: normal turn


async def test_card_edit_kind_and_strength_then_not_now(tmp_path):
    svc, chan = make(tmp_path)
    await svc.propose(chan, "c1", svc.draft("Sample Show", "show", 2))
    strength = next(b for b in chan.actions[0][1] if b.startswith("Strength"))
    assert strength == "Strength: big fan"
    await chan.on_action(strength)  # durable handler (no live callback): the card comes back changed
    text, buttons, card, _ = chan.actions[1]
    assert "big fan" in card.subtitle
    await chan.on_action("Not now")
    assert svc.store.all() == []


async def test_forget_phrase_asks_then_forgets(tmp_path):
    svc, chan = make(tmp_path)
    svc.add("The Examples", "artist")
    [intercept] = InterestsFeature.intercepts(SimpleNamespace(svc=svc, cfg=InterestsConfig()))
    assert await intercept(msg("forget Nothing Known as interest")) is None
    assert await intercept(msg("forget The Examples as interest")) == ""
    assert len(svc.store.all()) == 1
    await chan.on_action("Forget")
    assert svc.store.all() == [] and "Forgot The Examples" in chan.sent[-1].text


async def test_interests_command(tmp_path):
    svc, chan = make(tmp_path)
    cmd = interests_command(svc)
    assert "No interests yet" in await cmd(msg("/interests"), "")
    assert await cmd(msg("/interests add"), "add Sample Show (show)") == ""
    await chan.on_action("Add")
    out = await cmd(msg("/interests"), "")
    assert "Sample Show — show / series, fan" in out
    assert "Muted Sample Show until 2026-12-14" in await cmd(msg("x"), "mute sample show 5")
    assert "back in For you" in await cmd(msg("x"), "unmute sample show")
    assert "Spoiler guard for Sample Show: on" in await cmd(msg("x"), "spoiler sample show on")
    assert "score = strength" in await cmd(msg("x"), "why sample show")
    assert "Forgot Sample Show" in await cmd(msg("x"), "forget sample show")
    assert "No interest called" in await cmd(msg("x"), "forget sample show")


async def test_tool_posts_card(tmp_path):
    from personal_claude_assistant.interests.tools import create_interests_server

    svc, chan = make(tmp_path)
    server, names = create_interests_server(svc, ChatRef("fake", "c1", "fake:c1"))
    assert server is not None and "mcp__interests__interest_add" in names


# -- scoring + dedupe --------------------------------------------------------------------------------
def test_score_formula_and_freshness():
    now = NOW.timestamp()
    assert freshness(now, now) == 1.0
    assert freshness(now - 86400, now) == pytest.approx(0.5)
    assert freshness(now + 20 * 3600, now) == 1.0  # upcoming within 36 h
    assert freshness(now + 60 * 3600, now) == pytest.approx(0.5)
    it = SimpleNamespace(strength=3)
    s = score(it, Event(1, "result", "x", now - 86400, "a"), now)
    assert s.value == pytest.approx(3 * 0.6 * 0.5) and s.weight == 0.6
    near = Event(1, "show_near", "x", now, "b", payload={"nearness": 0.6})
    assert score(SimpleNamespace(strength=1), near, now).value == pytest.approx(0.54)


async def test_for_you_max3_ranked_one_per_interest_and_deduped(tmp_path):
    t = NOW.timestamp()
    src = FakeSource(
        {
            "Band A": [("release", "new album", t - 3600, "a1"), ("news", "interview", t - 3600, "a2")],
            "Show B": [("episode", "episode tonight", t + 12 * 3600, "b1")],
            "Hobby C": [("news", "club meetup", t - 3600, "c1")],
            "Band D": [("release", "new single", t - 30 * 3600, "d1")],
            "Casual E": [("news", "old story", t - 72 * 3600, "e1")],
        }
    )
    clock = Clock(NOW)
    svc, _ = make(tmp_path, [src], clock)
    svc.add("Band A", "artist", 3)
    svc.add("Show B", "show", 2)
    svc.add("Hobby C", "hobby", 2)
    svc.add("Band D", "artist", 2)
    svc.add("Casual E", "hobby", 1)
    assert await svc.poll() == 6
    assert await svc.poll() == 0 and src.calls == 5  # not due again yet
    picks = svc.for_you()
    assert [p.interest.name for p in picks] == ["Band A", "Show B", "Hobby C"]  # max 3, best first
    assert picks[0].event.type == "release"  # one per interest: its best event
    assert "artist · Band A: new album" == picks[0].line()
    assert [p.interest.name for p in svc.for_you()] == ["Band A", "Show B", "Hobby C"]  # same day: again
    clock.now = NOW + timedelta(days=1)
    names = [p.interest.name for p in svc.for_you()]
    assert "Show B" not in names and "Hobby C" not in names  # shown yesterday: deduped
    assert names == ["Band A"]  # its second (unshown) event; Band D's day-old single fell below 0.5


async def test_spoiler_hides_result(tmp_path):
    svc, _ = make(tmp_path)
    it = svc.add("Example FC", "team", 3, spoiler=True)
    svc.store.put_events(
        [
            Event(
                it.id,
                "result",
                "Example FC won 2–1",
                NOW.timestamp(),
                "r1",
                payload={"spoiler_title": "hidden"},
            )
        ]
    )
    assert svc.for_you()[0].line() == "team · hidden"


async def test_spoiler_guard_everywhere(tmp_path):
    svc, _ = make(tmp_path)
    it = svc.add("Example FC", "team", 3, spoiler=True)
    other = svc.add("Other FC", "team", 3)
    ev = [(it, "r1"), (other, "r2")]
    svc.store.put_events([Event(i.id, "result", f"{i.name} won 2–1", NOW.timestamp(), k) for i, k in ev])
    # brief line + for-you API item + My day item hide the score and carry the reveal text
    assert "2–1" not in svc.for_you()[0].line() + svc.for_you()[1].line().replace("Other FC won 2–1", "")
    items = {d["interest"]: d for d in (p.as_dict() for p in svc.ranked())}
    assert items["Example FC"]["spoiler"] is True
    assert items["Example FC"]["full_title"] == "Example FC won 2–1"
    assert "2–1" not in items["Example FC"]["title"] and "Result available" in items["Example FC"]["title"]
    assert items["Other FC"]["spoiler"] is False and "full_title" not in items["Other FC"]
    day = {d["interest_id"]: d for d in svc.today_items(NOW)}
    assert "2–1" not in day[it.id]["title"] and day[it.id]["spoiler"] is True
    assert day[other.id]["spoiler"] is False
    # "why" and its text never leak it either
    w = svc.why(it.id)
    assert all("2–1" not in e["title"] and e["spoiler"] for e in w["events"])
    assert "2–1" not in svc.why_text("Example FC")
    # switching the guard off shows it again
    svc.store.update(it.id, spoiler=False)
    assert "2–1" in svc.for_you(mark=False)[0].line() + svc.for_you(mark=False)[-1].line()


async def test_collector_and_today_items(tmp_path):
    t = NOW.timestamp()
    src = FakeSource({"Show B": [("episode", "episode tonight", t + 12 * 3600, "b1")]})
    svc, _ = make(tmp_path, [src])
    svc.add("Show B", "show", 3)
    feat = InterestsFeature()
    feat.svc = svc
    fn = feat.collectors()["for_you"]
    from personal_claude_assistant.routines.collectors import KINDS

    assert "for_you" in KINDS["briefing"]
    assert await fn(SimpleNamespace(), "evening") is None
    assert await fn(SimpleNamespace(), "briefing") == ["show · Show B: episode tonight"]
    [item] = feat.today_items(NOW)
    assert item["kind"] == "interest" and item["title"].endswith("episode tonight")
    assert feat.today_items(NOW + timedelta(days=2)) == []


async def test_poller_backoff():
    clock = [1000.0]
    bad, good = FakeSource(fail=True), FakeSource({"X": [("news", "n", 0, "1")]})
    good.name = "good"
    p = Poller([bad, good], clock=lambda: clock[0])
    it = SimpleNamespace(id=1, name="X", kind="artist")
    out = await p.run([it], NOW)
    assert len(out) == 1 and p.state["fake"].failures == 1
    assert p.state["fake"].next_due == 1000 + 7200  # interval x 2
    clock[0] += 3600
    assert [s.name for s in p.due()] == ["good"]
    clock[0] += 3600
    await p.run([it], NOW)
    assert p.state["fake"].failures == 2 and p.state["fake"].next_due == clock[0] + 4 * 3600


# -- football ----------------------------------------------------------------------------------------
def team(tid, name, short):
    return {"teamId": tid, "teamName": name, "shortName": short}


EX, OT, X = team(7, "Example FC", "Example"), team(9, "Other United", "Other"), team(3, "Third SC", "Third")


def match(home, away, utc, finished, score=None):
    res = [{"resultOrderID": 2, "pointsTeam1": score[0], "pointsTeam2": score[1]}] if score else []
    return {
        "matchDateTimeUTC": utc, "leagueName": "Liga Example 2026/2027", "team1": home, "team2": away,
        "matchIsFinished": finished, "matchResults": res,
    }  # fmt: skip


def openliga(table=None, fail=False):
    state = {"table": table or [9, 7, 3], "calls": []}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        state["calls"].append(path)
        if fail:
            return httpx.Response(500)
        if path.startswith("/getavailableteams/lg1/"):
            return httpx.Response(200, json=[EX, OT, X])
        if path.startswith("/getavailableteams/"):
            return httpx.Response(200, json=[])
        if path == "/getmatchdata/lg1/2026/Example FC":
            return httpx.Response(
                200,
                json=[
                    match(OT, EX, "2026-12-09T19:00:00Z", True, (1, 3)),
                    match(EX, X, "2026-12-10T19:30:00Z", False),
                ],
            )
        if path == "/getbltable/lg1/2026":
            return httpx.Response(200, json=[{"teamInfoId": t} for t in state["table"]])
        return httpx.Response(404)

    return httpx.MockTransport(handler), state


async def test_football_source_events_and_table_change(tmp_path):
    svc, _ = make(tmp_path)
    it = svc.add("Example FC", "team", 3, source_ids={"openligadb": {"leagues": ["lg1"]}})
    tr, state = openliga()
    src = FootballSource(svc.store, tr, BERLIN)
    events = await src.poll(it, NOW)
    assert [e.type for e in events] == ["result", "match_today"]  # first poll only records the table
    assert events[0].title == "Example FC won 3–1 at Other (Liga Example)"
    assert events[1].title == "Example FC play today 20:30 vs Third (Liga Example)"
    state["table"] = [7, 9, 3]
    events = await src.poll(it, NOW + timedelta(hours=1))
    assert events[-1].type == "table" and events[-1].title == "Example FC up to 1st in the table (was 2nd)"
    again = await src.poll(it, NOW + timedelta(hours=2))
    assert again[-1].key == events[-1].key  # same change, same key (deduped once shown)
    assert (await src.poll(it, NOW + timedelta(days=4)))[-1].type != "table"  # older than 3 days


async def test_football_source_error_raises_for_backoff(tmp_path):
    svc, _ = make(tmp_path)
    it = svc.add("Example FC", "team", 3, source_ids={"openligadb": {"leagues": ["lg1"]}})
    tr, _ = openliga(fail=True)
    with pytest.raises(httpx.HTTPStatusError):
        await FootballSource(svc.store, tr, BERLIN).poll(it, NOW)


def ctx_for(tmp_path, teams):
    s = Settings()
    s.routines.football = teams
    return FeatureContext(settings=s, channels={"fake": FakeChannel()}, data_dir=tmp_path, tz=BERLIN)


async def test_seed_from_football_config_once_and_fold(tmp_path):
    teams = [FootballTeamConfig(team="Example FC", leagues=["lg1"])]
    feat = InterestsFeature()
    svc = feat.build(ctx_for(tmp_path, teams), InterestsConfig())
    [it] = svc.store.all()
    assert (it.name, it.kind, it.strength, it.origin) == ("Example FC", "team", 3, "imported")
    assert it.source_ids == {"openligadb": {"leagues": ["lg1"]}}
    assert "football" not in feat.commands()  # the router's /football (from the config) stays
    assert svc.folds_football()
    svc.forget(it.id)
    await feat.close()
    feat2 = InterestsFeature()
    svc2 = feat2.build(ctx_for(tmp_path, teams), InterestsConfig())
    assert svc2.store.all() == []  # seeded once: a forgotten club does not come back

    # the routines football collector steps aside while a team interest exists
    from personal_claude_assistant.routines import collectors

    svc2.add("Example FC", "team", 3)
    ctx = SimpleNamespace(cfg=SimpleNamespace(football=teams), extra={"interests": svc2})
    assert await collectors.football(ctx, "briefing") is None
    await feat2.close()


async def test_football_alias_command_without_config(tmp_path, monkeypatch):
    feat = InterestsFeature()
    svc = feat.build(ctx_for(tmp_path, []), InterestsConfig())
    svc.clock = Clock(NOW)
    cmd = feat.commands()["football"]
    assert "No club followed" in await cmd(msg("/football"), "")
    svc.add("Example FC", "team", 3, source_ids={"openligadb": {"leagues": ["lg1"]}})
    tr, _ = openliga()
    from personal_claude_assistant.interests import commands

    cmd = commands.football_command(svc, svc.store, tr)
    out = await cmd(msg("/football"), "")
    assert out.startswith("Example FC: W 3–1 at Other") and "**TODAY** 20:30 vs Third" in out
    await feat.close()


# -- app API -----------------------------------------------------------------------------------------
@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    yield ch, devices
    log.close()
    devices.close()


async def test_api(parts, tmp_path):
    ch, devices = parts
    svc, _ = make(tmp_path)
    feat = InterestsFeature()
    feat.svc = svc
    app = FastAPI()
    app.include_router(
        app_api_router(ch, devices, features={"interests": True}, extra_routes=[feat.api_routes])
    )
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/interests")).status_code == 401
        assert (await c.post("/api/v1/interests", headers=auth, json={"name": " "})).status_code == 400
        bad = {"name": "X", "kind": "nope"}
        assert (await c.post("/api/v1/interests", headers=auth, json=bad)).status_code == 400
        r = await c.post("/api/v1/interests", headers=auth, json={"name": "Sample Show", "kind": "show"})
        it = r.json()["interest"]
        assert it["origin"] == "app" and it["strength"] == 2 and it["watch_for"] == ["episodes", "seasons"]
        iid = it["id"]
        body = {"strength": 3, "spoiler": True, "watch_for": ["episodes"]}
        r = await c.patch(f"/api/v1/interests/{iid}", headers=auth, json=body)
        assert r.json()["interest"]["strength"] == 3 and r.json()["interest"]["spoiler"] is True
        assert (
            await c.patch(f"/api/v1/interests/{iid}", headers=auth, json={"strength": 5})
        ).status_code == 400
        r = await c.post(f"/api/v1/interests/{iid}/mute", headers=auth, json={"days": 7})
        assert r.json()["interest"]["status"] == "muted"
        r = await c.patch(f"/api/v1/interests/{iid}", headers=auth, json={"status": "active"})
        assert r.json()["interest"]["status"] == "active"
        svc.store.put_events([Event(iid, "episode", "Sample Show: episode tonight", NOW.timestamp(), "e1")])
        listing = (await c.get("/api/v1/interests", headers=auth)).json()
        assert (
            len(listing["interests"]) == 1 and {"key": "show", "label": "show / series"} in listing["kinds"]
        )
        fy = (await c.get("/api/v1/interests/for-you", headers=auth)).json()["items"]
        assert fy[0]["score"] == pytest.approx(2.4) and fy[0]["interest"] == "Sample Show"
        why = (await c.get(f"/api/v1/interests/{iid}/why", headers=auth)).json()
        assert why["events"][0]["passes"] is True and "score = strength" in why["rule"]
        assert (await c.get("/api/v1/interests/99/why", headers=auth)).status_code == 404
        assert (await c.delete(f"/api/v1/interests/{iid}", headers=auth)).json()["ok"] is True
        assert (await c.delete(f"/api/v1/interests/{iid}", headers=auth)).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["interests"] is True


def test_naive_utc_clock_is_fine(tmp_path):
    svc, _ = make(tmp_path, clock=Clock(datetime(2026, 12, 10, 7, 0, tzinfo=UTC)))
    assert svc.today().isoformat() == "2026-12-10"


def test_brief_sections_show_for_you_and_template():
    from personal_claude_assistant.routines.brief import build_sections
    from personal_claude_assistant.routines.compose import render_template

    facts = {"for_you": ["team · Example FC won 2–1"]}
    sec = next(s for s in build_sections(facts) if s.key == "for_you")
    assert sec.heading == "For you" and sec.lines == ["team · Example FC won 2–1"] and sec.notable
    assert "**For you**" in render_template("briefing", facts, NOW.replace(tzinfo=None))


async def test_api_offline_replay_and_dismiss(parts, tmp_path):
    ch, devices = parts
    svc, _ = make(tmp_path)
    feat = InterestsFeature()
    feat.svc = svc
    app = FastAPI()
    app.include_router(
        app_api_router(ch, devices, features={"interests": True}, extra_routes=[feat.api_routes])
    )
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/interests", headers=auth, json={"name": "Sample Show", "kind": "show"})
        iid = r.json()["interest"]["id"]
        svc.store.put_events([Event(iid, "episode", "Sample Show: episode tonight", NOW.timestamp(), "e1")])
        # the same queued write twice, with a newer edit in between: the replay must not undo it
        up = {"strength": 3, "client_id": "c1"}
        assert (await c.patch(f"/api/v1/interests/{iid}", headers=auth, json=up)).json()["ok"]
        await c.patch(f"/api/v1/interests/{iid}", headers=auth, json={"strength": 1, "client_id": "c2"})
        r = await c.patch(f"/api/v1/interests/{iid}", headers=auth, json=up)
        assert r.json()["interest"]["strength"] == 1
        # dismiss: idempotent, gone from For you
        assert len((await c.get("/api/v1/interests/for-you", headers=auth)).json()["items"]) == 1
        d = {"interest_id": iid, "title": "Sample Show: episode tonight", "client_id": "d1"}
        assert (await c.post("/api/v1/interests/for-you/dismiss", headers=auth, json=d)).json()[
            "dismissed"
        ] == 1
        assert (await c.post("/api/v1/interests/for-you/dismiss", headers=auth, json=d)).json()[
            "dismissed"
        ] == 0
        assert (await c.get("/api/v1/interests/for-you", headers=auth)).json()["items"] == []
        # add with a client_id: a replay adds nothing; forget with a client_id: a replay is ok
        n0 = len((await c.get("/api/v1/interests", headers=auth)).json()["interests"])
        a = {"name": "Other Show", "kind": "show", "client_id": "a1"}
        await c.post("/api/v1/interests", headers=auth, json=a)
        assert (await c.post("/api/v1/interests", headers=auth, json=a)).json()["duplicate"]
        lst = (await c.get("/api/v1/interests", headers=auth)).json()["interests"]
        assert len(lst) == n0 + 1
        oid = next(i["id"] for i in lst if i["name"] == "Other Show")
        assert (await c.delete(f"/api/v1/interests/{oid}?client_id=f1", headers=auth)).json()["ok"]
        assert (await c.delete(f"/api/v1/interests/{oid}?client_id=f1", headers=auth)).json()["ok"]
        bad = {"interest_id": "x"}
        assert (await c.post("/api/v1/interests/for-you/dismiss", headers=auth, json=bad)).status_code == 400
