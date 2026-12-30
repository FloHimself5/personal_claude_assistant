"""Full-app smoke test: the real wiring phases (build_core -> build_tools -> build_agent -> run_app) on a
feature-complete temp config, offline. Catches wiring regressions (wrong kwarg, missing tool/command/route)
that piecemeal tests miss. Keep it green: when a feature is added, add its tools/route/command here."""

from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
import yaml

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.config import load_settings
from personal_claude_assistant.instances import registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.wiring.assemble import build_agent
from personal_claude_assistant.wiring.core import build_core
from personal_claude_assistant.wiring.run import run_app
from personal_claude_assistant.wiring.tools import build_tools


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    """The boot loop runs routines whose phrasing calls the model; never spawn the real Claude CLI here (it
    also left a subprocess transport behind: "Event loop is closed" at interpreter exit)."""
    from personal_claude_assistant.core.agent import MasterAgent

    async def offline(self, *a, **k):
        raise RuntimeError("offline test: no model calls")

    monkeypatch.setattr(MasterAgent, "oneshot", offline)

    def no_rate(currency):  # the credits estimate falls back to the configured rate
        raise OSError("offline test: no rate fetch")

    monkeypatch.setattr("personal_claude_assistant.usage.credits._fetch_rate", no_rate)


@pytest.fixture(autouse=True)
def _no_real_exchange_rate(monkeypatch):
    """The credit estimate fetches a USD rate on boot; keep it off the network (the fallback rate is used)."""
    from personal_claude_assistant.usage import credits

    def offline(currency):
        raise OSError("offline test: no rate fetch")

    monkeypatch.setattr(credits, "_fetch_rate", offline)


AGENTS_YAML = """
agents:
  helper:
    path: {path}
    description: Test helper.
    model: haiku
    tools: [Read]
    rules:
      - {{tool: "Read", action: allow}}
"""


class FakeUvicornServer:
    """Replaces uvicorn.Server: records the ASGI app, never binds a port."""

    def __init__(self, config) -> None:
        self.config = config
        self.should_exit = False

    async def serve(self) -> None:
        while not self.should_exit:
            await asyncio.sleep(0.01)


def route_paths(app) -> set[str]:
    """All route paths, also those of included routers (FastAPI wraps them in _IncludedRouter)."""

    def walk(routes) -> set[str]:
        out: set[str] = set()
        for r in routes:
            if hasattr(r, "path"):
                out.add(r.path)
            elif hasattr(r, "original_router"):
                out |= walk(r.original_router.routes)
        return out

    return walk(app.routes)


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "root"
    user_home = tmp_path / "userhome"  # the boot must not read the developer's own ~/.claude (usage files)
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("USERPROFILE", str(user_home))
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    home = root / "instances" / "alice"
    (home / "data" / "hue").mkdir(parents=True)
    (home / "data" / "hue" / "credentials.json").write_text(json.dumps({"username": "u", "clientkey": "k"}))
    helper = tmp_path / "helper"
    helper.mkdir()
    (home / "agents.yaml").write_text(AGENTS_YAML.format(path=helper))
    registry.save(
        [Instance("alice", 8787), Instance("bob", 8788)],
        root,
        shared={"messages": ["alice", "bob"], "ideas": ["alice", "bob"], "kitchen": ["alice", "bob"]},
    )
    cfg = {
        "channels": {"discord": {"enabled": False}},
        "notify": {"target": "app"},
        "agent": {"workspace": "workspace", "web": {"enabled": True}},
        "delegation": {"enabled": True, "registry": "agents.yaml", "agent_roots": [str(tmp_path)]},
        "dashboard": {"enabled": True, "port": 0},
        "app": {"enabled": True, "user_id": "owner1"},
        "routines": {"enabled": True, "timezone": "Europe/Berlin"},
        "kitchen": {"enabled": True, "open_food_facts": False},
        "smarthome": {"enabled": True, "hue": {"host": "127.0.0.1"}},
        "transit": {"enabled": True, "home": "Home Stop"},
        "driving": {"enabled": True},
        "parking": {"enabled": True},
        "location": {"enabled": True},
        "learning": {"enabled": True},
        "messages": {"enabled": True},
        "tts": {"enabled": True},
        "doctor": {"enabled": False},
        "connectivity": {"enabled": False},
        "logging": {"dir": str(tmp_path / "logs")},
    }
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    monkeypatch.setenv("JARVIS_HOME", str(home))
    monkeypatch.setenv("TOMTOM_API_KEY", "test-key")
    return home


async def test_a_missing_discord_token_does_not_keep_the_app_from_starting(home, caplog):
    settings = load_settings("config.yaml")
    settings.channels.discord.enabled, settings.discord_token = True, ""  # the default of a config without it
    app = build_core(settings)
    assert app is not None and set(app.ctx.channels) == {"app", "notify"}
    assert "DISCORD_TOKEN is missing" in caplog.text
    settings.app.enabled = False
    assert build_core(settings) is None  # nothing left to talk through


async def test_a_refused_discord_token_does_not_end_the_app(home, monkeypatch, caplog):
    """An invalid token used to end the whole process, which was then started again and again."""
    import discord
    import uvicorn

    async def refuse(self, token):
        raise discord.LoginFailure("Improper token has been passed.")

    monkeypatch.setattr(discord.Client, "login", refuse)
    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)
    settings = load_settings("config.yaml")
    settings.channels.discord.enabled, settings.discord_token = True, "invalid"
    settings.channels.discord.main_channel = 42
    settings.channels.discord.allowed_users = [1]
    settings.notify.target = "both"
    settings.tts.enabled = False
    devices = DeviceStore(settings.data_dir / "app.db")
    assert devices.redeem(devices.new_code("owner1")[0], "test phone") is not None
    devices.close()
    app = build_core(settings)
    assert "discord" in app.ctx.channels
    build_tools(app)
    build_agent(app)
    task = asyncio.create_task(run_app(app))
    async with asyncio.timeout(20):  # the start-up before the refusal took over 0.5 s on a busy machine
        while "discord" in app.ctx.channels and not task.done():
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)  # and the refusal does not end the app a moment later
    assert not task.done()
    assert set(app.ctx.channels) == {"app", "notify"}
    assert await asyncio.wait_for(app.notify.send("still here", must_deliver=True), 2)
    lines = [r for r in caplog.records if "discord" in r.getMessage().lower() and r.levelname == "ERROR"]
    assert ["DISCORD_TOKEN" in r.getMessage() for r in lines] == [True] and lines[0].exc_info is None
    assert "invalid" not in lines[0].getMessage()
    app.stop.set()
    assert await asyncio.wait_for(task, 5) == 0


async def test_full_app_boots_and_shuts_down(home, monkeypatch):
    import uvicorn

    from personal_claude_assistant.tts.service import TtsService

    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)
    monkeypatch.setattr(TtsService, "__init__", lambda self, cfg, out_dir: setattr(self, "cfg", cfg))
    settings = load_settings("config.yaml")
    assert home.parents[2] in settings.dashboard.plan_usage_file.parents  # "~" is the temp home, not ours
    devices = DeviceStore(settings.data_dir / "app.db")  # a paired phone: proactive posts need a target
    assert devices.redeem(devices.new_code("owner1")[0], "test phone") is not None
    devices.close()

    app = build_core(settings)
    assert settings.messages.db is not None and settings.kitchen.db.parent.name == "kitchen"  # share points
    assert any(p.name == "ideas.md" for p in settings.agent.extra_paths)
    assert app is not None and "app" in app.ctx.channels and app.proactive is not None
    build_tools(app)
    assert app.manager is not None and "helper" in app.registry
    build_agent(app)

    # router + commands
    assert app.router is not None and app.agent is not None
    assert app.messages.held("conversation", None) is False  # wired to the notice gate (no quiet hours set)
    for cmd in ("shop", "stock", "cook", "recipes", "light", "tell", "todo-for", "park", "location", "app"):
        assert cmd in app.router.commands, cmd

    # MCP tools registered on the agent
    tools = set(app.agent._server_tools)
    expected_servers = {
        "memory",
        "todos",
        "routines",
        "web",
        "kitchen",
        "home",
        "messages",
        "transit",
        "location",
    }
    present = {t.split("__")[1] for t in tools if t.startswith("mcp__")}
    assert expected_servers <= present, expected_servers - present
    assert "mcp__messages__send_message" in tools
    turn_servers, turn_tools = app.turn_servers("app:owner1")
    assert {"tasks", "parking"} <= set(turn_servers)
    assert any(t.startswith("mcp__tasks__") for t in turn_tools)
    assert "mcp__parking__where_did_i_park" in turn_tools
    assert "mcp__kiosk_todos__list_todos" not in turn_tools  # only a kiosk gets the screen's to-dos
    assert "mcp__kiosk_todos__list_todos" in app.turn_servers("app:kiosk:7")[1]
    assert "parking" in [a.feature.name for a in app.features]  # parking is wired as a Feature
    assert {"learning", "household"} <= {a.feature.name for a in app.features}
    assert "tts" in [a.feature.name for a in app.features]  # spoken replies are wired as a Feature
    assert "speak" in app.router.commands and "learn" in app.router.commands
    assert "mcp__learning__learn_start" in tools and "learn" in app.router.commands

    # recipe import: the extraction call carries no persona or memory
    from personal_claude_assistant.core.agent import MasterAgent

    asked: dict = {}

    async def record(self, prompt, **k):
        asked.update(k)
        return "{}"

    with monkeypatch.context() as m:
        m.setattr(MasterAgent, "oneshot", record)
        assert await app.kitchen.importer.extract("p", []) == "{}"
    assert asked["minimal"] is True and asked["source"] == "recipe_import"

    # routines
    assert app.routine_service is not None
    assert app.routine_service.quiet_now == app.notify.gate.quiet_now
    assert {"briefing", "evening", "weekly", "memory_upkeep"} <= {
        b.key for b in app.routine_service.builtins()
    }

    # run the real run_app loop; stop it as soon as the dashboard app exists
    task = asyncio.create_task(run_app(app))
    for _ in range(200):
        if app.dash_server is not None and app.stop is not None:
            break
        await asyncio.sleep(0.01)
    assert app.dash_server is not None
    paths = route_paths(app.dash_server.config.app)
    for p in (
        "/api/v1/status",
        "/api/v1/car/event",
        "/api/v1/car/parking",
        "/api/v1/chat",
        "/api/v1/home",
        "/api/v1/today",
        "/api/v1/learn/today",
        "/api/v1/household/privacy",
    ):
        assert p in paths, p
    assert any(p.startswith("/api/v1/kitchen") for p in paths)
    assert {"doctor", "errors"} & set(app.router.commands) == {"errors"}  # doctor is off in this config
    assert {"/ops/summary", "/instances", "/instances/{name}/{verb}"} <= paths
    assert {"instances", "restart"} <= set(app.router.commands) and app.router.role == "admin"
    assert app.dash_server.ctx.instances is not None and app.dash_server.ctx.ops_summary()["role"] == "admin"
    # admin console (Mac admin app): routes, /console, summary v2
    assert {
        "/admin",
        "/admin/users",
        "/admin/api/v1/overview",
        "/admin/api/v1/menubar",
        "/admin/pairing",
    } <= paths
    assert "console" in app.router.commands
    summary = app.dash_server.ctx.ops_summary()
    assert summary["features"]["admin_console"] is True and len(summary["usage_7d"]) == 7
    await asyncio.sleep(0.05)
    app.stop.set()
    assert await asyncio.wait_for(task, 5) == 0
    assert app.dash_server.should_exit


async def test_full_app_boots_with_linux_platform(home, monkeypatch):
    """Mac-only parts are guarded: the whole boot works as if on Linux (W1.3)."""
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    await test_full_app_boots_and_shuts_down(home, monkeypatch)


async def test_user_instance_boots_with_roles(home, monkeypatch):
    import uvicorn

    from personal_claude_assistant.tts.service import TtsService

    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)
    monkeypatch.setattr(TtsService, "__init__", lambda self, cfg, out_dir: setattr(self, "cfg", cfg))
    root = home.parent.parent
    registry.save(registry.load(root), root, admin="bob")  # alice becomes a user
    settings = load_settings("config.yaml")
    assert settings.instance.role == "user" and settings.instance.admin_name == "Bob"
    app = build_core(settings)
    build_tools(app)
    build_agent(app)
    assert app.router.role == "user" and app.notify.system_sink is not None
    assert app.manager.role == "user" and app.agent.on_budget_reached is not None
    task = asyncio.create_task(run_app(app))
    for _ in range(200):
        if app.dash_server is not None and app.stop is not None:
            break
        await asyncio.sleep(0.01)
    dash = app.dash_server.ctx
    assert dash.instances is None and dash.claude_scanner is None and dash.ops_summary()["role"] == "user"
    assert not any(p.startswith("/admin") for p in route_paths(app.dash_server.config.app))  # admin only
    assert "console" not in app.router.commands
    assert "errors" not in app.router.visible_commands()
    await asyncio.sleep(0.05)
    app.stop.set()
    assert await asyncio.wait_for(task, 5) == 0


async def test_registered_feature_contributes_everywhere_and_stops_cleanly(home, monkeypatch):
    import uvicorn
    from fastapi import APIRouter, Depends
    from httpx import ASGITransport, AsyncClient

    from personal_claude_assistant.core import features_registry
    from personal_claude_assistant.core.feature import Feature
    from personal_claude_assistant.tts.service import TtsService

    class Ping(Feature):
        name = "ping"
        app_capability = "ping"
        ticks = 0
        closed = False

        def prompt(self):
            return "PING-PROMPT"

        def mcp_servers(self):
            return {"ping": (object(), ["mcp__ping__ping"])}

        def turn_servers(self, chat):
            return {"ping_turn": (object(), ["mcp__ping_turn__ping"])}

        def commands(self):
            async def ping(msg, arg):
                return "pong"

            return {"ping": ping}

        def api_routes(self, router: APIRouter, deps) -> None:
            @router.get("/ping")
            async def ping(device=Depends(deps.auth)):  # noqa: B008
                return {"pong": True}

        def background(self):
            async def run(stop: asyncio.Event) -> None:
                Ping.ticks += 1
                await stop.wait()

            return [run]

        async def close(self) -> None:
            Ping.closed = True

    monkeypatch.setattr(features_registry, "_REGISTERED", [Ping()])
    monkeypatch.setattr(features_registry, "_load_entry_points", lambda: [])
    cfg = yaml.safe_load((home / "config.yaml").read_text())
    cfg["plugins"] = {"ping": {"enabled": True}}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)
    monkeypatch.setattr(TtsService, "__init__", lambda self, cfg, out_dir: setattr(self, "cfg", cfg))
    settings = load_settings("config.yaml")
    devices = DeviceStore(settings.data_dir / "app.db")
    token, _ = devices.redeem(devices.new_code("owner1")[0], "test phone")
    devices.close()

    app = build_core(settings)
    build_tools(app)
    build_agent(app)
    assert "mcp__ping__ping" in app.agent._server_tools
    assert "ping" in app.router.commands and "PING-PROMPT" in app.fragments
    turn_servers, turn_tools = app.turn_servers("app:owner1")
    assert "ping_turn" in turn_servers and "mcp__ping_turn__ping" in turn_tools

    task = asyncio.create_task(run_app(app))
    for _ in range(200):
        if app.dash_server is not None and app.stop is not None:
            break
        await asyncio.sleep(0.01)
    asgi = app.dash_server.config.app
    assert "/api/v1/ping" in route_paths(asgi)
    headers = {"Authorization": f"Bearer {token}"}
    async with AsyncClient(transport=ASGITransport(app=asgi), base_url="http://t") as c:
        status = (await c.get("/api/v1/status", headers=headers)).json()
        assert status["features"]["ping"] is True
        assert status["instance"]["person"] == settings.instance.person  # the app's greeting name
        assert (await c.get("/api/v1/ping", headers=headers)).json() == {"pong": True}
    await asyncio.sleep(0.05)
    assert Ping.ticks == 1
    app.stop.set()
    assert await asyncio.wait_for(task, 5) == 0
    assert Ping.closed and all(t.done() for t in app.background)


OPEN_ROUTES = {
    # the browser fetches the PWA shell without our cookie; none of these carries personal data
    ("GET", "/manifest.webmanifest"),
    ("GET", "/sw.js"),
    ("GET", "/offline"),
    ("GET", "/favicon.ico"),
    ("GET", "/healthz"),
    # the kiosk shell: static files without data (the page pairs itself)
    ("GET", "/kiosk"),
    ("GET", "/kiosk/{asset}"),
    # pairing: a one-time code is the credential (rate limited)
    ("POST", "/api/v1/pair"),
    ("POST", "/admin/api/v1/pair"),
    # opt-in kiosk.auto_pair_local: no token, but loopback peer + loopback Host + no proxy headers, else 404
    ("POST", "/api/v1/kiosk/pair/local"),
    # the app for a phone without it: a page without data; a one-time code (rate limited) gives a link
    ("GET", "/api/v1/app/get"),
    ("POST", "/api/v1/app/get/link"),
    ("GET", "/admin/pair"),
    ("POST", "/admin/pair"),
    ("GET", "/admin/welcome"),  # the admin console's "not paired" page
    ("GET", "/spotify/callback"),  # the browser comes back from Spotify's login; checks the one-time state
}
MORE_ROUTES = ("expenses", "mealplan", "spotify", "lidl", "plugs", "devbridge", "nightshift")
"""Features with routes that the shared boot config leaves off; the route check switches them on too."""


def http_routes(app) -> set[tuple[str, str]]:
    """(method, path) of every HTTP route, also those of included routers."""

    def walk(routes) -> set[tuple[str, str]]:
        out: set[tuple[str, str]] = set()
        for r in routes:
            if hasattr(r, "original_router"):
                out |= walk(r.original_router.routes)
            else:
                out |= {
                    (m, r.path) for m in getattr(r, "methods", None) or () if m not in ("HEAD", "OPTIONS")
                }
        return out

    return walk(app.routes)


@contextlib.asynccontextmanager
async def running_app(monkeypatch):
    """The full app behind an in-process HTTP client: yields (app, client, pairing code)."""
    import uvicorn
    from httpx import ASGITransport, AsyncClient

    from personal_claude_assistant.tts.service import TtsService

    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)
    monkeypatch.setattr(TtsService, "__init__", lambda self, cfg, out_dir: setattr(self, "cfg", cfg))
    settings = load_settings("config.yaml")
    devices = DeviceStore(settings.data_dir / "app.db")
    code = devices.new_code("owner1")[0]
    devices.close()
    app = build_core(settings)
    build_tools(app)
    build_agent(app)
    task = asyncio.create_task(run_app(app))
    for _ in range(200):
        if app.dash_server is not None and app.stop is not None:
            break
        await asyncio.sleep(0.01)
    try:
        asgi = app.dash_server.config.app
        async with AsyncClient(transport=ASGITransport(app=asgi), base_url="http://t") as client:
            yield app, client, code
    finally:
        app.stop.set()
        assert await asyncio.wait_for(task, 5) == 0


async def test_every_route_refuses_a_request_without_credentials(home, monkeypatch):
    """A route whose auth dependency is not wired answers 200/422/500 instead of 401: a new route must either
    check the token or be listed in OPEN_ROUTES on purpose."""
    import re

    # hundreds of requests without a token would trip the guessing brake (429) and hide what is behind it
    monkeypatch.setattr("personal_claude_assistant.app_api.api.FAILED_AUTH_PER_MINUTE", 10**6)
    cfg = yaml.safe_load((home / "config.yaml").read_text())
    for name in MORE_ROUTES:
        cfg[name] = {**(cfg.get(name) or {}), "enabled": True}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    async with running_app(monkeypatch) as (app, c, code):
        routes = http_routes(app.dash_server.config.app)
        assert len(routes) > 340 and OPEN_ROUTES <= routes  # the walk sees feature routers; no stale entry
        answered: list[tuple[str, str, int]] = []
        for method, path in sorted(routes - OPEN_ROUTES):
            resp = await c.request(method, re.sub(r"\{[^}]+\}", "1", path))
            to_sign_in = resp.status_code == 303 and resp.headers["location"] == "/admin/welcome"
            if resp.status_code not in (401, 403) and not to_sign_in:
                answered.append((method, path, resp.status_code))
        assert answered == []
        # the open self-pairing route is off by default: 404, and no kiosk device appears
        assert (await c.post("/api/v1/kiosk/pair/local")).status_code == 404
        # and the token opens them: the overview route once took `device` for a query parameter
        token = (await c.post("/api/v1/pair", json={"code": code, "device_name": "phone"})).json()["token"]
        ok = await c.get("/api/v1/status/overview", headers={"Authorization": f"Bearer {token}"})
        assert ok.status_code == 200 and ok.json()["groups"]


async def test_tokens_positions_and_texts_stay_out_of_the_log(home, monkeypatch, caplog):
    """What the phone sends is stored, not logged: no token, pairing code, coordinate or entered text may
    show up in a log line at any level (logs are kept for weeks and parts of them go into debug bundles)."""
    import logging

    caplog.set_level(logging.DEBUG)
    async with running_app(monkeypatch) as (app, c, code):
        dash_token = app.dash_server.ctx.token
        token = (await c.post("/api/v1/pair", json={"code": code, "device_name": "phone"})).json()["token"]
        auth = {"Authorization": f"Bearer {token}"}
        sent = [
            await c.post("/api/v1/todos/quick", headers=auth, json={"text": "QUICKMARK call the dentist"}),
            await c.post("/api/v1/notes", headers=auth, json={"title": "NOTEMARK", "text": "BODYMARK"}),
            await c.post("/api/v1/capture", headers=auth, json={"text": "CAPTUREMARK remember the milk"}),
            await c.post(
                "/api/v1/location",
                headers=auth,
                json={"_type": "location", "lat": 48.77713, "lon": 9.77713, "acc": 10, "tst": 1765321800},
            ),
            await c.post("/api/v1/dashboard-session", headers=auth),
        ]
        assert [r.status_code for r in sent] == [200] * len(sent)
        assert "QUICKMARK" in sent[0].text and "BODYMARK" in sent[1].text  # the requests did arrive
        assert (
            await c.get("/api/v1/status", headers={"Authorization": "Bearer BADTOKENMARK"})
        ).status_code == 401
        assert (await c.get("/login", params={"token": "BADLOGINMARK"})).status_code == 401
        assert (await c.get("/login", params={"token": dash_token})).status_code == 303
        await asyncio.sleep(0.1)  # background handlers (zone check, card posts) log after the response
    log = caplog.text
    assert "paired device" in log  # the capture works: this line is written on pairing
    for secret in (token, dash_token, code, "MARK", "48.77", "48.78", "9.777"):  # also a rounded position
        assert secret not in log, [ln for ln in log.splitlines() if secret in ln][:3]


async def test_malformed_bodies_are_refused_not_crashed_on(home, monkeypatch):
    """A field of the wrong JSON type once raised inside the handler: a 500 for the app and a traceback in
    the log that repeats what was sent. Each of these must be a plain 4xx."""
    cfg = yaml.safe_load((home / "config.yaml").read_text())
    for name in MORE_ROUTES:
        cfg[name] = {**(cfg.get(name) or {}), "enabled": True}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    cases = [
        ("/api/v1/kitchen/mealplan/accept", {"week": "next week"}, 400),
        ("/api/v1/kitchen/mealplan/accept", {"week": {"a": 1}}, 400),
        ("/api/v1/kitchen/mealplan/add-missing", {"week": "2026-13-45"}, 400),
        ("/api/v1/kitchen/recipes", {"title": "Soup", "ingredients": [], "servings": [2]}, 400),
        ("/api/v1/lists/1/order", {"items": 5}, 400),
        ("/api/v1/money/settle", {"to": "bob", "group": 5}, 400),
        ("/api/v1/money/settle", {"to": "bob", "from": ["alice"]}, 400),
        ("/api/v1/todos", {"text": "call", "due": []}, 400),
        ("/api/v1/todos", {"text": "call", "project": {"a": 1}}, 400),
        ("/api/v1/todos", {"text": None}, 400),
        ("/api/v1/workouts/1/sets", {"exercise_id": None, "reps": 5}, 404),
        ("/api/v1/workouts/1/sets", {"exercise_id": [1], "reps": 5}, 400),
        ("/api/v1/workouts/start", {"template_id": {"a": 1}}, 400),
        ("/api/v1/workouts/templates", {"workout_id": None, "name": "Push"}, 404),
        ("/api/v1/workouts/templates", {"workout_id": [1], "name": "Push"}, 400),
        ("/api/v1/workouts/templates", {"workout_id": 10**30, "name": "Push"}, 400),
        ("/api/v1/kitchen/duplicates", {"product_id": 10**30, "keep": "both"}, 400),
        ("/api/v1/contracts", {"name": "Gym", "amount": 1e308}, 400),
        ("/api/v1/contracts", {"name": "Gym", "amount": "inf"}, 400),
        ("/api/v1/contracts", {"name": "Gym", "amount_cents": 10**30}, 400),
    ]
    async with running_app(monkeypatch) as (app, c, code):
        token = (await c.post("/api/v1/pair", json={"code": code, "device_name": "phone"})).json()["token"]
        auth = {"Authorization": f"Bearer {token}"}
        got = [(p, body, (await c.post(p, headers=auth, json=body)).status_code) for p, body, _ in cases]
        assert got == cases
        ok = await c.post("/api/v1/todos", headers=auth, json={"text": "call", "due": "2026-12-24"})
        assert ok.status_code == 200 and ok.json()["todo"]["due"] == "2026-12-24"  # valid input still works


async def test_kiosk_token_is_denied_on_every_route_off_the_allow_list(home, monkeypatch):
    """Fully wired app, every registered route (feature routes included): a kiosk token gets 403 (or no
    access at all) anywhere off the kiosk allow-list; a new route is denied until listed on purpose."""
    import re

    from personal_claude_assistant.app_api.kiosk_routes import HOUSEHOLD_ROUTES, KIOSK_ROUTES

    monkeypatch.setattr("personal_claude_assistant.app_api.api.FAILED_AUTH_PER_MINUTE", 10**6)
    cfg = yaml.safe_load((home / "config.yaml").read_text())
    for name in MORE_ROUTES:
        cfg[name] = {**(cfg.get(name) or {}), "enabled": True}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    settings = load_settings("config.yaml")
    devices = DeviceStore(settings.data_dir / "app.db")
    kiosk_code = devices.new_code("owner1", role="kiosk")[0]
    devices.close()
    async with running_app(monkeypatch) as (app, c, code):
        routes = http_routes(app.dash_server.config.app)
        r = await c.post("/api/v1/pair", json={"code": kiosk_code, "device_name": "deck"})
        auth = {"Authorization": f"Bearer {r.json()['token']}"}
        prefix = "/api/v1"
        api = {(m, p[len(prefix) :]) for m, p in routes if p.startswith(prefix)}
        assert KIOSK_ROUTES - HOUSEHOLD_ROUTES == KIOSK_ROUTES & api  # no stale allow-list entry
        leaked: list[tuple[str, str, int]] = []
        denied = 0
        for method, path in sorted(routes - OPEN_ROUTES):
            if path.startswith(prefix + "/files/"):
                continue  # signed URLs carry their own check
            if (method, path[len(prefix) :]) in KIOSK_ROUTES and path.startswith(prefix):
                continue
            url = re.sub(r"\{[^}]+\}", "1", path)
            resp = await c.request(method, url, headers=auth, json={})
            ok_denied = resp.status_code in (401, 403) or resp.status_code in (303, 307)
            if path.startswith(prefix) and resp.status_code != 403:
                ok_denied = False
            if not ok_denied:
                leaked.append((method, path, resp.status_code))
            denied += 1
        assert leaked == [] and denied > 300


async def test_party_party_reaches_the_party_from_a_kiosk_and_the_app(home, monkeypatch):
    """The wiring, with a plug that does not answer: Jarvis says so at once, no model is asked, and the
    evening journal does not take the phrase for its answer."""
    from personal_claude_assistant.party.texts import LINES

    cfg = yaml.safe_load((home / "config.yaml").read_text())
    cfg["plugs"] = {"enabled": True, "devices": [{"name": "Tree", "host": "127.0.0.1:1", "gen": 3}]}
    cfg["party"] = {"enabled": True, "plugs": ["Tree"]}
    cfg["notes"] = {"enabled": True, "journal_enabled": True}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg))
    devices = DeviceStore(load_settings("config.yaml").data_dir / "app.db")
    kiosk_code = devices.new_code("owner1", role="kiosk")[0]
    devices.close()
    async with running_app(monkeypatch) as (app, c, code):
        names = [getattr(f, "__qualname__", "") for f in app.router.intercepts]
        safe = [f for f in app.router.intercepts if getattr(f, "kiosk_safe", False)]
        assert "NotesService.intercept" in names
        assert names.index("PartyService.handle") < names.index("NotesService.intercept")
        # on purpose a short list: what anybody in front of the kiosk may start
        assert {f.__qualname__ for f in safe} == {"PartyService.handle", "GlideTalk.handle"}
        for pair_code in (kiosk_code, code):
            r = await c.post("/api/v1/pair", json={"code": pair_code, "device_name": "x"})
            auth = {"Authorization": f"Bearer {r.json()['token']}"}
            r = await c.post("/api/v1/chat", headers=auth, json={"text": "Party party!"})
            assert r.status_code == 200
            await app.ctx.channels["app"].drain()
            last = (await c.get("/api/v1/messages", headers=auth)).json()["messages"][-1]["text"]
            assert last in (*LINES["en"]["silent"], *LINES["de"]["silent"])
