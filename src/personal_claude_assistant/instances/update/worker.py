"""The update itself: backup, checkout, sync, restart one by one, check; back again when something is wrong.

Runs detached (cli.launch) from a copy of the package, so neither a dropped connection nor the files
changing underneath stop it. Every step is written to ``<root>/updates/<id>/state.json`` first: that file is
what ``--status``, ``--rollback`` and the next update go by, also after a power cut.

Everything needed after the checkout is imported here at the top, while the old packages are in place."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ...admin_console.audit import AuditLog  # noqa: F401 - control.audit_cli imports it when it is called
from ...backup.service import BackupService, _sqlite_copy
from ...config import BackupConfig
from ...debugger import git as g
from ...debugger.git import GitError
from ...debugger.nightly import FileLock
from ...diagnostics.redact import hide_home, redact
from ..control import audit_cli
from ..home import instance_dir
from ..overrides import FILE_NAME as OVERRIDES_FILE
from ..registry import find, load
from . import dbs, deps, logs
from . import plan as planning
from .checkout import repair, untouched
from .machine import awake
from .plan import RUNNING, Host

FOLDER = "updates"
STATE = "state.json"
LOCK = "update.lock"
KEEP = 3
"""Updates whose backup and record are kept."""
POLL = 2.0
STEADY = 30.0
"""Without a start check line: this long up and answering counts as started."""
LATE_FEATURE = 90.0
"""A feature may come up this long after the start check (the wake word loads a model)."""
MAX_NEWS = 3
RESERVE, RESERVE_MB = "reserve", 64
"""Set aside before the first change and given back for the way back, which must also work on a full disk."""
FINAL = {"ok": 0, "nothing": 0, "refused": 1, "rolled_back": 3, "failed": 4}
"""result -> exit code; 5 = interrupted, 6 = still running (cli)."""

COMMAND = "jarvis-instances update --rollback"
FULL, UNDONE = "ok", "rolled_back"


class StepError(Exception):
    """The new version cannot be used; the message is the reason in the verdict."""


def updates_dir(root: Path) -> Path:
    return root / FOLDER


def lock_of(root: Path) -> FileLock:
    return FileLock(updates_dir(root) / LOCK)


def read_state(folder: Path) -> dict[str, Any]:
    try:
        data = json.loads((folder / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(folder: Path, data: dict[str, Any]) -> None:
    tmp = folder / (STATE + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())  # must be there after a power cut
    os.replace(tmp, folder / STATE)


def records(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every update folder with its state, newest first."""
    folders = [p for p in updates_dir(root).glob("*-*") if p.is_dir()]
    return [(p, read_state(p)) for p in sorted(folders, reverse=True)]


def last_change(root: Path) -> tuple[Path, dict[str, Any]] | None:
    """The newest update or rollback that touched the checkout."""
    return next(((p, s) for p, s in records(root) if s.get("changed")), None)


def undoable(root: Path) -> tuple[Path, dict[str, Any]] | None:
    """The update a rollback would undo: finished, failed or interrupted, and not undone yet."""
    rec = last_change(root)
    if rec is not None and rec[1].get("kind") == "rollback" and rec[1].get("result") != FULL:
        folder = updates_dir(root) / str(rec[1].get("of"))  # an unfinished rollback: the same update again
        rec = (folder, read_state(folder))
    if rec is None or rec[1].get("kind") != "update" or rec[1].get("result") == UNDONE:
        return None
    return rec


class Updater:
    def __init__(self, host: Host, folder: Path) -> None:
        self.host, self.folder = host, folder
        self.state = read_state(folder)
        self.opts: dict[str, Any] = self.state.get("options") or {}
        self.lines: list[str] = []
        self.runs: dict[str, Any] = {}
        """Restart counters at the start check, to notice a crash after it."""

    # ---- record ----
    def save(self, **kv: Any) -> None:
        begun = bool(self.state.get("changed"))
        self.state.update(kv)
        try:
            write_state(self.folder, self.state)
        except OSError as e:
            if not begun:
                raise
            print(f"state not written: {e}", flush=True)  # a full disk must not stop the way back
        if "phase" in kv:
            print(f"{datetime.now():%H:%M:%S} {kv['phase']}", flush=True)

    def finish(self, result: str, head: str) -> str:
        text = [hide_home(redact(line)) for line in (head, *self.lines)]
        self.save(phase="done", result=result, verdict=text, finished=datetime.now().isoformat())
        if self.state.get("changed"):
            audit_cli(self.host.root, f"instance.{self.state['kind']}", "all", text[0])
        return result

    # ---- entry ----
    def run(self) -> str:
        lock = lock_of(self.host.root)
        if not any(lock.acquire() or self.host.sleep(1) for _ in range(3)):  # a --status may look at it
            return self.finish("refused", "NOT UPDATED: another update is running")
        try:
            return self._rollback_by_hand() if self.state["kind"] == "rollback" else self._update()
        except Exception as e:  # noqa: BLE001 - a bug here must still leave a verdict
            traceback.print_exc()
            self.lines += self._way_out() if self.state.get("changed") else ["nothing was changed"]
            return self.finish("failed", f"FAILED: {type(e).__name__}: {str(e)[:200]}")
        finally:
            lock.release()

    def _update(self) -> str:
        self.save(phase="checks")
        prune(self.host.root, self.folder)
        if (before := last_change(self.host.root)) and not before[1].get("result"):
            return self.finish(
                "refused",
                "NOT UPDATED: the last update was interrupted, first run: jarvis-instances update --rollback",
            )
        p = planning.build(
            self.host,
            self.opts.get("to", ""),
            force=bool(self.opts.get("force")),
            allow_removals=bool(self.opts.get("allow_removals")),
        )
        self.save(plan=p.as_dict())
        self.lines += p.notes
        if p.problems:
            self.lines = [*(f"- {x}" for x in p.problems), *self.lines]
            return self.finish("refused", "NOT UPDATED, nothing was changed:")
        if p.nothing:
            return self.finish("nothing", f"Nothing to do: already on {p.prev_version} ({p.target})")
        self.save(phase="backup", instances=p.instances)
        try:
            self._backup()
        except Exception as e:  # noqa: BLE001 - disk full, damaged database: stop before anything changes
            traceback.print_exc()
            for left in ("backup", "venv"):  # give a full disk back, the instances still run on it
                shutil.rmtree(self.folder / left, ignore_errors=True)
            self._free_reserve()
            return self.finish("refused", f"NOT UPDATED, nothing was changed: backup failed: {_err(e)}")
        try:
            self._checkout(p)
        except (GitError, OSError) as e:
            return self._checkout_failed(p, e)
        try:
            self._sync(p.extras)
            self._ask_new_code(p.extras)
            for inst in self.state["instances"]:
                self._restart(inst)
            self._still_up()
        except Exception as e:  # noqa: BLE001 - whatever it is, go back
            if not isinstance(e, StepError):
                traceback.print_exc()
            return self._undo(str(e) if isinstance(e, StepError) else _err(e))
        for extra, why in p.extras_added.items():
            self.lines.append(f"extra {extra!r} added: {why} needs it")
        self.lines.append(f"undo: {self._undo_command()}")
        self._free_reserve()
        what = f"{p.prev_version} -> {p.new_version}" if p.prev != p.new else f"{p.new_version} repaired"
        return self.finish(FULL, f"OK: {what} ({len(p.commits)} commits; {p.diff.summary()})")

    # ---- steps ----
    def _backup(self) -> None:
        """Databases, small state files and config (secrets masked) of every running instance."""
        for inst in self.state["instances"]:
            home, data = instance_dir(inst["name"], self.host.root), Path(inst["data_dir"])
            files = [home / "config.yaml", home / OVERRIDES_FILE, Path(inst["registry"])]
            inst["backup"] = self._backup_one(inst["name"], [("data", data)], files)
        shared = self.host.root / "shared"
        self.save(shared=self._backup_one("shared", [("shared", shared)], []) if shared.is_dir() else "")
        try:
            deps.link_copy(self.host.venv, self.folder / "venv")
        except OSError as e:  # another disk: going back then relies on uv alone
            shutil.rmtree(self.folder / "venv", ignore_errors=True)
            print(f"no copy of the packages: {_err(e)}", flush=True)
        with (self.folder / RESERVE).open("wb") as f:
            for _ in range(RESERVE_MB):
                f.write(os.urandom(1024 * 1024))  # not zeros, a compressing disk stores those for free
            f.flush()
            os.fsync(f.fileno())
        os.sync()  # the backup is on the disk before the first change

    def _free_reserve(self) -> None:
        for folder in {self.folder, self._undone_folder()}:
            (folder / RESERVE).unlink(missing_ok=True)

    def _undone_folder(self) -> Path:
        """Of the update that is being undone: an earlier one (`--rollback`) or this one."""
        return updates_dir(self.host.root) / str(self.state.get("of") or self.folder.name)

    def _backup_one(self, name: str, sources: list[tuple[str, Path]], config: list[Path]) -> str:
        dest, data = self.folder / "backup" / name, sources[0][1]
        svc = BackupService(BackupConfig(), sources, dest, self.folder / "unused", data, config_files=config)
        folder = svc.backup()
        if dbs.databases(folder) and not (test := svc.restore_test(folder))["ok"]:
            raise RuntimeError(f"{name}: {test['detail']}")
        return str(folder)

    def _copies(self, inst: dict[str, Any] | None) -> list[tuple[Path, Path]]:
        """(copy, live file) of an instance's databases, or of the shared ones."""
        if inst is not None:
            if not inst.get("backup"):  # was not running at the update
                return []
            return dbs.pairs(Path(inst["backup"]) / "data", Path(inst["data_dir"]))
        folder = self.state.get("shared")
        return dbs.pairs(Path(folder) / "shared", self.host.root / "shared") if folder else []

    def _refresh(self, inst: dict[str, Any]) -> None:
        """The instance is stopped: copy its databases again, so the backup has everything the old version
        wrote. The shared ones only before the first start of the new version, which may migrate them."""
        todo = self._copies(inst)
        if not any(i.get("touched") for i in self.state["instances"] if i is not inst):
            todo += self._copies(None)
        for copy, live in todo:
            if live.is_file():
                tmp = copy.with_name(copy.name + ".new")
                tmp.unlink(missing_ok=True)
                _sqlite_copy(live, tmp)
                tmp.chmod(0o600)
                tmp.replace(copy)

    def _checkout(self, p: planning.Plan) -> None:
        self.save(phase="checkout", changed=True, prev=p.prev, new=p.new, prev_version=p.prev_version,
                  new_version=p.new_version, extras_prev=p.extras_prev, moving=True)  # fmt: skip
        if p.new != p.prev:
            g.git(self.host.repo, "merge", "--ff-only", "--quiet", p.new, timeout=300)
        self.save(moving=False)

    def _checkout_failed(self, p: planning.Plan, error: Exception) -> str:
        """Git mostly refuses before it writes anything, but a full disk stops it halfway."""
        self._free_reserve()
        try:
            if not untouched(self.host.repo, p.prev):
                repair(self.host.repo, p.prev, p.new, self.folder / "interrupted")
        except (GitError, OSError) as e:
            self.lines += [f"then: {e}", *self._way_out()]
            return self.finish("failed", f"FAILED: the checkout is half updated, nothing restarted: {error}")
        self.save(changed=False, moving=False)
        return self.finish("refused", f"NOT UPDATED, nothing was changed: {error}")

    def _sync(self, extras: list[str]) -> None:
        self.save(phase="sync")
        have = deps.installed(self.host.venv)
        r = self.host.sh(deps.sync_command(deps.find_uv(), extras), self.host.repo, deps.SYNC_TIMEOUT)
        if not r.ok:
            raise StepError(f"uv sync failed: {deps.tail(r)}")
        pyproject = (self.host.repo / "pyproject.toml").read_text(encoding="utf-8")
        if gone := deps.expected(pyproject, extras, have) - deps.installed(self.host.venv):
            raise StepError(f"packages missing after uv sync: {', '.join(sorted(gone))}")

    def _ask_new_code(self, extras: list[str]) -> None:
        """The new version reads every config before anything restarts: a setting it does not accept, or a
        feature that moved to an extra, shows here and not as a dead instance."""
        src = self.host.repo / "src"
        if not (src / "personal_claude_assistant/instances/update/probe.py").is_file():
            return
        more: dict[str, str] = {}
        for inst in self.state["instances"]:
            info, err = self.host.probe(inst["name"], src)
            if err:
                raise StepError(f"the new version cannot read the settings of {inst['name']}: {err}")
            more |= {e: why for e, why in info["needs"].items() if e not in extras}
        if more:
            self._sync(sorted({*extras, *more}))
            self.lines += [f"extra {e!r} added: {why} needs it" for e, why in more.items()]

    def _wait_idle(self, name: str) -> None:
        if self.opts.get("force"):
            return
        home, deadline = instance_dir(name, self.host.root), self.host.clock() + 600
        while self.host.jobs(home):
            if self.host.clock() >= deadline:
                raise StepError(f"{name} started an agent job that did not end within 10 minutes")
            self.host.sleep(5)

    def _service(self, name: str) -> Any:
        inst = find(name, self.host.root)
        if inst is None:
            raise StepError(f"{name} is no longer in instances.yaml")
        return self.host.service(inst)

    def _running(self, name: str) -> bool:
        return self._service(name).status().get("state") in RUNNING

    def _restart(self, inst: dict[str, Any]) -> None:
        name, svc = inst["name"], self._service(inst["name"])
        self.save(phase=f"restart {name}")
        self._wait_idle(name)
        inst["touched"] = True
        self.save()
        svc.stop()
        self._refresh(inst)
        self._start_and_check(inst, svc)

    def _start_and_check(self, inst: dict[str, Any], svc: Any) -> None:
        name, log_dir = inst["name"], Path(inst["log_dir"])
        known, marks = logs.known_problems(log_dir), logs.mark(log_dir)
        if err := svc.start():
            raise StepError(f"{name} did not start: {err}")
        found = self._watch(inst, svc, marks)
        self.runs[name] = svc.status().get("runs")
        line = f"{name}: {'start check ok' if inst['start_check'] else 'up'}, {len(found.on)} features on"
        news = [m for s, m in logs.problems(logs.since(log_dir, marks)).items() if s not in known]
        self.lines.append(line + ("" if news else ", no new warnings"))
        self.lines += [f"  new in the log: {m}" for m in news[:MAX_NEWS]]
        if len(news) > MAX_NEWS:
            self.lines.append(f"  ... and {len(news) - MAX_NEWS} more new warnings")

    def _still_up(self) -> None:
        """The first instance had time to crash while the others were restarted."""
        for inst in self.state["instances"]:
            st = self._service(inst["name"]).status()
            if st.get("state") not in RUNNING or st.get("runs") != self.runs.get(inst["name"]):
                raise StepError(f"{inst['name']} crashed after its start check")

    def _watch(self, inst: dict[str, Any], svc: Any, marks: dict[str, int]) -> logs.Start:
        """Until the start check passed and every feature that ran before is up; StepError otherwise."""
        name, host, log_dir = inst["name"], self.host, Path(inst["log_dir"])
        began, runs = host.clock(), svc.status().get("runs")
        limit = float(self.opts.get("timeout") or 180) + float(inst["start_check_delay"])
        before = set(inst["features"]) - set(self.opts.get("accept_missing") or [])
        ok_at: float | None = None
        while True:
            now, st = host.clock() - began, svc.status()
            if st.get("state") not in RUNNING or st.get("runs") != runs:
                raise StepError(f"{name} crashed after the start ({self._last_error(log_dir, marks)})")
            seen = logs.parse(logs.since(log_dir, marks))
            if seen.check_failed:
                raise StepError(f"{name}: start check failed: {seen.check_failed}")
            if ok_at is None and self._up(inst, seen, now):
                ok_at = now
            if ok_at is not None:
                missing = before - seen.on
                if not missing:
                    return seen
                if (off := missing & seen.off) or now - ok_at >= LATE_FEATURE:
                    if not off and (off := missing) and self._switched_off(inst):
                        self.lines.append(
                            f"{name}: off since the config changed: {', '.join(sorted(missing))}"
                        )
                        return seen
                    raise StepError(f"{name}: ran before and is missing now: {', '.join(sorted(off))}")
            elif now >= limit:
                raise StepError(f"{name}: no start check within {limit:.0f} s")
            host.sleep(POLL)

    def _up(self, inst: dict[str, Any], seen: logs.Start, now: float) -> bool:
        if inst["start_check"]:
            return seen.check_ok
        return now >= STEADY and (not inst["port"] or self.host.healthy(int(inst["port"])))

    def _switched_off(self, inst: dict[str, Any]) -> bool:
        """The config was edited after the start whose features we compare with, so a feature nobody
        mentions any more was most likely switched off there."""
        home = instance_dir(inst["name"], self.host.root)
        times = [f.stat().st_mtime for n in ("config.yaml", OVERRIDES_FILE) if (f := home / n).is_file()]
        started = inst.get("started")
        return bool(started and times and max(times) > float(started))

    @staticmethod
    def _last_error(log_dir: Path, marks: dict[str, int]) -> str:
        bad = [m for m in logs.problems(logs.since(log_dir, marks)).values() if not m.startswith("warning")]
        return bad[-1] if bad else "see its log"

    # ---- the way back ----
    def _undo(self, reason: str) -> str:
        """After a failed update: previous commit, previous packages, restart what was restarted."""
        self.lines = [f"reason: {reason}"]
        back = f"{self.state['prev_version']} ({self.state['prev'][:8]})"
        if problem := self._go_back([i for i in self.state["instances"] if i.get("touched")]):
            self.lines += [f"then: {problem}", *self._way_out()]
            return self.finish(
                "failed", f"FAILED: the update did not work, and neither did going back to {back}"
            )
        if not any(i.get("touched") for i in self.state["instances"]):
            self.lines.append("no instance was restarted")
        return self.finish(
            UNDONE, f"ROLLED BACK: {self.state['new_version']} did not work, {back} is running again"
        )

    def _rollback_by_hand(self) -> str:
        self.save(phase="checks")
        host = self.host
        found = undoable(host.root)
        if found is None:
            return self.finish("refused", "NOT ROLLED BACK: there is no update to undo")
        folder, rec = found
        problems = []
        cut_off = bool((last_change(host.root) or found)[1].get("moving"))
        if g.is_dirty(host.repo) and not cut_off:
            problems.append("the checkout has uncommitted changes")
        if g.head(host.repo) not in (rec["prev"], rec["new"]):
            problems.append(
                "the checkout has moved on since that update; going back would lose those commits"
            )
        ended_well = rec.get("result") == FULL
        running, names = [], {i["name"] for i in rec["instances"]}
        for inst in rec["instances"]:
            if ended_well and not self._running(inst["name"]):
                self.lines.append(f"{inst['name']} is not running and stays stopped")
            else:
                running.append(inst)
        for item in load(host.root):  # started since the update
            if item.enabled and item.name not in names and self._running(item.name):
                info, err = host.probe(item.name)
                if err:
                    problems.append(f"{item.name}: its settings cannot be read: {err}")
                else:
                    running.append({"name": item.name, "features": [], **info})
        for inst in running:
            if not self.opts.get("force") and (n := host.jobs(instance_dir(inst["name"], host.root))):
                problems.append(f"{inst['name']} has {n} running or waiting agent job(s): wait, or --force")
        if problems:
            self.lines += [f"- {x}" for x in problems]
            return self.finish("refused", "NOT ROLLED BACK, nothing was changed:")
        keys = ("prev", "new", "prev_version", "new_version", "extras_prev", "shared")
        self.save(
            of=folder.name, changed=True, moving=cut_off, instances=running, **{k: rec.get(k) for k in keys}
        )
        back = f"{rec['prev_version']} ({rec['prev'][:8]})"
        if problem := self._go_back(running, restore=bool(self.opts.get("restore_db"))):
            self.lines += [f"reason: {problem}", *self._way_out()]
            return self.finish("failed", f"FAILED: could not go back to {back}")
        return self.finish(FULL, f"OK: went back from {rec['new_version']} to {back}")

    def _go_back(self, touched: list[dict[str, Any]], restore: bool = False) -> str:
        """Returns what went wrong ("" = the previous version runs as before)."""
        self._free_reserve()
        self.save(phase="rollback")
        repo, prev = self.host.repo, self.state["prev"]
        try:
            for inst in touched:
                self._service(inst["name"]).stop()
            if self.state.get("moving"):
                repair(repo, prev, self.state["new"], self.folder / "interrupted")
            elif g.head(repo) != prev:
                self.save(moving=True)
                g.git(repo, "reset", "--keep", "--quiet", prev, timeout=300)  # refuses to lose local changes
            self.save(moving=False)
        except (GitError, StepError, OSError) as e:
            self._start_all(touched)
            return str(e)
        trouble = ""
        try:
            self._sync(self.state["extras_prev"])
        except StepError as e:
            trouble = self._packages_back(str(e))  # start anyway: a stopped Jarvis helps nobody
        self.save(phase="rollback: restart")
        if restore:
            self._restore(touched, only_safe=False)
        failed = self._check_all(touched)
        if failed and not restore and self._restore_if_safe(touched):
            failed = self._check_all(self.state["instances"])
        if not failed and not restore and (changed := self._migrated(touched)):
            self.lines.append(
                f"databases kept with all data; {len(changed)} got new tables or columns, the old version "
                "ignores them"
            )
        return "; ".join(x for x in (trouble, failed) if x)

    def _packages_back(self, error: str) -> str:
        """uv could not go back (no network, full disk): the copy from before the update takes over."""
        saved = self._undone_folder() / "venv"
        if not saved.is_dir():
            return error
        try:
            deps.put_back(saved, self.host.venv)
        except OSError as e:
            return f"{error}; and the copy of the packages: {_err(e)}"
        self.lines.append(f"packages: put back from the copy ({error})")
        return ""

    def _start_all(self, instances: list[dict[str, Any]]) -> None:
        for inst in instances:
            self._service(inst["name"]).start()

    def _check_all(self, touched: list[dict[str, Any]]) -> str:
        """Start and check every instance, also after one failed: the others should run again."""
        bad = []
        for inst in touched:
            try:
                self._start_and_check(inst, self._service(inst["name"]))
            except StepError as e:
                bad.append(str(e))
        return "; ".join(bad)

    def _migrated(self, touched: list[dict[str, Any]]) -> list[tuple[Path, Path]]:
        every = [c for i in touched for c in self._copies(i)] + (self._copies(None) if touched else [])
        return [(copy, live) for copy, live in every if dbs.migrated(copy, live)]

    def _restore_if_safe(self, touched: list[dict[str, Any]]) -> bool:
        """The old version does not start either: put the changed databases back when that loses nothing.
        Every instance is stopped for it, they share some of the files."""
        changed, everyone = self._migrated(touched), self.state["instances"]
        if not changed:
            return False
        for inst in everyone:
            self._service(inst["name"]).stop()
        newer = [live.name for copy, live in changed if dbs.written_since(copy, live)]
        if newer:
            self.lines.append(
                f"databases NOT restored: {', '.join(newer)} got new data since the update. To put the "
                "backup back anyway (the newer files are kept aside): --rollback --restore-db"
            )
            self._start_all(everyone)
            return False
        self._restore(touched, only_safe=True)
        return True

    def _restore(self, touched: list[dict[str, Any]], *, only_safe: bool) -> None:
        """Databases whose tables changed go back to the backup. Shared ones are used by every instance, and
        all running ones are in `touched` when this is called by hand; the caller has stopped them."""
        aside = self.folder / "replaced"
        changed = self._migrated(touched)
        for n, (copy, live) in enumerate(changed):
            lost = not only_safe and dbs.written_since(copy, live)
            dbs.put_back(copy, live, aside / f"{n}-{live.name}")
            self.lines.append(
                f"{live.name}: restored from the backup"
                + (", DATA WRITTEN SINCE THE UPDATE IS NOT IN IT" if lost else ", nothing lost")
            )
        self.lines.append(
            f"the replaced files are in {aside}"
            if changed
            else "no database changed its tables: none restored"
        )

    def _way_out(self) -> list[str]:
        """How to continue when even the command may not start any more."""
        return [
            f"backup: {self.folder / 'backup'}",
            f"try again: {COMMAND}, or if that does not start: {self._own_copy_command()}",
        ]

    def _own_copy_command(self) -> str:
        return (
            f"cd {self.host.repo} && PYTHONPATH={self.folder / 'code'} .venv/bin/python -m "
            "personal_claude_assistant.instances.cli update --repo . --rollback"
        )

    def _undo_command(self) -> str:
        """The version just installed may be from before this command."""
        there = self.host.repo / "src/personal_claude_assistant/instances/update/cli.py"
        return COMMAND if there.is_file() else self._own_copy_command()


def _err(e: Exception) -> str:
    return f"{type(e).__name__}: {str(e)[:200]}"


def prune(root: Path, current: Path) -> None:
    """Old records go; the newest `KEEP` that changed something stay, with their backups."""
    kept, undo = 0, undoable(root)
    for folder, state in records(root):
        if undo is not None and folder == undo[0]:  # with the copy of its packages
            kept += 1
            continue
        if folder != current:
            shutil.rmtree(folder / "venv", ignore_errors=True)
        if folder == current or (state.get("changed") and kept < KEEP):
            kept += bool(state.get("changed"))
            continue
        if not state.get("result") and time.time() - folder.stat().st_mtime < 3600:
            continue  # started at the same moment as this one and about to be refused
        shutil.rmtree(folder, ignore_errors=True)


def main(argv: list[str], host_of: Callable[[Path, Path, Path], Host] | None = None) -> int:
    """``worker <root> <repo> <update folder>`` (started by cli.launch)."""
    from .cli import make_host

    root, repo, folder = (Path(a) for a in argv)
    log = (folder / "worker.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    with awake():
        return FINAL[Updater((host_of or make_host)(root, repo, folder / "code"), folder).run()]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
