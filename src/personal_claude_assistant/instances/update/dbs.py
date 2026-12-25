"""Databases around an update: compare them with the backup and put single ones back.

Migrations only ever add tables and columns, which older code ignores, so a rollback keeps the databases.
A backup is only put back when the old version does not start with them, and by itself only when that
loses nothing."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from ...library.vault import BLOB_SUFFIX
from ...util.db import read_only_uri, snapshot_uri

SIDE_FILES = ("-wal", "-shm", "-journal")
Schema = dict[str, tuple[str, ...]]


def databases(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*.db") if p.is_file())


def size(folder: Path) -> int:
    """What a backup of the folder takes: databases with their write-ahead logs, and vault blobs."""
    kinds = (".db", ".db-wal", BLOB_SUFFIX)
    found = (p for p in folder.rglob("*") if p.name.endswith(kinds)) if folder.is_dir() else ()
    return sum(p.stat().st_size for p in found if p.is_file())


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _schema(con: sqlite3.Connection, prefix: str = "main") -> Schema:
    rows = con.execute(
        f"SELECT name FROM {prefix}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {t: tuple(r[1] for r in con.execute(f"PRAGMA {prefix}.table_info({_quote(t)})")) for (t,) in rows}


def schema(path: Path, *, snapshot: bool = False) -> Schema:
    con = sqlite3.connect(snapshot_uri(path) if snapshot else read_only_uri(path), uri=True, timeout=10)
    try:
        return _schema(con)
    finally:
        con.close()


def pairs(backup: Path, live: Path) -> list[tuple[Path, Path]]:
    """(copy, live file) for every database of a backup folder."""
    return [(p, live / p.relative_to(backup)) for p in databases(backup)]


def migrated(copy: Path, live: Path) -> bool:
    """Whether the tables or columns differ from the backup (a missing or unreadable live file counts)."""
    if not live.is_file():
        return True
    try:
        return schema(copy, snapshot=True) != schema(live)
    except sqlite3.Error:
        return True


def written_since(copy: Path, live: Path) -> bool:
    """Whether going back to the copy would lose anything written after it. Unsure counts as yes."""
    if not live.is_file():
        return False
    try:
        con = sqlite3.connect(read_only_uri(live), uri=True, timeout=10)
        try:
            con.execute("ATTACH DATABASE ? AS old", (snapshot_uri(copy),))
            was, now = _schema(con, "old"), _schema(con)
            for table, cols in now.items():
                t = _quote(table)
                count = con.execute(f"SELECT COUNT(*) FROM main.{t}").fetchone()[0]
                if table not in was:
                    if count:
                        return True
                    continue
                if count != con.execute(f"SELECT COUNT(*) FROM old.{t}").fetchone()[0]:
                    return True
                if not set(was[table]) <= set(cols):
                    return True
                names = ", ".join(_quote(c) for c in was[table])
                new = f"SELECT {names} FROM main.{t} EXCEPT SELECT {names} FROM old.{t} LIMIT 1"
                if con.execute(new).fetchone() is not None:
                    return True
            return False
        finally:
            con.close()
    except sqlite3.Error:
        return True


def put_back(copy: Path, live: Path, aside: Path) -> None:
    """The live file (with its side files) moves to `aside`, the copy takes its place. Only for a stopped
    instance."""
    aside.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", *SIDE_FILES):
        f = live.with_name(live.name + suffix)
        if f.exists():
            shutil.move(str(f), str(aside.with_name(aside.name + suffix)))
    live.parent.mkdir(parents=True, exist_ok=True)
    tmp = live.with_name(live.name + ".restore")
    shutil.copyfile(copy, tmp)
    tmp.chmod(0o600)
    tmp.replace(live)
