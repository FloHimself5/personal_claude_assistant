from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("readme_refresh", ROOT / "scripts/readme_refresh.py")
rr = importlib.util.module_from_spec(_spec)
sys.modules["readme_refresh"] = rr
_spec.loader.exec_module(rr)


def test_readme_matches_version() -> None:
    want = rr.major_minor(rr.project_version())
    m = re.search(r"<!-- readme-for: ([^ >]+) -->", (ROOT / "README.md").read_text())
    have = m.group(1) if m else None
    assert have == want, (
        f"Version bumped to {want}: refresh the README "
        "(run scripts/readme_refresh.py and review the Architecture section)"
    )


def test_refresh_replaces_blocks_and_keeps_markers(tmp_path: Path, monkeypatch) -> None:
    # collecting the real suite three times costs seconds; count_tests has its own tests below
    monkeypatch.setattr(rr, "count_tests", lambda root=ROOT: 123)
    src = (
        "# T\n<!-- readme-for: 0.0 -->\n<!-- auto:features -->\nstale text\n<!-- /auto:features -->\n"
        "text\n<!-- auto:stats -->\nstale text\n<!-- /auto:stats -->\n"
    )
    readme = tmp_path / "README.md"
    readme.write_text(src)
    assert rr.main(["--check", "--readme", str(readme)]) == 1
    assert rr.main(["--readme", str(readme)]) == 0
    out = readme.read_text()
    assert "stale text" not in out
    for marker in (*rr.FEATURES, *rr.STATS):
        assert marker in out
    assert f"<!-- readme-for: {rr.major_minor(rr.project_version())} -->" in out
    assert "| `nightshift` |" in out
    assert rr.project_version() in out
    assert "about 123 tests" in out
    assert rr.main(["--check", "--readme", str(readme)]) == 0


def _tests_root(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    body = "def test_one(): ...\ndef test_two(): ...\n"
    (tmp_path / "tests" / "test_a.py").write_text(body, encoding="utf-8")
    return tmp_path


def test_count_tests_reads_the_pytest_summary(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout="tests/test_a.py: 2\n\n41 tests collected in 0.10s\n")

    monkeypatch.setattr(rr.subprocess, "run", fake_run)
    assert rr.count_tests(_tests_root(tmp_path)) == 41
    assert "--collect-only" in calls[0]


def test_count_tests_falls_back_to_grep(tmp_path: Path, monkeypatch) -> None:
    root = _tests_root(tmp_path)
    monkeypatch.setattr(rr.subprocess, "run", lambda cmd, **kw: SimpleNamespace(stdout="no summary"))
    assert rr.count_tests(root) == 2

    def boom(cmd, **kw):
        raise OSError("no python")

    monkeypatch.setattr(rr.subprocess, "run", boom)
    assert rr.count_tests(root) == 2
