"""Documents in the backup: the library and the receipt files next to the expenses ledger, byte for byte.

Every dated folder looks complete, but a file that did not change is a hard link to the copy of an earlier
day: it takes space once, whatever the rotation keeps, and it goes with the last day that has it. Rotation
(rmtree), the off-machine archive and a restore (cp) see ordinary files. `DOCUMENTS.json` in the folder holds
size, times and sha256 of each file: that finds the unchanged ones the next night and is what the restore test
checks."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..library.store import TRASH as LIBRARY_TRASH
from . import files as F
from .tidy import TRASH_DIR as TIDY_TRASH

LIBRARY = "library"
"""Folder in the backup for a library that lies outside the data folder."""
LEDGER, RECEIPTS = "expenses.db", "receipts"
RESERVE = 1024**3
"""Documents never use the last GB of free space: the databases of the coming nights need it."""
NO_SPACE = "no disk space"
_FULL = {errno.ENOSPC, errno.EDQUOT}


def _within(p: Path, root: Path) -> Path | None:
    """`p` relative to `root`, also when one of them is spelled through a symlink."""
    for a, b in ((p, root), (p.resolve(), root.resolve())):
        if a.is_relative_to(b):
            return a.relative_to(b)
    return None


def folders(sources: list[tuple[str, Path]], library: Path, report: F.Report) -> list[tuple[str, Path]]:
    """(folder in the backup, live folder) of the library and of the receipts next to each ledger."""
    out: list[tuple[str, Path]] = []
    if library.is_dir():
        if any(_within(root, library) is not None for _label, root in sources):
            report.skip(LIBRARY + "/", "the library folder contains the data folder")
        else:
            place = LIBRARY
            for label, root in sources:
                if (rel := _within(library, root)) is not None:
                    place = f"{label}/{rel.as_posix()}"
                    break
            out.append((place, library))
    for label, root in sources:
        for db in sorted(root.rglob(LEDGER)) if root.is_dir() else []:
            rel, receipts = db.parent.relative_to(root), db.with_name(RECEIPTS)
            if TIDY_TRASH in rel.parts or not receipts.is_dir() or _within(receipts, library) is not None:
                continue
            out.append(((Path(label) / rel / RECEIPTS).as_posix(), receipts))
    return out


def is_document(p: Path, live: list[tuple[str, Path]]) -> bool:
    """Does `p` belong to the document copy? A SQLite database among the documents does not: it is copied
    like every other database."""
    return any(root in p.parents for _place, root in live) and not (p.suffix == ".db" and F.is_sqlite(p))


def _walk(place: str, root: Path, report: F.Report) -> list[tuple[str, Path, os.stat_result]]:
    """The library's trash stays out: it holds what the owner deleted, for example the readable original of a
    file that is in the vault now."""
    out = []
    for dirpath, dirs, names in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for d in list(dirs):
            if (base / d).is_symlink():
                report.links[f"{place}/{(base / d).relative_to(root).as_posix()}"] = os.readlink(base / d)
                dirs.remove(d)
        dirs[:] = sorted(d for d in dirs if d != LIBRARY_TRASH)
        for n in sorted(names):
            p = base / n
            rel = f"{place}/{p.relative_to(root).as_posix()}"
            if n in F.SKIP_NAMES or p.suffix.lower() in F.SKIP_SUFFIXES:
                continue
            try:
                if p.is_symlink():
                    report.links[rel] = os.readlink(p)
                elif p.is_file() and not (p.suffix == ".db" and F.is_sqlite(p)):
                    out.append((rel, p, p.stat()))
            except OSError:
                report.skip(rel, "not readable")
    return out


def _meta(st: os.stat_result) -> dict[str, int]:
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "ctime_ns": st.st_ctime_ns}


@dataclass
class _Earlier:
    """The documents of the earlier dated folders, newest day first."""

    check: bool
    """Hash an earlier copy before linking to it (after a failed restore test: it may be damaged)."""
    by_path: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_sha: dict[str, list[Path]] = field(default_factory=dict)

    def add(self, copy: Path, rel: str, meta: dict[str, Any]) -> None:
        self.by_path.setdefault(rel, meta)
        self.by_sha.setdefault(meta["sha256"], []).append(copy)

    def unchanged(self, rel: str, st: os.stat_result) -> str | None:
        """The sha256 of a file that is as it was: same size, mtime and ctime (every write changes ctime)."""
        meta = self.by_path.get(rel)
        if meta is None or any(meta.get(k) != v for k, v in _meta(st).items()):
            return None
        return meta["sha256"]

    def link(self, sha: str, size: int, dst: Path) -> bool:
        """False: no usable copy, or the disk has no hard links; the file is then copied."""
        for copy in self.by_sha.get(sha, []):
            try:
                if copy.stat().st_size != size or (self.check and F.sha256(copy) != sha):
                    continue
                os.link(copy, dst)
                return True
            except OSError:
                continue
        return False


def _copy(src: Path, dst: Path, st: os.stat_result) -> str:
    """Copy and return the sha256 of what was written."""
    h = hashlib.sha256()
    with src.open("rb") as r, dst.open("wb") as w:
        dst.chmod(0o600)
        for chunk in iter(lambda: r.read(1 << 20), b""):
            h.update(chunk)
            w.write(chunk)
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    return h.hexdigest()


def copy_documents(
    live: list[tuple[str, Path]],
    day: Path,
    earlier_days: list[Path],
    *,
    ensure_dir: Callable[[Path], None],
    report: F.Report,
    usage: Callable[[Path], Any] = shutil.disk_usage,
    check: bool = False,
) -> None:
    """Fill the document folders of `day` and write its DOCUMENTS.json. Unchanged and renamed files are
    linked, the rest is copied, small files first, while there is room; the report has what does not fit."""
    earlier = _Earlier(check)
    for old in earlier_days:
        for rel, meta in F.documents(old).items():
            earlier.add(old / rel, rel, meta)
    index: dict[str, dict[str, Any]] = {}
    new: list[tuple[int, str, Path, os.stat_result, str]] = []
    for place, root in live:
        for rel, p, st in _walk(place, root, report):
            try:
                sha = earlier.unchanged(rel, st)
                if sha is None:
                    if F.is_secret(p, st.st_size):
                        report.skip(rel, "holds a secret", st.st_size)
                        continue
                    sha = F.sha256(p)
            except OSError:
                report.skip(rel, "not readable", st.st_size)
                continue
            ensure_dir((day / rel).parent)
            if earlier.link(sha, st.st_size, day / rel):
                index[rel] = {**_meta(st), "sha256": sha}
            else:
                new.append((st.st_size, rel, p, st, sha))
    room = usage(day).free - RESERVE
    stored = 0
    for size, rel, p, st, sha in sorted(new, key=lambda x: x[:2]):
        dst = day / rel
        if not earlier.link(sha, size, dst):  # linked here: the same file twice among the new ones
            if size > room:
                report.skip(rel, NO_SPACE, size)
                continue
            try:
                sha = _copy(p, dst, st)
            except OSError as e:
                dst.unlink(missing_ok=True)
                full = e.errno in _FULL
                report.skip(rel, NO_SPACE if full else "not readable", size)
                room = 0 if full else room
                continue
            room -= size
            stored += size
        index[rel] = {**_meta(st), "sha256": sha}
        earlier.add(dst, rel, index[rel])
    total = sum(m["size"] for m in index.values())
    report.documents = {"files": len(index), "bytes": total, "new_bytes": stored}
    out = day / F.DOCUMENTS
    out.write_text(json.dumps({"files": index}, ensure_ascii=False), encoding="utf-8")
    out.chmod(0o600)


def missing(report: F.Report) -> str:
    """What did not fit, in words; "" when all is there."""
    left = [s for s in report.skipped if s["why"] == NO_SPACE]
    if not left:
        return ""
    size = sum(s["bytes"] for s in left) / 1024**2
    return f"{len(left)} document(s) ({size:.1f} MB) are not in the backup: not enough free disk space"


def check_copies(folder: Path) -> tuple[int, list[str]]:
    """Restore test: (documents, problems). Each must be there with its recorded sha256. Problems name no
    file: they end up in alerts."""
    files = F.documents(folder)
    lost = bad = 0
    for rel, meta in files.items():
        try:
            bad += F.sha256(folder / rel) != meta["sha256"]
        except OSError:
            lost += 1
    out = [f"{lost} document(s) missing or not readable"] if lost else []
    return len(files), out + ([f"{bad} document(s) damaged"] if bad else [])
