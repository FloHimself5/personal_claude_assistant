"""Tool search: a core set of MCP tools stays loaded, the rest is deferred (agent.tool_search)."""

from datetime import datetime

import pytest
import yaml
from claude_agent_sdk import create_sdk_mcp_server, tool

from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.core.tool_search import (
    ALWAYS_LOAD,
    DEFAULT_CORE_TOOLS,
    TOOL_SEARCH_PROMPT,
    mark_always_load,
    search_env,
)
from personal_claude_assistant.util import child_env


@pytest.fixture(autouse=True)
def no_own_keys(monkeypatch):
    """The env assertions below look at the tool search variable only (own keys: test_child_env.py)."""
    monkeypatch.setattr(child_env, "withheld_env", lambda environ=None: {})
    monkeypatch.setattr("personal_claude_assistant.core.agent.withheld_env", lambda environ=None: {})


def _server(*names: str):
    def make(n: str):
        @tool(n, f"{n} tool", {"type": "object", "properties": {}})
        async def fn(args):
            return {"content": [{"type": "text", "text": n}]}

        return fn

    return create_sdk_mcp_server(name="x", tools=[make(n) for n in names]), [f"mcp__x__{n}" for n in names]


async def _listed(server) -> dict[str, dict]:
    entry = server["instance"].get_request_handler("tools/list")
    result = await entry.handler(None, entry.params_type())
    return {t.name: (t.meta or {}) for t in result.tools}


def _agent(tmp_path, server, **kw) -> MasterAgent:
    cfg = AgentConfig(workspace=tmp_path / "ws", **kw)
    return MasterAgent(cfg, SessionStore(tmp_path / "s.db"), extra_servers={"x": server})


async def test_core_tools_always_loaded_rest_deferred(tmp_path):
    server = _server("journey", "stock_add", "delegate")
    a = _agent(tmp_path, server)
    o = a._options(None, "P", None)
    assert "ToolSearch" in o.tools and "ToolSearch" in o.allowed_tools
    assert o.env == {"ENABLE_TOOL_SEARCH": "true"}
    meta = await _listed(o.mcp_servers["x"])
    assert meta["journey"].get(ALWAYS_LOAD) is True and meta["delegate"].get(ALWAYS_LOAD) is True
    assert ALWAYS_LOAD not in meta["stock_add"]  # deferred (the CLI default with tool search on)
    a._options(None, "P", None)  # idempotent: wrapping twice keeps one marker
    assert (await _listed(o.mcp_servers["x"]))["journey"] == {ALWAYS_LOAD: True}
    assert TOOL_SEARCH_PROMPT in a._build_prompt(datetime.now().astimezone())


async def test_core_tools_override(tmp_path):
    server = _server("journey", "stock_add")
    o = _agent(tmp_path, server, core_tools=["stock_add"])._options(None, "P", None)
    meta = await _listed(o.mcp_servers["x"])
    assert meta["stock_add"].get(ALWAYS_LOAD) is True and ALWAYS_LOAD not in meta["journey"]


async def test_off_restores_everything(tmp_path):
    server = _server("journey", "stock_add")
    a = _agent(tmp_path, server, tool_search="off")
    o = a._options(None, "P", None)
    assert o.tools == [] and "ToolSearch" not in o.allowed_tools
    assert o.env == {"ENABLE_TOOL_SEARCH": "false"}
    assert {"mcp__x__journey", "mcp__x__stock_add"} <= set(o.allowed_tools)
    assert all(ALWAYS_LOAD not in m for m in (await _listed(o.mcp_servers["x"])).values())
    assert TOOL_SEARCH_PROMPT not in a._build_prompt(datetime.now().astimezone())


def test_summary_call_has_no_tools_but_keeps_search_mode(tmp_path):
    o = _agent(tmp_path, _server("journey"))._options("sid", "P", None, summary=True)
    assert o.allowed_tools == [] and o.mcp_servers == {} and o.env == {"ENABLE_TOOL_SEARCH": "true"}


def test_config_modes():
    assert AgentConfig.model_validate(yaml.safe_load("tool_search: off")).tool_search == "off"
    assert AgentConfig.model_validate(yaml.safe_load("tool_search: on")).tool_search == "on"
    assert AgentConfig().tool_search == "on" and AgentConfig().core_tools is None
    assert search_env("auto") == {"ENABLE_TOOL_SEARCH": "auto"}
    assert {"delegate", "add_todo", "remember", "journey"} <= set(DEFAULT_CORE_TOOLS)


def test_mark_ignores_non_sdk_servers():
    assert mark_always_load({"type": "stdio", "command": "x"}, {"a"}) is False
