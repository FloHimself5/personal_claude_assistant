"""scripts/update_models.py: only old model IDs change, comments and layout stay, dry run by default."""

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

_spec = importlib.util.spec_from_file_location(
    "update_models", Path(__file__).parent.parent / "scripts" / "update_models.py"
)
um = importlib.util.module_from_spec(_spec)
sys.modules["update_models"] = um
_spec.loader.exec_module(um)

CONFIG = """\
# claude-sonnet-5-5 was my first model
agent:
  model:   "claude-sonnet-5-5"   # 🐌 chat, was claude-sonnet-5-5
  models: {haiku: claude-haiku-5-5, sonnet: claude-sonnet-5-5}
  summary_model: haiku

delegation:
  registry: my-agents.yaml
  models:
    opus: claude-opus-5-5-20260901
routines:
  compose_model: 'claude-sonnet-5-5[1m]'
credits:
  prices:
    claude-sonnet-5-5: {input: 2, output: 10}
notes:
  text: claude-sonnet-5-5
"""
AGENTS = """\
agents:
  mail:
    path: ~/mail
    model: claude-sonnet-5-5
    models: {draft: sonnet, deep: claude-opus-5-6}
    instructions: Never mention claude-opus-5-5.
"""


@pytest.fixture
def inst(tmp_path):
    (tmp_path / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "my-agents.yaml").write_text(AGENTS, encoding="utf-8")
    return tmp_path


def test_dry_run_lists_and_writes_nothing(inst, capsys):
    assert um.main([str(inst)]) == 0
    out = capsys.readouterr().out
    assert "line 3: claude-sonnet-5-5 -> claude-sonnet-5-6" in out and "dry run" in out
    assert "config.yaml: 4 old" in out and "my-agents.yaml: 1 old" in out
    assert sorted(p.name for p in inst.iterdir()) == ["config.yaml", "my-agents.yaml"]
    assert (inst / "config.yaml").read_text(encoding="utf-8") == CONFIG


def test_apply_changes_only_the_ids(inst):
    (inst / "config.yaml").chmod(0o600)
    assert um.main([str(inst), "--apply"]) == 0
    new = (inst / "config.yaml").read_text(encoding="utf-8")
    pairs = [(a, b) for a, b in zip(CONFIG.splitlines(), new.splitlines(), strict=True) if a != b]
    assert pairs == [
        (
            '  model:   "claude-sonnet-5-5"   # 🐌 chat, was claude-sonnet-5-5',
            '  model:   "claude-sonnet-5-6"   # 🐌 chat, was claude-sonnet-5-5',
        ),
        (
            "  models: {haiku: claude-haiku-5-5, sonnet: claude-sonnet-5-5}",
            "  models: {haiku: claude-haiku-5-5, sonnet: claude-sonnet-5-6}",
        ),
        ("    opus: claude-opus-5-5-20260901", "    opus: claude-opus-5-6"),
        ("  compose_model: 'claude-sonnet-5-5[1m]'", "  compose_model: 'claude-sonnet-5-6[1m]'"),
    ]
    assert (inst / "config.yaml").stat().st_mode & 0o777 == 0o600
    agents = yaml.safe_load((inst / "my-agents.yaml").read_text(encoding="utf-8"))["agents"]["mail"]
    assert agents["model"] == "claude-sonnet-5-6" and agents["models"]["draft"] == "sonnet"
    assert agents["instructions"].endswith("claude-opus-5-5.")
    backups = {p.name.split(".bak-")[0]: p.read_text(encoding="utf-8") for p in inst.glob("*.bak-*")}
    assert backups == {"config.yaml": CONFIG, "my-agents.yaml": AGENTS}


def test_second_run_changes_nothing(inst, capsys):
    um.main([str(inst), "--apply"])
    capsys.readouterr()
    assert um.main([str(inst), "--apply"]) == 0
    assert "0 old" in capsys.readouterr().out and len(list(inst.glob("*.bak-*"))) == 2


def test_line_endings_and_anchors_survive():
    text = "agent:\r\n  model: &m claude-sonnet-5-5\r\nmemo:\r\n  model: *m\r\n"
    new, changes = um.update_text(text)
    assert new == text.replace("5-5", "5-6") and len(changes) == 1
    assert um.update_text("") == ("", []) and um.update_text("# only a comment\n")[1] == []


def test_missing_file(tmp_path, capsys):
    assert um.main([str(tmp_path / "nope.yaml")]) == 2


def test_the_examples_are_current():
    root = Path(__file__).parent.parent
    for name in ("config.example.yaml", "agents.example.yaml"):
        assert um.update_text((root / name).read_text(encoding="utf-8"))[1] == []
