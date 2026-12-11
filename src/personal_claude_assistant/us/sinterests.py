# ruff: noqa: E501
"""Shared "us" interests (C8). An interest becomes shared only when BOTH partners said yes.

Each partner owns one consent row per interest (``sinterests``, visible to both, so the other one can be asked).
Proposing writes my row; the partner's Yes writes theirs; the interest is shared while every member has a row.
Unsharing deletes my own row (the other row alone is just an open proposal again). Only name and kind of an
interest that I proposed cross; nothing else of my private interests is ever written here."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from ..interests.model import KINDS
from .store import BOTH, UsStore, _iso

MAX_NAME = 80
DECLINED = "sinterest_no"
EXPIRE_DAYS = 30
"""An unanswered or declined proposal of mine is dropped after this many days."""


def key_of(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


class SharedInterests:
    def __init__(self, store: UsStore, members: list[str]) -> None:
        self.store, self.members = store, members
        self.me = store.me

    def _rows(self, where: str = "1", args: tuple = ()) -> list[dict[str, Any]]:
        return self.store._select("sinterests", where, args, "ORDER BY created, name")

    def propose(self, name: str, kind: str, now: datetime) -> tuple[dict[str, Any], bool]:
        """Say yes to sharing `name`. Returns (row, shared_now): shared at once when the partner already said yes."""
        name = " ".join(name.split())
        if not name or len(name) > MAX_NAME:
            raise ValueError("the interest needs a short name")
        kind = kind if kind in KINDS else "hobby"
        k = key_of(name)
        self.store._db.execute(
            "INSERT OR IGNORE INTO sinterests (owner, visible_to, key, name, kind, created) VALUES (?,?,?,?,?,?)",
            (self.me, BOTH, k, name, kind, _iso(now)),
        )
        self.store._db.commit()
        return self._mine(k) or {}, self.is_shared(k)

    def _mine(self, k: str) -> dict[str, Any] | None:
        rows = self._rows("owner=? AND key=?", (self.me, k))
        return rows[0] if rows else None

    def _owners(self, k: str) -> set[str]:
        return {r["owner"] for r in self._rows("key=?", (k,))}

    def is_shared(self, k: str) -> bool:
        return len(self.members) >= 2 and set(self.members) <= self._owners(key_of(k))

    def shared(self) -> list[dict[str, Any]]:
        """Interests both said yes to (one entry each: key, name, kind)."""
        out: dict[str, dict[str, Any]] = {}
        for r in self._rows():
            if self.is_shared(r["key"]):
                out.setdefault(r["key"], {"key": r["key"], "name": r["name"], "kind": r["kind"]})
        return list(out.values())

    def _declined_keys(self) -> set[str]:
        """Keys the partner declined (their notice row; only the key crosses, no reason)."""
        return {r["key"] for r in self.store._select("sdeclines", "owner<>?", (self.me,))}

    def waiting(self) -> list[dict[str, Any]]:
        """Interests I proposed that the partner has neither confirmed nor declined yet."""
        gone = self._declined_keys()
        return [
            r
            for r in self._rows("owner=?", (self.me,))
            if not self.is_shared(r["key"]) and r["key"] not in gone
        ]

    def declined(self) -> list[dict[str, Any]]:
        """Interests I proposed that the partner declined."""
        gone = self._declined_keys()
        return [
            r for r in self._rows("owner=?", (self.me,)) if not self.is_shared(r["key"]) and r["key"] in gone
        ]

    def dismiss(self, k: str) -> bool:
        """Drop my own waiting/declined proposal (cleans up a "declined" row)."""
        cur = self.store._db.execute("DELETE FROM sinterests WHERE owner=? AND key=?", (self.me, key_of(k)))
        self.store._db.commit()
        return cur.rowcount > 0

    def expire(self, now: datetime, days: int = EXPIRE_DAYS) -> int:
        """Delete my proposals that stayed unanswered or declined for `days` days. Shared ones stay."""
        cutoff = _iso(now - timedelta(days=days))
        return sum(self.dismiss(r["key"]) for r in self.waiting() + self.declined() if r["created"] < cutoff)

    def pending(self) -> list[dict[str, Any]]:
        """The partner's proposals I have neither confirmed nor declined (what I get asked)."""
        mine = {r["key"] for r in self._rows("owner=?", (self.me,))}
        return [
            r for r in self._rows("owner<>?", (self.me,))
            if r["key"] not in mine and not self.store.is_seen(DECLINED, r["key"])
        ]  # fmt: skip

    def asked(self, k: str) -> bool:
        return self.store.is_seen("sinterest_asked", k)

    def mark_asked(self, k: str) -> None:
        self.store.mark_seen("sinterest_asked", k)

    def confirm(self, k: str, now: datetime) -> dict[str, Any]:
        """My yes to the partner's proposal."""
        theirs = next((r for r in self._rows("owner<>? AND key=?", (self.me, key_of(k)))), None)
        if theirs is None:
            raise LookupError("no such proposal")
        self.propose(theirs["name"], theirs["kind"], now)
        return theirs

    def decline(self, k: str, now: datetime | None = None) -> None:
        """No to the partner's proposal: never ask again, and tell them "declined" (the key only)."""
        k = key_of(k)
        self.store.mark_seen(DECLINED, k)
        self.store._db.execute(
            "INSERT OR IGNORE INTO sdeclines (owner, visible_to, key, created) VALUES (?,?,?,?)",
            (self.me, BOTH, k, _iso(now or datetime.now())),
        )
        self.store._db.commit()

    def unshare(self, ref: str) -> dict[str, Any] | None:
        """Withdraw my yes (shared -> no longer shared; also drops my open proposal). By name or part of it."""
        want = key_of(ref)
        mine = self._rows("owner=?", (self.me,))
        hit = next((r for r in mine if r["key"] == want), None)
        if hit is None:
            hits = [r for r in mine if want and want in r["key"]]
            hit = hits[0] if len(hits) == 1 else None
        if hit is None:
            return None
        self.store._db.execute("DELETE FROM sinterests WHERE owner=? AND key=?", (self.me, hit["key"]))
        self.store._db.commit()
        self.store.mark_seen(DECLINED, hit["key"])  # do not ask me again about the partner's still-open row
        return hit

    def text(self) -> str:
        lines = [f"- {r['name']} ({KINDS.get(r['kind'], r['kind'])})" for r in self.shared()]
        lines += [f"- {r['name']}: waiting for the other one" for r in self.waiting()]
        lines += [f"- {r['name']}: declined" for r in self.declined()]
        return "\n".join(lines) or "No shared interests yet. /us interest <name> proposes one."
