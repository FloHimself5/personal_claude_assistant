"""Move non-food stock (deodorant, bin bags, sponges...) to the "household" location; dry run by default.

    # dry run: lists the stock rows that would move (product, current location)
    uv run python scripts/kitchen_nonfood_cleanup.py --db kitchen.db
    # apply (writes kitchen.db.bak-<time> first)
    uv run python scripts/kitchen_nonfood_cleanup.py --db kitchen.db --apply
    # also give undated fridge rows a default best-before (kitchen/shelf_life.py; real dates stay)
    uv run python scripts/kitchen_nonfood_cleanup.py --db kitchen.db --fill-best-before [--apply]
    # extra non-food words (like config kitchen.nonfood_keywords)
    uv run python scripts/kitchen_nonfood_cleanup.py --db kitchen.db --keyword Katzenstreu --keyword Vlies

Household stock stays in the stock list and on the shopping list; recipes, cookable, use-it-up and eat soon
skip it.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.kitchen.nonfood import HOUSEHOLD, is_nonfood
from personal_claude_assistant.kitchen.shelf_life import default_best_before
from personal_claude_assistant.kitchen.store import KitchenStore


def _backup(src: Path, dst: Path) -> None:
    """Consistent copy of a live WAL database."""
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, sqlite3.connect(dst) as d:
        s.backup(d)


def nonfood_moves(store: KitchenStore, extra: list[str]) -> list[tuple[str, str, float, str]]:
    """(product, location, qty, unit) of stock rows outside household whose product is non-food."""
    cats = {p.id: p.category for p in store.products()}
    return [
        (r.name, r.location, r.qty, r.unit)
        for r in store.stock()
        if r.location != HOUSEHOLD and is_nonfood(r.name, cats.get(r.product_id), extra)
    ]


def best_before_fills(store: KitchenStore, extra: list[str]) -> list[tuple[int, str, str]]:
    """(stock id, product, default date) for fridge rows without a best-before (non-food left out)."""
    cats = {p.id: p.category for p in store.products()}
    out = []
    for r in store.stock(location="fridge"):
        cat = cats.get(r.product_id)
        if r.best_before is None and not is_nonfood(r.name, cat, extra):
            bb = default_best_before(r.name, cat, store.today())
            if bb is not None:
                out.append((r.id, r.name, bb))
    return out


def run(db: Path, apply: bool, fill: bool = False, extra: list[str] | None = None) -> str:
    extra = list(extra or [])
    out: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        target = db
        if not apply:
            target = Path(tmp) / "kitchen.db"
            _backup(db, target)
        else:
            bak = db.with_name(f"{db.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
            _backup(db, bak)
            out.append(f"backup: {bak}")
        store = KitchenStore(target)
        try:
            moves = nonfood_moves(store, extra)
            out.append(f"non-food stock to move to {HOUSEHOLD}: {len(moves)}")
            out.extend(f"  {name}  [{loc}]  {qty:g} {unit}" for name, loc, qty, unit in moves)
            for name in dict.fromkeys(m[0] for m in moves):
                store.stock_move(name, HOUSEHOLD)
            if fill:
                fills = best_before_fills(store, extra)
                out.append(f"fridge rows without best-before to fill: {len(fills)}")
                out.extend(f"  {name}  -> {bb}" for _, name, bb in fills)
                for sid, _, bb in fills:  # only rows that had no date (never overwrites a real one)
                    store._db.execute(
                        "UPDATE stock SET best_before=? WHERE id=? AND best_before IS NULL", (bb, sid)
                    )
                store._db.commit()
            out.append("APPLIED" if apply else "DRY RUN (nothing changed; --apply to write)")
        finally:
            store.close()
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--fill-best-before", action="store_true")
    ap.add_argument("--keyword", action="append", default=[], help="extra non-food keyword (repeatable)")
    args = ap.parse_args(argv)
    if not args.db.is_file():
        print(f"no database at {args.db}", file=sys.stderr)
        return 2
    print(run(args.db, args.apply, args.fill_best_before, args.keyword))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
