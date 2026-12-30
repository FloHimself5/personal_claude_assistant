#!/usr/bin/env python3
"""Regenerate the auto blocks in README.md (stats, readme-for marker) and docs/features.md (features table).

uv run python scripts/readme_refresh.py          # rewrite both files
uv run python scripts/readme_refresh.py --check  # exit 1 when the blocks are stale
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tomllib
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

FEATURES = ("<!-- auto:features -->", "<!-- /auto:features -->")
STATS = ("<!-- auto:stats -->", "<!-- /auto:stats -->")
FEATURES_DOC = ROOT / "docs/features.md"
MARKER = re.compile(r"<!-- readme-for: [^>]*-->")


def major_minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


def version_file(root: Path = ROOT) -> str | None:
    f = root / "VERSION"
    return f.read_text(encoding="utf-8").strip() if f.is_file() else None


def project_version(root: Path = ROOT) -> str:
    """The release version: the VERSION file (pyproject.toml and the Android app follow it)."""
    if (v := version_file(root)) is not None:
        return v
    return tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def app_version(root: Path = ROOT) -> str:
    if (v := version_file(root)) is not None:
        return v
    text = (root / "android/app/build.gradle.kts").read_text(encoding="utf-8")
    m = re.search(r'versionName\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "?"


def _first_sentence(doc: str | None) -> str:
    """The first sentence of a docstring, also when it runs over several lines."""
    first = " ".join((doc or "").strip().split("\n\n")[0].split())
    first = re.split(r"(?<=[^.\s][.!?])\s+(?=[A-Z`])", first, maxsplit=1)[0]
    return first.rstrip(".").replace("``", "`").replace("|", "/")


def builtin_features() -> list[tuple[str, str]]:
    """(name, one-line description) of each built-in feature."""
    from personal_claude_assistant.core.features_registry import BUILTIN

    rows = []
    for spec in BUILTIN:
        module, _, attr = spec.partition(":")
        mod = import_module(f"personal_claude_assistant.{module}")
        cls = getattr(mod, attr)
        own = cls.__doc__ if "__doc__" in vars(cls) else None
        rows.append((cls.name, _first_sentence(own) or _first_sentence(mod.__doc__)))
    return rows


def count_tools(root: Path = ROOT) -> int:
    return sum(
        len(re.findall(r"^\s*@tool\(", p.read_text(encoding="utf-8"), re.M))
        for p in (root / "src").rglob("*.py")
    )


def _grep_tests(root: Path) -> int:
    return sum(
        len(re.findall(r"def test_", p.read_text(encoding="utf-8")))
        for p in (root / "tests").rglob("test_*.py")
    )


def count_tests(root: Path = ROOT) -> int:
    """Real pytest collected count; falls back to a `def test_` grep if collection fails."""
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return _grep_tests(root)
    m = re.search(r"(\d+)(?:/\d+)? tests? collected", out)
    return int(m.group(1)) if m else _grep_tests(root)


def features_block(rows: list[tuple[str, str]]) -> str:
    lines = ["| Feature | What it does |", "|---|---|"]
    lines += [f"| `{name}` | {desc} |" for name, desc in rows]
    return "\n".join(lines)


def stats_block(root: Path = ROOT, n_features: int | None = None) -> str:
    n = n_features if n_features is not None else len(builtin_features())
    return (
        f"Version **{project_version(root)}** (Android app {app_version(root)}) · "
        f"{n} pluggable built-in features · about {count_tools(root)} MCP tools · "
        f"about {count_tests(root)} tests"
    )


def _replace(text: str, markers: tuple[str, str], body: str) -> str:
    start, end = markers
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
    if not pattern.search(text):
        return text
    return pattern.sub(lambda _: f"{start}\n{body}\n{end}", text, count=1)


def refresh_text(text: str, root: Path = ROOT, rows: list[tuple[str, str]] | None = None) -> str:
    rows = builtin_features() if rows is None else rows
    text = _replace(text, FEATURES, features_block(rows))
    if STATS[0] in text:  # counting the tests takes a while
        text = _replace(text, STATS, stats_block(root, len(rows)))
    marker = f"<!-- readme-for: {major_minor(project_version(root))} -->"
    return MARKER.sub(marker, text, count=1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="exit 1 if the auto blocks are stale")
    ap.add_argument("--readme", type=Path, default=None, help="only this file (default: README + docs)")
    args = ap.parse_args(argv)
    stale = 0
    for path in [args.readme] if args.readme else [ROOT / "README.md", FEATURES_DOC]:
        old = path.read_text(encoding="utf-8")
        new = refresh_text(old)
        if new == old:
            continue
        stale = 1
        if args.check:
            print(f"{path.name}: auto blocks are stale: run scripts/readme_refresh.py", file=sys.stderr)
        else:
            path.write_text(new, encoding="utf-8")
            print(f"updated {path}")
    return stale if args.check else 0


if __name__ == "__main__":
    sys.exit(main())
