"""One-off clean-up of the to-do table: archive rows that are not to-dos. Never hard-deletes.

    uv run python scripts/todos_cleanup.py --db data/state.db            # dry run (default): prints the plan
    uv run python scripts/todos_cleanup.py --db data/state.db --apply    # backup, then archive
    uv run python scripts/todos_cleanup.py --db data/state.db --undo data/state.db.cleanup-<ts>.json

Rules (open, unarchived rows only):
  IDEA   text starts with "Idea:" / "Idee:" / "Idea (gimmick):" / "Ideen für ..." -> archived, kind=idea
  NOTE   text starts with "Note:" / "Notiz:" / "Design:" -> archived, kind=note
  TEST   test step / checklist text, or "Test <word> ..." -> archived, kind=test (review the plan: a real
         task that merely starts with "Test" would match too)
  ERR    error-looking text (error #N, Traceback, ...)   -> reported for you (archived with --archive-errors)
  DEV    project "Jarvis" (a bug or dev task)             -> reported for you (archived with --archive-dev)
  SLIP   more than 3 days overdue                        -> reported for the user, untouched
`--apply` first copies the database (`<db>.bak-<ts>`) and writes an action log with the before-images
(`<db>.cleanup-<ts>.json`); `--undo <log>` restores those rows. Run it while the assistant is stopped or
accept SQLite's WAL locking. The plan prints only reason codes and the first 40 characters of each text.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.todos.format import is_slipped
from personal_claude_assistant.todos.store import _ERROR_RE, _IDEA_RE, _TEST_RE, Todo, TodoStore

_NOTE_RE = re.compile(r"^\s*(note|notiz|design)\s*[:\-]", re.I)
# looser than the store's creation guards, for rows that already exist (the plan is reviewed before --apply)
_IDEA_LOOSE_RE = re.compile(r"^\s*(ideas?|ideen?)\b\s*(\([^)]*\)\s*)?(:|-|für\b|for\b|zu\b|to\b)", re.I)
_TEST_LOOSE_RE = re.compile(r"^\s*tests?\s+\w", re.I)
SHOW = 40


def classify(t: Todo, now: datetime) -> tuple[str, str | None]:
    """`(reason, kind)`: reason IDEA|NOTE|TEST|ERR|SLIP|KEEP; `kind` = archive kind or None."""
    if _IDEA_RE.match(t.text) or _IDEA_LOOSE_RE.match(t.text):
        return "IDEA", "idea"
    if _NOTE_RE.match(t.text):
        return "NOTE", "note"
    if _TEST_RE.match(t.text) or _TEST_LOOSE_RE.match(t.text):
        return "TEST", "test"
    if _ERROR_RE.search(t.text):
        return "ERR", "error"
    if (t.project or "").strip().lower() == "jarvis":
        return "DEV", "dev"
    if is_slipped(t, now):
        return "SLIP", None
    return "KEEP", None


def plan(
    store: TodoStore, now: datetime, archive_errors: bool = False, archive_dev: bool = False
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for t in store.list("open", include_hidden=True, now=now):
        reason, kind = classify(t, now)
        if reason == "KEEP":
            continue
        held = (reason == "ERR" and not archive_errors) or (reason == "DEV" and not archive_dev)
        archive = kind is not None and not held
        rows.append(
            {
                "id": t.id,
                "reason": reason,
                "action": "archive" if archive else "ask",
                "kind": kind if archive else t.kind,
                "before": {"kind": t.kind, "archived_at": t.archived_at},
                "text": t.text[:SHOW],
            }
        )
    return rows


def print_plan(rows: list[dict[str, object]]) -> None:
    print(f"{'id':>6}  {'action':<8} {'reason':<6} {'kind':<6} text")
    for r in rows:
        print(f"{r['id']:>6}  {r['action']:<8} {r['reason']:<6} {r['kind'] or '-':<6} {r['text']}")
    n = sum(r["action"] == "archive" for r in rows)
    print(f"\n{n} to archive, {len(rows) - n} for you to decide, nothing deleted.")


def backup(db: Path, stamp: str) -> Path:
    dest = db.with_name(f"{db.name}.bak-{stamp}")
    src, dst = sqlite3.connect(db), sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def apply(db: Path, rows: list[dict[str, object]], stamp: str) -> Path:
    bak = backup(db, stamp)
    store = TodoStore(db)
    done: list[dict[str, object]] = []
    try:
        for r in rows:
            if r["action"] != "archive":
                continue
            store.update(int(r["id"]), kind=str(r["kind"]), archived=True)  # type: ignore[call-overload]
            done.append({"id": r["id"], "reason": r["reason"], "before": r["before"]})
    finally:
        store.close()
    log = db.with_name(f"{db.name}.cleanup-{stamp}.json")
    log.write_text(json.dumps({"backup": bak.name, "actions": done}, indent=1), encoding="utf-8")
    return log


def undo(db: Path, log: Path) -> int:
    data = json.loads(log.read_text(encoding="utf-8"))
    store = TodoStore(db)
    restored = 0
    try:
        for a in data["actions"]:
            before = a["before"]
            if store.update(int(a["id"]), kind=before["kind"], archived=before["archived_at"] is not None):
                restored += 1
    finally:
        store.close()
    return restored


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, type=Path, help="path to state.db (the instance's data dir)")
    ap.add_argument("--apply", action="store_true", help="back up, then archive (default: dry run)")
    ap.add_argument("--undo", type=Path, metavar="LOG", help="restore the rows listed in an action log")
    ap.add_argument("--archive-errors", action="store_true", help="also archive error-looking rows")
    ap.add_argument(
        "--archive-dev", action="store_true", help="also archive rows of project Jarvis (bugs/dev tasks)"
    )
    ap.add_argument("--report", type=Path, help="JSON list of rows that need you (default: next to the db)")
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no such database: {args.db}", file=sys.stderr)
        return 2
    if args.undo:
        print(f"restored {undo(args.db, args.undo)} row(s)")
        return 0
    now = datetime.now()
    stamp = f"{now:%Y%m%d-%H%M%S}"
    store = TodoStore(args.db)
    try:
        rows = plan(store, now, args.archive_errors, args.archive_dev)
    finally:
        store.close()
    print_plan(rows)
    report = args.report or args.db.with_name(f"{args.db.name}.todos-report.json")
    ask = [{k: r[k] for k in ("id", "reason", "text")} for r in rows if r["action"] == "ask"]
    report.write_text(json.dumps({"needs_you": ask}, indent=1), encoding="utf-8")
    print(f"report: {report} ({len(ask)} row(s) need you)")
    if args.apply:
        print(f"applied; undo with --undo {apply(args.db, rows, stamp)}")
    else:
        print("dry run: nothing changed (use --apply)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
