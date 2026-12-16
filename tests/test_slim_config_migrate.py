"""Slim-install config migration: pins `enabled: true`, keeps comments, never overrides an explicit value."""

import importlib.util
import sys
from pathlib import Path

import yaml

_spec = importlib.util.spec_from_file_location(
    "slim_config_migrate", Path(__file__).parent.parent / "scripts" / "slim_config_migrate.py"
)
mig = importlib.util.module_from_spec(_spec)
sys.modules["slim_config_migrate"] = mig
_spec.loader.exec_module(mig)

SAMPLE = """\
# my config
channels:
  discord:
    enabled: true   # keep me

notes:        # quick notes
  # a comment inside
  journal_enabled: true

lists:
  enabled: false   # deliberately off
memo: {}
routines:
  enabled: true
  briefing: "07:00"
"""


def test_pins_missing_and_keeps_comments_and_explicit_false():
    out, pinned, warn = mig.migrate_text(SAMPLE, ["notes", "lists", "memo", "care", "routines.mail_review"])
    data = yaml.safe_load(out)
    assert data["notes"] == {"journal_enabled": True, "enabled": True}
    assert data["lists"]["enabled"] is False  # never overridden
    assert data["memo"] == {"enabled": True}
    assert data["care"] == {"enabled": True}
    assert data["routines"]["mail_review"] == {"enabled": True}
    assert data["routines"]["briefing"] == "07:00"
    assert "lists" not in pinned and not warn
    for c in ("# my config", "# keep me", "# quick notes", "# a comment inside", "# deliberately off"):
        assert c in out


def test_idempotent():
    once, _, _ = mig.migrate_text(SAMPLE, mig.DEFAULT_FEATURES)
    twice, pinned, _ = mig.migrate_text(once, mig.DEFAULT_FEATURES)
    assert twice == once and pinned == []


def test_default_list_has_all_names():
    assert len(mig.DEFAULT_FEATURES) == 29 and "overview" in mig.DEFAULT_FEATURES


def test_dry_run_leaves_file(tmp_path, capsys):
    p = tmp_path / "config.yaml"
    p.write_text(SAMPLE)
    assert mig.main([str(p), "--features", "care"]) == 0
    assert p.read_text() == SAMPLE
    o = capsys.readouterr().out
    assert "+care:" in o and "uv sync --extra all" in o
    assert list(tmp_path.iterdir()) == [p]


def test_apply_writes_backup(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(SAMPLE)
    assert mig.main([str(p), "--features", "care,notes", "--apply"]) == 0
    backups = [f for f in tmp_path.iterdir() if ".bak-" in f.name]
    assert len(backups) == 1 and backups[0].read_text() == SAMPLE
    assert yaml.safe_load(p.read_text())["care"]["enabled"] is True


def test_features_file_and_inline_value_warning(tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("care  # x\nnotes ideas\n")
    p = tmp_path / "c.yaml"
    p.write_text("ideas: {a: 1}\n")
    assert mig.main([str(p), "--features-file", str(f), "--apply"]) == 0
    d = yaml.safe_load(p.read_text())
    assert d["care"]["enabled"] and d["notes"]["enabled"] and d["ideas"] == {"a": 1}


def test_from_diff_paths():
    old = "class A(BaseModel):\n    enabled: bool = True\n\n\n"
    old += "class B(BaseModel):\n    enabled: bool = True\n\n\n"
    new = old.replace("A(BaseModel):\n    enabled: bool = True", "A(BaseModel):\n    enabled: bool = False")
    root = "class Settings(BaseModel):\n    a: A = x\n    b: B = x\n"
    before, after = mig._paths(old + root), mig._paths(new + root)
    assert [k for k, v in before.items() if v and after[k] is False] == ["a"]
