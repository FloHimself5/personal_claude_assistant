"""Disk tidy (autonomy kind ``backup.disk_tidy``): clearly safe leftovers move to a trash folder for 24 h
(that is the undo), then they are purged. Never user data: only rotated logs, the TTS audio cache past its
age, partial downloads / temp files in the data folder and backups beyond the retention."""

from __future__ import annotations

import json
import logging
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("assistant")

TRASH_DIR = ".tidy_trash"
TRASH_TTL = 24 * 3600.0
PARTIAL_SUFFIXES = (".part", ".partial", ".crdownload", ".download", ".tmp")
PARTIAL_AGE_DAYS = 1
KIND = "backup.disk_tidy"
MANIFEST = "manifest.json"


def human(n: float) -> str:
    if n < 1024:
        return f"{n:.0f} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} GB"


def _size(p: Path) -> int:
    """What removing `p` frees: documents a newer backup still links to do not count."""
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and f.stat().st_nlink <= 1)


class DiskTidy:
    def __init__(
        self,
        data_dir: Path,
        *,
        log_files: Callable[[], list[Path]] = list,
        tts_cache: Path | None = None,
        cache_days: int = 14,
        log_days: int = 14,
        old_backups: Callable[[], list[Path]] = list,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.data_dir, self.trash = data_dir, data_dir / TRASH_DIR
        self.log_files, self.tts_cache, self.cache_days = log_files, tts_cache, cache_days
        self.log_days, self.old_backups, self.clock = log_days, old_backups, clock

    # ---- what is safe -------------------------------------------------------------------------
    def _old(self, p: Path, days: float) -> bool:
        try:
            return p.stat().st_mtime < self.clock() - days * 86400
        except OSError:
            return False

    def candidates(self) -> list[dict[str, Any]]:
        """[{path, size, why}] of everything clearly safe to clear right now."""
        out: dict[Path, str] = {}
        for p in self.log_files():
            if p.is_file() and self._old(p, self.log_days):
                out[p] = "rotated log"
        if self.tts_cache is not None and self.tts_cache.is_dir():
            for p in self.tts_cache.iterdir():
                if p.is_file() and self._old(p, self.cache_days):
                    out[p] = "voice cache"
        if self.data_dir.is_dir():
            for p in self.data_dir.rglob("*"):
                if TRASH_DIR in p.parts or p.suffix.lower() not in PARTIAL_SUFFIXES or not p.is_file():
                    continue
                if self._old(p, PARTIAL_AGE_DAYS):
                    out[p] = "partial download"
        for p in self.old_backups():
            if p.is_dir():
                out[p] = "old backup"
        items = []
        for p, why in out.items():
            try:
                items.append({"path": str(p), "size": _size(p), "why": why})
            except OSError:
                continue
        return items

    # ---- do / undo / purge --------------------------------------------------------------------
    def do(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Move the listed items to the trash. The stored payload is data: only paths the scan itself offers
        right now are moved."""
        stamp = str(int(self.clock()))
        folder = self.trash / stamp
        allowed = {c["path"] for c in self.candidates()}
        moved: list[dict[str, Any]] = []
        for i, it in enumerate(payload.get("items", [])):
            src = Path(str(it.get("path", "")))
            if str(src) not in allowed or not src.exists():
                continue
            size = _size(src)
            dst = folder / str(i)
            try:
                dst.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst / src.name))
            except OSError:
                log.exception("disk tidy: cannot move %s", src.name)
                continue
            moved.append({"from": str(src), "to": str(dst / src.name), "size": size})
        if moved:
            (folder / MANIFEST).write_text(json.dumps(moved), encoding="utf-8")
        return {"undo": {"stamp": stamp}, "freed": sum(m["size"] for m in moved), "moved": len(moved)}

    def undo(self, payload: dict[str, Any]) -> None:
        folder = self.trash / str(payload.get("stamp", ""))
        try:
            moved = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # already purged
        for m in moved:
            src, dst = Path(m["to"]), Path(m["from"])
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
        shutil.rmtree(folder, ignore_errors=True)

    def purge(self) -> int:
        """Remove trash folders past their 24 h; returns how many."""
        n = 0
        if not self.trash.is_dir():
            return 0
        for f in self.trash.iterdir():
            try:
                age = self.clock() - int(f.name)
            except ValueError:
                continue
            if age >= TRASH_TTL:
                shutil.rmtree(f, ignore_errors=True)
                n += 1
        return n

    # ---- the proposal -------------------------------------------------------------------------
    def plan(self) -> tuple[dict[str, Any], str] | None:
        items = self.candidates()
        total = sum(i["size"] for i in items)
        if not items or total <= 0:
            return None
        return {"items": items}, f"Disk tidy: freed {human(total)} ({len(items)} old files; undo within 24 h)"
