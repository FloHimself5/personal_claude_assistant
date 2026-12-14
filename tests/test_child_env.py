"""The Claude CLI child processes get the assistant's own keys empty (util/child_env.py)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.instances import secrets_state
from personal_claude_assistant.util import child_env

SRC = Path(__file__).resolve().parents[1] / "src" / "personal_claude_assistant"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(child_env, "_configured", set())
    for name in child_env.OWN_KEYS:
        monkeypatch.delenv(name, raising=False)


def test_only_keys_that_are_set_are_handed_over_empty():
    env = {
        "DISCORD_TOKEN": "abc",
        "ZEPP_EMAIL": "",
        "PATH": "/bin",
        "ANTHROPIC_API_KEY": "k",
        "TS_AUTHKEY": "t",
    }
    assert child_env.withheld_env(env) == {"DISCORD_TOKEN": "", "TS_AUTHKEY": ""}
    assert child_env.withheld_env({}) == {}


def test_names_from_config_are_withheld_but_never_the_claude_login():
    settings = SimpleNamespace(
        mail_listener=SimpleNamespace(user_env="MAIL_USER", password_env=None),
        plugs=SimpleNamespace(
            devices=[
                SimpleNamespace(user_env="", password_env="PLUG_PW"),
                SimpleNamespace(user_env="ANTHROPIC_API_KEY", password_env="CLAUDE_CODE_OAUTH_TOKEN"),
                SimpleNamespace(user_env="not a name", password_env="PATH=x"),
            ]
        ),
    )
    assert child_env.configured_names(settings)[:2] == ["MAIL_USER", "PLUG_PW"]
    child_env.register(child_env.configured_names(settings))
    env = {
        "MAIL_USER": "u",
        "PLUG_PW": "p",
        "ANTHROPIC_API_KEY": "k",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
        "not a name": "x",
        "HOME": "/h",
    }
    assert child_env.withheld_env(env) == {"MAIL_USER": "", "PLUG_PW": ""}
    assert child_env.configured_names(SimpleNamespace()) == []


def test_load_settings_registers_the_configured_names(tmp_path, monkeypatch):
    from personal_claude_assistant.config import load_settings

    (tmp_path / "config.yaml").write_text(
        "mail_listener: {user_env: NIGHT_MAIL_USER, password_env: NIGHT_MAIL_PW}\n"
        "plugs: {devices: [{name: desk, host: plug.invalid, password_env: NIGHT_PLUG_PW}]}\n",
        encoding="utf-8",
    )
    load_settings(tmp_path / "config.yaml")
    for name in ("NIGHT_MAIL_USER", "NIGHT_MAIL_PW", "NIGHT_PLUG_PW"):
        monkeypatch.setenv(name, "x")
    assert child_env.withheld_env() == {"NIGHT_MAIL_PW": "", "NIGHT_MAIL_USER": "", "NIGHT_PLUG_PW": ""}


def test_chat_agent_and_delegated_agents_start_the_cli_without_own_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "abc")
    monkeypatch.setenv("DASHBOARD_TOKEN", "def")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "keep")
    blank = {"DASHBOARD_TOKEN": "", "DISCORD_TOKEN": ""}

    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), SessionStore(tmp_path / "s.db"))
    for summary in (False, True):
        env = agent._options(None, "P", None, summary=summary).env
        assert {k: v for k, v in env.items() if k != "ENABLE_TOOL_SEARCH"} == blank
        assert "ENABLE_TOOL_SEARCH" in env

    folder = tmp_path / "proj"
    folder.mkdir()
    spec = AgentSpec(name="a", path=folder, tools=["Read", "Bash"])
    store = JobStore(tmp_path / "state.db")
    manager = JobManager({"a": spec}, store, DelegationLimits(), SimpleNamespace(), None)
    assert manager._build_options(store.create("a", "t", "d", "1"), spec, hooks=None).env == blank


def test_every_secret_the_code_reads_from_the_environment_is_on_the_list():
    """A new ``os.environ.get("X_TOKEN")`` must be added to OWN_KEYS (or it reaches every agent's shell)."""
    console = {name for name, _ in secrets_state.ENV_KEYS} - {"ANTHROPIC_API_KEY"}
    assert console <= set(child_env.OWN_KEYS)
    read = re.compile(r"""os\.(?:environ\.get|getenv|environ)\s*[\(\[]\s*["']([A-Z0-9_]+)["']""")
    secret = re.compile(r"TOKEN|PASSWORD|SECRET|_KEY$|_USER$|_EMAIL$")
    found = set()
    for path in SRC.rglob("*.py"):
        found |= {n for n in read.findall(path.read_text(encoding="utf-8")) if secret.search(n)}
    assert found - {"ANTHROPIC_API_KEY"} <= set(child_env.OWN_KEYS), sorted(found - set(child_env.OWN_KEYS))
