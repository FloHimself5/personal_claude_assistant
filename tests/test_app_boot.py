"""Full-app smoke test: the real wiring phases (build_core -> build_tools -> build_agent -> run_app) on a
feature-complete temp config, offline. Catches wiring regressions (wrong kwarg, missing tool/command/route)
that piecemeal tests miss. Keep it green: when a feature is added, add its tools/route/command here."""

from __future__ import annotations

import asyncio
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


async def test_full_app_boots_and_shuts_down(home, monkeypatch):
    import uvicorn

    from personal_claude_assistant.tts.service import TtsService

    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)
    monkeypatch.setattr(TtsService, "__init__", lambda self, cfg, out_dir: setattr(self, "cfg", cfg))
    settings = load_settings("config.yaml")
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

    # routines
    assert app.routine_service is not None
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
    for p in ("/api/v1/status", "/api/v1/car/event", "/api/v1/chat", "/api/v1/home", "/api/v1/today"):
        assert p in paths, p
    assert any(p.startswith("/api/v1/kitchen") for p in paths)
    assert {"doctor", "errors"} & set(app.router.commands) == {"errors"}  # doctor is off in this config
    await asyncio.sleep(0.05)
    app.stop.set()
    assert await asyncio.wait_for(task, 5) == 0
    assert app.dash_server.should_exit
