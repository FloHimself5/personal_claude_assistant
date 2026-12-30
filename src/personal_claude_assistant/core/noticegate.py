"""Quiet hours and digests for proactive messages (notifications v2).

During quiet hours everything except safety, running approvals (needs_you) and reminders the user set for a
certain time (`Notice.rings`) is held. Outside quiet hours, low-tier reports and nudges without buttons are
collected into the next digest (one message listing the items; an empty digest sends nothing). Held night
items are handed to the briefing through `morning_info()` (its "while you slept" block) and are otherwise
released after quiet hours end. Items live in a small SQLite file."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from datetime import datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from .interfaces import Card, Notice
from .notice import (
    DIGESTIBLE,
    FOR_YOU,
    PASS_DRIVING,
    PASS_QUIET,
    PROGRESS,
    REPORT,
    WHENEVER,
    make_notice,
    stored_notifications,
    t,
)
from .quiet import QuietHours, parse_hhmm

log = logging.getLogger(__name__)

GRACE = timedelta(minutes=30)
"""Held night items that the briefing did not take are released this long after quiet hours end."""
KEEP = timedelta(hours=36)
SAME_MORNING = timedelta(hours=20)
"""A briefing that is built again shows the night's items again for this long, the next one does not."""
MAX_LINES = 12
LINE_MAX = 110

Send = Callable[..., Awaitable[Any]]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS held (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, reason TEXT NOT NULL, kind TEXT NOT NULL,
    tier TEXT NOT NULL, open TEXT NOT NULL, line TEXT NOT NULL, shown INTEGER NOT NULL DEFAULT 0,
    released INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def parse_window(text: str) -> QuietHours | None:
    """``"22:00-07:00"`` -> QuietHours; empty = None (off)."""
    if not text or not text.strip():
        return None
    start, _, end = text.partition("-")
    return QuietHours(start.strip(), end.strip())


def line_of(text: str, card: Card | None = None, notice: Notice | None = None) -> str:
    """One short line for a held item: notice title, else card title, else the text's first line."""
    first = (notice.title if notice else "") or (card.title if card else "") or text
    first = " ".join(first.strip().split("\n", 1)[0].split())
    return first if len(first) <= LINE_MAX else first[: LINE_MAX - 1] + "…"


class NoticeGate:
    def __init__(
        self,
        path: Path,
        quiet: str = "",
        digests: list[str] | None = None,
        tz: tzinfo | None = None,
        language: str = "de",
        clock: Callable[[], datetime] | None = None,
        overrides: Path | None = None,
        driving: Any | None = None,
    ) -> None:
        self.path = path
        self.driving = driving
        """core/driving.DrivingState; while on, whenever/for_you items are held until driving ends."""
        self.overrides = overrides
        self._cfg_window = parse_window(quiet)
        self._cfg_times = sorted({parse_hhmm(x) for x in digests or []})
        self.tz = tz
        self.language = language
        self.clock = clock or (lambda: datetime.now(tz).astimezone(tz) if tz else datetime.now().astimezone())
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db:
            db.executescript(_SCHEMA)
            db.execute("INSERT OR IGNORE INTO meta VALUES ('released', ?)", (self.clock().isoformat(),))
            db.commit()

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _stored(self) -> tuple[QuietHours | None, list[time]] | None:
        """The phone app's choice (app_settings.json); it beats the config. None = not set."""
        got = stored_notifications(self.overrides) if self.overrides else None
        if got is None:
            return None
        try:
            return parse_window(got[0]), sorted({parse_hhmm(x) for x in got[1]})
        except ValueError:
            return None

    @property
    def window(self) -> QuietHours | None:
        st = self._stored()
        return st[0] if st else self._cfg_window

    @property
    def times(self) -> list[time]:
        st = self._stored()
        return st[1] if st else self._cfg_times

    @property
    def active(self) -> bool:
        return self.window is not None or bool(self.times)

    def quiet_now(self, now: datetime | None = None) -> bool:
        now = now or self.clock()
        return (self.window is not None and self.window.active(now)) or self.calm_now(now)

    # ---- calm morning (A27): after a short night non-urgent notices wait until mid-morning ---------

    @property
    def calm_until(self) -> datetime | None:
        with closing(self._db()) as db:
            row = db.execute("SELECT v FROM meta WHERE k='calm_until'").fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def calm_now(self, now: datetime | None = None) -> bool:
        until = self.calm_until
        return until is not None and (now or self.clock()) < until

    def set_calm(self, hhmm: str | None) -> None:
        """Hold like quiet hours until `hhmm` today (None / "" clears it); urgent kinds still pass."""
        with closing(self._db()) as db:
            if hhmm:
                until = datetime.combine(self.clock().date(), parse_hhmm(hhmm), tzinfo=self.clock().tzinfo)
                db.execute("INSERT OR REPLACE INTO meta VALUES ('calm_until', ?)", (until.isoformat(),))
            else:
                db.execute("DELETE FROM meta WHERE k='calm_until'")
            db.commit()

    def driving_now(self) -> bool:
        return bool(self.driving is not None and self.driving.on)

    # ---- intake ---------------------------------------------------------------------------------

    def holds(self, notice: Notice | None, has_actions: bool = False) -> str:
        """Why a message would not go out right now: quiet | driving | digest; "" = it goes out."""
        if notice is None or not notice.kind or notice.kind == PROGRESS:
            return ""
        if self.quiet_now():
            return "" if notice.kind in PASS_QUIET or notice.rings else "quiet"
        if self.driving_now():
            passes = notice.kind in PASS_DRIVING or notice.tier not in (WHENEVER, FOR_YOU)
            return "" if passes else "driving"
        if self.times and notice.tier == WHENEVER and notice.kind in DIGESTIBLE and not has_actions:
            return "digest"
        return ""

    def consider(
        self, text: str, notice: Notice | None, card: Card | None = None, has_actions: bool = False
    ) -> bool:
        """True when the message was taken (held for quiet hours or collected into a digest)."""
        reason = self.holds(notice, has_actions)
        if not reason or notice is None:
            return False
        with closing(self._db()) as db:
            db.execute(
                "INSERT INTO held (at, reason, kind, tier, open, line) VALUES (?,?,?,?,?,?)",
                (
                    self.clock().isoformat(),
                    reason,
                    notice.kind,
                    notice.tier,
                    notice.open,
                    line_of(text, card, notice),
                ),
            )
            db.commit()
        return True

    # ---- reading --------------------------------------------------------------------------------

    def morning_info(self) -> list[str] | None:
        """Lines for the briefing's "while you slept" block (items held during quiet hours); they count as
        delivered and are not repeated by a digest. None when nothing was held."""
        since = (self.clock() - SAME_MORNING).isoformat()
        with closing(self._db()) as db:
            rows = db.execute(
                "SELECT id, line FROM held WHERE reason='quiet' AND released=0 AND (shown=0 OR at>=?)"
                " ORDER BY id",
                (since,),
            ).fetchall()
            if not rows:
                return None
            db.execute("UPDATE held SET shown=1 WHERE reason='quiet' AND released=0")
            db.commit()
        return [r[1] for r in rows]

    def pending(self) -> list[tuple[str, str, str]]:
        """(reason, line, open) of everything waiting for release (not yet shown in a briefing)."""
        with closing(self._db()) as db:
            return db.execute(
                "SELECT reason, line, open FROM held WHERE released=0 AND shown=0 ORDER BY id"
            ).fetchall()

    # ---- release --------------------------------------------------------------------------------

    def _moments(self, now: datetime) -> list[datetime]:
        out = []
        for back in (1, 0):
            day = (now - timedelta(days=back)).date()
            for tm in self.times:
                out.append(datetime.combine(day, tm, tzinfo=now.tzinfo))
            if self.window is not None:
                end = datetime.combine(day, self.window.end, tzinfo=now.tzinfo) + GRACE
                out.append(end)
        if (calm := self.calm_until) is not None:
            out.append(calm)
        return [m for m in sorted(out) if m <= now and not (self.window and self.window.active(m))]

    def _last(self, db: sqlite3.Connection) -> datetime | None:
        row = db.execute("SELECT v FROM meta WHERE k='released'").fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def due(self, now: datetime | None = None) -> bool:
        now = now or self.clock()
        if self.quiet_now(now) or self.driving_now():
            return False
        with closing(self._db()) as db:
            if db.execute("SELECT 1 FROM held WHERE reason='driving' AND released=0 LIMIT 1").fetchone():
                return True  # driving ended: release what was held
        moments = self._moments(now)
        if not moments:
            return False
        with closing(self._db()) as db:
            last = self._last(db)
        return last is None or moments[-1] > last

    def digest_text(self, rows: list[tuple[str, str, str]]) -> tuple[str, str] | None:
        """(title, body) of a digest listing the items; None for an empty digest."""
        if not rows:
            return None
        lines = [f"• {line}" for _, line, _ in rows[:MAX_LINES]]
        if len(rows) > MAX_LINES:
            lines.append(t(self.language, "digest_more", n=len(rows) - MAX_LINES))
        count = (
            t(self.language, "digest_one")
            if len(rows) == 1
            else t(self.language, "digest_count", n=len(rows))
        )
        return t(self.language, "digest_title"), count + "\n" + "\n".join(lines)

    async def release(self, send: Send, now: datetime | None = None) -> bool:
        """Post the waiting items as one digest when a digest time (or the end of quiet hours) has passed.
        Returns whether a message went out; an empty digest posts nothing."""
        now = now or self.clock()
        if not self.due(now):
            return False
        with closing(self._db()) as db:  # what arrives while the digest is posted waits for the next one
            top = db.execute("SELECT COALESCE(MAX(id), 0) FROM held").fetchone()[0]
        rows = self.pending()
        built = self.digest_text(rows)
        sent = False
        if built is not None:
            title, body = built
            notice = make_notice(REPORT, FOR_YOU, "chat", title, body, inbox="digest")
            await send(f"{title}\n{body}", notice=notice)
            sent = True
        with closing(self._db()) as db:
            db.execute("UPDATE held SET released=1 WHERE released=0 AND shown=0 AND id<=?", (top,))
            db.execute("DELETE FROM held WHERE released=1 OR at < ?", ((now - KEEP).isoformat(),))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('released', ?)", (now.isoformat(),))
            db.commit()
        return sent

    async def run(self, stop: asyncio.Event, send: Send, every: float = 60.0) -> None:
        while not stop.is_set():
            try:
                await self.release(send)
            except Exception:
                log.exception("notifications: digest release failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass
