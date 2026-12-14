"""plugs.db: every reading of every plug, kept forever (no retention); API, CSV and summary helpers."""

import csv
import io
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse

if TYPE_CHECKING:
    from fastapi import APIRouter

    from ..core.feature import ApiDeps

COLUMNS = ("id", "ts", "plug", "is_on", "power_w", "voltage_v", "current_a", "energy_wh", "reachable")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, plug TEXT NOT NULL, is_on INTEGER,
  power_w REAL, voltage_v REAL, current_a REAL, energy_wh REAL, reachable INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS readings_plug_ts ON readings(plug, ts);
CREATE INDEX IF NOT EXISTS readings_ts ON readings(ts);
"""
# same rows as SELECT DISTINCT plug ... ORDER BY plug, but one index lookup per name, not one per reading
_PLUG_NAMES = """
WITH RECURSIVE names(plug) AS (
  SELECT min(plug) FROM readings
  UNION ALL
  SELECT (SELECT min(plug) FROM readings WHERE plug > names.plug) FROM names WHERE names.plug IS NOT NULL)
SELECT plug FROM names WHERE plug IS NOT NULL
"""
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _fold(name: str) -> str:
    """Lower-case A-Z only: the same rule as SQLite's NOCASE, which this replaces."""
    return name.translate(_ASCII_LOWER)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ReadingsStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        # one commit per plug per minute: the write-ahead log syncs once per commit, not three times
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    def add(self, status: dict[str, Any], ts: str | None = None) -> None:
        """Store one `PlugService.status()` dict; unreachable plugs get reachable=0 and null values."""
        ok = bool(status.get("reachable"))
        on = status.get("on")
        vals = [status.get(k) if ok else None for k in ("power_w", "voltage_v", "current_a", "energy_wh")]
        with self.db:
            self.db.execute(
                "INSERT INTO readings(ts, plug, is_on, power_w, voltage_v, current_a, energy_wh, reachable)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ts or _now(), status["name"], None if not ok or on is None else int(on), *vals, int(ok)),
            )

    def query(
        self, plug: str = "", since: str = "", until: str = "", limit: int = 1000, newest_first: bool = True
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        args: list[Any] = []
        if plug:
            # the (plug, ts) index compares exactly, so look the stored spelling up first: asking with
            # NOCASE walks every plug's rows, the whole table for a plug that stopped reporting or a typo
            names = [n for n in self.plugs() if _fold(n) == _fold(plug)]
            if not names:
                return []
            where.append("plug = ?" if len(names) == 1 else "plug = ? COLLATE NOCASE")
            args.append(names[0] if len(names) == 1 else plug)
        if since:
            where.append("ts >= ?")
            args.append(since)
        if until:
            where.append("ts <= ?")
            args.append(until)
        order = "DESC" if newest_first else "ASC"
        sql = f"SELECT {', '.join(COLUMNS)} FROM readings"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY ts {order}, id {order} LIMIT ?"
        out = []
        for r in self.db.execute(sql, (*args, max(1, limit))).fetchall():
            d = dict(zip(COLUMNS, r, strict=True))
            d["is_on"] = None if d["is_on"] is None else bool(d["is_on"])
            d["reachable"] = bool(d["reachable"])
            out.append(d)
        return out

    def plugs(self) -> list[str]:
        """Every plug name with a reading, sorted; hops from name to name in the index (no table walk)."""
        return [r[0] for r in self.db.execute(_PLUG_NAMES)]

    def summary(self, plug: str, hours: int = 24) -> dict[str, Any]:
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        rows = self.query(plug, since=since, limit=10**7, newest_first=False)
        ok = [r for r in rows if r["reachable"] and r["power_w"] is not None]
        wh = 0.0  # sum of positive counter deltas (a reset to a lower value is skipped)
        prev = None
        for r in ok:
            e = r["energy_wh"]
            if e is None:
                continue
            if prev is not None and e >= prev:
                wh += e - prev
            prev = e
        powers = [r["power_w"] for r in ok]
        return {
            "plug": plug,
            "samples": len(rows),
            "kwh": wh / 1000,
            "peak_w": max(powers) if powers else None,
            "avg_w": sum(powers) / len(powers) if powers else None,
        }

    def summary_text(self, plug: str, hours: int = 24) -> str:
        lines = []
        for n in [plug] if plug else self.plugs():
            s = self.summary(n, hours)
            if s["peak_w"] is None:
                lines.append(f"{n}: no readings in the last {hours} h")
            else:
                lines.append(
                    f"{n}: {s['kwh']:.3f} kWh, peak {s['peak_w']:.1f} W, avg {s['avg_w']:.1f} W"
                    f" (last {hours} h, {s['samples']} samples)"
                )
        return "\n".join(lines) or "no readings yet"


def to_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow(["" if r[c] is None else (int(r[c]) if isinstance(r[c], bool) else r[c]) for c in COLUMNS])
    return buf.getvalue()


def register_routes(router: "APIRouter", deps: "ApiDeps", store: ReadingsStore) -> None:
    Authed = Annotated[Any, Depends(deps.auth)]

    @router.get("/plugs/readings", response_model=None)
    async def get_readings(
        device: Authed,
        plug: str = "",
        since: str = "",
        until: str = "",
        limit: Annotated[int, Query(ge=1, le=10000)] = 1000,
        format: str = "json",  # noqa: A002
    ) -> Any:
        for v in (since, until):
            if v:
                try:
                    datetime.fromisoformat(v)
                except ValueError as e:
                    raise HTTPException(400, f"bad timestamp '{v}' (ISO 8601 expected)") from e
        rows = store.query(plug, since, until, limit)
        if format == "csv":
            return PlainTextResponse(to_csv(rows), media_type="text/csv")
        return {"readings": rows}
