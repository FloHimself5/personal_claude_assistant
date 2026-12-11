"""Sent-notification counter (admin console Insights): how many proactive messages went out or were held,
per local day, kind and tier. Counts only: never the text, the card or who it was for."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .notice import KINDS, TIERS

OUTCOMES = ("sent", "held")
KEEP_DAYS = 120

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notice_counts (
    day TEXT NOT NULL, kind TEXT NOT NULL, tier TEXT NOT NULL, outcome TEXT NOT NULL,
    n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, kind, tier, outcome));
"""


class NoticeCounter:
    def __init__(self, path: Path, clock: Callable[[], datetime] | None = None) -> None:
        self.path = path
        self.clock = clock or (lambda: datetime.now().astimezone())
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db:
            db.executescript(_SCHEMA)
            db.commit()

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def add(self, kind: str | None, tier: str | None, outcome: str = "sent") -> None:
        """One message; unknown kinds/tiers are counted as ``other`` (never free text)."""
        kind = kind if kind in KINDS else "other"
        tier = tier if tier in TIERS else "other"
        outcome = outcome if outcome in OUTCOMES else "sent"
        today = self.clock().date()
        with closing(self._db()) as db:
            db.execute(
                "INSERT INTO notice_counts (day, kind, tier, outcome, n) VALUES (?,?,?,?,1) "
                "ON CONFLICT(day, kind, tier, outcome) DO UPDATE SET n = n + 1",
                (today.isoformat(), kind, tier, outcome),
            )
            db.execute(
                "DELETE FROM notice_counts WHERE day < ?", ((today - timedelta(days=KEEP_DAYS)).isoformat(),)
            )
            db.commit()

    def daily(self, days: int = 30) -> dict[str, Any]:
        """``{sent: [per day, oldest first], held: [...], by_kind: {kind: n}, by_tier: {tier: n}}`` over the
        last `days` local days (sent and held together in the kind/tier totals)."""
        today: date = self.clock().date()
        dates = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
        with closing(self._db()) as db:
            rows = db.execute(
                "SELECT day, kind, tier, outcome, n FROM notice_counts WHERE day >= ?", (dates[0],)
            ).fetchall()
        per: dict[str, dict[str, int]] = {o: dict.fromkeys(dates, 0) for o in OUTCOMES}
        by_kind: dict[str, int] = {}
        by_tier: dict[str, int] = {}
        for day, kind, tier, outcome, n in rows:
            if outcome in per and day in per[outcome]:
                per[outcome][day] += int(n)
            by_kind[kind] = by_kind.get(kind, 0) + int(n)
            by_tier[tier] = by_tier.get(tier, 0) + int(n)
        return {
            "sent": [per["sent"][d] for d in dates],
            "held": [per["held"][d] for d in dates],
            "by_kind": by_kind,
            "by_tier": by_tier,
        }
