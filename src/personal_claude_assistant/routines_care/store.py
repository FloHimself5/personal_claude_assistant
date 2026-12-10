"""SQLite store for care reminders (`care.db`): routines + one row per announced slot."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..util.db import connect as locked_connect
from .logic import DAYS, Med, Slot


class CareStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS care_meds (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL,"
            " time TEXT NOT NULL, days TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS care_slots (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " med_id INTEGER NOT NULL,"
            " day TEXT NOT NULL, sent_ts REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',"
            " followup_ts REAL, taken_ts REAL, UNIQUE (med_id, day))"
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- routines --------------------------------------------------------------------------------
    @staticmethod
    def _med(r) -> Med:
        return Med(r[0], r[1], r[2], tuple(d for d in r[3].split(",") if d), bool(r[4]))

    def add(self, text: str, time: str, days: list[str] | None = None) -> Med:
        text = " ".join(text.split())[:120]
        h, _, m = time.partition(":")
        if not text or not (h.isdigit() and m.isdigit() and int(h) < 24 and int(m) < 60 and len(m) == 2):
            raise ValueError("need a text and a time HH:MM")
        keys = list(days) if days else list(DAYS)
        cur = self._db.execute(
            "INSERT INTO care_meds (text, time, days) VALUES (?,?,?)",
            (text, f"{int(h):02d}:{m}", ",".join(keys)),
        )
        self._db.commit()
        return self.get(cur.lastrowid or 0)  # type: ignore[return-value]

    def get(self, med_id: int) -> Med | None:
        r = self._db.execute(
            "SELECT id,text,time,days,enabled FROM care_meds WHERE id=?", (med_id,)
        ).fetchone()
        return self._med(r) if r else None

    def meds(self) -> list[Med]:
        rows = self._db.execute(
            "SELECT id,text,time,days,enabled FROM care_meds ORDER BY time, id"
        ).fetchall()
        return [self._med(r) for r in rows]

    def remove(self, med_id: int) -> bool:
        cur = self._db.execute("DELETE FROM care_meds WHERE id=?", (med_id,))
        self._db.commit()
        return cur.rowcount > 0

    def find(self, ref: str) -> Med | None:
        """By id ("3", "#3") or by (part of) the text."""
        ref = ref.strip().lstrip("#").lower()
        if ref.isdigit():
            return self.get(int(ref))
        hits = [m for m in self.meds() if ref and ref in m.text.lower()]
        return hits[0] if len(hits) == 1 else None

    # -- slots -----------------------------------------------------------------------------------
    @staticmethod
    def _slot(r) -> Slot:
        return Slot(r[0], r[1], r[2], r[3], r[4], r[5])

    def slots_open(self, now: datetime) -> list[Slot]:
        """Today's slots plus every pending one (what `plan` needs)."""
        rows = self._db.execute(
            "SELECT id,med_id,day,sent_ts,status,followup_ts FROM care_slots WHERE day=? OR status='pending'",
            (f"{now:%Y-%m-%d}",),
        ).fetchall()
        return [self._slot(r) for r in rows]

    def open_slot(self, med_id: int, now: datetime) -> Slot | None:
        cur = self._db.execute(
            "INSERT OR IGNORE INTO care_slots (med_id, day, sent_ts) VALUES (?,?,?)",
            (med_id, f"{now:%Y-%m-%d}", now.timestamp()),
        )
        self._db.commit()
        if not cur.rowcount:
            return None
        r = self._db.execute(
            "SELECT id,med_id,day,sent_ts,status,followup_ts FROM care_slots WHERE id=?", (cur.lastrowid,)
        ).fetchone()
        return self._slot(r)

    def followed_up(self, slot_id: int, now: datetime) -> None:
        """The one follow-up went out: the slot is `missed` unless the user answers later."""
        self._db.execute(
            "UPDATE care_slots SET followup_ts=?, status='missed' WHERE id=? AND status='pending'",
            (now.timestamp(), slot_id),
        )
        self._db.commit()

    def mark_taken(self, slot_id: int, now: datetime) -> bool:
        cur = self._db.execute(
            "UPDATE care_slots SET status='taken', taken_ts=? WHERE id=? AND status!='taken'",
            (now.timestamp(), slot_id),
        )
        self._db.commit()
        return cur.rowcount > 0

    def latest_slot(self, med_id: int) -> Slot | None:
        r = self._db.execute(
            "SELECT id,med_id,day,sent_ts,status,followup_ts FROM care_slots"
            " WHERE med_id=? ORDER BY id DESC LIMIT 1",
            (med_id,),
        ).fetchone()
        return self._slot(r) if r else None

    def pending_slots(self) -> list[tuple[Slot, Med | None]]:
        rows = self._db.execute(
            "SELECT id,med_id,day,sent_ts,status,followup_ts FROM care_slots"
            " WHERE status IN ('pending','missed')"
            " ORDER BY id DESC LIMIT 20"
        ).fetchall()
        return [(self._slot(r), self.get(r[1])) for r in rows]

    def log(self, since_day: str) -> list[tuple[str, str, str]]:
        """(day, text, status) since `since_day`, oldest first."""
        rows = self._db.execute(
            "SELECT s.day, m.text, s.status FROM care_slots s LEFT JOIN care_meds m ON m.id=s.med_id"
            " WHERE s.day>=? ORDER BY s.day, s.id",
            (since_day,),
        ).fetchall()
        return [(r[0], r[1] or "(removed)", r[2]) for r in rows]
