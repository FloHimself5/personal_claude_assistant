"""Merge duplicate kitchen products (dry run by default).

    # write a starting plan from the automatic suggestions (edit it by hand afterwards)
    uv run python scripts/kitchen_merge_products.py --db kitchen.db --suggest plan.json
    # dry run: applies the plan to a temporary copy, prints the groups and cookable % before/after
    uv run python scripts/kitchen_merge_products.py --db kitchen.db --plan plan.json
    # apply (writes kitchen.db.bak-<time> first)
    uv run python scripts/kitchen_merge_products.py --db kitchen.db --plan plan.json --apply

Plan file: JSON list of {"name": "Sojasauce", "ids": [411, 190, 332], "keep": 411 (optional)}.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.kitchen.merge import MergeGroup, merge_products, pick_keep, refs, suggest
from personal_claude_assistant.kitchen.store import KitchenStore


def _backup(src: Path, dst: Path) -> None:
    """Consistent copy of a live WAL database."""
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, sqlite3.connect(dst) as d:
        s.backup(d)


def _cookable(store: KitchenStore, n: int) -> list[tuple[str, int]]:
    return [(c.recipe.title, round(c.share * 100)) for c in store.cookable(limit=n)]


def _describe(store: KitchenStore, g: MergeGroup) -> list[str]:
    keep = g.keep if g.keep is not None else pick_keep(store, g.ids)
    lines = [f"* {g.name}  (keep #{keep})"]
    for pid in g.ids:
        p = store.product(pid)
        if p is None:
            lines.append(f"    #{pid}  MISSING")
            continue
        r = refs(store, pid)
        mark = "=" if pid == keep else "-"
        lines.append(
            f"    {mark} #{pid} {p.name}  [recipes {r['recipe_ingredients']}, stock {r['stock']}, "
            f"shopping {r['shopping']}]"
        )
    return lines


def run(db: Path, plan: list[MergeGroup], apply: bool, top: int = 10) -> str:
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
            before_n = len(store.products())
            before = _cookable(store, top)
            for g in plan:
                out.extend(_describe(store, g))
            moved = 0
            for g in plan:
                moved += sum(merge_products(store, g).moved.values())
            after = _cookable(store, top)
            out.append("")
            out.append(
                f"{'APPLIED' if apply else 'DRY RUN'}: {len(plan)} groups, products {before_n} -> "
                f"{len(store.products())}, rows moved {moved}"
            )
            out.append("cookable before: " + ", ".join(f"{t} {p}%" for t, p in before[:5]))
            out.append("cookable after:  " + ", ".join(f"{t} {p}%" for t, p in after[:5]))
            drafts = len(store.drafts_all())
            if drafts:
                out.append(f"note: {drafts} open recipe draft(s) may still point at merged product ids")
        finally:
            store.close()
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--suggest", type=Path, help="write automatic suggestions as a plan file and stop")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if not args.db.is_file():
        print(f"no database at {args.db}", file=sys.stderr)
        return 2
    if args.suggest:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "kitchen.db"
            _backup(args.db, copy)
            store = KitchenStore(copy)
            groups = suggest(store)
            store.close()
        data = [{"name": g.name, "ids": g.ids, "keep": g.keep} for g in groups]
        args.suggest.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{len(groups)} suggested groups -> {args.suggest}")
        return 0
    if not args.plan:
        ap.error("--plan or --suggest is required")
    plan = [MergeGroup.parse(x) for x in json.loads(args.plan.read_text(encoding="utf-8"))]
    print(run(args.db, plan, args.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
