"""The public-repo boundary: personal files (and their copies/backups) are git-ignored, templates are not."""

from __future__ import annotations

import re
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
    "instances.yaml.old",
    "instances/main/data/kitchen.db.pre-share",
    "instances/main/plans/ideas.md.pre-share",
    "backups/main-premigrate-20260101-000000.tar.gz",
    "private/notes.md",
    "workspace/MEMORY.md",
    "data/state.db",
    "state.db",
    "kitchen.db-wal",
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


# --- tracked text: no home folders, no real mail addresses ---------------------------------------

_HOME = re.compile(r"(?:/Users/|/home/|[A-Za-z]:[\\/]+Users[\\/]+)([A-Za-z0-9._-]+)")
HOME_NAMES = {"someone", "x", "y", "o", "jarvis", "hue"}
"""Placeholder accounts in tests and docs, the container user, and the `/home/hue/...` API route."""
_MAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@(?!\dx\.)((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![A-Za-z0-9-])"
)
"""A mail address; `icon@2x.png` is a file name."""
RESERVED = (
    "example",
    "test",
    "invalid",
    "localhost",
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",  # the public commit address GitHub hands out
    "group.calendar.google.com",  # calendar ids look like addresses
)
"""Domains (and their subdomains) that never lead to a person's mailbox (RFC 2606 / 6761, service ids)."""
MAIL_OK = {
    "git@github.com",
    "noreply@dhl.de",
    "a@b.de",
    "a@b.com",
    "a@x.de",
    # webmail senders in the mail tests (the triage treats webmail domains as people): generic names only
    "friend@gmail.com",
    "sam@gmail.com",
    "jonas@gmail.com",
}
"""Addresses outside the reserved domains that are tracked on purpose (lower case). Add a new one only
when it is a placeholder or a public service address, never a real person's."""


def _tracked_text() -> list[tuple[str, str]]:
    """(path, text) of every tracked text file (asks git, so ignored personal files are never read)."""
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        pytest.skip(f"git ls-files unavailable: {r.stderr.strip()[:100]}")
    out = []
    for name in r.stdout.split("\0"):
        if not name or name == "uv.lock":
            continue
        try:
            raw = (ROOT / name).read_bytes()
        except OSError:
            continue
        if b"\0" not in raw:
            out.append((name, raw.decode("utf-8", errors="replace")))
    return out


def _reserved(domain: str) -> bool:
    domain = domain.lower()
    return any(domain == r or domain.endswith("." + r) for r in RESERVED)


def test_tracked_files_name_no_home_folder():
    found = sorted(
        {
            f"{name}: {m[0]}"
            for name, text in _tracked_text()
            for m in _HOME.finditer(text)
            if m[1] not in HOME_NAMES
        }
    )
    assert found == []


def test_tracked_files_hold_no_real_mail_address():
    found = sorted(
        {
            f"{name}: {m[0]}"
            for name, text in _tracked_text()
            for m in _MAIL.finditer(text)
            if not _reserved(m[1]) and m[0].lower() not in MAIL_OK
        }
    )
    assert found == []


def test_tracked_files_do_not_name_this_machine():
    """Whoever runs the tests: their home folder must not sit in a tracked file. Only file names are
    reported, so a failure does not repeat the path."""
    home = str(Path.home())
    if Path.home().name in HOME_NAMES | {"root", "runner", "user", "ubuntu", "pi"} or len(home) < 8:
        pytest.skip("generic account name")
    assert sorted(name for name, text in _tracked_text() if home in text) == []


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
