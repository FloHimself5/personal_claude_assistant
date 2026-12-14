#!/usr/bin/env python3
"""Merge readings of one plug name into another in plugs.db (idempotent, backs up first).

uv run python scripts/merge_plug_readings.py DB --from OLD --to NEW            # dry run (counts only)
uv run python scripts/merge_plug_readings.py DB --from OLD --to NEW --apply    # backup + rename rows
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path


def count(db: sqlite3.Connection, name: str) -> int:
    return db.execute("SELECT COUNT(*) FROM readings WHERE plug = ?", (name,)).fetchone()[0]


def merge(path: Path, old: str, new: str, apply: bool = False) -> dict[str, int | str]:
    db = sqlite3.connect(str(path))
    try:
        res: dict[str, int | str] = {"from_rows": count(db, old), "to_rows": count(db, new)}
        if not apply or res["from_rows"] == 0:
            return res
        backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        dst = sqlite3.connect(str(backup))
        try:
            db.backup(dst)
        finally:
            dst.close()
        with db:
            db.execute("UPDATE readings SET plug = ? WHERE plug = ?", (new, old))
        res.update(backup=backup.name, moved=res["from_rows"], to_rows=count(db, new))
        res["from_rows"] = count(db, old)
        return res
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db", type=Path)
    ap.add_argument("--from", dest="old", required=True)
    ap.add_argument("--to", dest="new", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if not a.db.is_file():
        print("db not found", file=sys.stderr)
        return 2
    print(("applied" if a.apply else "dry run"), merge(a.db, a.old, a.new, a.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
