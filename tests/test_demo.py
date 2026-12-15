"""Demo mode (screenshots): active only for JARVIS_DEMO=1 + instance demo; the seeder refuses real tokens."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from personal_claude_assistant import demo

SEED = Path(__file__).resolve().parents[1] / "scripts" / "screenshots" / "seed_demo.py"
spec = importlib.util.spec_from_file_location("seed_demo", SEED)
seed_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed_demo)  # type: ignore[union-attr]


def settings(name: str):
    return SimpleNamespace(instance=SimpleNamespace(name=name))


def test_demo_only_for_instance_demo_with_env(monkeypatch):
    monkeypatch.setenv("JARVIS_DEMO", "1")
    assert demo.active(settings("demo"))
    assert not demo.active(settings("alice"))
    assert demo.now_fn(settings("alice")) is None
    assert demo.agent_class(settings("alice"), dict) is dict
    monkeypatch.delenv("JARVIS_DEMO")
    assert not demo.active(settings("demo"))
    assert demo.agent_class(settings("demo"), dict) is dict


def test_demo_clock_is_fixed(monkeypatch):
    monkeypatch.setenv("JARVIS_DEMO", "1")
    now = demo.now_fn(settings("demo"))()
    assert (now.hour, now.minute) == (9, 41)


def test_install_is_noop_outside_demo(monkeypatch):
    monkeypatch.delenv("JARVIS_DEMO", raising=False)
    app = SimpleNamespace(settings=settings("demo"), cal_client=None, transit=None, home=None)
    demo.install(app)
    assert app.cal_client is None and app.transit is None


async def test_demo_agent_never_calls_a_model(monkeypatch):
    class Real:
        async def run(self, *a, **k):
            raise AssertionError("real agent called")

    monkeypatch.setenv("JARVIS_DEMO", "1")
    agent = demo.agent_class(settings("demo"), Real)()
    reply = await agent.run("k", "please add to my shopping list")
    assert "shopping list" in reply.text


@pytest.mark.parametrize(
    "line",
    [
        "DISCORD_TOKEN=MTIzNDU2Nzg5.abcdef.ghijklmnop",
        "ANTHROPIC_API_KEY=sk-ant-api03-xyz",
        "ZEPP_PASSWORD=hunter2",
    ],
)
def test_seed_refuses_real_looking_secrets(tmp_path, line):
    env = tmp_path / ".env"
    env.write_text(f"# x\n{line}\n")
    with pytest.raises(seed_demo.RefusedError):
        seed_demo.check_env_file(env)


def test_seed_accepts_placeholders(tmp_path):
    env = tmp_path / ".env"
    env.write_text("DISCORD_TOKEN=\nANTHROPIC_API_KEY=demo-key\nOTHER=plain\n")
    seed_demo.check_env_file(env)
    seed_demo.check_env_file(tmp_path / "missing.env")


def test_seed_refuses_shared_demo(tmp_path):
    (tmp_path / "instances.yaml").write_text("instances: []\nshared:\n  kitchen: [alice, demo]\n")
    with pytest.raises(seed_demo.RefusedError):
        seed_demo.check_root(tmp_path)
    (tmp_path / "instances.yaml").write_text("instances: []\nshared:\n  kitchen: [alex, sam]\n")
    seed_demo.check_root(tmp_path)


def test_demo_config_has_no_outbound_features():
    cfg = seed_demo.demo_config(Path("."))
    assert cfg["channels"]["discord"]["enabled"] is False
    assert cfg["notify"]["target"] == "app" and cfg["app"]["enabled"] is True
    assert cfg["instance"]["name"] == "demo"
    assert all(cfg[k]["enabled"] is False for k in ("calendar", "transit", "driving", "commute", "tts"))


def test_seed_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(seed_demo, "refuse_if_running", lambda port=0: None)
    assert seed_demo.main(["--root", str(tmp_path)]) == 0
    home = tmp_path / "instances" / "demo"
    assert (home / "data" / "app.db").exists() and (home / "data" / "kitchen.db").exists()
    assert "shared" not in (tmp_path / "instances.yaml").read_text()
