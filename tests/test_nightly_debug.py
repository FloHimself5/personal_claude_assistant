"""Nightly self-check: grouping/ranking, skip ignored, one summary card, nothing new, lock."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from personal_claude_assistant.config import NightlyDebugConfig
from personal_claude_assistant.debugger.nightly import (
    FileLock,
    NightlyDebug,
    NightlyStore,
    collect,
)
from personal_claude_assistant.diagnostics.tracker import ErrorStore, fingerprint

NOW = datetime(2026, 12, 10, 4, 15).astimezone()


class FakeDebugger:
    def __init__(self, fix_for: set[str] | None = None) -> None:
        self.started: list[dict] = []
        self.fixes: dict[str, SimpleNamespace] = {}
        self.fix_for = fix_for or set()
        self.applied: list[str] = []
        self.bridge = SimpleNamespace(
            report_of=lambda job: SimpleNamespace(
                status="ok", headline=f"cause of {job.id}", counts={"confidence": "high"}, details=""
            )
        )

    async def start_investigation(self, channel, chat_id, error_id=None, description="", silent=False, **kw):
        self.started.append({"error_id": error_id, "description": description, "silent": silent})
        return SimpleNamespace(id=f"j{len(self.started)}", status="done", report=""), "ok"

    async def wait_finished(self, job_id, poll=2.0, timeout=0):
        return SimpleNamespace(id=job_id, status="done", report="")

    async def prepare_fix(self, diag_id):
        if self.started and diag_id in self.fix_for:
            self.fixes[diag_id] = SimpleNamespace(
                id=diag_id, job_id="f" + diag_id, committed=True, done=False
            )
        return ""

    async def apply(self, fid):
        self.applied.append(fid)

    async def discard(self, fid):
        return ""


def _setup(tmp_path: Path, debugger=None, lock: FileLock | None = None, n_errors=(5, 2, 9, 1)):
    errors = ErrorStore(tmp_path / "state.db")
    words = ["alpha", "bravo", "charlie", "delta"]
    for word, n in zip(words, n_errors, strict=False):
        for _ in range(n):
            msg = f"boom {word}"
            errors.record("kitchen", fingerprint("", msg), msg, now=NOW - timedelta(hours=1))
    posts: list[tuple] = []

    async def post(text, actions, card):
        posts.append((text, actions, card))

    dbg = debugger or FakeDebugger()
    night = NightlyDebug(
        NightlyDebugConfig(max_issues=2),
        dbg,
        errors,
        NightlyStore(tmp_path / "state.db"),
        tmp_path / "logs",
        post,
        ("app", "chat"),
        lock or FileLock(tmp_path / "locks" / "n.lock"),
        clock=lambda: NOW,
        poll=0.001,
    )
    return night, dbg, posts, errors


def test_collect_ranks_and_skips_ignored(tmp_path):
    night, _, _, errors = _setup(tmp_path)
    issues = collect(errors, tmp_path / "logs", set(), NOW)
    assert [i.count for i in issues] == [9, 5, 2, 1]
    skip = {issues[0].fingerprint}
    assert collect(errors, tmp_path / "logs", skip, NOW)[0].count == 5


def test_log_errors_grouped_and_redacted(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    day = NOW.date().isoformat()
    ts = (NOW - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    lines = []
    for _ in range(3):
        lines += [
            f"{ts},123 ERROR   personal_claude_assistant.kitchen.x: lookup failed token=abcdef123456789",
            "Traceback (most recent call last):",
            "ValueError: bad",
        ]
    (logs / f"assistant-{day}.log").write_text("\n".join(lines) + "\n")
    errors = ErrorStore(tmp_path / "state.db")
    out = collect(errors, logs, set(), NOW)
    assert len(out) == 1 and out[0].count == 3 and out[0].component == "kitchen"
    assert "abcdef123456789" not in out[0].message


async def test_one_summary_card(tmp_path):
    night, dbg, posts, _ = _setup(tmp_path, FakeDebugger(fix_for={"j1"}))
    assert await night.run_once() == "posted"
    assert len(dbg.started) == 2 and all(s["silent"] for s in dbg.started)
    assert len(posts) == 1
    text, actions, card = posts[0]
    assert card.sections[0].lines[0].startswith("1.") and "fix ready" in card.sections[0].lines[0]
    assert "needs you" in card.sections[0].lines[1]
    assert {"Apply 1", "Discard 1", "Ignore this error 1", "Ignore this error 2"} <= set(actions)
    await actions["Apply 1"]()
    assert dbg.applied == ["j1"]
    await actions["Ignore this error 2"]()
    # handled + ignored fingerprints are not picked up the next night
    assert await night.run_once() == "posted"  # remaining two errors
    assert await night.run_once() == "nothing"


async def test_summary_hides_home_folder_and_coordinates(tmp_path):
    night, _, posts, errors = _setup(tmp_path, n_errors=())
    msg = "no route from 52.123456,13.987654 (see /home/someone/app/x.py)"
    errors.record("driving", fingerprint("", msg), msg, now=NOW - timedelta(hours=1))
    assert await night.run_once() == "posted"
    text, _, card = posts[0]
    assert "no route from <coords> (see ~/app/x.py)" in text
    assert "someone" not in text + card.sections[0].lines[0] and "52.1234" not in text


async def test_nothing_new_posts_nothing(tmp_path):
    night, dbg, posts, _ = _setup(tmp_path, n_errors=())
    assert await night.run_once() == "nothing"
    assert posts == [] and dbg.started == []


async def test_lock_prevents_concurrent_run(tmp_path):
    path = tmp_path / "locks" / "n.lock"
    other = FileLock(path)
    assert other.acquire()
    night, dbg, posts, _ = _setup(tmp_path, lock=FileLock(path))
    assert await night.run_once() == "locked"
    assert dbg.started == [] and posts == []
    other.release()
    assert await night.run_once() == "posted"
