# ruff: noqa: E501
"""CLI: python -m personal_claude_assistant.expenses.importers <file|dir> --group NAME --map ... [--apply]"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .apply import ExpenseSink, apply_import, build_plan, parse_map
from .csv_adapter import load_csv
from .neutral import Group, read_neutral, to_cents
from .tricount import load_tricount

HELP_TEXT = (
    "Import (e.g. from Tricount): 1) take a read-only snapshot on the Mac:\n"
    "  uv run --with tricount-api==0.1.2 python scripts/tricount_snapshot.py <share-link> --out private/imports/\n"
    "2) preview:  uv run python -m personal_claude_assistant.expenses.importers private/imports/tricount-<id>.json "
    '--group "<name>" --map "TricountName=alex,Other=sam" --expect "alex=-23.40,sam=23.40" --dry-run\n'
    "3) the same with --apply once the balance check matches."
)


def load_source(path: Path) -> Group:
    if path.is_dir():
        if (path / "entries.csv").exists():
            return read_neutral(path)
        files = sorted(path.glob("tricount-*.json"))
        if len(files) != 1:
            raise ValueError(f"{path}: expected one tricount-*.json or entries.csv, found {len(files)}")
        path = files[0]
    if path.suffix.lower() == ".json":
        return load_tricount(path)
    return load_csv(path)


def open_store_sink() -> ExpenseSink:
    """Bind to the expenses store. ASSUMPTION: adapter filled in once the store API is final."""
    try:
        from ..sink import StoreSink  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(
            "The expenses store adapter (expenses/sink.py: StoreSink) is not available yet."
        ) from exc
    return StoreSink()


def run(argv: list[str], sink: ExpenseSink | None = None) -> int:
    ap = argparse.ArgumentParser(prog="expenses.importers", description=__doc__)
    ap.add_argument("source", type=Path, help="tricount-<id>.json, a CSV file, or a dir with entries.csv")
    ap.add_argument("--group", required=True, help="group name to import into")
    ap.add_argument("--map", default="", help='"SourceName=member,Other=member2"')
    ap.add_argument("--expect", default="", help='balances read off the app, e.g. "alex=-23.40,sam=23.40"')
    ap.add_argument("--library-dir", type=Path, help="copy receipts into <dir>/Finances/<group>/")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview only (default)")
    mode.add_argument("--apply", action="store_true", help="write to the store")
    args = ap.parse_args(argv)

    group = load_source(args.source)
    mapping = parse_map(args.map)
    expect = {k: to_cents(v, group.currency) for k, v in parse_map(args.expect).items()} or None
    sink = sink or (open_store_sink() if args.apply else None)
    existing = sink.existing_refs(args.group) if sink else set()
    plan = build_plan(group, args.group, mapping, expect, existing)
    print(plan.render())
    if not args.apply:
        print("(dry run, nothing written)")
        return 0
    if plan.balance_ok is False or plan.unmapped:
        print("Not applying: fix the mapping / balance mismatch first.")
        return 1
    assert sink is not None
    done, skipped = apply_import(group, args.group, mapping, sink, args.library_dir)
    print(json.dumps({"imported": done, "already_present": skipped}))
    return 0
