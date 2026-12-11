# ruff: noqa: E501
"""Bucket list with private swipes (R52).

Ideas are shared (both see the title). The votes are not: a ``swipes`` row has ``visible_to`` = its owner only,
so the wall (``UsStore._select``) never hands the partner's vote to this instance. The one privileged read is
``_votes()``: it runs on every write, reduces the votes of all members to one boolean (match or not) and stores
that in ``matches`` (visible to both). Nothing else about the other's vote (no, maybe, or who voted) leaves it."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .store import BOTH, UsStore, _iso, vis_of

VOTES = ("yes", "maybe", "no")
KINDS = ("trip", "restaurant", "activity", "try")
MAX_TITLE = 120
MAX_NOTE = 500
_VOTE_ALIASES = {"ja": "yes", "vielleicht": "maybe", "nein": "no", "y": "yes", "n": "no"}


def parse_vote(text: str) -> str:
    v = text.strip().lower()
    v = _VOTE_ALIASES.get(v, v)
    if v not in VOTES:
        raise ValueError(f"vote must be one of {', '.join(VOTES)}")
    return v


def is_match(votes: list[str], mode: str, n_members: int) -> bool:
    """`votes` of everyone who swiped; a match needs all members to have voted."""
    if n_members < 2 or len(votes) < n_members or "no" in votes:
        return False
    if mode == "yes":
        return all(v == "yes" for v in votes)
    return "yes" in votes  # yes_maybe: nobody said no and at least one yes


def _check_link(link: str) -> str:
    link = link.strip()
    if link and not re.match(r"https?://\S+$", link):
        raise ValueError("the link must start with http:// or https://")
    return link


class Bucket:
    def __init__(self, store: UsStore, members: list[str], mode: str = "yes") -> None:
        self.store, self.members, self.mode = store, members, mode
        self.me = store.me

    @property
    def _db(self):
        return self.store._db

    # -- ideas ---------------------------------------------------------------------------------
    def add(self, title: str, kind: str, now: datetime, link: str = "") -> int:
        title = " ".join(title.split())
        if not title or len(title) > MAX_TITLE:
            raise ValueError("the idea needs a short title")
        kind = kind.strip().lower() or "try"
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        link = _check_link(link)
        for r in self._items():
            if r["title"].lower() == title.lower() and not r["done_at"]:
                return int(r["id"])  # already on the list
        cur = self._db.execute(
            "INSERT INTO bucket (owner, visible_to, title, kind, link, created) VALUES (?,?,?,?,?,?)",
            (self.me, BOTH, title, kind, link, _iso(now)),
        )
        self._db.commit()
        item = int(cur.lastrowid)
        self.swipe(item, "yes", now)  # adding an idea means you want it
        return item

    def _items(self, where: str = "1", args: tuple = ()) -> list[dict[str, Any]]:
        return self.store._select("bucket", where, args, "ORDER BY id")

    def get(self, item_id: int) -> dict[str, Any] | None:
        rows = self._items("id=?", (item_id,))
        return rows[0] if rows else None

    def find(self, ref: str) -> dict[str, Any] | None:
        """An item by id (``12`` / ``#12``) or by a part of its title (only when unambiguous)."""
        ref = ref.strip().lstrip("#")
        if ref.isdigit():
            return self.get(int(ref))
        hits = [r for r in self._items() if ref.lower() in r["title"].lower()]
        return hits[0] if len(hits) == 1 else None

    # -- swipes --------------------------------------------------------------------------------
    def deck(self) -> list[dict[str, Any]]:
        """Open ideas I have not swiped yet (what the swipe deck shows)."""
        mine = {r["item_id"] for r in self.store._select("swipes", "owner=?", (self.me,))}
        return [r for r in self._items("done_at IS NULL") if r["id"] not in mine]

    def swipe(self, item_id: int, vote: str, now: datetime) -> bool:
        """Store my vote; returns True when the idea is a match now. Matches are computed on write."""
        vote = parse_vote(vote)
        if self.get(item_id) is None:
            raise LookupError(f"no idea #{item_id}")
        self._db.execute(
            "INSERT INTO swipes (owner, visible_to, item_id, vote, created) VALUES (?,?,?,?,?) "
            "ON CONFLICT(owner, item_id) DO UPDATE SET vote=excluded.vote, created=excluded.created",
            (self.me, vis_of(self.me), item_id, vote, _iso(now)),
        )
        self._db.commit()
        return self._recompute(item_id, now)

    def _votes(self, item_id: int) -> list[str]:
        """Privileged: every member's vote on the item, for the match test only (never returned to callers)."""
        with self._db.lock:
            cur = self._db.execute("SELECT vote FROM swipes WHERE item_id=?", (item_id,))
            return [r[0] for r in cur.fetchall()]

    def _recompute(self, item_id: int, now: datetime) -> bool:
        match = is_match(self._votes(item_id), self.mode, len(self.members))
        have = bool(self.store._select("matches", "item_id=?", (item_id,)))
        if match and not have:
            self._db.execute(
                "INSERT OR IGNORE INTO matches (item_id, owner, visible_to, created) VALUES (?,?,?,?)",
                (item_id, self.me, BOTH, _iso(now)),
            )
            self._db.commit()
            title = (self.get(item_id) or {}).get("title", "?")
            other = next((m for m in self.members if m != self.me), self.me)
            self.store.log_cross(now, "match", f"bucket list match: {title}", to=other)
        elif not match and have:
            self._db.execute("DELETE FROM matches WHERE item_id=?", (item_id,))
            self._db.commit()
        return match

    # -- matches and done ----------------------------------------------------------------------
    def matches(self, include_done: bool = False) -> list[dict[str, Any]]:
        ids = {r["item_id"] for r in self.store._select("matches")}
        return [r for r in self._items() if r["id"] in ids and (include_done or not r["done_at"])]

    def done(self, item_id: int, now: datetime, note: str = "", link: str = "") -> dict[str, Any]:
        item = self.get(item_id)
        if item is None or item_id not in {r["id"] for r in self.matches(include_done=True)}:
            raise LookupError("only a match of you both can be ticked off")
        note = " ".join(note.split())[:MAX_NOTE]
        link = _check_link(link)
        self._db.execute(
            "UPDATE bucket SET done_at=?, done_note=?, done_link=? WHERE id=? AND done_at IS NULL",
            (now.date().isoformat(), note, link, item_id),
        )
        self._db.commit()
        return self.get(item_id) or item

    def remove(self, item_id: int) -> bool:
        """Only the one who added an idea can remove it (also removes everyone's swipes on it)."""
        cur = self._db.execute("DELETE FROM bucket WHERE id=? AND owner=?", (item_id, self.me))
        if cur.rowcount:
            with self._db.lock:
                self._db.execute("DELETE FROM swipes WHERE item_id=?", (item_id,))
                self._db.execute("DELETE FROM matches WHERE item_id=?", (item_id,))
        self._db.commit()
        return cur.rowcount > 0

    # -- text ----------------------------------------------------------------------------------
    def matches_text(self) -> str:
        rows = self.matches()
        if not rows:
            return "No match yet. A match shows up here once you both said yes."
        return "\n".join(f"#{r['id']} {r['title']} ({r['kind']})" for r in rows)

    def done_text(self) -> str:
        rows = [r for r in self.matches(include_done=True) if r["done_at"]]
        return (
            "\n".join(
                f"{r['done_at']} {r['title']}" + (f" - {r['done_note']}" if r["done_note"] else "")
                for r in rows
            )
            or "Nothing ticked off yet."
        )
