"""Move cardio numbers that were stored as a weight into their own fields. Never deletes anything.

    uv run python scripts/workouts_fix_cardio.py --db data/workouts.db                # dry run (default)
    uv run python scripts/workouts_fix_cardio.py --db data/workouts.db --apply        # backup, then fix
    uv run python scripts/workouts_fix_cardio.py --db data/workouts.db --undo <db>.cardiofix-<ts>.json

Before the cardio fields existed, "treadmill 30 min 11 km/h incline 5%" ended up as a weight ("5 kg") on the
treadmill set. Rule, for sets of cardio exercises that have a weight and no cardio fields yet:
  treadmill / elliptical: weight up to 15 -> incline in %; above 15 up to 25 -> speed in km/h
  other cardio (bike, rower, ...): weight up to 40 -> resistance level
  anything else (a real weight on a cardio machine, or a number that fits neither) -> listed, left alone
The weight is cleared on the corrected rows. `--workout N` / `--since YYYY-MM-DD` narrow the rows (the
plan is reviewed first anyway). `--apply` copies the database to `<db>.bak-<ts>` and writes an undo log
(`<db>.cardiofix-<ts>.json`, before and after values by set id); `--undo <log>` puts the old weight back for
every row that still has the corrected values. The plan prints only ids and numbers. Run it while the
assistant is stopped or accept SQLite's WAL locking."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.workouts.library import INCLINE_KEYS, is_cardio
from personal_claude_assistant.workouts.store import _CARDIO_COLS

MAX_INCLINE = 15.0
MAX_SPEED = 25.0
MAX_LEVEL = 40.0


def _cols(db: sqlite3.Connection) -> set[str]:
    return {r[1] for r in db.execute("PRAGMA table_info(sets)")}


def plan(db: sqlite3.Connection, workout: int | None = None, since: str | None = None) -> list[dict]:
    """[{id, workout_id, exercise, old, field, new}] for every cardio set whose weight is a mistaken value;
    `field` is None for rows that are only reported."""
    have = _cols(db)
    extra = (
        " AND s.speed_kmh IS NULL AND s.incline_pct IS NULL AND s.level IS NULL" if "level" in have else ""
    )
    sql = (
        "SELECT s.id, s.workout_id, e.key, e.muscle, s.weight_kg "
        "FROM sets s JOIN exercises e ON e.id = s.exercise_id "
        "WHERE s.weight_kg IS NOT NULL AND s.weight_kg > 0" + extra
    )
    args: list = []
    if workout is not None:
        sql += " AND s.workout_id = ?"
        args.append(workout)
    if since:
        sql += " AND s.done_at >= ?"
        args.append(since)
    rows = []
    for sid, wid, key, muscle, w in db.execute(sql + " ORDER BY s.id", args):
        if not is_cardio(key, muscle or ""):
            continue
        if key in INCLINE_KEYS:
            field = "incline_pct" if w <= MAX_INCLINE else "speed_kmh" if w <= MAX_SPEED else None
        else:
            field = "level" if w <= MAX_LEVEL else None
        rows.append({"id": sid, "workout_id": wid, "exercise": key, "old": w, "field": field, "new": w})
    return rows


def show(rows: list[dict]) -> str:
    out = [f"{'set':>6} {'workout':>8} {'exercise':<16} {'weight':>8}  ->  field"]
    for r in rows:
        to = f"{r['field']} = {r['new']:g}, weight cleared" if r["field"] else "left alone (no fit)"
        out.append(f"{r['id']:>6} {r['workout_id']:>8} {r['exercise']:<16} {r['old']:>8g}  ->  {to}")
    return "\n".join(out)


def apply(db_path: Path, rows: list[dict], now: datetime) -> Path:
    stamp = now.strftime("%Y%m%d-%H%M%S")
    bak = db_path.with_name(f"{db_path.name}.bak-{stamp}")
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(bak)
    src.backup(dst)
    dst.close()
    todo = [r for r in rows if r["field"]]
    log = db_path.with_name(f"{db_path.name}.cardiofix-{stamp}.json")
    with src:
        for col in _CARDIO_COLS:
            if col not in _cols(src):
                src.execute(f"ALTER TABLE sets ADD COLUMN {col} REAL")  # noqa: S608
        for r in todo:
            src.execute(
                f"UPDATE sets SET weight_kg = NULL, {r['field']} = ? WHERE id = ?", (r["new"], r["id"])
            )  # noqa: S608
    src.close()
    log.write_text(json.dumps({"backup": bak.name, "rows": todo}, indent=1), encoding="utf-8")
    return log


def undo(db_path: Path, log_path: Path) -> tuple[int, int]:
    """(restored, skipped): rows changed again since the fix are skipped."""
    data = json.loads(log_path.read_text(encoding="utf-8"))
    db = sqlite3.connect(db_path)
    ok = skipped = 0
    with db:
        for r in data["rows"]:
            col = r["field"]
            if col not in _cols(db):
                skipped += 1
                continue
            cur = db.execute(
                f"UPDATE sets SET weight_kg = ?, {col} = NULL "  # noqa: S608
                f"WHERE id = ? AND weight_kg IS NULL AND {col} = ?",
                (r["old"], r["id"], r["new"]),
            )
            ok += cur.rowcount
            skipped += 1 - cur.rowcount
    db.close()
    return ok, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="data/workouts.db")
    ap.add_argument("--apply", action="store_true", help="back up the database, then write the fix")
    ap.add_argument("--undo", metavar="LOG", help="restore the rows listed in an undo log")
    ap.add_argument("--workout", type=int, help="only sets of this workout id")
    ap.add_argument("--since", help="only sets done on or after this date (YYYY-MM-DD)")
    a = ap.parse_args(argv)
    path = Path(a.db)
    if not path.exists():
        print(f"no database at {path}", file=sys.stderr)
        return 2
    if a.undo:
        ok, skipped = undo(path, Path(a.undo))
        print(f"restored {ok} set(s), skipped {skipped} (changed since)")
        return 0
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    rows = plan(db, a.workout, a.since)
    db.close()
    if not rows:
        print("nothing to fix")
        return 0
    print(show(rows))
    n = sum(1 for r in rows if r["field"])
    if not a.apply:
        print(f"\ndry run: {n} set(s) would change; add --apply to write (a backup is made first)")
        return 0
    log = apply(path, rows, datetime.now())
    print(f"\nfixed {n} set(s); undo log: {log}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
