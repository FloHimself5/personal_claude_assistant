"""Merge the members' ``mealplan.db`` files into the shared one (share point ``mealplan``).

One dinner per evening: when both planned the same evening differently, the household sees one (what the
shared plan already has, else cooked before accepted before proposed, then the newer plan) and the other stays
on the day as an ``option`` until somebody chooses. Nothing is dropped: before anything is saved every source
dinner is looked up in the result, and the whole merge (one transaction) is rolled back when one is missing.
Sources are only read. The shared file remembers which weeks it took in (a hash), so a rerun adds nothing,
also not what somebody chose against in the meantime. The report has dates and counts, no meals."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..util.db import read_only_uri
from .planner import Day
from .store import NOT_SHARED, MealPlanStore, day_to_shared

RecipeMap = Callable[[int, str], "int | str | None"]
"""(recipe id, the plan's ``updated``) -> the id in the shared kitchen, or the title when it is not there."""


def _same_id(rid: int, _updated: str) -> int | str | None:
    return rid


@dataclass
class Source:
    name: str
    """The member's instance name."""
    db: Path
    partner: str = ""
    recipe: RecipeMap = _same_id


@dataclass
class Report:
    sources: int = 0
    dinners: int = 0
    weeks: int = 0
    both: list[str] = field(default_factory=list)
    """Evenings (ISO dates) with more than one planned dinner after the merge."""
    lost_recipes: int = 0

    def lines(self) -> list[str]:
        out = [
            f"meal plans: {self.sources} own plan file(s), {self.dinners} planned evening(s)",
            f"  shared plan afterwards: {self.weeks} week(s)",
            f"  planned by both, differently: {len(self.both)}"
            + (f" ({', '.join(self.both)}); both stay visible until one is chosen" if self.both else ""),
        ]
        if self.lost_recipes:
            out.append(f"  recipes that are not in the shared kitchen (kept by name): {self.lost_recipes}")
        return out


def _rows(db: Path) -> tuple[list[tuple], list[tuple], dict[str, str]]:
    con = sqlite3.connect(read_only_uri(db), uri=True)
    try:
        plans = con.execute("SELECT week, status, days, short_by, posted, updated FROM plans").fetchall()
        asks = con.execute("SELECT msg_id, week, date, answer FROM asks").fetchall()
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    finally:
        con.close()
    return plans, asks, meta


def _mark(name: str, week: str, status: str, days: str) -> tuple[str, str]:
    """(meta key, value) that says this version of a member's week is in the shared plan."""
    return f"merged:{name}:{week}", hashlib.sha256(f"{status}\n{days}".encode()).hexdigest()


def meal_key(d: dict[str, Any]) -> tuple[Any, ...] | None:
    """What is eaten (None: nothing planned)."""
    if d["kind"] == "recipe":
        return ("recipe", d.get("recipe_id"))
    if d["kind"] == "free":
        text = next((r for r in d.get("reasons") or [] if r.endswith(NOT_SHARED)), "")
        return ("text", text) if text else None
    return (d["kind"],)


def _keys(d: dict[str, Any]) -> set[tuple[Any, ...]]:
    return {k for x in (d, *(o["day"] for o in d["options"])) if (k := meal_key(x)) is not None}


@dataclass
class _Entry:
    by: str
    rank: tuple[Any, ...]
    day: dict[str, Any]


def _source_day(raw: dict[str, Any], src: Source, updated: str, rep: Report) -> dict[str, Any]:
    d = Day.from_json(raw).json()
    if d["kind"] == "recipe" and d["recipe_id"]:
        hit = src.recipe(int(d["recipe_id"]), updated)
        if isinstance(hit, str):
            rep.lost_recipes += 1
            d.update(kind="free", recipe_id=None, reasons=[hit + NOT_SHARED])
        elif hit is not None:
            d["recipe_id"] = hit
    return day_to_shared(d, src.name, src.partner)


def _merge_day(iso: str, entries: list[_Entry]) -> dict[str, Any]:
    """The best entry with every other dinner as an option."""
    entries = sorted(entries, key=lambda e: e.rank, reverse=True)
    main = {**entries[0].day, "options": list(entries[0].day["options"])}
    main_key = meal_key(main)
    seen = _keys(main)
    for e in entries[1:]:
        key = meal_key(e.day)
        if key == main_key:
            main["cooked"] = main["cooked"] or e.day["cooked"]
        for by, day in [(e.by, e.day), *((o["by"], o["day"]) for o in e.day["options"])]:
            k = meal_key(day)
            if k is None or k in seen:
                continue
            seen.add(k)
            oid = "-".join(str(x) for x in k)[:80]
            main["options"].append({"id": oid, "by": by, "day": {**day, "date": iso, "options": []}})
    return main


def merge(sources: list[Source], target: Path, *, dry_run: bool = True) -> Report:
    rep = Report()
    live = [s for s in sources if s.db.is_file()]
    rep.sources = len(live)
    store = None if dry_run else MealPlanStore(target)
    try:
        if store is None:
            _merge(live, target, None, rep)
        else:
            store.use_wal()  # the two instances that open it next find it ready
            with store.transaction():
                _merge(live, target, store, rep)
    finally:
        if store is not None:
            store.close()
    return rep


def _merge(live: list[Source], target: Path, store: MealPlanStore | None, rep: Report) -> None:
    weeks: dict[str, dict[str, list[_Entry]]] = {}
    status: dict[str, set[str]] = {}
    short: dict[str, list[int]] = {}
    want: dict[str, set[tuple[Any, ...]]] = {}
    posted: list[tuple[str, str]] = []
    asks: list[tuple[int, str, str, str | None, str]] = []

    def take(week: str, st: str, days: list[dict[str, Any]], n: int, by: str, home: bool, upd: str) -> None:
        status.setdefault(week, set()).add(st)
        short.setdefault(week, []).append(int(n))
        for d in days:
            key = meal_key(d)
            rank = (key is not None, home, bool(d["cooked"]), st == "accepted", upd)
            weeks.setdefault(week, {}).setdefault(d["date"], []).append(_Entry(by, rank, d))
            want.setdefault(d["date"], set()).update(_keys(d))
            if by and key is not None:
                rep.dinners += 1

    marks: dict[str, str] = {}
    known: dict[str, str] = {}
    asked: set[int] = set()
    if target.is_file():
        plans, own_asks, known = _rows(target)
        asked = {a[0] for a in own_asks}
        for week, st, days, n, _posted, upd in plans:
            take(week, st, [Day.from_json(d).json() for d in json.loads(days)], n, "", True, upd)
    for src in live:
        plans, own_asks, _meta = _rows(src.db)
        for week, st, days, n, was_posted, upd in plans:
            key, digest = _mark(src.name, week, st, days)
            if known.get(key) == digest:
                continue
            marks[key] = digest
            rows = [_source_day(d, src, upd, rep) for d in json.loads(days)]
            take(week, st, rows, n, src.name, False, upd)
            if was_posted:
                posted.append((week, src.name))
        asks += [(m, w, d, a, src.name) for m, w, d, a in own_asks if m not in asked]

    rep.weeks = len(weeks)
    for week, by_date in sorted(weeks.items()):
        days = [_merge_day(iso, by_date[iso]) for iso in sorted(by_date)]
        for d in days:
            if d["options"]:
                rep.both.append(d["date"])
            missing = want.get(d["date"], set()) - _keys(d)
            if missing:
                raise RuntimeError(f"merge would lose a dinner on {d['date']}; nothing was changed")
        if store is not None:
            st = "accepted" if "accepted" in status[week] else "proposed"
            store.put_raw(week, st, days, min(short[week]))
    if store is not None:
        for key, digest in marks.items():
            store.set_meta(key, digest)
        for week, name in posted:
            store.mark_posted(week, name)
        for mid, week, iso, answer, owner in asks:
            store.add_ask(mid, week, iso, owner)
            if answer is not None:
                store.answer(mid, answer)


def recipe_map(old_kitchen: Path, kitchen: Path, shared_at: datetime | None) -> RecipeMap:
    """For a member whose own kitchen was replaced by the shared one: plans from before `shared_at` name the
    recipes of `old_kitchen`; the shared recipe with the same title takes over."""

    def titles(db: Path) -> dict[int, str]:
        con = sqlite3.connect(read_only_uri(db), uri=True)
        try:
            return {int(i): str(t) for i, t in con.execute("SELECT id, title FROM recipes")}
        finally:
            con.close()

    old, new = titles(old_kitchen), titles(kitchen)
    by_title = {t.strip().casefold(): i for i, t in sorted(new.items(), reverse=True)}

    def convert(rid: int, updated: str) -> int | str | None:
        title = old.get(rid)
        if title is None:
            return rid
        if rid in new:
            if new[rid].strip().casefold() == title.strip().casefold():
                return rid
            try:
                at = datetime.fromisoformat(updated)
            except ValueError:
                at = None
            if at is not None and shared_at is not None and at > shared_at:
                return rid
        return by_title.get(title.strip().casefold(), title)

    return convert
