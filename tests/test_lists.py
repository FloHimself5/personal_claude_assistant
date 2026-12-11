"""Lists: store, service, tools, /list, the fast path (match and fall-through), sharing (walls), the API."""

import sqlite3

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.lists.commands import list_command
from personal_claude_assistant.lists.feature import ListsFeature
from personal_claude_assistant.lists.service import ListError, ListsService
from personal_claude_assistant.lists.store import ListStore, norm
from personal_claude_assistant.lists.tools import create_lists_server

NAMES = {"alice": "Alice", "bob": "Bob"}


def pair(tmp_path):
    """Two instances (alice, bob): each its own lists.db, one shared db."""
    sh = tmp_path / "shared" / "lists.db"
    a = ListsService(ListStore(tmp_path / "a.db", "alice"), ListStore(sh, "alice"), "alice", NAMES)
    b = ListsService(ListStore(tmp_path / "b.db", "bob"), ListStore(sh, "bob"), "bob", NAMES)
    return a, b


def solo(tmp_path):
    return ListsService(ListStore(tmp_path / "l.db", "me"), None, "me", {"me": "Me"})


def msg(text):
    return IncomingMessage("app", "c", "u", text)


def test_norm():
    assert norm("The Packing List") == "packing"
    assert norm("Packliste") == "pack"
    assert norm("Films to watch!") == "films to watch"
    assert norm("Größe") == norm("grosse")


def test_store_items_order_and_dedupe(tmp_path):
    svc = solo(tmp_path)
    v = svc.create("Packing", "🧳")
    ref = v["id"]
    a, b, c = svc.add(ref, ["socks", "passport", "charger"])
    first = svc.add(ref, ["towel"], client_id="x1")[0]
    again = svc.add(ref, ["towel"], client_id="x1")[0]
    assert first["id"] == again["id"] and svc.view(ref)["count"] == 4
    svc.tick(ref, "passport")
    assert svc.view(ref)["done"] == 1 and svc.view(ref)["items"][1]["done_at"]
    svc.tick(ref, b["id"], False)
    assert svc.view(ref)["done"] == 0
    svc.reorder(ref, [c["id"], a["id"]])
    assert [i["text"] for i in svc.view(ref)["items"]] == ["charger", "socks", "passport", "towel"]
    assert svc.remove(ref, "sock") == "socks"  # unique partial match
    with pytest.raises(ListError):
        svc.tick(ref, "zzz")
    with pytest.raises(ListError):
        svc.add(ref, ["  "])
    with pytest.raises(ListError):
        svc.create("packing list")  # same normalised name


def test_rename_archive_delete(tmp_path):
    svc = solo(tmp_path)
    ref = svc.create("Gifts")["id"]
    assert svc.rename(ref, "Gift ideas", "🎁")["emoji"] == "🎁"
    assert svc.find("gift ideas") == ref
    svc.archive(ref)
    assert svc.all() == [] and len(svc.all(archived=True)) == 1
    svc.archive(ref, False)
    assert svc.delete(ref) == "Gift ideas"
    with pytest.raises(ListError):
        svc.view(ref)


async def test_command(tmp_path):
    svc = solo(tmp_path)
    cmd = list_command(svc)
    assert await cmd(msg(""), "") == "No lists yet."
    assert "Created" in await cmd(msg(""), "new Films")
    assert "Added" in await cmd(msg(""), "add films: Heat, Alien")
    assert "Ticked Heat" in await cmd(msg(""), "tick Films: heat")
    out = await cmd(msg(""), "films")
    assert "[x] Heat" in out and "[ ] Alien" in out
    assert "Repeat with" in await cmd(msg(""), "delete films")
    assert svc.find("films")
    assert "Deleted" in await cmd(msg(""), "delete films yes")
    assert svc.find("films") is None
    assert "No list called" in await cmd(msg(""), "add nothing: x")


async def test_tools(tmp_path, monkeypatch):
    from personal_claude_assistant.lists import tools as T

    seen = {}
    monkeypatch.setattr(
        T, "create_sdk_mcp_server", lambda name, tools: seen.update({t.name: t for t in tools})
    )
    svc = solo(tmp_path)
    _, names = create_lists_server(svc)
    assert len(names) == len(seen) == 9

    async def call(tool_name, /, **a):
        return (await seen[tool_name].handler(a))["content"][0]["text"]

    assert "Created" in await call("list_create", name="Gym plan")
    assert "Added 2" in await call("list_add", list="gym plan", items=["squats", "rows"])
    assert "Ticked squats" in await call("list_tick", list="gym plan", item="squats")
    assert "[x] squats" in await call("lists_show", list="Gym plan")
    assert "1 open" in await call("lists_show")
    assert "Error" in await call("list_add", list="nope", item="x")
    assert "Not deleted" in await call("list_delete", list="gym plan")
    assert svc.find("gym plan")
    assert "Deleted" in await call("list_delete", list="gym plan", confirm=True)
    assert "not set up" in await call("list_share", list="gym plan")
    assert T.PROMPT


def test_sharing_walls(tmp_path):
    a, b = pair(tmp_path)
    priv = a.create("Secret gifts")["id"]
    a.add(priv, ["ring"])
    shared_ref = a.create("Trip")["id"]
    a.add(shared_ref, ["tent"])
    s = a.set_shared(shared_ref, True)
    assert s["id"].startswith("s") and s["shared"]
    # bob sees only the shared list; the private list never crossed
    assert [x["name"] for x in b.all()] == ["Trip"]
    assert b.find("secret gifts") is None
    dump = "\n".join(sqlite3.connect(tmp_path / "shared" / "lists.db").iterdump())
    assert "ring" not in dump and "Secret" not in dump and "tent" in dump
    # both edit; authorship is visible
    b.add(s["id"], ["stove"])
    b.tick(s["id"], "tent")
    v = a.view(s["id"])
    by = {i["text"]: i for i in v["items"]}
    assert by["stove"]["added_by_name"] == "Bob" and by["tent"]["added_by_name"] == "Alice"
    assert by["tent"]["done_by_name"] == "Bob"
    assert "Bob" in a.render(s["id"])
    # only the owner can unshare / delete
    with pytest.raises(ListError):
        b.set_shared(s["id"], False)
    with pytest.raises(ListError):
        b.delete(s["id"])
    back = a.set_shared(s["id"], False)
    assert back["id"].startswith("l") and not back["shared"]
    assert b.all() == [] and len(a.view(back["id"])["items"]) == 2
    assert a.view(back["id"])["items"][0]["done"] is True  # tick survived the round trip


def test_share_needs_partner_and_name_clash(tmp_path):
    svc = solo(tmp_path)
    ref = svc.create("Trip")["id"]
    with pytest.raises(ListError):
        svc.set_shared(ref, True)
    a, b = pair(tmp_path)
    b.create("Trip", shared=True)
    ref = a.create("Trip2")["id"]
    a.rename(ref, "x")
    assert a.find("trip") is not None  # the partner's shared list is visible to alice too
    with pytest.raises(ListError):
        a.create("Trip")


def fast(svc):
    return FastPath({"lists"}, lists=svc)


async def test_fastpath_match_and_fallthrough(tmp_path):
    svc = solo(tmp_path)
    ref = svc.create("Packing list")["id"]
    svc.create("Films to watch")
    de = svc.create("Packliste")["id"]
    fp = fast(svc)
    out = await fp.handle(msg("add socks to the packing list"))
    assert "socks" in out
    assert "Socken" in await fp.handle(msg("Socken auf die Packliste"))
    assert "Passport" in await fp.handle(msg("Add Passport, charger to my packing list"))
    assert [i["text"] for i in svc.view(de)["items"]] == ["Socken"]
    assert [i["text"] for i in svc.view(ref)["items"]] == ["socks", "Passport", "charger"]
    assert "Ticked" in await fp.handle(msg("tick charger on packing"))
    assert svc.view(ref)["done"] == 1
    assert "Unticked" in await fp.handle(msg("untick charger on packing"))
    assert svc.view(ref)["done"] == 0
    assert "[ ] socks" in await fp.handle(msg("show packing"))
    assert "Films" in await fp.handle(msg("add Heat to films to watch"))
    # fall-through: unknown list, shopping list, unknown item, clauses, questions
    assert await fp.handle(msg("add milk to the shopping list")) is None
    assert await fp.handle(msg("Milch auf die Einkaufsliste")) is None
    assert await fp.handle(msg("add socks to the camping list")) is None
    assert await fp.handle(msg("tick banana on packing")) is None
    assert await fp.handle(msg("add socks to packing and then call mom")) is None
    assert await fp.handle(msg("can I add socks to the packing list?")) is None
    assert await fp.handle(msg("show me the weather")) is None
    assert len(svc.view(ref)["items"]) == 3


async def test_fastpath_off_without_service():
    assert FastPath({"lists"}, lists=None).intents == set()


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    yield ch, devices
    log.close()
    devices.close()


def client(parts, svc) -> httpx.AsyncClient:
    ch, devices = parts
    app = FastAPI()
    feat = ListsFeature()
    feat.svc = svc
    flags = {"lists": True} if svc is not None else {}
    routes = [feat.api_routes] if svc is not None else []
    app.include_router(app_api_router(ch, devices, features=flags, extra_routes=routes))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_api(parts, tmp_path):
    ch, devices = parts
    a, b = pair(tmp_path)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with client(parts, a) as c:
        assert (await c.get("/api/v1/lists")).status_code == 401
        r = await c.post("/api/v1/lists", headers=auth, json={"name": "Gym plan", "emoji": "💪"})
        ref = r.json()["list"]["id"]
        assert (await c.post("/api/v1/lists", headers=auth, json={"name": "gym plan"})).status_code == 400
        r = await c.post(
            f"/api/v1/lists/{ref}/items", headers=auth, json={"text": "squats", "client_id": "k1"}
        )
        iid = r.json()["items"][0]["id"]
        r2 = await c.post(
            f"/api/v1/lists/{ref}/items", headers=auth, json={"text": "squats", "client_id": "k1"}
        )
        assert r2.json()["items"][0]["id"] == iid
        await c.post(f"/api/v1/lists/{ref}/items", headers=auth, json={"texts": ["rows", "dips"]})
        r = await c.patch(f"/api/v1/lists/{ref}/items/{iid}", headers=auth, json={"done": True})
        assert r.json()["item"]["done"] is True
        # offline add + tick from the phone's outbox: upsert by client id, a replay changes nothing
        up = f"/api/v1/lists/{ref}/items/by-client/off-1"
        r = await c.put(up, headers=auth, json={"text": "lunges", "done": True})
        again = await c.put(up, headers=auth, json={"text": "lunges", "done": True})
        assert r.json()["item"]["done"] is True and again.json()["item"]["id"] == r.json()["item"]["id"]
        r = await c.put(up, headers=auth, json={"done": False})
        assert r.json()["item"]["done"] is False and r.json()["item"]["text"] == "lunges"
        assert (
            await c.put(f"/api/v1/lists/{ref}/items/by-client/off-2", headers=auth, json={})
        ).status_code == 400
        assert (await c.delete(f"/api/v1/lists/{ref}/items/{r.json()['item']['id']}", headers=auth)).json()[
            "ok"
        ]
        lst = (await c.get("/api/v1/lists", headers=auth)).json()
        assert lst["can_share"] is True and lst["partner"] == "Bob"
        assert (lst["lists"][0]["count"], lst["lists"][0]["done"]) == (3, 1)
        items = (await c.get(f"/api/v1/lists/{ref}", headers=auth)).json()["list"]["items"]
        order = [items[2]["id"], items[0]["id"], items[1]["id"]]
        r = await c.post(f"/api/v1/lists/{ref}/order", headers=auth, json={"items": order})
        assert [i["id"] for i in r.json()["list"]["items"]] == order
        # share, partner sees it, unshare
        r = await c.post(f"/api/v1/lists/{ref}/share", headers=auth, json={"shared": True})
        sref = r.json()["list"]["id"]
        assert sref.startswith("s") and [x["name"] for x in b.all()] == ["Gym plan"]
        assert (await c.get(f"/api/v1/lists/{ref}", headers=auth)).status_code == 404
        r = await c.patch(f"/api/v1/lists/{sref}", headers=auth, json={"archived": True, "name": "Gym"})
        assert r.json()["list"]["archived"] is True and r.json()["list"]["name"] == "Gym"
        r = await c.post(f"/api/v1/lists/{sref}/share", headers=auth, json={"shared": False})
        assert r.json()["list"]["id"].startswith("l") and b.all() == []
        lref = r.json()["list"]["id"]
        assert (await c.delete(f"/api/v1/lists/{lref}/items/9999", headers=auth)).status_code == 400
        assert (await c.delete(f"/api/v1/lists/{lref}", headers=auth)).json()["ok"] is True
        assert (await c.get("/api/v1/lists/zz", headers=auth)).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["lists"] is True
    async with client(parts, None) as c:
        assert (await c.get("/api/v1/lists", headers=auth)).status_code == 404
