"""SQLite job store (table ``jobs`` in the shared state db)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

ACTIVE = ("queued", "running", "waiting")
INTERRUPTED_ERROR = "interrupted by restart"
RECOVERY_LABELS = ("requeued", "resumed", "rerun", "interrupted", "dropped")
"""`Job.recovery` after a restart: started again from the queue, continued via its session, run again
from scratch, waiting for the user (Retry / Drop card), dropped by the agent's ``on_restart``."""


@dataclass
class Job:
    id: str
    agent: str
    task: str
    status: str
    origin_channel: str
    origin_chat_id: str
    created_at: str
    updated_at: str
    sdk_session_id: str | None = None
    thread_chat_id: str | None = None
    summary: str | None = None
    error: str | None = None
    cost_usd: float = 0.0
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    quiet: bool = False
    """Routine jobs: no inline started/finished messages."""
    resumes: int = 0
    """Automatic resumes after a restart (capped to avoid crash loops)."""
    report: str | None = None
    """The agent's full final message (no cap)."""
    report_json: str | None = None
    """Parsed REPORT fields (see delegation.report)."""
    mode: str | None = None
    """Task mode (key of the agent's `models`): picks the model for this job and its follow-ups."""
    workdir: str | None = None
    """Folder the job runs in instead of the agent's path (e.g. a git worktree); rules apply to it."""
    attempts: int = 0
    """Runs of the current request (start or follow-up); recovery after a restart stops at the cap."""
    checkpoint: str | None = None
    """Last progress the job reported (note or tool step), persisted while it runs."""
    checkpoint_at: str | None = None
    interrupted_from: str | None = None
    """The status (queued / running / waiting) the job had when a restart interrupted it."""
    recovery: str | None = None
    """What the restart recovery did (see RECOVERY_LABELS); None for an undisturbed job."""
    prompt: str | None = None
    """The prompt of the current run (a queued job starts again with it after a restart)."""


_COLS = [f.name for f in fields(Job)]


def _job(row: tuple) -> Job:
    job = Job(*row)
    job.quiet = bool(job.quiet)
    return job


def _ts(dt: datetime | None = None) -> str:
    return (dt or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")


class JobStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, agent TEXT NOT NULL, task TEXT NOT NULL,
                status TEXT NOT NULL, sdk_session_id TEXT,
                origin_channel TEXT NOT NULL, origin_chat_id TEXT NOT NULL, thread_chat_id TEXT,
                summary TEXT, error TEXT,
                cost_usd REAL NOT NULL DEFAULT 0, turns INTEGER NOT NULL DEFAULT 0,
                input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        )
        if "quiet" not in {r[1] for r in self._db.execute("PRAGMA table_info(jobs)")}:
            self._db.execute("ALTER TABLE jobs ADD COLUMN quiet INTEGER NOT NULL DEFAULT 0")
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(jobs)")}
        if "resumes" not in cols:
            self._db.execute("ALTER TABLE jobs ADD COLUMN resumes INTEGER NOT NULL DEFAULT 0")
        for col in ("report", "report_json", "mode", "workdir"):
            if col not in cols:
                self._db.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        if "attempts" not in cols:
            self._db.execute("ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        for col in ("checkpoint", "checkpoint_at", "interrupted_from", "recovery", "prompt"):
            if col not in cols:
                self._db.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS job_runs "
            "(job_id TEXT NOT NULL, cost_usd REAL NOT NULL, created_at TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS job_messages "
            "(message_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, kind TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS approvals "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, tool_name TEXT NOT NULL, "
            "decision TEXT NOT NULL, ts TEXT NOT NULL)"
        )
        self._db.commit()

    def add_approval(self, job_id: str, tool_name: str, decision: str) -> None:
        """Log a user decision: 'allow' | 'allow_rest' | 'deny' | 'timeout'."""
        self._db.execute(
            "INSERT INTO approvals (job_id, tool_name, decision, ts) VALUES (?, ?, ?, ?)",
            (job_id, tool_name, decision, _ts()),
        )
        self._db.commit()

    def list_approvals(self, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT job_id, tool_name, decision, ts FROM approvals ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [{"job_id": r[0], "tool_name": r[1], "decision": r[2], "ts": r[3]} for r in rows]

    def add_message(self, message_id: str, job_id: str, kind: str) -> None:
        """Remember a chat message posted for a job (kind: 'question' | 'info') for reply routing."""
        self._db.execute(
            "INSERT OR REPLACE INTO job_messages (message_id, job_id, kind) VALUES (?, ?, ?)",
            (str(message_id), job_id, kind),
        )
        self._db.commit()

    def job_for_message(self, message_id: str) -> tuple[str, str] | None:
        row = self._db.execute(
            "SELECT job_id, kind FROM job_messages WHERE message_id = ?", (str(message_id),)
        ).fetchone()
        return (row[0], row[1]) if row else None

    def add_run(self, job_id: str, cost_usd: float) -> None:
        """Ledger row for one run (a job can have several: start + follow-ups)."""
        self._db.execute(
            "INSERT INTO job_runs (job_id, cost_usd, created_at) VALUES (?, ?, ?)",
            (job_id, cost_usd, _ts()),
        )
        self._db.commit()

    def create(
        self,
        agent: str,
        task: str,
        origin_channel: str,
        origin_chat_id: str,
        thread_chat_id: str | None = None,
        quiet: bool = False,
        mode: str | None = None,
        workdir: str | None = None,
    ) -> Job:
        now = _ts()
        while True:
            job_id = secrets.token_hex(3)
            if not self._db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
                break
        self._db.execute(
            "INSERT INTO jobs (id, agent, task, status, origin_channel, origin_chat_id, thread_chat_id, "
            "created_at, updated_at, quiet, mode, workdir) "
            "VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job_id,
                agent,
                task,
                origin_channel,
                origin_chat_id,
                thread_chat_id,
                now,
                now,
                int(quiet),
                mode,
                workdir,
            ),
        )
        self._db.commit()
        job = self.get(job_id)
        assert job is not None
        return job

    def update(self, job_id: str, **changes: Any) -> Job | None:
        bad = set(changes) - set(_COLS) | ({"id"} & set(changes))
        if bad:
            raise ValueError(f"cannot update fields: {sorted(bad)}")
        changes["updated_at"] = _ts()
        sets = ", ".join(f"{k} = ?" for k in changes)
        self._db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*changes.values(), job_id))
        self._db.commit()
        return self.get(job_id)

    def get(self, job_id: str) -> Job | None:
        row = self._db.execute(f"SELECT {', '.join(_COLS)} FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _job(row) if row else None

    def list(self, active_only: bool = False, limit: int = 20) -> list[Job]:
        where = f"WHERE status IN ({', '.join('?' * len(ACTIVE))})" if active_only else ""
        args = ACTIVE if active_only else ()
        rows = self._db.execute(
            f"SELECT {', '.join(_COLS)} FROM jobs {where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (*args, limit),
        ).fetchall()
        return [_job(r) for r in rows]

    def list_status(self, *statuses: str) -> list[Job]:
        rows = self._db.execute(
            f"SELECT {', '.join(_COLS)} FROM jobs WHERE status IN ({', '.join('?' * len(statuses))}) "
            "ORDER BY created_at, rowid",
            statuses,
        ).fetchall()
        return [_job(r) for r in rows]

    def revision(self) -> tuple[Any, ...]:
        """Cheap change marker for live views."""
        return tuple(
            self._db.execute(
                "SELECT COUNT(*), COALESCE(MAX(updated_at), ''), (SELECT COUNT(*) FROM approvals) FROM jobs"
            ).fetchone()
        )

    def cost_since(self, since: datetime) -> float:
        row = self._db.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM job_runs WHERE created_at >= ?", (_ts(since),)
        ).fetchone()
        return float(row[0])
