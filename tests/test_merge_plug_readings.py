from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

from personal_claude_assistant.plugs.readings import ReadingsStore

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("mpr", ROOT / "scripts/merge_plug_readings.py")
mpr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mpr)


def _db(tmp_path: Path) -> Path:
    p = tmp_path / "plugs.db"
    s = ReadingsStore(p)
    for plug in ("Old", "Old", "New", "Other"):
        s.add({"name": plug, "reachable": True, "power_w": 1.0})
    s.close()
    return p


def _counts(p: Path) -> dict[str, int]:
    db = sqlite3.connect(str(p))
    try:
        return dict(db.execute("SELECT plug, COUNT(*) FROM readings GROUP BY plug"))
    finally:
        db.close()


def test_dry_run_changes_nothing(tmp_path: Path) -> None:
    p = _db(tmp_path)
    assert mpr.merge(p, "Old", "New") == {"from_rows": 2, "to_rows": 1}
    assert _counts(p) == {"Old": 2, "New": 1, "Other": 1}
    assert not list(tmp_path.glob("*.bak-*"))


def test_apply_backs_up_and_is_idempotent(tmp_path: Path) -> None:
    p = _db(tmp_path)
    r = mpr.merge(p, "Old", "New", apply=True)
    assert r["moved"] == 2 and r["to_rows"] == 3 and r["from_rows"] == 0
    assert _counts(p) == {"New": 3, "Other": 1}
    assert len(list(tmp_path.glob("*.bak-*"))) == 1
    assert mpr.merge(p, "Old", "New", apply=True) == {"from_rows": 0, "to_rows": 3}
    assert _counts(p) == {"New": 3, "Other": 1}
