"""What the backup takes besides the data folder: the instance's workspace (memory and files) and its config
files. Everything that can be regenerated is left out, secrets are never copied, and a size guard keeps
one big download from filling the disk. Whatever was left out is listed in the report."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..diagnostics import redact as R
from ..security.scan import is_secret_file

WORKSPACE = "workspace"
CONFIG = "config"
REPORT = "BACKUP.json"
"""Written into every dated folder: what was skipped, masked and linked."""
DOCUMENTS = "DOCUMENTS.json"
"""Size, times and sha256 of every document in the dated folder (documents.py)."""

SKIP_DIRS = {
    ".venv", "venv", "node_modules", "__pycache__", ".cache", "cache", ".trash", ".mypy_cache", ".ruff_cache",
    ".pytest_cache", ".tox", ".gradle", ".worktrees", "worktrees", ".next", ".tidy_trash", ".npm", ".uv",
}  # fmt: skip
"""Caches, virtual environments and git worktrees: they can be made again."""
BUILD_DIRS = {"build", "dist", "target"}
"""Skipped only inside a code project (next to a build file): elsewhere they may be documents."""
_BUILD_FILES = (
    "package.json",
    "pyproject.toml",
    "build.gradle",
    "build.gradle.kts",
    "Cargo.toml",
    "setup.py",
)
SKIP_SUFFIXES = {".pyc", ".tmp", ".part", ".partial", ".crdownload", ".sock", ".lock", ".pid"}
SKIP_NAMES = {".DS_Store"}
_SIDE_FILES = ("-wal", "-shm", "-journal")
_CONFIG_SUFFIXES = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf"}
_SECRET_TXT = re.compile(r"token|secret|passw|credential|^id_(rsa|dsa|ecdsa|ed25519)", re.IGNORECASE)
_KEY_TEXT = (b"PRIVATE KEY-----", b"AGE-SECRET-KEY-1")
_TEXT_MAX = 1024 * 1024
_SQLITE_HEADER = b"SQLite format 3\0"


@dataclass
class Report:
    """One run's record; `as_dict` is what BACKUP.json holds."""

    skipped: list[dict[str, Any]] = field(default_factory=list)
    masked: list[str] = field(default_factory=list)
    links: dict[str, str] = field(default_factory=dict)
    documents: dict[str, int] = field(default_factory=dict)
    """files, bytes and new_bytes (what this day really added) of the documents; empty: none wanted."""

    def skip(self, path: str, why: str, size: int = 0) -> None:
        self.skipped.append({"path": path, "why": why, "bytes": size})

    def as_dict(self) -> dict[str, Any]:
        out = {"skipped": self.skipped, "masked": self.masked, "links": self.links}
        return {**out, "documents": self.documents} if self.documents else out

    def notable(self) -> list[dict[str, Any]]:
        """Skipped things the owner may miss after a restore (not the caches)."""
        return [s for s in self.skipped if s["why"] != "can be regenerated"]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def documents(folder: Path) -> dict[str, dict[str, Any]]:
    """{path in the dated folder: {size, mtime_ns, ctime_ns, sha256}} of its documents; {} without any."""
    try:
        found = json.loads((folder / DOCUMENTS).read_text(encoding="utf-8"))["files"]
        return {str(rel): m for rel, m in found.items() if isinstance(m["sha256"], str)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def is_sqlite(p: Path) -> bool:
    try:
        with p.open("rb") as f:
            return f.read(16) == _SQLITE_HEADER
    except OSError:
        return False


def databases(folder: Path) -> list[Path]:
    """The databases of a backup folder a restore test must open. A `*.db` of the workspace that never was a
    SQLite file (copied as it is) does not count, nor does such a document; elsewhere in the data folder it
    does, there it means damage."""
    docs = documents(folder)
    return [
        p
        for p in sorted(folder.rglob("*.db"))
        if p.relative_to(folder).as_posix() not in docs
        and (p.relative_to(folder).parts[0] != WORKSPACE or p.stat().st_size == 0 or is_sqlite(p))
    ]


def mask_secrets(text: str) -> str:
    """Config text with inline secrets masked; addresses, names and ordinary settings stay as they are."""

    def kv(m: re.Match[str]) -> str:
        val = m.group(0)[len(m["key"]) + len(m["sep"]) :].strip("\"'")
        real = len(val) >= 8 and (any(c.isdigit() for c in val) or len(val) >= 16)
        return R._kv(m) if real else m.group(0)

    text = R._BEARER.sub(lambda m: f"{m[1]} {R.MASK}", text)
    text = R._SHAPES.sub(R.MASK, R._SK.sub(R.MASK, text))
    text = R._USERINFO.sub(lambda m: f"{m[1]}{R.MASK}@", text)
    text = R._PEM.sub(R._pem, text)
    for pattern in (R._KV, R._CAMEL, R._ENV_KEY):
        text = pattern.sub(kv, text)
    return text


def copy_config(src: Path, dst: Path, rel: str, report: Report) -> None:
    """Copy one config-like text file; inline secrets are masked and the file is named in the report."""
    text = src.read_text(encoding="utf-8", errors="surrogateescape")
    clean = mask_secrets(text)
    if clean != text:
        report.masked.append(rel)
    dst.write_text(clean, encoding="utf-8", errors="surrogateescape")
    shutil.copystat(src, dst)
    dst.chmod(0o600)


def is_secret(p: Path, size: int) -> bool:
    if is_secret_file(p) or (p.suffix.lower() in ("", ".txt") and _SECRET_TXT.search(p.name)):
        return True
    if size > _TEXT_MAX:
        return False
    data = p.read_bytes()
    return b"\0" not in data[:8192] and any(k in data for k in _KEY_TEXT)


def _skip_dir(parent: Path, name: str) -> bool:
    p = parent / name
    if name in SKIP_DIRS or (p / "pyvenv.cfg").is_file() or (p / ".git").is_file():  # `.git` file: worktree
        return True
    if name in BUILD_DIRS:
        return any((parent / f).is_file() for f in _BUILD_FILES)
    if name == ".git":  # with a remote it can be cloned again; without one this is the only copy
        try:
            return "[remote " in (p / "config").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
    return False


def workspace_files(root: Path, exclude: list[Path], report: Report) -> list[tuple[int, Path]]:
    """(size, path) of every file worth keeping, smallest first, so that the size guard drops big files and
    never the notes. `exclude`: folders backed up elsewhere, and the backup folder itself."""
    out: list[tuple[int, Path]] = []
    gone = {p.resolve() for p in exclude}
    for dirpath, dirs, names in os.walk(root, followlinks=False):
        base = Path(dirpath)
        keep = []
        for d in sorted(dirs):
            p, rel = base / d, (base / d).relative_to(root).as_posix()
            if p.is_symlink():
                report.links[rel] = os.readlink(p)
            elif p.resolve() in gone:
                continue
            elif _skip_dir(base, d):
                report.skip(rel + "/", "can be regenerated")
            else:
                keep.append(d)
        dirs[:] = keep
        for n in sorted(names):
            p, rel = base / n, (base / n).relative_to(root).as_posix()
            if p.is_symlink():
                report.links[rel] = os.readlink(p)
                continue
            if p.suffix.lower() in SKIP_SUFFIXES or n in SKIP_NAMES or n.endswith(_SIDE_FILES):
                continue
            try:
                if not p.is_file():
                    continue
                size = p.stat().st_size
                if is_secret(p, size):
                    report.skip(rel, "holds a secret", size)
                    continue
            except OSError:
                report.skip(rel, "not readable")
                continue
            out.append((size, p))
    return sorted(out)


def copy_workspace(
    root: Path,
    target: Path,
    *,
    exclude: list[Path],
    max_file: int,
    max_total: int,
    ensure_dir: Any,
    sqlite_copy: Any,
    report: Report,
) -> tuple[int, int]:
    """(databases, files) copied. A file that cannot be read is reported; it never stops the backup."""
    dbs = files = total = 0
    for size, p in workspace_files(root, exclude, report):
        rel = p.relative_to(root)
        if size > max_file:
            report.skip(rel.as_posix(), "too big", size)
            continue
        if total + size > max_total:
            report.skip(rel.as_posix(), "workspace limit reached", size)
            continue
        dst = target / rel
        ensure_dir(dst.parent)
        try:
            if is_sqlite(p):
                sqlite_copy(p, dst)
                dbs += 1
            elif p.suffix.lower() in _CONFIG_SUFFIXES and size <= _TEXT_MAX:
                copy_config(p, dst, f"{WORKSPACE}/{rel.as_posix()}", report)
                files += 1
            else:
                shutil.copy2(p, dst)
                files += 1
            dst.chmod(0o600)
        except (OSError, sqlite3.Error) as e:
            if getattr(e, "errno", None) == 28:  # disk full: the whole backup is broken, say so
                raise
            dst.unlink(missing_ok=True)
            report.skip(rel.as_posix(), "not readable", size)
            continue
        total += size
    return dbs, files
