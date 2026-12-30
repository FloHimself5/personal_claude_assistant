"""MCP servers of the really wired app: no two share a name (the later one would silently replace the other),
so every tool Jarvis may call exists. Offline, on the feature-complete config of the boot test."""

from collections import Counter

import pytest
import yaml
from test_app_boot import home  # noqa: F401 - fixture

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.config import Settings, load_settings
from personal_claude_assistant.core.feature import ChatRef
from personal_claude_assistant.core.kiosk import KIOSK_TOOLS
from personal_claude_assistant.wiring.assemble import build_agent
from personal_claude_assistant.wiring.core import build_core
from personal_claude_assistant.wiring.tools import build_tools

CHAT = "app:owner1"
FILES_TOOLS = {
    f"mcp__files__{n}"
    for n in ("send_file", "task_save", "open_on_mac")
    + ("files_find", "files_rename", "files_move", "files_delete")
}
CHAT_AWARE = {"location", "music"}
"""Known, on purpose: the per-turn server is the same one again, with buttons for the asking chat."""
NEEDS_SETUP = {
    "mail_listener",
    "doctor",
    "connectivity",
    "secrets",
    "update_canary",
    "desktop",
    "discord_board",
}


@pytest.fixture
async def app(home, monkeypatch):  # noqa: F811
    """The wired app with every feature on that needs no setup of its own."""
    from personal_claude_assistant.tts.service import TtsService

    monkeypatch.setattr(TtsService, "__init__", lambda self, cfg, out_dir: setattr(self, "cfg", cfg))
    path = home / "config.yaml"
    cfg = yaml.safe_load(path.read_text())
    for name, field in Settings.model_fields.items():
        if "enabled" in getattr(field.annotation, "model_fields", {}) and name not in NEEDS_SETUP:
            cfg.setdefault(name, {"enabled": True})
    path.write_text(yaml.safe_dump(cfg))
    settings = load_settings("config.yaml")
    devices = DeviceStore(settings.data_dir / "app.db")  # a paired phone: routines need a target
    assert devices.redeem(devices.new_code("owner1")[0], "test phone") is not None
    devices.close()
    app = build_core(settings)
    build_tools(app)
    build_agent(app)
    return app


async def listed(servers) -> set[str]:
    out = set()
    for name, server in servers.items():
        entry = server["instance"].get_request_handler("tools/list")
        result = await entry.handler(None, entry.params_type())
        out |= {f"mcp__{name}__{t.name}" for t in result.tools}
    return out


async def test_no_two_servers_share_a_name(app, caplog):
    always, per_turn = app.agent._servers, app.turn_servers(CHAT)[0]
    assert set(always) & set(per_turn) <= CHAT_AWARE  # else the per-turn server hides the other one's tools
    for name in set(always) & set(per_turn):
        assert await listed({name: always[name]}) == await listed({name: per_turn[name]}), name
    chat = ChatRef("app", "owner1", CHAT)
    names = Counter(n for a in app.features for n in a.feature.mcp_servers())
    names.update(n for a in app.features for n in a.feature.turn_servers(chat))
    assert not [n for n, count in names.items() if count > 1 and n not in CHAT_AWARE]
    boot = [r.getMessage() for r in caplog.get_records("setup")]
    assert not [
        m for m in boot if "already exists: skipped" in m
    ]  # a feature clashing with a built-in server

    # a clash anywhere else shows up as an allowed tool that no attached server has
    options = app.agent._options(None, "P", None, session_key=CHAT)
    allowed = {t for t in options.allowed_tools if t.startswith("mcp__")}
    rules_only = {"mcp__plugs__plug_rule_pause"}  # there only when plug rules are configured
    assert allowed - rules_only == await listed(options.mcp_servers)


async def test_chat_has_all_files_tools_and_the_kiosk_none(app):
    options = app.agent._options(None, "P", None, session_key=CHAT)
    assert FILES_TOOLS <= await listed(options.mcp_servers)
    assert FILES_TOOLS <= set(options.allowed_tools)

    assert not FILES_TOOLS & KIOSK_TOOLS
    kiosk = app.agent._options(None, "P", None, session_key="app:kiosk:1")
    assert "files" not in kiosk.mcp_servers and not FILES_TOOLS & set(kiosk.allowed_tools)
