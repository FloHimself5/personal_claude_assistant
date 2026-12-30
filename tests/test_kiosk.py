"""Kiosk device role: server-side route and tool allow-lists, session isolation, revoke, no token leaks."""

import logging
import re
import secrets

import httpx
import pytest
from fakes import Clock, FakeAgent
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from test_app_api import USER, make_router, running

from personal_claude_assistant.app_api import kiosk_cli
from personal_claude_assistant.app_api.api import PREFIX, app_api_router
from personal_claude_assistant.app_api.devices import ROLE_KIOSK, DeviceStore
from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.kiosk import (
    KIOSK_PROMPT,
    KIOSK_TOOLS,
    filter_kiosk_tools,
    is_kiosk_session,
    kiosk_chat_id,
    make_kiosk_guard,
)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def parts(tmp_path, clock):
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, USER, session="shared:main", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices
    log.close()
    devices.close()


def pair(devices, name, role="owner"):
    code, _ = devices.new_code(USER, role=role)
    token, dev = devices.redeem(code, name)
    return {"Authorization": f"Bearer {token}"}, token, dev


def unlisted_feature_routes(router: APIRouter, deps) -> None:
    @router.get("/some/future/feature")
    async def future(device=Depends(deps.auth)) -> dict:  # noqa: B008
        return {"secret": "owner data"}

    @router.delete("/todos/{todo_id}")
    async def del_todo(todo_id: int, device=Depends(deps.auth)) -> dict:  # noqa: B008
        return {"ok": True}


def make_app(ch, devices, clock, tmp_path):
    app = FastAPI()
    router = app_api_router(
        ch,
        devices,
        version="1.2",
        clock=clock,
        wall=clock,
        inbox=tmp_path / "inbox",
        extra_routes=[unlisted_feature_routes],
    )
    app.include_router(router)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    return router, client


def fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


async def test_kiosk_denied_on_every_route_not_on_the_allow_list(parts, clock, tmp_path):
    ch, devices = parts
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    owner_auth, _, _ = pair(devices, "Phone")
    router, client = make_app(ch, devices, clock, tmp_path)
    checked = denied = 0
    async with client:
        for route in router.routes:
            if not isinstance(route, APIRoute) or not route.path.startswith(PREFIX):
                continue
            if route.path in (f"{PREFIX}/pair", f"{PREFIX}/kiosk/pair/local", f"{PREFIX}/files/{{file_id}}"):
                continue  # pairing (also test_kiosk_local_pair.py) and signed file URLs: own checks
            if route.path in APP_DOWNLOAD:
                continue  # for a phone without the app, so without a token: checked below
            template = route.path[len(PREFIX) :]
            for method in route.methods - {"HEAD", "OPTIONS"}:
                url = PREFIX + fill(template) + ("?stream=0" if template == "/events" else "")
                r = await client.request(method, url, headers=kiosk_auth, json={})
                checked += 1
                if (method, template) in KIOSK_ROUTES:
                    assert r.status_code != 403 or "kiosk" not in r.text, (method, template)
                else:
                    assert r.status_code == 403, (method, template, r.status_code)
                    assert "owner data" not in r.text
                    denied += 1
                # owner tokens are never restricted by the kiosk table
                ro = await client.request(method, url, headers=owner_auth, json={})
                assert not (ro.status_code == 403 and "kiosk" in ro.text), (method, template)
    assert checked > 40 and denied > 30


APP_DOWNLOAD = tuple(f"{PREFIX}/app/get{p}" for p in ("", "/link", "/apk"))


async def test_a_kiosk_gets_no_more_from_the_app_download_than_a_stranger(parts, clock, tmp_path):
    ch, devices = parts
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client:
        for auth in (kiosk_auth, {}):
            page = await client.get(APP_DOWNLOAD[0], headers=auth)
            assert page.status_code == 200 and "owner data" not in page.text
            assert (
                await client.post(APP_DOWNLOAD[1], headers=auth, json={"code": "WRONG234"})
            ).status_code >= 400
            assert (await client.get(APP_DOWNLOAD[2], headers=auth)).status_code >= 400
            unsigned = await client.get(APP_DOWNLOAD[2], headers=auth, params={"exp": 9999999999, "sig": "x"})
            assert unsigned.status_code >= 400
        assert (await client.post(f"{PREFIX}/app/download-code", headers=kiosk_auth)).status_code == 403


async def test_allow_list_entries_are_registered_routes(parts, clock, tmp_path):
    ch, devices = parts
    router, _ = make_app(ch, devices, clock, tmp_path)
    registered = {
        (m, r.path[len(PREFIX) :]) for r in router.routes if isinstance(r, APIRoute) for m in r.methods
    }
    core = {("GET", "/status"), ("POST", "/chat"), ("POST", "/chat/stop"), ("GET", "/events")}
    core |= {("GET", "/messages"), ("GET", "/home"), ("POST", "/home")}
    assert core <= registered
    assert not any(m in ("DELETE", "PUT", "PATCH") for m, _ in KIOSK_ROUTES)  # read/switch/add only
    assert ("GET", "/todos") in KIOSK_ROUTES and ("POST", "/todos") not in KIOSK_ROUTES


async def test_kiosk_cannot_set_home_location(parts, clock, tmp_path):
    ch, devices = parts
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client:
        r = await client.post(f"{PREFIX}/home", headers=kiosk_auth, json={"lat": 1.0, "lon": 2.0})
        assert r.status_code == 403


async def test_kiosk_chat_is_its_own_session_and_isolated(parts, clock, tmp_path):
    ch, devices = parts  # app.session shared: the owner's chat uses the shared key
    kiosk_auth, _, kdev = pair(devices, "Deck", ROLE_KIOSK)
    owner_auth, _, _ = pair(devices, "Phone")
    agent = FakeAgent()
    router = make_router(ch, agent)
    seen: list[str] = []

    async def intercept(msg):  # like the local fast path: never for a kiosk
        seen.append(msg.text)

    router.intercepts.append(intercept)
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client, running(ch, router.handle):
        await client.post(f"{PREFIX}/chat", headers=owner_auth, json={"text": "my secret plan"})
        await ch.drain()
        # slash commands do not run on a kiosk: it is plain text for the restricted session
        await client.post(f"{PREFIX}/chat", headers=kiosk_auth, json={"text": "/tools stats"})
        await ch.drain()
        assert seen == ["my secret plan"]
        keys = [k for k, _ in agent.prompts]
        assert keys[0] == "shared:main"
        assert keys[1] == f"app:{kiosk_chat_id(kdev.id)}" and is_kiosk_session(keys[1])
        k_hist = (await client.get(f"{PREFIX}/messages", headers=kiosk_auth)).json()["messages"]
        assert all("secret" not in m["text"] for m in k_hist) and len(k_hist) == 2
        k_ev = (await client.get(f"{PREFIX}/events?stream=0", headers=kiosk_auth)).json()["events"]
        assert all("secret" not in str(e) for e in k_ev) and k_ev
        o_hist = (await client.get(f"{PREFIX}/messages", headers=owner_auth)).json()["messages"]
        assert all("/tools" not in m["text"] for m in o_hist)


async def test_kiosk_stop_only_stops_its_own_turns(parts, clock, tmp_path):
    import asyncio

    ch, devices = parts
    owner_auth, _, _ = pair(devices, "Phone")
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    gate = asyncio.Event()
    agent = FakeAgent(gate=gate)
    router = make_router(ch, agent)
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client, running(ch, router.handle):
        await client.post(f"{PREFIX}/chat", headers=owner_auth, json={"text": "long task"})
        await agent.started.wait()
        r = await client.post(f"{PREFIX}/chat/stop", headers=kiosk_auth)
        assert r.json()["stopped"] == 0
        gate.set()
        await ch.drain()


async def test_revoke_cuts_the_kiosk_off_and_owner_stays(parts, clock, tmp_path):
    ch, devices = parts
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    owner_auth, _, _ = pair(devices, "Phone")
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client:
        assert (await client.get(f"{PREFIX}/status", headers=kiosk_auth)).status_code == 200
        assert devices.revoke("deck") == 1
        assert (await client.get(f"{PREFIX}/status", headers=kiosk_auth)).status_code == 401
        assert (await client.get(f"{PREFIX}/status", headers=owner_auth)).status_code == 200


def test_roles_pairing_and_migration(parts, tmp_path):
    _, devices = parts
    _, _, kdev = pair(devices, "Deck", ROLE_KIOSK)
    _, _, odev = pair(devices, "Phone")
    assert kdev.is_kiosk and not odev.is_kiosk
    assert {d.name: d.is_kiosk for d in devices.list()} == {"Deck": True, "Phone": False}


class FakeServer:
    pass


def test_tool_filter_denies_everything_off_the_list():
    servers = {
        n: FakeServer()
        for n in ("memory", "kitchen", "home", "mail", "files", "web", "tasks", "todos", "kiosk_todos")
    }
    all_tools = [
        "mcp__memory__memory_write",
        "mcp__kitchen__shopping_add",
        "mcp__kitchen__stock_remove",
        "mcp__home__light_set",
        "mcp__mail__mail_send",
        "mcp__files__read_file",
        "mcp__web__fetch",
        "mcp__tasks__delegate",
        "mcp__todos__add_todo",
        "mcp__todos__list_todos",
        "mcp__kiosk_todos__list_todos",
        "mcp__expenses__expense_add",
        "Bash",
        "WebFetch",
    ]
    keep, allowed = filter_kiosk_tools(servers, all_tools)
    assert set(allowed) == {
        "mcp__kitchen__shopping_add",
        "mcp__home__light_set",
        "mcp__kiosk_todos__list_todos",
    }
    assert set(keep) == {"kitchen", "home", "kiosk_todos"}  # never the owner's full to-do list
    assert set(allowed) <= KIOSK_TOOLS
    leaked = [
        t
        for t in KIOSK_TOOLS
        if re.search(r"mail|expense|money|memory|file|calendar|health|bash|web|task", t)
    ]
    assert leaked == []


async def test_guard_denies_a_tool_the_model_asks_for_anyway():
    guard = make_kiosk_guard()
    for name in ("mcp__mail__mail_send", "Bash", "mcp__memory__memory_write", "mcp__tasks__delegate"):
        out = await guard({"tool_name": name, "tool_input": {}}, None, None)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", name
    assert await guard({"tool_name": "mcp__home__light_set", "tool_input": {}}, None, None) == {}


def test_agent_options_for_a_kiosk_session(tmp_path):
    from personal_claude_assistant.config import AgentConfig
    from personal_claude_assistant.core.agent import MasterAgent
    from personal_claude_assistant.core.sessions import SessionStore

    cfg = AgentConfig(workspace=tmp_path / "ws")
    extra = {"kitchen": (FakeServer(), ["mcp__kitchen__shopping_add", "mcp__kitchen__stock_remove"])}
    agent = MasterAgent(cfg, SessionStore(tmp_path / "s.db"), extra_servers=extra)
    owner = agent._options(None, "p", None, session_key="app:42")
    kiosk = agent._options(None, KIOSK_PROMPT, None, session_key="app:kiosk:7")
    assert "mcp__memory__memory_write" in owner.allowed_tools or owner.allowed_tools
    assert kiosk.allowed_tools == ["mcp__kitchen__shopping_add"]
    assert kiosk.tools == [] and set(kiosk.mcp_servers) == {"kitchen"}
    assert kiosk.hooks and kiosk.setting_sources == [] and kiosk.permission_mode == "dontAsk"
    assert "shared display" in KIOSK_PROMPT and "unlock" in KIOSK_PROMPT


async def test_kiosk_session_is_never_summarized_into_owner_notes(tmp_path):
    from personal_claude_assistant.config import AgentConfig
    from personal_claude_assistant.core.agent import MasterAgent
    from personal_claude_assistant.core.sessions import SessionStore

    store = SessionStore(tmp_path / "s.db")
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), store)
    store.record_turn("app:kiosk:7", "sdk-1", 0.0, {}, "p")
    assert await agent.summarize_and_reset("app:kiosk:7") is None
    assert store.get("app:kiosk:7") is None or store.get("app:kiosk:7").sdk_session_id is None
    assert not list((tmp_path / "ws").rglob("*summary*"))


def test_cli_create_prints_code_never_a_stored_token(tmp_path, capsys, monkeypatch, caplog):
    from personal_claude_assistant.config import Settings

    settings = Settings.model_construct()
    monkeypatch.setattr("personal_claude_assistant.config.load_settings", lambda _p: _FakeSettings(tmp_path))
    caplog.set_level(logging.DEBUG)
    kiosk_cli.main(["create", "Living room"])
    out = capsys.readouterr().out
    assert "Pairing code" in out and "Living room" in out
    code = re.search(r"Pairing code: ([A-Z0-9]{8})", out).group(1)
    store = DeviceStore(tmp_path / "app.db")
    token, dev = store.redeem(code, "Living room")
    assert dev.is_kiosk and token not in out and token not in caplog.text
    store.close()
    kiosk_cli.main(["list"])
    assert "Living room" in capsys.readouterr().out
    kiosk_cli.main(["revoke", "living room"])
    assert "Revoked 1" in capsys.readouterr().out
    del settings


class _FakeSettings:
    def __init__(self, data_dir) -> None:
        from types import SimpleNamespace

        self.data_dir = data_dir
        self.dashboard = SimpleNamespace(public_url="")
        self.app = SimpleNamespace(user_id=USER, enabled=True)
        self.channels = SimpleNamespace(discord=SimpleNamespace(allowed_users=[USER]))


async def test_bad_kiosk_token_never_echoed(parts, clock, tmp_path, caplog):
    ch, devices = parts
    fake = secrets.token_urlsafe(32)
    _, client = make_app(ch, devices, clock, tmp_path)
    caplog.set_level(logging.DEBUG)
    async with client:
        r = await client.get(f"{PREFIX}/status", headers={"Authorization": f"Bearer {fake}"})
        assert r.status_code == 401 and fake not in r.text and fake not in caplog.text
        _, tok, _ = pair(devices, "Deck", ROLE_KIOSK)
        r = await client.delete(f"{PREFIX}/todos/1", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 403 and tok not in r.text and tok not in caplog.text


async def test_kiosk_status_is_minimal(parts, clock, tmp_path):
    ch, devices = parts
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    owner_auth, _, _ = pair(devices, "Phone")
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client:
        k = (await client.get(f"{PREFIX}/status", headers=kiosk_auth)).json()
        o = (await client.get(f"{PREFIX}/status", headers=owner_auth)).json()
    assert set(k) == {"ok", "name", "ready", "device", "kiosk"} and USER not in str(k)
    assert o["user"] == USER and "features" in o


async def test_kiosk_events_and_messages_are_scoped_to_its_own_chat(parts, clock, tmp_path):
    from personal_claude_assistant.core.interfaces import Notice, OutgoingMessage

    ch, devices = parts
    kiosk_auth, _, kdev = pair(devices, "Deck", ROLE_KIOSK)
    owner_auth, _, _ = pair(devices, "Phone")
    router = make_router(ch, FakeAgent())
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client, running(ch, router.handle):
        # owner-side content: a chat message, a needs-you notice, a live event
        await ch.send(OutgoingMessage(USER, "OWNERSECRET mail from the bank"))
        await ch.send(
            OutgoingMessage(
                USER,
                "OWNERSECRET inbox item",
                notice=Notice(kind="inbox", tier="now", open="inbox", title="OWNERSECRET", body="x"),
            )
        )
        ch.broadcast("my_day", {"text": "OWNERSECRET"})
        await client.post(f"{PREFIX}/chat", headers=kiosk_auth, json={"text": "lights on"})
        await ch.drain()
        for url in (f"{PREFIX}/events?stream=0", f"{PREFIX}/messages"):
            body = (await client.get(url, headers=kiosk_auth)).text
            assert "OWNERSECRET" not in body and "lights on" in body, url
        ev = await client.get(f"{PREFIX}/events?stream=0", headers={**kiosk_auth, "Last-Event-ID": "0"})
        assert "OWNERSECRET" not in ev.text
        assert "OWNERSECRET" in (await client.get(f"{PREFIX}/messages", headers=owner_auth)).text
        # member-to-member messages and the owner's other routes are not reachable
        for path in ("/messages/latest", "/inbox", "/today"):
            assert (await client.get(PREFIX + path, headers=kiosk_auth)).status_code == 403
        # the live stream of the kiosk carries only its own chat
        q = ch.subscribe(kiosk_chat_id(kdev.id))
        ch.broadcast("my_day", {"text": "OWNERSECRET"})
        await ch.send(OutgoingMessage(USER, "OWNERSECRET again"))
        assert q.empty()
