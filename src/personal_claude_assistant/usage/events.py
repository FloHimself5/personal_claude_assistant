"""SQLite-backed log of model runs (one row per run) for usage dashboards."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


class UsageStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS usage_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                source TEXT NOT NULL,
                ref TEXT NOT NULL,
                agent TEXT,
                model TEXT,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL DEFAULT 0,
                web_search_requests INTEGER NOT NULL DEFAULT 0
            )"""
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_usage_events_ts ON usage_events(ts)")
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(usage_events)")}
        for col in ("total_ms", "tool_calls"):  # added later: migrate older databases in place
            if col not in cols:
                self._db.execute(f"ALTER TABLE usage_events ADD COLUMN {col} INTEGER NULL")
        if "configured_model" not in cols:
            self._db.execute("ALTER TABLE usage_events ADD COLUMN configured_model TEXT NULL")
        self._db.commit()

    def record(
        self,
        source: str,
        ref: str,
        model: str | None,
        usage: dict | None,
        cost_usd: float | None,
        agent: str | None = None,
        ts: datetime | None = None,
        total_ms: int | None = None,
        tool_calls: int | None = None,
        answered: str | None = None,
    ) -> None:
        """total_ms / tool_calls: wall time and tool uses of the run, when known. `model` is the configured
        model, `answered` the one that really answered: that one is stored as `model`, the configured one as
        `configured_model` ("" = none set, NULL = the answering model is not known)."""
        u = usage or {}
        tool = u.get("server_tool_use") or {}
        self._db.execute(
            """INSERT INTO usage_events (ts, source, ref, agent, model, input_tokens,
                cache_creation_tokens, cache_read_tokens, output_tokens, cost_usd, web_search_requests,
                total_ms, tool_calls, configured_model)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                _iso(ts or datetime.now(UTC)),
                source,
                ref,
                agent,
                answered or model,
                _int(u.get("input_tokens")),
                _int(u.get("cache_creation_input_tokens")),
                _int(u.get("cache_read_input_tokens")),
                _int(u.get("output_tokens")),
                float(cost_usd or 0.0),
                _int(tool.get("web_search_requests") if isinstance(tool, dict) else 0),
                total_ms,
                tool_calls,
                (model or "") if answered else None,
            ),
        )
        self._db.commit()

    def events_between(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT * FROM usage_events WHERE ts >= ? AND ts <= ? ORDER BY ts", (_iso(since), _iso(until))
        )
        return [dict(r) for r in rows]

    def totals_since(self, since: datetime) -> dict[str, Any]:
        row = self._db.execute(
            """SELECT COUNT(*) AS runs, COALESCE(SUM(input_tokens),0) AS input_tokens,
                COALESCE(SUM(cache_creation_tokens),0) AS cache_creation_tokens,
                COALESCE(SUM(cache_read_tokens),0) AS cache_read_tokens,
                COALESCE(SUM(output_tokens),0) AS output_tokens,
                COALESCE(SUM(cost_usd),0) AS cost_usd,
                COALESCE(SUM(web_search_requests),0) AS web_search_requests
            FROM usage_events WHERE ts >= ?""",
            (_iso(since),),
        ).fetchone()
        return dict(row)

    def daily(self, days: int = 30, tz: tzinfo | None = None) -> list[dict[str, Any]]:
        """Rows per local date and source, oldest first, covering the last `days` local dates."""
        tz = tz or datetime.now().astimezone().tzinfo
        first = datetime.now(tz).date().toordinal() - max(days, 1) + 1
        start = datetime.combine(datetime.fromordinal(first).date(), datetime.min.time(), tzinfo=tz)
        agg: dict[tuple[str, str], dict[str, Any]] = {}
        for r in self._db.execute("SELECT * FROM usage_events WHERE ts >= ? ORDER BY ts", (_iso(start),)):
            day = datetime.fromisoformat(r["ts"]).astimezone(tz).date().isoformat()
            row = agg.setdefault(
                (day, r["source"]),
                {
                    "date": day,
                    "source": r["source"],
                    "runs": 0,
                    "input_tokens": 0,
                    "cache_creation_tokens": 0,
                    "cache_read_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                },
            )
            row["runs"] += 1
            for k in ("input_tokens", "cache_creation_tokens", "cache_read_tokens", "output_tokens"):
                row[k] += r[k]
            row["cost_usd"] += r["cost_usd"]
        return [agg[k] for k in sorted(agg)]

    def by_model(self, since: datetime) -> list[dict[str, Any]]:
        rows = self._db.execute(
            """SELECT COALESCE(model, 'unknown') AS model, COUNT(*) AS runs,
                SUM(input_tokens) AS input_tokens, SUM(cache_creation_tokens) AS cache_creation_tokens,
                SUM(cache_read_tokens) AS cache_read_tokens, SUM(output_tokens) AS output_tokens,
                SUM(cost_usd) AS cost_usd
            FROM usage_events WHERE ts >= ? GROUP BY 1 ORDER BY cost_usd DESC""",
            (_iso(since),),
        )
        return [dict(r) for r in rows]

    def last_run(self, source: str, ref: str) -> dict[str, Any] | None:
        """The newest row of a source and ref (e.g. one chat)."""
        row = self._db.execute(
            "SELECT * FROM usage_events WHERE source = ? AND ref = ? ORDER BY id DESC LIMIT 1", (source, ref)
        ).fetchone()
        return dict(row) if row else None

    def last_per_job(self, since: datetime) -> list[dict[str, Any]]:
        """The newest row per source and agent whose answering model is known."""
        rows = self._db.execute(
            """SELECT * FROM usage_events WHERE id IN (
                SELECT MAX(id) FROM usage_events WHERE ts >= ? AND configured_model IS NOT NULL
                GROUP BY source, COALESCE(agent, '')) ORDER BY id""",
            (_iso(since),),
        )
        return [dict(r) for r in rows]

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT * FROM usage_events ORDER BY ts DESC, id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def close(self) -> None:
        self._db.close()
