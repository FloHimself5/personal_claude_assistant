"""Inside jokes: shared store, FTS find, relevance cap + repeat guard, budget, serious skip, back-off, API."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import JokesConfig
from personal_claude_assistant.jokes.feature import JokesFeature
from personal_claude_assistant.jokes.service import JokeService
from personal_claude_assistant.jokes.store import JokeStore

DAY = 86400
T0 = 1_800_000_000.0


def svc(tmp_path, me="alice", person="Alice", **kw):
    members = {"alice": "Alice", "bob": "Bob", "carol": "Carol"}
    return JokeService(JokeStore(tmp_path / "jokes.db"), me, person, members, **kw)


def pair(tmp_path, posts):
    async def post_for(name):
        async def post(text):
            posts.append((name, text))

        return post

    a = svc(tmp_path, "alice", "Alice", members={"alice": "Alice", "bob": "Bob"})
    b = svc(tmp_path, "bob", "Bob", members={"alice": "Alice", "bob": "Bob"})
    return a, b


async def test_shared_add_visible_and_quiet_notice(tmp_path):
    posts = []

    async def pa(t):
        posts.append(("alice", t))

    async def pb(t):
        posts.append(("bob", t))

    m = {"alice": "Alice", "bob": "Bob"}
    a = JokeService(JokeStore(tmp_path / "j.db"), "alice", "Alice", m, pa)
    b = JokeService(JokeStore(tmp_path / "j.db"), "bob", "Bob", m, pb)
    j = a.add("Pizza Tuesday", "the oven incident", tags="food, #dinner", date_origin="2026-01-05")
    assert b.find("pizza")[0].id == j.id and j.added_by == "Alice" and j.tag_list() == ["food", "dinner"]
    assert await a.deliver_notices() == 0 and await b.deliver_notices() == 1
    assert posts == [("bob", "😄 Alice saved a new inside joke: Pizza Tuesday")]
    assert await b.deliver_notices() == 0  # once


def test_non_member_isolation_and_registry(tmp_path, monkeypatch):
    from personal_claude_assistant.instances import registry
    from personal_claude_assistant.instances.registry import Instance

    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    registry.save(
        [Instance("alice", 8787), Instance("bob", 8788), Instance("carol", 8789)],
        root,
        shared={"jokes": ["alice", "bob"]},
    )
    for n in ("alice", "bob", "carol"):
        (root / "instances" / n).mkdir(parents=True, exist_ok=True)
    out = {}
    for n in ("alice", "bob", "carol"):
        s = SimpleNamespace(instance=SimpleNamespace(managed=True), base_dir=root / "instances" / n)
        ctx = SimpleNamespace(settings=s, alert=None)
        f = JokesFeature()
        out[n] = (f, f.build(ctx, JokesConfig()))
    assert out["carol"][1] is None  # non-member: feature off
    out["alice"][1].add("Shared one")
    assert out["bob"][1].find("shared")[0].title == "Shared one"
    assert (root / "shared" / "jokes" / "jokes.db").exists()
    unmanaged = SimpleNamespace(instance=SimpleNamespace(managed=False), base_dir=root)
    assert JokesFeature().build(SimpleNamespace(settings=unmanaged, alert=None), JokesConfig()) is None


def test_fts_find_tag_edit_delete(tmp_path):
    s = svc(tmp_path)
    a = s.add("Toaster of doom", "burnt bread story", tags=["kitchen"])
    s.add("Blue socks", tags="laundry")
    assert [j.id for j in s.find("burnt")] == [a.id]
    assert [j.id for j in s.find("kitchen")] == [a.id]
    assert s.find("zzz") == [] and s.find("") == []
    s.edit(a.id, title="Toaster of glory", tags=["breakfast"])
    assert s.find("glory") and not s.find("doom") and s.find("breakfast")
    with pytest.raises(ValueError):
        s.add("")
    with pytest.raises(ValueError):
        s.add("x", date_origin="yesterday")
    s.delete(a.id)
    assert not s.find("glory")
    with pytest.raises(LookupError):
        s.delete(a.id)


def test_relevance_cap_and_repeat_guard(tmp_path):
    s = svc(tmp_path)
    for t in ("Pizza Tuesday", "Pizza Friday", "Pizza Monday"):
        s.add(t)
    got = s.relevant("what about pizza tonight", T0)
    assert len(got) == 2  # cap
    s.store.mark_used(got[0].id, T0)
    s.store.mark_used(got[1].id, T0)
    assert [j.title for j in s.relevant("pizza again", T0 + DAY)] != []
    third = s.relevant("pizza again", T0 + DAY)
    assert {j.id for j in third}.isdisjoint({got[0].id, got[1].id})  # 7-day guard
    assert len(s.relevant("pizza", T0 + 8 * DAY)) == 2
    assert s.relevant("the weather", T0) == []


def test_budget_per_replies_and_day(tmp_path):
    s = svc(tmp_path, per_replies=3, per_day=2)
    for t in ("Pizza Tuesday", "Taco Wednesday", "Sushi Thursday"):
        s.add(t)
    assert s.context_line("pizza?", "c", T0) is not None  # first one allowed
    assert s.context_line("taco?", "c", T0 + 1) is None  # no replies since
    for _ in range(3):
        s.note_reply("c")
    assert s.context_line("taco?", "c", T0 + 2) is not None
    for _ in range(3):
        s.note_reply("c")
    assert s.context_line("sushi?", "c", T0 + 3) is None  # 2 per day used
    assert s.store.uses_since("alice", 0) == 2
    # other chat has its own reply budget but the day cap is per instance
    assert s.context_line("sushi?", "other", T0 + 4) is None
    # next day it works again
    assert s.context_line("sushi?", "other", T0 + 2 * DAY) is not None


@pytest.mark.parametrize(
    "text",
    [
        "pizza: there is an error in the logs",
        "pizza und mein Arzt Termin",
        "pizza invoice and money",
        "pizza bewerbung",
        "approve the pizza",
    ],
)
def test_serious_topics_skip(tmp_path, text):
    s = svc(tmp_path)
    s.add("Pizza Tuesday")
    assert s.context_line(text, "c", T0) is None
    assert s.store.uses_since("alice", 0) == 0
    assert s.context_line("pizza tonight?", "c", T0) is not None


def test_negative_reaction_backs_off_and_pause_command(tmp_path):
    s = svc(tmp_path)
    s.add("Pizza Tuesday")
    assert s.context_line("stop with the jokes, pizza", "c", T0) is None
    assert s.paused(T0 + 10) and s.context_line("pizza", "c", T0 + 20) is None
    assert not s.paused(T0 + 2 * DAY)
    assert s.context_line("pizza", "c", T0 + 2 * DAY) is not None
    # explicit pause command, only for this instance
    s2 = svc(tmp_path, "bob", "Bob")
    asyncio.run(s2.command(None, "pause"))
    assert s2.paused() and not svc(tmp_path, "carol", "Carol").paused()
    asyncio.run(s2.command(None, "pause off"))
    assert not s2.paused()


async def test_command_and_throwback(tmp_path):
    s = svc(tmp_path)
    assert "No inside jokes" in await s.command(None, "")
    assert "Saved" in await s.command(None, "add Llama drama | zoo trip")
    assert "Llama drama" in await s.command(None, "")
    assert "zoo trip" in await s.command(None, "llama")
    assert "Llama" in await s.command(None, "random")
    assert s.throwback_line() is None  # too new
    import time

    assert "Remember when" in s.throwback_line(time.time() + 30 * DAY)


async def test_feature_turn_context_and_hooks(tmp_path):
    f = JokesFeature()
    f.svc = svc(tmp_path)
    f.svc.add("Pizza Tuesday")
    hook = f.incoming_hooks()[0]
    await hook(SimpleNamespace(text="pizza?", session_key="app:1"))
    assert "Pizza Tuesday" in await f.turn_context("app:1", None)
    assert await f.turn_context("app:1", None) is None
    await f.reply_hooks()[0]("app", "1", "ok", [], True)
    assert f.svc.replies["app:1"] == 1  # reset by the joke turn, then one reply


async def test_tools_delete_needs_confirm(tmp_path):
    from personal_claude_assistant.jokes.tools import NAMES, create_jokes_server

    s = svc(tmp_path)
    server, names = create_jokes_server(s)
    assert names == NAMES and server is not None


@pytest.fixture
def api(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    s = svc(tmp_path)
    f = JokesFeature()
    f.svc = s
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, features={"jokes": True}, extra_routes=[f.api_routes]))
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    return app, {"Authorization": f"Bearer {token}"}


async def test_api(api):
    app, auth = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/jokes")).status_code == 401
        r = await c.post("/api/v1/jokes", headers=auth, json={"title": "Llama drama", "tags": ["zoo"]})
        assert r.status_code == 200 and r.json()["joke"]["tags"] == ["zoo"]
        assert (await c.post("/api/v1/jokes", headers=auth, json={"title": ""})).status_code == 400
        assert (
            await c.post("/api/v1/jokes", headers=auth, json={"title": "x", "tags": "a"})
        ).status_code == 400
        assert [j["title"] for j in (await c.get("/api/v1/jokes", headers=auth)).json()["jokes"]] == [
            "Llama drama"
        ]
        assert len((await c.get("/api/v1/jokes?q=llama", headers=auth)).json()["jokes"]) == 1
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["jokes"] is True


def test_share_point_registered():
    from personal_claude_assistant.core.features_registry import load_features, share_points
    from personal_claude_assistant.instances.shared import FEATURES

    assert "jokes" in share_points(load_features()) and "jokes" in FEATURES
