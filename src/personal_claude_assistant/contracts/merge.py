"""Merge the members' ``contracts.db`` files into the shared one (share point ``contracts``) and copy each
contract's linked document into ``<shared dir>/docs/``; ``doc`` becomes ``shared:<file name>``.

Safe and idempotent: every source and an existing target db is copied to a timestamped ``*.bak-<time>`` next
to it first, originals are never deleted, a rerun adds nothing (contracts are matched on provider + name +
start; the newer ``created`` wins). Dry run reports counts only."""

from __future__ import annotations

import re
import shutil
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..util.db import read_only_uri
from .store import COLS, Contract, ContractStore

SHARED_PREFIX = "shared:"
MAX_DOC_BYTES = 50 * 1024 * 1024
_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")

DocResolver = Callable[[str], Path | None]
"""Maps a contract's ``doc`` to the file on that instance's disk (None: not resolvable)."""


def _no_doc(doc: str) -> Path | None:
    return None


@dataclass
class Source:
    db: Path
    resolve: DocResolver = _no_doc


@dataclass
class Report:
    sources: int = 0
    rows: int = 0
    added: int = 0
    updated: int = 0
    docs_copied: int = 0
    docs_unresolved: int = 0
    backups: list[Path] = field(default_factory=list)

    def lines(self) -> list[str]:
        return [
            f"contracts: {self.sources} source db(s), {self.rows} row(s)",
            f"  new in shared: {self.added}, updated (newer edit): {self.updated}",
            f"  documents copied: {self.docs_copied}, not found (kept as is): {self.docs_unresolved}",
        ]


def doc_name(doc: str) -> str | None:
    return doc[len(SHARED_PREFIX) :] if doc.startswith(SHARED_PREFIX) else None


def safe_name(name: str) -> str:
    return (_SAFE.sub("_", Path(name or "").name).strip(" .") or "document")[:120]


def docs_dir(db: Path) -> Path:
    return db.parent / "docs"


def doc_path(db: Path, doc: str) -> Path | None:
    """The shared file of a ``shared:<name>`` doc (None: other kind of doc or file missing)."""
    n = doc_name(doc)
    p = docs_dir(db) / safe_name(n) if n else None
    return p if p is not None and p.is_file() else None


def _key(c: Contract) -> tuple[str, str, str]:
    return (c.provider.strip().lower(), c.name.strip().lower(), c.start)


def _read(db: Path) -> list[Contract]:
    con = sqlite3.connect(read_only_uri(db), uri=True)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(contracts)")}
        sel = COLS if "intent" in cols else COLS.replace("intent", "'keep'")
        rows = con.execute(f"SELECT {sel} FROM contracts ORDER BY id").fetchall()
    finally:
        con.close()
    return [ContractStore._row(r) for r in rows]


def _backup(db: Path, stamp: str) -> Path:
    out = db.with_name(f"{db.name}.bak-{stamp}")
    con = sqlite3.connect(db)
    dst = sqlite3.connect(out)
    try:
        con.backup(dst)  # consistent even with a WAL
    finally:
        dst.close()
        con.close()
    return out


def _same(a: Path, b: Path) -> bool:
    return a.stat().st_size == b.stat().st_size and a.read_bytes() == b.read_bytes()


def _copy_doc(src: Path, dest_dir: Path, taken: dict[str, Path], dry: bool) -> str | None:
    """Copy into the shared folder under a free name (same content reuses its name); returns that name."""
    try:
        if src.stat().st_size > MAX_DOC_BYTES:
            return None
        base = safe_name(src.name)
        stem, dot, ext = base.rpartition(".")
        stem, ext = (stem, dot + ext) if dot and stem else (base, "")
        n, i = base, 1
        while True:
            dest = dest_dir / n
            have = taken.get(n) or (dest if dest.is_file() else None)
            if have is None:
                break
            if _same(have, src):
                return n
            i += 1
            n = f"{stem}-{i}{ext}"
        taken[n] = src if dry else dest
        if not dry:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
        return n
    except OSError:
        return None


def merge(sources: list[Source], target: Path, *, dry_run: bool = True) -> Report:
    rep = Report()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    live = [s for s in sources if s.db.is_file()]
    rep.sources = len(live)
    ddir = docs_dir(target)
    existing: dict[tuple[str, str, str], Contract] = {}
    if target.is_file():
        existing = {_key(c): c for c in _read(target)}
    tstore: ContractStore | None = None
    if not dry_run:
        for f in [*(s.db for s in live), *([target] if target.is_file() else [])]:
            rep.backups.append(_backup(f, stamp))
        tstore = ContractStore(target)
    taken: dict[str, Path] = {}
    pending: dict[tuple[str, str, str], tuple[Contract, Source]] = {}
    for s in live:
        for c in _read(s.db):
            rep.rows += 1
            k = _key(c)
            if k not in pending or c.created > pending[k][0].created:
                pending[k] = (c, s)
    for k, (c, s) in pending.items():
        cur = existing.get(k)
        if cur is not None and cur.created >= c.created:
            continue
        if c.doc and doc_name(c.doc) is None:
            src = s.resolve(c.doc)
            name = _copy_doc(src, ddir, taken, dry_run) if src is not None and src.is_file() else None
            if name:
                c.doc = SHARED_PREFIX + name
                rep.docs_copied += 1
            else:
                rep.docs_unresolved += 1
        if cur is None:
            rep.added += 1
        else:
            rep.updated += 1
        if tstore is not None:
            _write(tstore, c, cur)
    if tstore is not None:
        _union_keys(tstore, [s.db for s in live])
        tstore.close()
    return rep


def _write(store: ContractStore, c: Contract, cur: Contract | None) -> None:
    if cur is None:
        store.insert(c, datetime.fromisoformat(c.created) if c.created else datetime.now())
        return
    c.id = cur.id
    store.save(c)
    store._db.execute("UPDATE contracts SET created=? WHERE id=?", (c.created, cur.id))
    store._db.commit()


def _union_keys(store: ContractStore, dbs: list[Path]) -> None:
    """Dismissed suggestions and sent reminders of every member (so none comes back or is sent twice)."""
    for db in dbs:
        con = sqlite3.connect(read_only_uri(db), uri=True)
        try:
            for table in ("dismissed", "sent"):
                try:
                    rows = con.execute(f"SELECT key, at FROM {table}").fetchall()
                except sqlite3.Error:
                    continue
                store._db.executemany(f"INSERT OR IGNORE INTO {table} (key, at) VALUES (?,?)", rows)
        finally:
            con.close()
    store._db.commit()
