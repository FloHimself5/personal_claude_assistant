"""Backup service: sqlite3 backup API for every *.db, small JSON/YAML state files (never secrets), vault
ciphertext blobs (*.vblob, copied as stored), the workspace and the config files (files.py), the library and
receipt files (documents.py), rotation, monthly restore test. Optionally followed by an encrypted
off-machine copy (offsite.py)."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import BackupConfig
from ..library.vault import BLOB_SUFFIX as VAULT_BLOB
from ..security.scan import is_secret_file
from ..util.clock import missed, seconds_until
from ..util.db import read_only_uri, snapshot_uri
from . import documents as D
from . import files as F
from .offsite import Offsite, OffsiteError
from .tidy import human

log = logging.getLogger("assistant")

STATE_SUFFIXES = {".json", ".yaml", ".yml"}
MAX_STATE_BYTES = 1024 * 1024
_SECRET_HINTS = ("token", "cred", "secret", "password", "private", "key")
PARTIAL = ".partial"
"""Suffix of the folder a running (or failed) backup writes to."""
STALE = timedelta(hours=36)
REMIND = timedelta(days=3)
DAY_FROM, DAY_TO = 8, 21
"""Alerts wait for the day: the backup runs at night, and nobody can fix it at 3 in the morning."""


def _skip_state(p: Path, data_dir: Path) -> bool:
    n = p.name.lower()
    return is_secret_file(p, data_dir) or any(h in n for h in _SECRET_HINTS) or p.name.startswith(".env")


def _sqlite_copy(src: Path, dst: Path) -> None:
    """A consistent copy that is one self-contained file. The backup API also copies the WAL marker of the
    source; a copy left like that can only be opened where SQLite may create side files next to it, so the
    copy goes back to the plain journal."""
    s = sqlite3.connect(read_only_uri(src), uri=True)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
        d.execute("PRAGMA journal_mode=DELETE").fetchone()
    finally:
        d.close()
        s.close()


def _ensure_dir(p: Path, top: Path) -> None:
    """mkdir -p with mode 0700 for every level from `top` down. Missing folders above `top` are created
    private too; those that exist keep their mode."""
    for q in reversed([q for q in top.parents if not q.exists()]):
        q.mkdir(exist_ok=True)
        q.chmod(0o700)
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
        workspace: Path | None = None,
        config_files: list[Path] | None = None,
        library: Path | None = None,
        usage: Callable[[Path], Any] = shutil.disk_usage,
    ) -> None:
        self.offsite = offsite
        if offsite is not None:
            offsite.work_dir = dest
        self.library, self.usage = library, usage
        """The library root; None = no documents at all (the small backup before an update)."""
        self.workspace, self.config_files = workspace, list(config_files or [])
        self.report = F.Report()
        """What the last run of this process skipped or masked."""
        self.cfg, self.sources, self.dest, self.state_path, self.data_dir = (
            cfg,
            sources,
            dest,
            state_path,
            data_dir,
        )
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.state: dict[str, Any] = self._load()
        self._running = threading.RLock()
        """One run at a time: nightly, caught up after an outage, `/backup now`."""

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
        """One dated folder with every db and small state file, the workspace and the config files. Returns
        the folder; `report` (also BACKUP.json in it) says what was left out. It gets its date only when it is
        complete: a run that fails halfway neither replaces the day's good copy nor counts as a backup."""
        now = self.clock()
        final = self.dest / now.date().isoformat()
        _ensure_dir(self.dest, self.dest)
        self._drop_partial()
        day = final.with_name(final.name + PARTIAL)
        _ensure_dir(day, self.dest)
        self.report = report = F.Report()
        docs = D.folders(self.sources, self.library, report) if self.library is not None else []
        for label, root in self.sources:
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*")):
                if not p.is_file() or self.dest in p.parents or D.is_document(p, docs):
                    continue
                rel = p.relative_to(root)
                if p.suffix == ".db":
                    target = day / label / rel
                    _ensure_dir(target.parent, self.dest)
                    _sqlite_copy(p, target)
                    target.chmod(0o600)
                elif p.suffix == VAULT_BLOB:  # vault ciphertext as stored (the key never leaves the phone)
                    target = day / label / rel
                    _ensure_dir(target.parent, self.dest)
                    shutil.copyfile(p, target)
                    target.chmod(0o600)
                elif (
                    p.suffix.lower() in STATE_SUFFIXES
                    and p.stat().st_size <= MAX_STATE_BYTES
                    and not _skip_state(p, self.data_dir)
                ):
                    target = day / label / rel
                    _ensure_dir(target.parent, self.dest)
                    shutil.copyfile(p, target)
                    target.chmod(0o600)
        self._copy_config(day, report)
        self._copy_workspace(day, report)
        if self.library is not None:  # last: they get the space that everything else leaves
            self._copy_documents(docs, day, report)
        note = day / F.REPORT
        note.write_text(json.dumps(report.as_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
        note.chmod(0o600)
        if final.exists():
            shutil.rmtree(final)
        day.rename(final)
        self.rotate()
        return final

    def _drop_partial(self) -> None:
        for left in self.dest.glob("*" + PARTIAL):
            shutil.rmtree(left, ignore_errors=True)

    def _copy_config(self, day: Path, report: F.Report) -> None:
        for p in self.config_files:
            if not p.is_file():
                continue
            target = day / F.CONFIG / p.name
            _ensure_dir(target.parent, self.dest)
            F.copy_config(p, target, f"{F.CONFIG}/{p.name}", report)

    def _copy_workspace(self, day: Path, report: F.Report) -> None:
        if self.workspace is None or not self.workspace.is_dir():
            return
        F.copy_workspace(
            self.workspace,
            day / F.WORKSPACE,
            exclude=[
                self.dest,
                self.data_dir,
                *(root for _label, root in self.sources),
                *([self.library] if self.library is not None else []),
            ],
            max_file=int(self.cfg.workspace_max_file_mb * 1024**2),
            max_total=int(self.cfg.workspace_max_total_mb * 1024**2),
            ensure_dir=lambda d: _ensure_dir(d, self.dest),
            sqlite_copy=_sqlite_copy,
            report=report,
        )

    def _copy_documents(self, docs: list[tuple[str, Path]], day: Path, report: F.Report) -> None:
        D.copy_documents(
            docs,
            day,
            [self.dest / d.isoformat() for d in self._days()],
            ensure_dir=lambda d: _ensure_dir(d, self.dest),
            report=report,
            usage=self.usage,
            check=not self.state.get("restore", {}).get("ok", True),
        )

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
        """Open each backed-up db read-only: integrity_check + row counts of the tables; read every document
        and compare its sha256."""
        days = self._days()
        folder = folder or (self.dest / days[0].isoformat() if days else None)
        problems: list[str] = []
        n = rows = 0
        for p in F.databases(folder) if folder else []:
            n += 1
            try:
                con = sqlite3.connect(snapshot_uri(p), uri=True)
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
        docs, damaged = D.check_copies(folder) if folder else (0, [])
        problems = damaged + problems
        ok = not problems
        detail = f"{n} db(s), {rows} rows, {docs} document(s)" if ok else "; ".join(problems[:3])
        return {"at": self.clock().isoformat(), "ok": ok, "detail": detail}

    # ---- one run ----
    def last_run(self) -> datetime | None:
        """The latest run, good or failed (a failed one is announced, not caught up)."""
        runs = []
        for k in ("last_success", "last_failure"):
            try:
                runs.append(datetime.fromisoformat(self.state[k]))
            except (KeyError, ValueError):
                pass
        return max(runs, default=None)

    def missed(self) -> bool:
        return missed(self.cfg.time, self.clock(), self.last_run())

    def run_if_missed(self) -> str:
        """The run of the latest backup time, unless it was already made; "" = nothing to do."""
        with self._running:
            return self.run_sync() if self.missed() else ""

    def run_sync(self, force_restore: bool = False) -> str:
        with self._running:
            return self._run(force_restore)

    def _run(self, force_restore: bool) -> str:
        now = self.clock()
        try:
            was_failing = bool(self.state.get("failing"))
            folder = self.backup()
            self.state.update(last_success=now.isoformat(), failing=False, error="", folder=str(folder))
            self.state["left_out"] = len(self.report.notable())
            last = self.state.get("restore", {})
            # monthly, and every night after a failed test: a problem is over when a test passes, not sooner
            if force_restore or last.get("at", "")[:7] != now.strftime("%Y-%m") or not last.get("ok"):
                self.state["restore"] = self.restore_test(folder)
                if not self.state["restore"]["ok"]:
                    self._fail("restore test: " + self.state["restore"]["detail"])
            msg = f"backup ok: {folder.name}"
            self.state["documents"] = {**self.report.documents, "missing": D.missing(self.report)}
            if gap := self.state["documents"]["missing"]:  # the rest is safe, but the owner must hear of it
                self._fail(gap)
                msg += f" ({gap})"
            msg += self._push_offsite(folder, now)
            if was_failing and not self.state["failing"]:
                self.state["recovered"] = True
        except Exception as e:  # noqa: BLE001 - recorded, never raised
            log.exception("backup failed")
            self._drop_partial()  # half a copy is no backup, and on a full disk it is in the way
            self.state.update(
                last_failure=now.isoformat(), failing=True, error=f"{type(e).__name__}: {str(e)[:120]}"
            )
            msg = f"backup FAILED: {self.state['error']}"
        self._track_problem(now)
        self._save()
        return msg

    def _fail(self, error: str) -> None:
        """This run has a problem (one run can have several)."""
        before = self.state.get("error") if self.state.get("failing") else ""
        self.state.update(failing=True, error=f"{before}; {error}" if before else error)

    # ---- alerts ----
    def _track_problem(self, now: datetime) -> None:
        """Since when it fails; forgotten (with the alert times) as soon as a run is fine."""
        if self.state.get("failing"):
            self.state.setdefault("failing_since", now.isoformat())
            self.state["failures"] = int(self.state.get("failures", 0)) + 1
        else:
            for k in ("failing_since", "failures", "alerted_at"):
                self.state.pop(k, None)

    def problem(self) -> dict[str, Any] | None:
        """{since, error, failures} while no good backup is being made (failing, or none for 36 hours although
        one worked before); None when all is well or on a new instance before its first night."""
        ls = self.last_success()
        if self.state.get("failing"):
            since = self.state.get("failing_since") or self.state.get("last_failure") or ""
            return {
                "since": str(since),
                "error": str(self.state.get("error") or "unknown"),
                "failures": int(self.state.get("failures", 1)),
            }
        if ls is not None and self.clock() - ls > STALE:
            return {"since": ls.isoformat(), "error": "no backup ran since then", "failures": 0}
        return None

    def alert_due(self) -> bool:
        """An alert at the first daytime moment of a problem, then a reminder every REMIND days."""
        if self.problem() is None or not DAY_FROM <= self.clock().hour < DAY_TO:
            return False
        try:
            return self.clock() - datetime.fromisoformat(self.state["alerted_at"]) >= REMIND
        except (KeyError, ValueError):
            return True

    def alerted(self) -> None:
        self.state["alerted_at"] = self.clock().isoformat()
        self._save()

    def _push_offsite(self, folder: Path, now: datetime) -> str:
        if self.offsite is None or not self.offsite.configured():
            return ""
        try:
            notes = self.offsite.push(folder)
            self.state["offsite"] = {"at": now.isoformat(), "ok": True, "detail": ", ".join(notes)}
            if self.offsite.missing:
                self._fail(f"off-machine copy: {self.offsite.missing}")
            return f" (off-machine: {', '.join(notes)})"
        except (OffsiteError, OSError) as e:
            detail = str(e)[:120] if isinstance(e, OffsiteError) else type(e).__name__
            self.state["offsite"] = {"at": now.isoformat(), "ok": False, "detail": detail}
            self._fail(f"off-machine copy: {detail}")
            return f" (off-machine FAILED: {detail})"

    def verify_offsite(self) -> dict[str, Any]:
        """Restore test of the newest off-machine copy (`/backup verify`)."""
        if self.offsite is None or not self.offsite.configured():
            return {"ok": False, "detail": "off-machine copy not set up"}
        with self._running:  # a backup starting now would clear away the folder it works in
            res = self.offsite.verify()
        self.state["offsite_verify"] = {"at": self.clock().isoformat(), **res}
        if not res["ok"]:
            self.state.update(failing=True, error="off-machine restore test: " + res["detail"])
            self._track_problem(self.clock())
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
        if n := self.state.get("left_out"):
            lines.append(f"Left out: {n} file(s) (too big, unreadable or secret), listed in {F.REPORT}")
        if (d := self.state.get("documents", {})).get("files") is not None:
            lines.append(
                f"Documents: {d['files']} file(s), {human(d['bytes'])}, new in the last run: "
                f"{human(d['new_bytes'])}"
            )
        if d.get("missing"):
            lines.append(f"Missing: {d['missing']}; listed in {F.REPORT}")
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
