from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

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


def test_refresh_replaces_blocks_and_keeps_markers(tmp_path: Path) -> None:
    src = (
        "# T\n<!-- readme-for: 0.0 -->\n<!-- auto:features -->\nold\n<!-- /auto:features -->\n"
        "text\n<!-- auto:stats -->\nold\n<!-- /auto:stats -->\n"
    )
    readme = tmp_path / "README.md"
    readme.write_text(src)
    assert rr.main(["--check", "--readme", str(readme)]) == 1
    assert rr.main(["--readme", str(readme)]) == 0
    out = readme.read_text()
    assert "old" not in out
    for marker in (*rr.FEATURES, *rr.STATS):
        assert marker in out
    assert f"<!-- readme-for: {rr.major_minor(rr.project_version())} -->" in out
    assert "| `nightshift` |" in out
    assert rr.project_version() in out
    assert rr.main(["--check", "--readme", str(readme)]) == 0
