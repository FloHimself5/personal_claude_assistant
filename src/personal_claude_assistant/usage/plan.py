"""Account-wide Claude plan usage: the status-line file plus rate-limit events from the bot's own runs."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

WINDOWS = ("five_hour", "seven_day")
LABELS = {
    "five_hour": "5-hour",
    "seven_day": "7-day",
    "seven_day_opus": "7-day Opus",
    "seven_day_sonnet": "7-day Sonnet",
    "overage": "overage",
}
WARN_STATUSES = ("allowed_warning", "rejected")


@dataclass(frozen=True)
class PlanWindow:
    percent: float
    resets_at: int | None


@dataclass(frozen=True)
class PlanFile:
    updated_at: int
    windows: dict[str, PlanWindow]


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def read_plan_file(path: Path) -> PlanFile | None:
    """Parse the file written by scripts/statusline.py; None if missing, unreadable or empty."""
    try:
        data = json.loads(Path(path).expanduser().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    updated = _num(data.get("updated_at"))
    if updated is None:
        return None
    windows: dict[str, PlanWindow] = {}
    for name in WINDOWS:
        w = data.get(name)
        if not isinstance(w, dict):
            continue
        pct = _num(w.get("used_percentage"))
        if pct is None:
            continue
        resets = _num(w.get("resets_at"))
        windows[name] = PlanWindow(pct, int(resets) if resets is not None else None)
    if not windows:
        return None
    return PlanFile(int(updated), windows)


def file_mtime(path: Path) -> float:
    try:
        return Path(path).expanduser().stat().st_mtime
    except OSError:
        return 0.0


@dataclass(frozen=True)
class RateLimit:
    rate_limit_type: str
    status: str
    utilization: float | None
    resets_at: int | None
    updated_at: str

    @property
    def ts(self) -> int:
        try:
            return int(datetime.fromisoformat(self.updated_at).timestamp())
        except ValueError:
            return 0


class RateLimitStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS rate_limits (
                rate_limit_type TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                utilization REAL,
                resets_at INTEGER,
                updated_at TEXT NOT NULL
            )"""
        )
        self._db.commit()

    def record(self, info: Any) -> None:
        """Upsert from an SDK RateLimitInfo; keeps the previous utilization if the new one is None."""
        rtype = getattr(info, "rate_limit_type", None)
        if not rtype:
            return
        now = datetime.now(UTC).isoformat(timespec="seconds")
        self._db.execute(
            """INSERT INTO rate_limits (rate_limit_type, status, utilization, resets_at, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(rate_limit_type) DO UPDATE SET
                 status = excluded.status,
                 utilization = COALESCE(excluded.utilization, utilization),
                 resets_at = COALESCE(excluded.resets_at, resets_at),
                 updated_at = excluded.updated_at""",
            (str(rtype), str(info.status), info.utilization, info.resets_at, now),
        )
        self._db.commit()

    def all(self) -> list[RateLimit]:
        rows = self._db.execute("SELECT * FROM rate_limits ORDER BY rate_limit_type").fetchall()
        return [RateLimit(**dict(r)) for r in rows]

    def blocked_until(self, now: datetime | None = None) -> datetime | None:
        """Latest reset time (aware, UTC) of a window that is currently rejecting calls, else None."""
        ts = int((now or datetime.now(UTC)).timestamp())
        row = self._db.execute(
            "SELECT MAX(resets_at) FROM rate_limits WHERE status = 'rejected' AND resets_at > ?", (ts,)
        ).fetchone()
        return datetime.fromtimestamp(row[0], UTC) if row and row[0] else None

    def revision(self) -> str:
        row = self._db.execute("SELECT MAX(updated_at), COUNT(*) FROM rate_limits").fetchone()
        return f"{row[0]}/{row[1]}"


@dataclass(frozen=True)
class WindowView:
    name: str
    label: str
    percent: float | None
    resets_at: int | None
    as_of: int | None
    source: str  # "status line" | "bot" | ""
    stale_window: bool = False


@dataclass(frozen=True)
class PlanView:
    windows: list[WindowView]
    warnings: list[str] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return any(w.percent is not None or w.stale_window for w in self.windows)


def combine(plan_file: PlanFile | None, rate_limits: list[RateLimit], now: float) -> PlanView:
    events = {r.rate_limit_type: r for r in rate_limits}
    views: list[WindowView] = []
    for name in WINDOWS:
        fw = plan_file.windows.get(name) if plan_file else None
        ev = events.get(name)
        file_ts = plan_file.updated_at if plan_file else 0
        ev_resets = ev.resets_at if ev else None
        if ev is not None and ev.utilization is not None and (fw is None or ev.ts > file_ts):
            views.append(
                WindowView(
                    name,
                    LABELS[name],
                    ev.utilization * 100,
                    ev_resets or (fw.resets_at if fw else None),
                    ev.ts,
                    "bot",
                )
            )
        elif fw is not None:
            rolled = (
                ev_resets is not None and fw.resets_at is not None and ev_resets > fw.resets_at + 60
            ) or (fw.resets_at is not None and fw.resets_at <= now)
            if rolled:
                resets = ev_resets if ev_resets and ev_resets > now else None
                views.append(WindowView(name, LABELS[name], None, resets, file_ts, "status line", True))
            else:
                views.append(WindowView(name, LABELS[name], fw.percent, fw.resets_at, file_ts, "status line"))
        else:
            views.append(
                WindowView(name, LABELS[name], None, ev_resets, ev.ts if ev else None, "bot" if ev else "")
            )
    warnings = []
    for r in rate_limits:
        if r.status not in WARN_STATUSES or (r.resets_at is not None and r.resets_at <= now):
            continue
        label = LABELS.get(r.rate_limit_type, r.rate_limit_type)
        pct = f" ({r.utilization * 100:.0f}%)" if r.utilization is not None else ""
        verb = "limit reached" if r.status == "rejected" else "approaching limit"
        warnings.append(f"{label}: {verb}{pct}")
    return PlanView(views, warnings)
