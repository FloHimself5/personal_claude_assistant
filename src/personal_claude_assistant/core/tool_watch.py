"""Tool-search watch: which deferred tools the model finds through ToolSearch, and turns that end with a
"can't do that" reply without trying any tool. Counts and tool names only, never queries or reply text.
`/tools stats` (admin) shows the last 7 days so `agent.core_tools` / DEFAULT_CORE_TOOLS can be tuned."""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .tool_search import TOOL_SEARCH, short_name

log = logging.getLogger(__name__)

CANT = re.compile(
    r"\b(i\s+can(?:'|’)?t|i\s+cannot|i\s+am\s+(?:not\s+able|unable)|i'm\s+(?:not\s+able|unable)|"
    r"i\s+don(?:'|’)?t\s+have\s+access|no\s+access\s+to|"
    r"kann\s+(?:ich\s+)?(?:das\s+|dir\s+)?(?:leider\s+)?nicht|ich\s+kann\s+leider\s+nicht|"
    r"habe\s+keinen\s+zugriff|keinen\s+zugriff|nicht\s+möglich)",
    re.I,
)

FOUND, MISS, CANT_KIND = "found", "search_miss", "cant"


def search_outcomes(uses: Iterable[str]) -> tuple[int, list[str], int]:
    """(ToolSearch calls, deferred tools used right after a search, searches not followed by a tool)."""
    searches, found, pending = 0, [], 0
    for name in uses:
        if name == TOOL_SEARCH:
            searches += 1
            pending += 1
            continue
        if pending:
            found.append(short_name(name))
            pending = 0
    return searches, found, pending


class ToolWatch:
    """Events in SQLite (`path=None`: in memory). Thread-safe enough for one process (short writes)."""

    def __init__(self, path: Path | None = None) -> None:
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path) if path else ":memory:", timeout=10, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS tool_watch (ts TEXT NOT NULL, kind TEXT NOT NULL, tool TEXT NOT NULL)"
        )
        self._db.commit()

    def _add(self, kind: str, tool: str = "", now: datetime | None = None) -> None:
        ts = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
        self._db.execute("INSERT INTO tool_watch(ts, kind, tool) VALUES (?,?,?)", (ts, kind, tool))

    def observe(self, session_key: str, uses: list[str], reply: str, now: datetime | None = None) -> None:
        """One finished turn: `uses` = tool names in call order; `reply` = the final text (only matched)."""
        try:
            searches, found, missed = search_outcomes(uses)
            cant = not uses and bool(CANT.search(reply or ""))
            if searches:
                log.info(
                    "tool search: key=%s searches=%d then_used=%s unused=%d",
                    session_key,
                    searches,
                    ",".join(found) or "-",
                    missed,
                )
                for tool in found:
                    self._add(FOUND, tool, now)
                for _ in range(missed):
                    self._add(MISS, "", now)
            if cant:
                log.info("tool search: key=%s can't-style reply after no tool use", session_key)
                self._add(CANT_KIND, "", now)
            if searches or cant:
                self._db.commit()
        except Exception:
            log.exception("tool watch failed")

    def stats(self, days: int = 7, top: int = 10, now: datetime | None = None) -> str:
        since = ((now or datetime.now(UTC)) - timedelta(days=days)).astimezone(UTC).isoformat()
        rows = self._db.execute(
            "SELECT tool, COUNT(*) FROM tool_watch WHERE kind = ? AND ts >= ? "
            "GROUP BY tool ORDER BY COUNT(*) DESC, tool LIMIT ?",
            (FOUND, since, top),
        ).fetchall()
        counts = dict(
            self._db.execute(
                "SELECT kind, COUNT(*) FROM tool_watch WHERE ts >= ? GROUP BY kind", (since,)
            ).fetchall()
        )
        lines = [f"Tool search, last {days} days:"]
        if rows:
            lines += [f"{i}. `{tool}` {n}×" for i, (tool, n) in enumerate(rows, 1)]
        else:
            lines.append("no deferred tools found via search")
        lines.append(
            f"searches without a tool: {counts.get(MISS, 0)} · "
            f"can't-replies without tool use: {counts.get(CANT_KIND, 0)}"
        )
        lines.append("Frequent ones are candidates for `agent.core_tools`.")
        return "\n".join(lines)
