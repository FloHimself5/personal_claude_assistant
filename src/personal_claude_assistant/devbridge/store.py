"""The developer inbox: an append-only JSONL file, ``<instance workspace>/dev-inbox.jsonl`` (owner-only).

Every line is a full entry ``{id, ts, kind, text, priority, status, answer, updated, by}``. A status change
appends the entry again with the same id; the last line per id wins, so the file is only ever appended to
and a watcher can follow it. Writes hold an exclusive lock on the file itself. This module reads and writes
that one file and nothing else (no code, git, network); the dev script imports it too."""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..diagnostics.redact import redact
from ..util.filelock import try_lock, unlock

FILE_NAME = "dev-inbox.jsonl"
KINDS = ("hint", "task", "question")
PRIORITIES = ("low", "normal", "high")
STATUSES = ("new", "seen", "working", "done", "wontdo")
OPEN = ("new", "seen", "working")
MAX_TEXT = 1500
MAX_ANSWER = 1500
BY = ("jarvis", "app", "dev")


def clean(text: str, limit: int) -> str:
    """One whitespace-normalised, secret-masked line of at most ``limit`` characters."""
    return redact(" ".join(str(text).split()))[:limit]


class DevInbox:
    def __init__(self, path: Path | str, clock: Callable[[], datetime] = datetime.now) -> None:
        self.path = Path(path)
        self.clock = clock

    @classmethod
    def in_workspace(cls, workspace: Path | str, **kw: Any) -> DevInbox:
        return cls(Path(workspace) / FILE_NAME, **kw)

    # -- reading ------------------------------------------------------------------------------
    def entries(self) -> list[dict[str, Any]]:
        """Current state of every entry, oldest first (the last line per id wins)."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return []
        out: dict[str, dict[str, Any]] = {}
        for line in raw.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and isinstance(e.get("id"), str):
                out[e["id"]] = e
        return list(out.values())

    def get(self, entry_id: str) -> dict[str, Any] | None:
        return next((e for e in self.entries() if e["id"] == entry_id), None)

    def open_entries(self) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e.get("status") in OPEN]

    # -- writing ------------------------------------------------------------------------------
    def add(self, kind: str, text: str, priority: str = "normal", by: str = "jarvis") -> dict[str, Any]:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
        body = clean(text, MAX_TEXT)
        if not body:
            raise ValueError("empty text")
        now = f"{self.clock():%Y-%m-%d %H:%M:%S}"
        entry = {
            "id": secrets.token_hex(3),
            "ts": now,
            "kind": kind,
            "text": body,
            "priority": priority,
            "status": "new",
            "answer": "",
            "updated": now,
            "by": by if by in BY else "jarvis",
        }
        self._append(entry)
        return entry

    def set_status(self, entry_id: str, status: str, answer: str | None = None) -> dict[str, Any]:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        entry = self.get(entry_id)
        if entry is None:
            raise KeyError(entry_id)
        entry = dict(entry, status=status, updated=f"{self.clock():%Y-%m-%d %H:%M:%S}")
        if answer is not None:
            entry["answer"] = clean(answer, MAX_ANSWER)
        self._append(entry)
        return entry

    def _append(self, entry: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            end = time.monotonic() + 3.0
            while not try_lock(fd):
                if time.monotonic() > end:
                    raise TimeoutError("dev-inbox.jsonl is busy")
                time.sleep(0.02)
            try:
                size = os.fstat(fd).st_size
                prefix = b""
                if size:
                    os.lseek(fd, size - 1, os.SEEK_SET)
                    if os.read(fd, 1) != b"\n":
                        prefix = b"\n"
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, prefix + json.dumps(entry, ensure_ascii=False).encode("utf-8") + b"\n")
                os.fsync(fd)
            finally:
                unlock(fd)
        finally:
            os.close(fd)


def entry_line(e: dict[str, Any]) -> str:
    ans = f" -> {e['answer']}" if e.get("answer") else ""
    return f"{e['id']} [{e.get('kind')}/{e.get('priority')}/{e.get('status')}] {e.get('text')}{ans}"


BOARD_FILE = Path("plans") / "helpers.md"
BOARD_LINES = 20
OPEN_SHOWN = 15


def board_summary(workspace: Path | str, lines: int = BOARD_LINES) -> str:
    """First ``lines`` lines of ``plans/helpers.md`` (each cut to 160 chars), "" when absent."""
    try:
        with open(Path(workspace) / BOARD_FILE, encoding="utf-8", errors="replace") as fh:
            head = [ln.rstrip()[:160] for _, ln in zip(range(lines), fh, strict=False)]
    except OSError:
        return ""
    return "\n".join(head).strip()


def status_text(inbox: DevInbox, workspace: Path | str | None = None) -> str:
    opened = inbox.open_entries()
    rows = [entry_line(e) for e in opened[-OPEN_SHOWN:]]
    head = f"Open dev inbox entries: {len(opened)}"
    if len(opened) > OPEN_SHOWN:
        head += f" (latest {OPEN_SHOWN} shown)"
    parts = [head] + (rows or ["Nothing open."])
    board = board_summary(workspace) if workspace is not None else ""
    if board:
        parts += ["", f"Helper board (first {BOARD_LINES} lines):", board]
    return "\n".join(parts)
