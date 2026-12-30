from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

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
        "(run scripts/readme_refresh.py and review what it does, the limits and the quick start)"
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


def test_both_files_are_refreshed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(rr, "ROOT", tmp_path)
    monkeypatch.setattr(rr, "FEATURES_DOC", tmp_path / "features.md")
    monkeypatch.setattr(rr, "stats_block", lambda root, n: "about 123 tests")
    monkeypatch.setattr(rr, "project_version", lambda root: "0.8.4")
    (tmp_path / "README.md").write_text("<!-- auto:stats -->\nold\n<!-- /auto:stats -->\n")
    (tmp_path / "features.md").write_text("<!-- auto:features -->\nold\n<!-- /auto:features -->\n")
    assert rr.main(["--check"]) == 1
    assert rr.main([]) == 0
    assert "about 123 tests" in (tmp_path / "README.md").read_text()
    assert "| `nightshift` |" in (tmp_path / "features.md").read_text()
    assert rr.main(["--check"]) == 0


def test_feature_descriptions_are_whole_sentences() -> None:
    assert (
        rr._first_sentence("Rings the phone\nwhen asked. More text.\n\nDetails.")
        == "Rings the phone when asked"
    )
    assert rr._first_sentence("Notes (`a | b`), see docs/x.md") == "Notes (`a / b`), see docs/x.md"


def test_real_files_hold_their_markers() -> None:
    assert all(m in (ROOT / "README.md").read_text(encoding="utf-8") for m in rr.STATS)
    assert all(m in rr.FEATURES_DOC.read_text(encoding="utf-8") for m in rr.FEATURES)


PAGES = [
    ROOT / "README.md",
    *(ROOT / f for f in ("CONTRIBUTING.md", "PLAN.md", "PRIVACY.md", "SECURITY.md", "THIRD_PARTY.md")),
    ROOT / "android/README.md",
    *sorted((ROOT / "docs").glob("**/*.md")),
]
IMAGES = ROOT / "docs/images"


def _local_targets(text: str) -> set[str]:
    found = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|srcset)="([^"]+)"', text)
    return {t.split("#")[0] for t in found if not re.match(r"https?:|#|mailto:", t)}


def _missing(pictures: bool) -> list[str]:
    out = []
    for page in PAGES:
        for t in _local_targets(page.read_text(encoding="utf-8")):
            target = (page.parent / t).resolve()
            if target.is_relative_to(IMAGES) == pictures and not target.exists():
                out.append(f"{page.relative_to(ROOT)}: {t}")
    return out


def test_links_between_the_pages_work() -> None:
    assert not _missing(pictures=False)


@pytest.mark.skipif(not (IMAGES / "README.md").exists(), reason="the pictures are not there yet")
def test_pictures_exist() -> None:
    assert not _missing(pictures=True)


def test_every_page_is_in_the_index() -> None:
    index = (ROOT / "docs/README.md").read_text(encoding="utf-8")
    assert not [
        p.name for p in (ROOT / "docs").glob("*.md") if p.name != "README.md" and f"]({p.name})" not in index
    ]


def test_every_picture_has_an_alt_text() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "![](" not in text
    assert all(re.search(r'alt="[^"]{15,}"', tag) for tag in re.findall(r"<img [^>]*>", text))


def test_the_template_starts_without_discord() -> None:
    """The quick start copies the example files and starts: no token, and nothing set up on the machine."""
    cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    assert cfg["channels"]["discord"]["enabled"] is False
    assert cfg["app"]["enabled"] is True and cfg["notify"]["target"] == "app"
    assert cfg["connectivity"]["enabled"] is False and cfg["connectivity"]["manage_serve"] is False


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
