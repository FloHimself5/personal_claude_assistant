"""Backup service: sqlite3 backup API for every *.db, small JSON/YAML state files (never secrets), vault
ciphertext blobs (*.vblob, copied as stored), rotation,
monthly restore test. Optionally followed by an encrypted off-machine copy (offsite.py)."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import BackupConfig
from ..library.vault import BLOB_SUFFIX as VAULT_BLOB
from ..security.scan import is_secret_file
from ..util.clock import seconds_until
from ..util.db import read_only_uri
from .offsite import Offsite, OffsiteError

log = logging.getLogger("assistant")

STATE_SUFFIXES = {".json", ".yaml", ".yml"}
MAX_STATE_BYTES = 1024 * 1024
_SECRET_HINTS = ("token", "cred", "secret", "password", "private", "key")
STALE = timedelta(hours=36)


def _skip_state(p: Path, data_dir: Path) -> bool:
    n = p.name.lower()
    return is_secret_file(p, data_dir) or any(h in n for h in _SECRET_HINTS) or p.name.startswith(".env")


def _sqlite_copy(src: Path, dst: Path) -> None:
    s = sqlite3.connect(read_only_uri(src), uri=True)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def _ensure_dir(p: Path, top: Path) -> None:
    """mkdir -p with mode 0700 for every level from `top` down."""
    todo = [p, *p.parents]
    for q in reversed([q for q in todo if q == top or top in q.parents]):
        q.mkdir(exist_ok=True)
        q.chmod(0o700)


class BackupService:
    def __init__(
        self,
        cfg: BackupConfig,
        sources: list[tuple[str, Path]],
        dest: Path,
        state_path: Path,
        data_dir: Path,
        clock: Callable[[], datetime] | None = None,
        offsite: Offsite | None = None,
    ) -> None:
        self.offsite = offsite
        self.cfg, self.sources, self.dest, self.state_path, self.data_dir = (
            cfg,
            sources,
            dest,
            state_path,
            data_dir,
        )
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.state: dict[str, Any] = self._load()

    # ---- state ----
    def _load(self) -> dict[str, Any]:
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(self.state), encoding="utf-8")
            self.state_path.chmod(0o600)
        except OSError:
            log.warning("backup: state not saved")

    # ---- backup ----
    def backup(self) -> Path:
        """One dated folder with every db and small state file. Returns the folder."""
        now = self.clock()
        day = self.dest / now.date().isoformat()
        _ensure_dir(self.dest, self.dest)
        if day.exists():
            shutil.rmtree(day)
        _ensure_dir(day, self.dest)
        dbs = files = 0
        for label, root in self.sources:
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*")):
                if not p.is_file() or self.dest in p.parents:
                    continue
                rel = p.relative_to(root)
                if p.suffix == ".db":
                    target = day / label / rel
                    _ensure_dir(target.parent, self.dest)
                    _sqlite_copy(p, target)
                    target.chmod(0o600)
                    dbs += 1
                elif p.suffix == VAULT_BLOB:  # vault ciphertext as stored (the key never leaves the phone)
                    target = day / label / rel
                    _ensure_dir(target.parent, self.dest)
                    shutil.copyfile(p, target)
                    target.chmod(0o600)
                    files += 1
                elif (
                    p.suffix.lower() in STATE_SUFFIXES
                    and p.stat().st_size <= MAX_STATE_BYTES
                    and not _skip_state(p, self.data_dir)
                ):
                    target = day / label / rel
                    _ensure_dir(target.parent, self.dest)
                    shutil.copyfile(p, target)
                    target.chmod(0o600)
                    files += 1
        self.rotate()
        return day

    def _days(self) -> list[date]:
        out = []
        for p in self.dest.iterdir() if self.dest.is_dir() else []:
            try:
                out.append(date.fromisoformat(p.name))
            except ValueError:
                pass
        return sorted(out, reverse=True)

    def expired_days(self) -> list[date]:
        """Backup days beyond the retention: not among the newest `keep_daily` days nor the newest backup
        of each of the last `keep_weekly` weeks."""
        days = self._days()
        keep = set(days[: self.cfg.keep_daily])
        weeks: dict[tuple[int, int], date] = {}
        for d in days:  # newest first: first seen per week is its newest
            weeks.setdefault(d.isocalendar()[:2], d)
        keep |= set(sorted(weeks.values(), reverse=True)[: self.cfg.keep_weekly])
        return [d for d in days if d not in keep]

    def rotate(self) -> list[str]:
        """Remove the backups beyond the retention (see `expired_days`)."""
        gone = []
        for d in self.expired_days():
            shutil.rmtree(self.dest / d.isoformat(), ignore_errors=True)
            gone.append(d.isoformat())
        return gone

    # ---- restore test ----
    def restore_test(self, folder: Path | None = None) -> dict[str, Any]:
        """Open each backed-up db read-only: integrity_check + row counts of the tables."""
        days = self._days()
        folder = folder or (self.dest / days[0].isoformat() if days else None)
        problems: list[str] = []
        n = rows = 0
        for p in sorted(folder.rglob("*.db")) if folder else []:
            n += 1
            try:
                con = sqlite3.connect(read_only_uri(p), uri=True)
                try:
                    res = con.execute("PRAGMA integrity_check").fetchone()
                    if not res or res[0] != "ok":
                        problems.append(f"{p.name}: {res[0] if res else 'no result'}")
                        continue
                    tables = [
                        r[0]
                        for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        )
                    ]
                    for t in tables[:30]:
                        rows += con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                finally:
                    con.close()
            except sqlite3.Error as e:
                problems.append(f"{p.name}: {type(e).__name__}")
        if folder is None or n == 0:
            problems.append("no backup to test")
        ok = not problems
        detail = f"{n} db(s), {rows} rows" if ok else "; ".join(problems[:3])
        return {"at": self.clock().isoformat(), "ok": ok, "detail": detail}

    # ---- one run ----
    def run_sync(self, force_restore: bool = False) -> str:
        now = self.clock()
        try:
            folder = self.backup()
            if self.state.get("failing"):
                self.state["recovered"] = True
            self.state.update(last_success=now.isoformat(), failing=False, error="", folder=str(folder))
            month = now.strftime("%Y-%m")
            if force_restore or self.state.get("restore", {}).get("at", "")[:7] != month:
                self.state["restore"] = self.restore_test(folder)
                if not self.state["restore"]["ok"]:
                    self.state["failing"] = True
                    self.state["error"] = "restore test: " + self.state["restore"]["detail"]
            msg = f"backup ok: {folder.name}"
            msg += self._push_offsite(folder, now)
        except Exception as e:  # noqa: BLE001 - recorded, never raised
            log.exception("backup failed")
            self.state.update(
                last_failure=now.isoformat(), failing=True, error=f"{type(e).__name__}: {str(e)[:120]}"
            )
            msg = f"backup FAILED: {self.state['error']}"
        self._save()
        return msg

    def _push_offsite(self, folder: Path, now: datetime) -> str:
        if self.offsite is None or not self.offsite.configured():
            return ""
        try:
            notes = self.offsite.push(folder)
            self.state["offsite"] = {"at": now.isoformat(), "ok": True, "detail": ", ".join(notes)}
            return f" (off-machine: {', '.join(notes)})"
        except (OffsiteError, OSError) as e:
            detail = str(e)[:120] if isinstance(e, OffsiteError) else type(e).__name__
            self.state["offsite"] = {"at": now.isoformat(), "ok": False, "detail": detail}
            self.state.update(failing=True, error=f"off-machine copy: {detail}")
            return f" (off-machine FAILED: {detail})"

    def verify_offsite(self) -> dict[str, Any]:
        """Restore test of the newest off-machine copy (`/backup verify`)."""
        if self.offsite is None or not self.offsite.configured():
            return {"ok": False, "detail": "off-machine copy not set up"}
        res = self.offsite.verify()
        self.state["offsite_verify"] = {"at": self.clock().isoformat(), **res}
        if not res["ok"]:
            self.state.update(failing=True, error="off-machine restore test: " + res["detail"])
        self._save()
        return res

    # ---- reporting ----
    def last_success(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.state["last_success"])
        except (KeyError, ValueError):
            return None

    def status(self) -> str:
        ls = self.last_success()
        lines = [f"Backup: last success {ls:%Y-%m-%d %H:%M}" if ls else "Backup: no successful run yet"]
        if self.state.get("failing"):
            lines.append(f"Problem: {self.state.get('error', '')}")
        r = self.state.get("restore")
        if r:
            lines.append(f"Restore test {r['at'][:10]}: {'ok' if r['ok'] else 'FAILED'} ({r['detail']})")
        lines.append(
            f"Folder: {self.dest} (keeps {self.cfg.keep_daily} daily, {self.cfg.keep_weekly} weekly)"
        )
        o = self.state.get("offsite")
        if self.offsite is None or not self.offsite.configured():
            lines.append("Off-machine copy: not set up (backup.offsite)")
        elif o:
            lines.append(f"Off-machine copy {o['at'][:16]}: {'ok' if o['ok'] else 'FAILED'} ({o['detail']})")
        else:
            lines.append("Off-machine copy: no run yet")
        v = self.state.get("offsite_verify")
        if v:
            lines.append(
                f"Off-machine restore test {v['at'][:10]}: {'ok' if v['ok'] else 'FAILED'} ({v['detail']})"
            )
        return "\n".join(lines)

    def morning_info(self) -> str | None:
        """One line only on failure, or the first success after a failure."""
        if self.state.get("failing"):
            return f"Backup problem: {self.state.get('error', 'unknown')}"
        if self.state.pop("recovered", False):
            self._save()
            return "Backup: working again"
        return None

    def healthy(self) -> tuple[bool, str]:
        ls = self.last_success()
        if ls is None:
            return False, "no successful backup yet"
        age = self.clock() - ls
        if age > STALE:
            return False, f"last success {ls:%Y-%m-%d %H:%M} (over 36 h ago)"
        if self.state.get("failing"):
            return False, self.state.get("error", "failing")
        return True, f"{ls:%Y-%m-%d %H:%M}"

    def disk(self, usage: Callable[[Path], Any] = shutil.disk_usage) -> dict[str, Any] | None:
        """Free space where the data lives, against the disk watch limit (admin console)."""
        try:
            free = usage(self.data_dir).free / 1024**3
        except OSError:
            return None
        limit = float(self.cfg.disk_min_gb)
        return {"free_gb": free, "min_gb": limit, "low": bool(limit and free < limit)}

    def seconds_until(self) -> float:
        return seconds_until(self.cfg.time, self.clock())
