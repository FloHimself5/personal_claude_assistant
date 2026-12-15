"""The public-repo boundary: personal files (and their copies/backups) are git-ignored, templates are not."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

PERSONAL = [
    ".env",
    ".env.local",
    ".env.bak",
    "docker.env",
    "config.yaml",
    "config.yaml.bak",
    "config.yaml.2026-01-01",
    "agents.yaml",
    "agents.yaml.old",
    "instances.yaml",
    "private/notes.md",
    "workspace/MEMORY.md",
    "data/state.db",
    "state.db",
    "kitchen.db-wal",
    "kitchen.db-journal",
    "export.sqlite",
    "token.json",
    "credentials.json",
    "client_secret_1.json",
    "server.pem",
    "server.key",
    "release.jks",
    "android/app/release.keystore",
    "logs/assistant.log",
    "jarvis-data/instances/main/config.yaml",
    "NIGHT_REPORT.md",
]
TEMPLATES = [
    ".env.example",
    "docker.env.example",
    "config.example.yaml",
    "agents.example.yaml",
    "workspace.example/MEMORY.md",
    "README.md",
    "src/personal_claude_assistant/config.py",
]


def _ignored(paths: list[str]) -> set[str]:
    """Paths git would ignore (asks git itself, so nested rules and negations count)."""
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    r = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        cwd=ROOT,
        input="\n".join(paths),
        capture_output=True,
        text=True,
        timeout=20,
    )
    if r.returncode not in (0, 1):  # 0: some ignored, 1: none ignored
        pytest.skip(f"git check-ignore unavailable: {r.stderr.strip()[:100]}")
    return set(r.stdout.split("\n")) - {""}


def test_personal_files_are_git_ignored():
    assert sorted(set(PERSONAL) - _ignored(PERSONAL)) == []


def test_templates_are_not_ignored():
    assert sorted(_ignored(TEMPLATES)) == []


def test_docker_image_leaves_personal_files_out():
    rules = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    for name in (
        ".env",
        ".env.*",
        "docker.env",
        "config.yaml",
        "agents.yaml",
        "data/",
        "private/",
        "workspace/",
    ):
        assert name in rules, name
    assert "!.env.example" in rules  # the Dockerfile copies the template
    # stray personal files inside a copied folder (src/…): a rule without `**/` only covers the top level
    for name in ("*.db", "*.db-wal", "*.db-journal", "*.sqlite", "*.bak", "*.log", "*.pem", "*.key", ".env"):
        assert f"**/{name}" in rules, name
    for name in ("credentials*.json", "client_secret*.json", "token*.json"):
        assert f"**/{name}" in rules, name
