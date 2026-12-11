"""Nightly self-check: diagnose (and fix in a worktree) the top recent errors, then post ONE summary card.

Errors come from the tracker (state.db) and the ERROR lines/tracebacks of this instance's daily log,
grouped by fingerprint. Ignored and recently handled fingerprints are skipped. Only one instance per
machine runs this at a time (file lock under ``<root>/shared/locks/``)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.interfaces import Card, CardSection
from ..diagnostics.redact import hide_personal, redact
from ..diagnostics.tracker import ErrorStore, fingerprint
from ..util.filelock import try_lock

if TYPE_CHECKING:
    from ..config import NightlyDebugConfig
    from .service import DebuggerService

log = logging.getLogger(__name__)

LOCK_NAME = "nightly-debug.lock"
HANDLED_DAYS = 7
"""A fingerprint investigated within this many days is not investigated again."""
_LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[,.]\d+\s+(ERROR|CRITICAL)\s+(\S+?):\s(.*)$")
_DATED = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
_EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning|Interrupt)\w*)(?::|$)")

Post = Callable[[str, dict[str, Callable[[], Awaitable[None]]], Card], Awaitable[None]]


@dataclass
class Issue:
    fingerprint: str
    component: str
    message: str
    count: int
    last_seen: datetime
    traceback: str = ""
    error_id: int | None = None
    status: str = ""
    """'fix ready' | 'needs you' (set after the investigation)."""
    detail: str = ""
    fix_id: str = ""


class NightlyStore:
    """`nightly_issues` table in state.db: fingerprint -> ignored | handled (+ when)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS nightly_issues (fingerprint TEXT PRIMARY KEY, "
            "state TEXT NOT NULL, at TEXT NOT NULL)"
        )
        self._db.commit()

    def mark(self, fp: str, state: str, now: datetime | None = None) -> None:
        at = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
        with self._lock:
            self._db.execute(
                "INSERT INTO nightly_issues (fingerprint, state, at) VALUES (?, ?, ?) "
                "ON CONFLICT(fingerprint) DO UPDATE SET "
                "state = CASE WHEN state = 'ignored' THEN 'ignored' ELSE excluded.state END, "
                "at = excluded.at",
                (fp, state, at),
            )
            self._db.commit()

    def ignore(self, fp: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO nightly_issues (fingerprint, state, at) VALUES (?, 'ignored', ?) "
                "ON CONFLICT(fingerprint) DO UPDATE SET state = 'ignored'",
                (fp, datetime.now().astimezone().isoformat(timespec="seconds")),
            )
            self._db.commit()

    def skip(self, now: datetime) -> set[str]:
        """Ignored fingerprints plus those handled within HANDLED_DAYS."""
        cutoff = (now - timedelta(days=HANDLED_DAYS)).isoformat(timespec="seconds")
        with self._lock:
            rows = self._db.execute(
                "SELECT fingerprint FROM nightly_issues WHERE state = 'ignored' OR at >= ?", (cutoff,)
            ).fetchall()
        return {r[0] for r in rows}


class FileLock:
    """Non-blocking exclusive flock on a file (shared by all instances on the machine)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        if not try_lock(fd):
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)  # closing drops the flock
            self._fd = None


def lock_path(data_dir: Path) -> Path:
    """``<JARVIS_ROOT>/shared/locks`` for a managed instance (shared by all of them), else under data."""
    from ..instances.home import active_home, jarvis_root

    root = jarvis_root() if active_home() is not None else data_dir
    return root / "shared" / "locks" / LOCK_NAME


def scan_log(log_dir: Path, since: datetime, prefix: str = "assistant") -> list[Issue]:
    """ERROR/CRITICAL records (with their traceback) in the daily logs since `since`, by fingerprint."""
    groups: dict[str, Issue] = {}
    days = {since.date(), since.date() + timedelta(days=1), date.today()}
    for day in sorted(days):
        path = log_dir / f"{prefix}-{day.isoformat()}.log"
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        records: list[tuple[datetime, str, str, list[str]]] = []
        for line in lines:
            m = _LOG_LINE.match(line)
            if m:
                ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").astimezone()
                records.append((ts, m.group(3), m.group(4), []))
            elif records and not _DATED.match(line):
                records[-1][3].append(line)
        for ts, name, msg, extra in records:
            if ts < since:
                continue
            cls = next(
                (m.group(1).rsplit(".", 1)[-1] for ln in reversed(extra) if (m := _EXC_LINE.match(ln))), ""
            )
            fp = fingerprint(cls, msg)
            tb = redact("\n".join(extra))
            g = groups.get(fp)
            if g is None:
                comp = name.split(".")[1] if name.startswith("personal_claude_assistant.") else name
                groups[fp] = Issue(fp, comp.split(".")[0], redact(msg)[:300], 1, ts, tb)
            else:
                g.count += 1
                g.last_seen = max(g.last_seen, ts)
                g.traceback = tb or g.traceback
    return list(groups.values())


def collect(
    store: ErrorStore, log_dir: Path, skip: set[str], now: datetime, window: timedelta = timedelta(hours=24)
) -> list[Issue]:
    """Tracked + logged errors of the window, grouped by fingerprint, minus `skip`, ranked count/recency."""
    since = now - window
    by_fp: dict[str, Issue] = {}
    for g in store.since(since, limit=200):
        by_fp[g.fingerprint] = Issue(
            g.fingerprint,
            g.component,
            g.message,
            g.count,
            datetime.fromisoformat(g.last_seen),
            g.last_traceback,
            error_id=g.id,
        )
    for issue in scan_log(log_dir, since):
        known = by_fp.get(issue.fingerprint)
        if known is None:
            by_fp[issue.fingerprint] = issue
        elif issue.count:
            known.count = issue.count  # occurrences inside the window (the tracker counts all time)
    out = [i for i in by_fp.values() if i.fingerprint not in skip]
    out.sort(key=lambda i: (i.count, i.last_seen), reverse=True)
    return out


def _short(text: str, n: int = 110) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


class NightlyDebug:
    def __init__(
        self,
        cfg: NightlyDebugConfig,
        debugger: DebuggerService,
        errors: ErrorStore,
        store: NightlyStore,
        log_dir: Path,
        post: Post,
        route: tuple[str, str],
        lock: FileLock,
        clock: Callable[[], datetime] | None = None,
        poll: float = 2.0,
        soft: Callable[[], int] | None = None,
    ) -> None:
        self.cfg = cfg
        self.debugger = debugger
        self.errors = errors
        self.store = store
        self.log_dir = log_dir
        self.post = post
        self.route = route
        self.lock = lock
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.poll = poll
        self.soft = soft  # collects soft failures (R05) from the chat log into the local store

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), self._seconds_until())
                return
            except TimeoutError:
                pass
            try:
                await self.run_once()
            except Exception:
                log.exception("nightly self-check failed")

    def _seconds_until(self) -> float:
        now = self.clock()
        hh, mm = (int(x) for x in self.cfg.time.split(":"))
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        return (nxt - now).total_seconds()

    async def run_once(self) -> str:
        """One pass. Returns 'locked' | 'nothing' | 'posted'."""
        if self.soft is not None:
            try:
                n = await asyncio.to_thread(self.soft)
                log.info("nightly self-check: %d new soft failure(s) kept for the weekly review", n)
            except Exception:
                log.exception("nightly: soft-failure scan failed")
        if not self.lock.acquire():
            log.info("nightly self-check: another instance holds the lock; skipping")
            return "locked"
        try:
            now = self.clock()
            issues = collect(self.errors, self.log_dir, self.store.skip(now), now)[: self.cfg.max_issues]
            if not issues:
                return "nothing"
            for issue in issues:
                try:
                    await self._investigate(issue)
                except Exception:
                    log.exception("nightly: investigating %s failed", issue.fingerprint)
                    issue.status, issue.detail = "needs you", "investigation crashed"
            await self._post_summary(issues)
            return "posted"
        finally:
            self.lock.release()

    async def _investigate(self, issue: Issue) -> None:
        from .service import confidence_of

        dbg = self.debugger
        channel, chat_id = self.route
        desc = ""
        if issue.error_id is None:
            desc = f"{issue.component}: {issue.message}\n{issue.traceback[-3000:]}"
        job, text = await dbg.start_investigation(
            channel, chat_id, error_id=issue.error_id, description=desc, silent=True
        )
        if job is None:
            issue.status, issue.detail = "needs you", text
            return
        self.store.mark(issue.fingerprint, "handled")
        done = await dbg.wait_finished(job.id, self.poll)
        if done is None or done.status != "done":
            issue.status, issue.detail = "needs you", "diagnosis failed"
            return
        report = dbg.bridge.report_of(done)
        issue.detail = report.headline or "diagnosed"
        conf, _ = confidence_of(report, done.report or "")
        issue.status = "needs you"
        if report.status == "failed" or conf == "low":
            return
        await dbg.prepare_fix(job.id)
        fix = dbg.fixes.get(job.id)
        if fix is None or fix.job_id is None:
            return
        await dbg.wait_finished(fix.job_id, self.poll)
        fix = dbg.fixes.get(job.id)
        if fix is not None and fix.committed and not fix.done:
            issue.status, issue.fix_id = "fix ready", fix.id

    async def _post_summary(self, issues: list[Issue]) -> None:
        lines: list[str] = []
        actions: dict[str, Callable[[], Awaitable[None]]] = {}
        dbg = self.debugger
        for n, i in enumerate(issues, 1):
            what = _short(hide_personal(f"{i.component}: {i.message}"))  # posted to chat
            tail = f" — {_short(hide_personal(i.detail), 80)}" if i.detail else ""
            lines.append(f"{n}. {what} (×{i.count}) · {i.status}{tail}")
            if i.fix_id:
                actions[f"Apply {n}"] = lambda fid=i.fix_id: dbg.apply(fid)
                actions[f"Discard {n}"] = lambda fid=i.fix_id: dbg.discard(fid)
            actions[f"Ignore this error {n}"] = lambda fp=i.fingerprint: self._ignore(fp)
        card = Card(
            title="🌙 Nightly self-check",
            subtitle=f"{len(issues)} issue(s) from the last 24 h",
            accent="attention" if any(i.status != "fix ready" for i in issues) else "ok",
            sections=[CardSection("Issues", lines)],
        )
        await self.post("🌙 Nightly self-check\n" + "\n".join(lines), actions, card)

    async def _ignore(self, fp: str) -> str:
        self.store.ignore(fp)
        return "Ignored; it will not be investigated again."


def make_nightly(
    settings: Any, debugger: Any, error_store: Any, notify: Any, proactive: Any, applog: Any = None
) -> NightlyDebug | None:
    """Wire the nightly check; None unless enabled and a proactive chat exists."""
    cfg = settings.debugger.nightly
    if not cfg.enabled or debugger is None or proactive is None or error_store is None:
        return None

    async def post(text: str, actions: dict, card: Card) -> None:
        await notify.send(
            text, actions, card=card, importance="alert", kind="report", open="chat", audience="system"
        )

    log.info("nightly self-check on (%s, max %d issues)", cfg.time, cfg.max_issues)
    soft = None
    if applog is not None:
        from .soft_failures import SoftFailureStore, collect

        store = SoftFailureStore(settings.data_dir / "soft_failures.json")

        def soft() -> int:
            return collect(applog(), store)

    return NightlyDebug(
        cfg,
        debugger,
        error_store,
        NightlyStore(settings.data_dir / "state.db"),
        settings.logging.dir,
        post,
        (proactive[0], proactive[1]),
        FileLock(lock_path(settings.data_dir)),
        soft=soft,
    )
