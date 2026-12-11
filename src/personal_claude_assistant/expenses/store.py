# ruff: noqa: E501
"""SQLite store of the shared ledger (``expenses.db``). Members of the share point open the same file (WAL, 5 s
busy timeout). Money is integer cents; times are epoch seconds; dates ISO ``YYYY-MM-DD``.

Allocation sign convention: ``allocations.cents`` sum to the entry's *signed* total (income and refunds are
negative); a member's balance = what they paid - what they owe (sum of their allocations). A transfer entry
(settle-up) has payer = the one who paid and one allocation for the receiver."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from ..util.db import connect

BUSY_TIMEOUT_MS = 5000

ENTRY_FIELDS = (
    "id, group_id, date, description, category, type, payer, amount_cents, currency, created_by, created_at, "
    "source, attachment, import_ref, split, original_amount_cents, original_currency, exchange_rate, "
    "updated_at, deleted_at"
)
SIGNED = "CASE e.type WHEN 'income' THEN -e.amount_cents ELSE e.amount_cents END"
BUCKETS = {
    "day": "e.date",
    "week": "strftime('%Y-W%W', e.date)",
    "month": "substr(e.date,1,7)",
    "year": "substr(e.date,1,4)",
}


class ExpenseStore:
    def __init__(self, path: str | Path) -> None:
        path = Path(path)
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = connect(path, timeout=BUSY_TIMEOUT_MS / 1000)
        self._db.row_factory = sqlite3.Row
        with self._db.lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS groups (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, default_currency TEXT NOT NULL DEFAULT 'EUR',
                    default_split TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'household',
                    start TEXT NOT NULL DEFAULT '', end TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS members (
                    group_id TEXT NOT NULL, key TEXT NOT NULL, display TEXT NOT NULL,
                    PRIMARY KEY (group_id, key));
                CREATE TABLE IF NOT EXISTS entries (
                    id TEXT PRIMARY KEY, group_id TEXT NOT NULL, date TEXT NOT NULL, description TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'other', type TEXT NOT NULL DEFAULT 'expense',
                    payer TEXT NOT NULL, amount_cents INTEGER NOT NULL, currency TEXT NOT NULL,
                    created_by TEXT NOT NULL, created_at REAL NOT NULL, source TEXT NOT NULL DEFAULT 'chat',
                    attachment TEXT NOT NULL DEFAULT '', import_ref TEXT NOT NULL DEFAULT '',
                    split TEXT NOT NULL DEFAULT '', original_amount_cents INTEGER, original_currency TEXT NOT NULL DEFAULT '',
                    exchange_rate TEXT NOT NULL DEFAULT '', updated_at REAL, deleted_at REAL);
                CREATE INDEX IF NOT EXISTS entries_group_date ON entries (group_id, date);
                CREATE TABLE IF NOT EXISTS allocations (
                    entry TEXT NOT NULL, member TEXT NOT NULL, cents INTEGER NOT NULL, PRIMARY KEY (entry, member));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, who TEXT NOT NULL, entry TEXT NOT NULL,
                    kind TEXT NOT NULL, old TEXT NOT NULL DEFAULT '', new TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS events_entry ON events (entry);
                CREATE TABLE IF NOT EXISTS recurring (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, group_id TEXT NOT NULL, description TEXT NOT NULL,
                    category TEXT NOT NULL, payer TEXT NOT NULL, amount_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL, split TEXT NOT NULL DEFAULT '', day INTEGER NOT NULL,
                    start TEXT NOT NULL, created_by TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS notices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, to_instance TEXT NOT NULL, text TEXT NOT NULL,
                    created REAL NOT NULL, delivered INTEGER NOT NULL DEFAULT 0);
                """
            )
            self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- groups / members ------------------------------------------------------------------------
    def upsert_group(self, g: dict[str, Any]) -> None:
        with self._db.lock:
            self._db.execute(
                "INSERT INTO groups (id, name, default_currency, default_split, kind, start, end, archived) "
                "VALUES (:id,:name,:default_currency,:default_split,:kind,:start,:end,:archived) "
                "ON CONFLICT(id) DO UPDATE SET name=:name, default_currency=:default_currency, "
                "default_split=:default_split, kind=:kind, start=:start, end=:end, archived=:archived",
                {
                    "default_currency": "EUR",
                    "default_split": "",
                    "kind": "household",
                    "start": "",
                    "end": "",
                    "archived": 0,
                    **g,
                },
            )
            self._db.commit()

    def group(self, gid: str) -> dict[str, Any] | None:
        r = self._db.execute("SELECT * FROM groups WHERE id=?", (gid,)).fetchone()
        return dict(r) if r else None

    def groups(self, include_archived: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM groups" + ("" if include_archived else " WHERE archived=0") + " ORDER BY rowid"
        return [dict(r) for r in self._db.execute(q).fetchall()]

    def add_members(self, gid: str, members: list[tuple[str, str]]) -> None:
        with self._db.lock:
            self._db.executemany(
                "INSERT OR IGNORE INTO members (group_id, key, display) VALUES (?,?,?)",
                [(gid, k, d) for k, d in members],
            )
            self._db.commit()

    def members(self, gid: str) -> list[tuple[str, str]]:
        rows = self._db.execute("SELECT key, display FROM members WHERE group_id=? ORDER BY rowid", (gid,))
        return [(r["key"], r["display"]) for r in rows.fetchall()]

    # -- entries ---------------------------------------------------------------------------------
    def insert_entry(self, e: dict[str, Any], alloc: dict[str, int]) -> bool:
        """False when an entry with that id exists (idempotent adds)."""
        cols = [c.strip() for c in ENTRY_FIELDS.split(",")]
        row = {c: e.get(c) for c in cols}
        if row.get("created_at") is None:  # setdefault would keep the None the dict comprehension put there
            row["created_at"] = time.time()
        with self._db.lock:
            try:
                cur = self._db.execute(
                    f"INSERT OR IGNORE INTO entries ({', '.join(cols)}) "
                    f"VALUES ({', '.join(':' + c for c in cols)})",
                    row,
                )
                if cur.rowcount == 0:
                    self._db.rollback()
                    return False
                self._db.executemany(
                    "INSERT INTO allocations (entry, member, cents) VALUES (?,?,?)",
                    [(e["id"], m, c) for m, c in alloc.items()],
                )
                self._db.commit()
            except BaseException:
                self._db.rollback()  # never leave half an entry for the next commit to persist
                raise
        return True

    def entry(self, eid: str) -> dict[str, Any] | None:
        r = self._db.execute(f"SELECT {ENTRY_FIELDS} FROM entries e WHERE id=?", (eid,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["allocations"] = self.allocations(eid)
        return d

    def all_entries(self) -> list[dict[str, Any]]:
        rows = self._db.execute(f"SELECT {ENTRY_FIELDS} FROM entries e").fetchall()
        return [dict(r) for r in rows]

    def find_entry_prefix(self, prefix: str) -> list[str]:
        rows = self._db.execute(
            "SELECT id FROM entries WHERE id LIKE ? LIMIT 5", (prefix.replace("%", "") + "%",)
        )
        return [r["id"] for r in rows.fetchall()]

    def allocations(self, eid: str) -> dict[str, int]:
        rows = self._db.execute("SELECT member, cents FROM allocations WHERE entry=? ORDER BY rowid", (eid,))
        return {r["member"]: r["cents"] for r in rows.fetchall()}

    def list_entries(
        self, gid: str | None = None, limit: int = 10, before: str = "", include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        where, args = [], []
        if gid:
            where.append("group_id=?")
            args.append(gid)
        if before:
            where.append("date < ?")
            args.append(before)
        if not include_deleted:
            where.append("deleted_at IS NULL")
        q = f"SELECT {ENTRY_FIELDS} FROM entries e" + (" WHERE " + " AND ".join(where) if where else "")
        q += " ORDER BY date DESC, created_at DESC, id LIMIT ?"
        out = []
        for r in self._db.execute(q, (*args, max(1, limit))).fetchall():
            d = dict(r)
            d["allocations"] = self.allocations(d["id"])
            out.append(d)
        return out

    def replace_entry(self, eid: str, fields: dict[str, Any], alloc: dict[str, int] | None) -> None:
        with self._db.lock:
            try:
                if fields:
                    sets = ", ".join(f"{k}=:{k}" for k in fields)
                    self._db.execute(f"UPDATE entries SET {sets} WHERE id=:id", {**fields, "id": eid})
                if alloc is not None:
                    self._db.execute("DELETE FROM allocations WHERE entry=?", (eid,))
                    self._db.executemany(
                        "INSERT INTO allocations (entry, member, cents) VALUES (?,?,?)",
                        [(eid, m, c) for m, c in alloc.items()],
                    )
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def has_import_ref(self, group_id: str, ref: str) -> bool:
        r = self._db.execute(
            "SELECT 1 FROM entries WHERE group_id=? AND import_ref=? LIMIT 1", (group_id, ref)
        ).fetchone()
        return r is not None

    # -- events ----------------------------------------------------------------------------------
    def add_event(
        self, who: str, entry: str, kind: str, old: Any, new: Any, now: float | None = None
    ) -> None:
        with self._db.lock:
            self._db.execute(
                "INSERT INTO events (ts, who, entry, kind, old, new) VALUES (?,?,?,?,?,?)",
                (
                    now or time.time(),
                    who,
                    entry,
                    kind,
                    json.dumps(old, sort_keys=True) if old is not None else "",
                    json.dumps(new, sort_keys=True) if new is not None else "",
                ),
            )
            self._db.commit()

    def events(self, entry: str) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT * FROM events WHERE entry=? ORDER BY id", (entry,))
        return [dict(r) for r in rows.fetchall()]

    # -- aggregates (fixed SQL, no free-form queries) --------------------------------------------
    def paid_owed(self, gid: str) -> tuple[dict[tuple[str, str], int], dict[tuple[str, str], int]]:
        """(paid, owed) as {(currency, member): cents} over the live entries of a group."""
        paid: dict[tuple[str, str], int] = {}
        owed: dict[tuple[str, str], int] = {}
        for r in self._db.execute(
            f"SELECT currency, payer, SUM({SIGNED}) s FROM entries e WHERE group_id=? AND deleted_at IS NULL "
            "GROUP BY currency, payer",
            (gid,),
        ).fetchall():
            paid[(r["currency"], r["payer"])] = int(r["s"])
        for r in self._db.execute(
            "SELECT e.currency, a.member, SUM(a.cents) s FROM allocations a JOIN entries e ON e.id=a.entry "
            "WHERE e.group_id=? AND e.deleted_at IS NULL GROUP BY e.currency, a.member",
            (gid,),
        ).fetchall():
            owed[(r["currency"], r["member"])] = int(r["s"])
        return paid, owed

    def aggregate(
        self,
        by: str,
        bucket: str = "month",
        gid: str | None = None,
        since: str = "",
        until: str = "",
        category: str = "",
        payer: str = "",
        currency: str = "",
    ) -> list[dict[str, Any]]:
        """Totals (signed sum of expense + income entries, no transfers) grouped by category / period / payer /
        group; filters are bound parameters, the grouping column comes from a fixed map."""
        key = {
            "category": "e.category",
            "period": BUCKETS.get(bucket, BUCKETS["month"]),
            "payer": "e.payer",
            "group": "e.group_id",
        }.get(by)
        if key is None:
            raise ValueError("by must be category, period, payer or group")
        where, args = ["e.deleted_at IS NULL", "e.type != 'transfer'"], []
        for col, val, op in (
            ("e.group_id", gid, "="),
            ("e.date", since, ">="),
            ("e.date", until, "<="),
            ("e.category", category, "="),
            ("e.payer", payer, "="),
            ("e.currency", currency, "="),
        ):
            if val:
                where.append(f"{col} {op} ?")
                args.append(val)
        q = (
            f"SELECT {key} k, e.currency c, SUM({SIGNED}) total, COUNT(*) n FROM entries e "
            f"WHERE {' AND '.join(where)} GROUP BY k, e.currency ORDER BY {'k' if by == 'period' else 'total DESC'}"
        )
        return [
            {"key": r["k"], "currency": r["c"], "total_cents": int(r["total"]), "count": int(r["n"])}
            for r in self._db.execute(q, args).fetchall()
        ]

    def my_share(self, member: str, gid: str | None = None, since: str = "", until: str = "") -> int:
        """Sum of one member's allocations (what the spending cost them), expense/income entries only."""
        where, args = ["e.deleted_at IS NULL", "e.type != 'transfer'", "a.member=?"], [member]
        for col, val, op in (("e.group_id", gid, "="), ("e.date", since, ">="), ("e.date", until, "<=")):
            if val:
                where.append(f"{col} {op} ?")
                args.append(val)
        r = self._db.execute(
            f"SELECT COALESCE(SUM(a.cents),0) s FROM allocations a JOIN entries e ON e.id=a.entry WHERE {' AND '.join(where)}",
            args,
        ).fetchone()
        return int(r["s"])

    # -- recurring -------------------------------------------------------------------------------
    def add_recurring(self, r: dict[str, Any]) -> int:
        with self._db.lock:
            cur = self._db.execute(
                "INSERT INTO recurring (group_id, description, category, payer, amount_cents, currency, split, "
                "day, start, created_by) VALUES (:group_id,:description,:category,:payer,:amount_cents,"
                ":currency,:split,:day,:start,:created_by)",
                r,
            )
            self._db.commit()
            return int(cur.lastrowid or 0)

    def recurring(self, active_only: bool = True) -> list[dict[str, Any]]:
        q = "SELECT * FROM recurring" + (" WHERE active=1" if active_only else "") + " ORDER BY id"
        return [dict(r) for r in self._db.execute(q).fetchall()]

    def stop_recurring(self, rid: int) -> bool:
        with self._db.lock:
            cur = self._db.execute("UPDATE recurring SET active=0 WHERE id=? AND active=1", (rid,))
            self._db.commit()
            return cur.rowcount > 0

    # -- notices to the other members ------------------------------------------------------------
    def add_notice(self, to_instance: str, text: str, now: float | None = None) -> None:
        with self._db.lock:
            self._db.execute(
                "INSERT INTO notices (to_instance, text, created) VALUES (?,?,?)",
                (to_instance, text, now or time.time()),
            )
            self._db.commit()

    def pending_notices(self, to_instance: str) -> list[tuple[int, str]]:
        rows = self._db.execute(
            "SELECT id, text FROM notices WHERE to_instance=? AND delivered=0 ORDER BY id", (to_instance,)
        )
        return [(int(r["id"]), str(r["text"])) for r in rows.fetchall()]

    def mark_delivered(self, notice_id: int) -> None:
        with self._db.lock:
            self._db.execute("UPDATE notices SET delivered=1 WHERE id=?", (notice_id,))
            self._db.commit()
