"""Ideas inbox: file format, lock, list/search, commands, tools, fast path, API, admin card."""

import os
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.admin_console.ideas import collect
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.ideas.commands import idea_command, ideas_command
from personal_claude_assistant.ideas.feature import IdeasFeature
from personal_claude_assistant.ideas.service import IdeasService
from personal_claude_assistant.ideas.store import HEADER, IdeasStore, parse_line
from personal_claude_assistant.ideas.tools import create_ideas_server
from personal_claude_assistant.util import filelock


def clock():
    return datetime(2026, 12, 11, 14, 3)


def make(tmp_path):
    ws = tmp_path / "workspace"
    return IdeasService(IdeasStore(ws, clock=clock)), ws


def msg(text, channel="discord"):
    return IncomingMessage(channel=channel, chat_id="c", user_id="u", text=text)


def test_append_and_format(tmp_path):
    svc, ws = make(tmp_path)
    svc.add("smart plugs for the lamps", "App")
    svc.add("  second\nidea  ", source="voice")
    body = (ws / "ideas.md").read_text()
    assert body.startswith(HEADER)
    lines = body.splitlines()
    assert lines[-2] == "- 2026-12-11 14:03 — smart plugs for the lamps (tags: app; from: chat)"
    assert lines[-1] == "- 2026-12-11 14:03 — second idea (tags: general; from: voice)"
    assert body.count("# Ideas inbox") == 1
    assert parse_line(lines[-2]).tags == ["app"]
    with pytest.raises(ValueError):
        svc.add("   ")


def test_appends_after_missing_newline(tmp_path):
    svc, ws = make(tmp_path)
    ws.mkdir()
    (ws / "ideas.md").write_text("# mine\n- 2026-01-01 10:00 — old (tags: app; from: chat)")
    svc.add("new")
    assert len(svc.store.all()) == 2


def test_lock_held_times_out(tmp_path, monkeypatch):
    svc, ws = make(tmp_path)
    svc.add("one")
    monkeypatch.setattr(filelock, "try_lock", lambda fd, shared=False: False)
    monkeypatch.setattr("personal_claude_assistant.ideas.store.try_lock", lambda fd, shared=False: False)
    with pytest.raises(TimeoutError):
        svc.store._lock(os.open(ws / "ideas.md", os.O_RDWR), wait=0.05)


def test_lock_real_contention(tmp_path):
    svc, ws = make(tmp_path)
    svc.add("one")
    fd = os.open(ws / "ideas.md", os.O_RDWR)
    assert filelock.try_lock(fd)
    fd2 = os.open(ws / "ideas.md", os.O_RDWR)
    try:
        with pytest.raises(TimeoutError):
            IdeasStore._lock(fd2, wait=0.05)
    finally:
        filelock.unlock(fd)
        os.close(fd)
        os.close(fd2)
    svc.add("two")  # free again
    assert svc.store.count() == 2


def test_list_and_search(tmp_path):
    svc, _ = make(tmp_path)
    for t, tag in [("smart plugs", "app"), ("recipe import", "kitchen"), ("dark widget", "app")]:
        svc.add(t, tag)
    assert svc.list_text(n=2).splitlines()[0].count("dark widget") == 1
    assert len(svc.list_text(n=2).splitlines()) == 2
    assert "recipe import" in svc.list_text("kitchen")
    assert "smart plugs" not in svc.list_text("kitchen")
    assert svc.list_text("zebra") == "Nothing found."
    empty = IdeasService(IdeasStore(tmp_path / "none"))
    assert "No ideas" in empty.list_text()


async def test_commands(tmp_path):
    svc, ws = make(tmp_path)
    assert "Usage" in await idea_command(svc)(msg(""), "")
    assert await idea_command(svc)(msg("x"), "dark mode for the app") == "Saved to your ideas list."
    await idea_command(svc)(msg("x", "app"), "from phone")
    assert "dark mode" in await ideas_command(svc)(msg(""), "")
    assert "from: app" in await ideas_command(svc)(msg(""), "phone")
    assert sorted(p.name for p in ws.iterdir()) == ["ideas.md"]


async def test_tools(tmp_path):
    svc, ws = make(tmp_path)
    server, names = create_ideas_server(svc)
    assert server is not None and names == ["mcp__ideas__idea_add", "mcp__ideas__ideas_list"]
    svc.add("seed")
    assert svc.store.count() == 1


async def test_fastpath_prefix(tmp_path):
    svc, _ = make(tmp_path)
    fp = FastPath({"ideas"}, ideas=svc)
    assert await fp.handle(msg("idea: smart plugs for the lamps")) is not None
    out = await fp.handle(msg("Idee: Widget für Timer"))
    assert "Ideenliste" in str(out)
    assert svc.store.count() == 2
    assert await fp.handle(msg("I have an idea for later")) is None
    assert await fp.handle(msg("idea:")) is None
    assert await FastPath({"ideas"}).handle(msg("idea: x")) is None  # no service: intent off


async def test_feature_writes_only_ideas_md(tmp_path):
    ws = tmp_path / "workspace"
    (ws / "plans").mkdir(parents=True)
    plan = ws / "plans" / "plan.md"
    plan.write_text("keep")
    top = tmp_path / "PLAN.md"
    top.write_text("keep")
    feat = IdeasFeature()
    ctx = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(workspace=ws)))
    feat.build(ctx, None)
    cmds = feat.commands()
    await cmds["idea"](msg("x"), "something")
    assert sorted(p.name for p in ws.iterdir()) == ["ideas.md", "plans"]
    assert plan.read_text() == "keep" and top.read_text() == "keep"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["PLAN.md", "workspace"]


async def test_api(tmp_path):
    ws = tmp_path / "workspace"
    feat = IdeasFeature()
    feat.build(SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(workspace=ws))), None)
    devices = DeviceStore(tmp_path / "d.db")
    code, _ = devices.new_code("u")
    token, _ = devices.redeem(code, "phone")
    app = FastAPI()
    app.include_router(_router(feat, devices))
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/ideas", json={"text": "dark mode", "tag": "app"}, headers=h)
        assert r.status_code == 200 and r.json()["idea"]["source"] == "app"
        assert (await c.post("/api/v1/ideas", json={"text": " "}, headers=h)).status_code == 400
        twice = {"text": "from the train", "client_id": "c1"}  # replayed by the phone's offline queue
        first = (await c.post("/api/v1/ideas", json=twice, headers=h)).json()
        assert (await c.post("/api/v1/ideas", json=twice, headers=h)).json() == {
            "ok": True,
            "duplicate": True,
        }
        await c.delete(f"/api/v1/ideas/{first['idea']['id']}", headers=h)
        got = (await c.get("/api/v1/ideas", headers=h)).json()
        assert got["count"] == 1 and got["ideas"][0]["text"] == "dark mode"
        assert (await c.get("/api/v1/ideas?q=zebra", headers=h)).json()["ideas"] == []
        iid = got["ideas"][0]["id"]
        assert (await c.delete("/api/v1/ideas/nope", headers=h)).status_code == 404
        assert (await c.delete(f"/api/v1/ideas/{iid}", headers=h)).status_code == 200
        assert (await c.get("/api/v1/ideas", headers=h)).json()["count"] == 0


async def test_api_retry_after_a_failed_write_is_filed(tmp_path, monkeypatch):
    feat = IdeasFeature()
    agent = SimpleNamespace(workspace=tmp_path / "workspace")
    feat.build(SimpleNamespace(settings=SimpleNamespace(agent=agent)), None)
    devices = DeviceStore(tmp_path / "d.db")
    code, _ = devices.new_code("u")
    token, _ = devices.redeem(code, "phone")
    app = FastAPI()
    app.include_router(_router(feat, devices))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    body = {"text": "from the train", "client_id": "c1"}

    def full(*a, **kw):
        raise OSError("disk full")

    async with httpx.AsyncClient(
        transport=transport, base_url="http://t", headers={"Authorization": f"Bearer {token}"}
    ) as c:
        with monkeypatch.context() as m:
            m.setattr(feat.svc, "add", full)
            assert (await c.post("/api/v1/ideas", json=body)).status_code == 500
        assert (await c.post("/api/v1/ideas", json=body)).json()["idea"]["text"] == "from the train"
        assert (await c.post("/api/v1/ideas", json=body)).json()["duplicate"] is True
        assert (await c.get("/api/v1/ideas")).json()["count"] == 1


async def test_api_knows_a_queued_idea_after_a_restart(tmp_path):
    agent = SimpleNamespace(workspace=tmp_path / "workspace")
    ctx = SimpleNamespace(settings=SimpleNamespace(agent=agent), data_dir=tmp_path / "data")
    devices = DeviceStore(tmp_path / "d.db")
    code, _ = devices.new_code("u")
    token, _ = devices.redeem(code, "phone")
    for n in range(2):
        feat = IdeasFeature()
        feat.build(ctx, None)
        app = FastAPI()
        app.include_router(_router(feat, devices))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post(
                "/api/v1/ideas",
                json={"text": "once", "client_id": "c1"},
                headers={"Authorization": f"Bearer {token}"},
            )
        assert r.json().get("duplicate", False) is (n == 1)
        await feat.close()
    assert len(IdeasStore(agent.workspace).all()) == 1


def _router(feat, devices):
    from fastapi import APIRouter, HTTPException, Request

    from personal_claude_assistant.core.feature import ApiDeps

    async def auth(request: Request):
        h = request.headers.get("Authorization", "")[7:]
        dev = devices.authenticate(h)
        if dev is None:
            raise HTTPException(401)
        return dev

    router = APIRouter(prefix="/api/v1")
    feat.api_routes(router, ApiDeps(auth=auth))
    return router


def test_admin_card_reads_each_instance(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    for name, n in (("main", 4), ("partner", 1)):
        st = IdeasStore(root / "instances" / name / "workspace", clock=clock)
        for i in range(n):
            st.add(f"idea {i}")
    ctx = SimpleNamespace(instances=lambda: None, settings=None)
    out = collect(ctx, [{"name": "main"}, {"name": "partner"}, {"name": "empty"}])
    assert [o["count"] for o in out] == [4, 1, 0]
    assert len(out[0]["latest"]) == 3 and "idea 3" in out[0]["latest"][0]
    assert collect(None, [{"name": "x"}]) == [{"name": "x", "count": 0, "latest": []}]
