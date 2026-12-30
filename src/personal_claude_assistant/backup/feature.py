"""Backup feature: nightly backup, `/backup`, doctor check, briefing line, start smoke test, disk watch."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

from ..config import BackupConfig
from ..core.feature import BackgroundTask, DoctorCheck, Feature, FeatureContext
from ..core.interfaces import CommandHandler, IncomingMessage, admin_only
from ..core.notice import t
from ..doctor.checks import Check
from ..instances.overrides import FILE_NAME as OVERRIDES_FILE
from ..util.clock import stopped_within
from .offsite import Offsite
from .service import BackupService
from .tidy import KIND as TIDY_KIND
from .tidy import DiskTidy
from .watch import DiskWatch, db_check, http_check, httpx_status, smoke

log = logging.getLogger("assistant")

STATE_FILE = "backup_state.json"
ALERT_CHECK_SECONDS = 900.0
CATCH_UP_DELAY = 180.0
"""A backup missed while the server was off runs this long after the start."""
CATCH_UP_SKIP = 1800.0
"""No catching up when the regular backup is this close."""
LOCK_RETRY, LOCK_TRIES = 30.0, 40


def default_dest(instance: str) -> Path:
    from ..instances.home import jarvis_root

    return jarvis_root() / "backups" / instance


class BackupFeature(Feature):
    name = "backup"
    config_model = BackupConfig
    config_section = "backup"

    def __init__(self) -> None:
        self.svc: BackupService | None = None
        self.cfg: BackupConfig | None = None
        self.ctx: FeatureContext | None = None
        self.tidy: DiskTidy | None = None

    def build(self, ctx: FeatureContext, cfg: BackupConfig) -> Any:
        from ..instances.home import active_home, jarvis_root

        self.cfg, self.ctx = cfg, ctx
        s = ctx.settings
        instance = active_home().name if active_home() else "default"
        dest = Path(cfg.dir).expanduser() if cfg.dir else default_dest(instance)
        sources = [("data", ctx.data_dir)]
        shared = jarvis_root() / "shared"
        if shared.is_dir():
            sources.append(("shared", shared))
        off = Offsite(cfg.offsite) if cfg.offsite else None
        self.svc = BackupService(
            cfg,
            sources,
            dest,
            ctx.data_dir / STATE_FILE,
            ctx.data_dir,
            offsite=off,
            workspace=s.agent.workspace if cfg.workspace else None,
            config_files=[
                s.base_dir / "config.yaml",
                s.base_dir / OVERRIDES_FILE,
                s.delegation.registry,
            ],
            library=(s.library.dir or ctx.data_dir / "library") if cfg.documents else None,
        )
        self._build_tidy(cfg, dest, instance)
        log.info("backup on (%s, to %s)", cfg.time, dest)
        return self.svc

    def _build_tidy(self, cfg: BackupConfig, dest: Path, instance: str) -> None:
        from ..core.autonomy import ActionKind, register_kind
        from ..instances.home import log_file
        from ..tts.service import CACHE_DAYS

        assert self.svc is not None and self.ctx is not None
        svc = self.svc

        def logs() -> list[Path]:
            f = log_file(None if instance == "default" else instance)
            return [p for p in f.parent.glob(f.name + ".*")] if f.parent.is_dir() else []

        self.tidy = DiskTidy(
            self.ctx.data_dir,
            log_files=logs,
            tts_cache=self.ctx.data_dir / "tts" / "cache",
            cache_days=CACHE_DAYS,
            log_days=cfg.tidy_log_days,
            old_backups=lambda: [dest / d.isoformat() for d in svc.expired_days()],
        )
        register_kind(
            ActionKind(
                TIDY_KIND,
                reversible=True,
                max_level="tell",
                default_level="tell",
                title="Tidy the disk (old logs, caches, partial downloads)",
            ),
            do=self.tidy.do,
            undo=self.tidy.undo,
        )

    async def _propose_tidy(self) -> None:
        from ..core.autonomy_service import autonomy

        auto = autonomy()
        if auto is None or self.tidy is None:
            return
        plan = await asyncio.to_thread(self.tidy.plan)
        if plan is not None:
            payload, title = plan
            await auto.propose(TIDY_KIND, payload, title=title, source="backup")

    async def _tidy_loop(self, stop: asyncio.Event) -> None:
        """Purges expired trash and tidies once a week (the low-space trigger is the disk watch)."""
        assert self.cfg is not None and self.ctx is not None and self.tidy is not None
        state = self.ctx.data_dir / "tidy_state.json"
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.tidy.purge)
                if self.cfg.tidy_weekly and self._tidy_due(state):
                    state.write_text(json.dumps({"last": time.time()}), encoding="utf-8")
                    await self._propose_tidy()
            except Exception:
                log.exception("disk tidy failed")
            try:
                await asyncio.wait_for(stop.wait(), self.cfg.disk_check_minutes * 60)
                return
            except TimeoutError:
                pass

    @staticmethod
    def _tidy_due(state: Path) -> bool:
        try:
            last = float(json.loads(state.read_text(encoding="utf-8")).get("last", 0))
        except (OSError, ValueError, AttributeError):
            last = 0.0
        return time.time() - last >= 7 * 86400

    async def _say(self, text: str, kind: str) -> None:
        notify = self.ctx.notify if self.ctx else None
        if notify is None:
            log.warning("backup: %s", text)
            return
        await notify.send(
            text,
            None,
            importance="alert" if kind == "safety" else None,
            kind=kind,
            open="chat",
            audience="system",  # backup failures, smoke test, disk watch: the admin's job
        )

    async def command(self, msg: IncomingMessage, args: str) -> str:
        assert self.svc is not None
        if args.strip().lower() == "now":
            res = await asyncio.to_thread(self.svc.run_sync, True)
            return f"{res}\n{self.svc.status()}"
        if args.strip().lower() == "verify":
            res = await asyncio.to_thread(self.svc.verify_offsite)
            if not res["ok"]:
                self.svc.alerted()
                await self._say(f"Off-machine restore test FAILED: {res['detail']}", "safety")
            return f"Off-machine restore test: {'ok' if res['ok'] else 'FAILED'} ({res['detail']})"
        return self.svc.status()

    def commands(self) -> dict[str, CommandHandler]:
        return {"backup": admin_only(self.command)} if self.svc else {}

    async def _nightly(self, stop: asyncio.Event) -> None:
        assert self.svc is not None
        while not stop.is_set():
            if await stopped_within(stop, self.svc.seconds_until()):
                return
            try:
                # a failure is announced by _alerts; nothing to do when the catch-up was faster
                await asyncio.to_thread(self.svc.run_if_missed)
            except Exception:
                log.exception("backup run failed")

    async def _catch_up(self, stop: asyncio.Event, delay: float = CATCH_UP_DELAY) -> None:
        """Once after the start: the backup of a night the server was off. Instances on one machine start
        together, so they take turns (a lock file they share). After a sleep `_nightly` runs by itself."""
        from ..debugger.nightly import FileLock, lock_path

        assert self.svc is not None and self.ctx is not None
        if await stopped_within(stop, delay):  # checked after the wait: the clock may be wrong until then
            return
        if not self.svc.missed() or self.svc.seconds_until() < CATCH_UP_SKIP:
            return
        lock = FileLock(lock_path(self.ctx.data_dir).with_name("backup-catch-up.lock"))
        try:
            held = lock.acquire()
            for _ in range(LOCK_TRIES):
                if held:
                    break
                if await stopped_within(stop, LOCK_RETRY):
                    return
                held = lock.acquire()
            if res := await asyncio.to_thread(self.svc.run_if_missed):
                log.info("missed backup made up for: %s", res)
        except Exception:
            log.exception("catching up on the backup failed")
        finally:
            lock.release()

    async def alert_if_due(self) -> bool:
        """One alert to the admin when backups stop working, then reminders until one works."""
        assert self.svc is not None
        p = self.svc.problem()
        if p is None or not self.svc.alert_due():
            return False
        self.svc.alerted()  # first, so that a failing channel cannot turn this into a message per check
        await self._say(self._t("backup_alert", since=p["since"][:10], error=p["error"]), "safety")
        return True

    async def _alerts(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), ALERT_CHECK_SECONDS)
                return
            except TimeoutError:
                pass
            try:
                await self.alert_if_due()
            except Exception:
                log.exception("backup alert failed")

    def inbox_items(self) -> list[dict[str, Any]]:
        """Stays in "needs you" of the admin until a backup works again. Dismissing hides it for the day."""
        if self.svc is None or self._role() == "user":
            return []
        out = []
        if (p := self.svc.problem()) is not None:
            out.append(self._item("backup:problem", self._t("backup_title"), p))
        for name, state in self._other_instances():
            if state.get("failing"):
                since = str(state.get("failing_since") or state.get("last_failure") or "")
                p = {"since": since, "error": str(state.get("error") or "unknown")}
                out.append(self._item(f"backup:problem:{name}", self._t("backup_title_of", name=name), p))
        return out

    def _t(self, key: str, **kw: Any) -> str:
        return t(self.ctx.settings.notifications.language if self.ctx else None, key, **kw)

    def _role(self) -> str:
        return str(self.ctx.settings.instance.role) if self.ctx is not None else "admin"

    def _item(self, item_id: str, title: str, p: dict[str, Any]) -> dict[str, Any]:
        assert self.svc is not None
        return {
            "id": item_id,
            "kind": "other",
            "title": title,
            "body": self._t("backup_body", since=p["since"][:10] or "?", error=p["error"]),
            "open": "chat",
            "urgency": "high",
            "ask": True,
            "fp": f"{p['since']}|{self.svc.clock().date().isoformat()}",
        }

    def _other_instances(self) -> list[tuple[str, dict[str, Any]]]:
        """Backup state of the instances next to this one (a user's instance cannot fix its own backup)."""
        from ..instances.home import active_home

        home = active_home()
        if home is None:
            return []
        out = []
        for f in sorted(home.parent.glob(f"*/data/{STATE_FILE}")):
            if f.parent.parent == home or "." in f.parent.parent.name:  # x.pre-migrate-…: an old copy
                continue
            try:
                state = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(state, dict):
                out.append((f.parent.parent.name, state))
        return out

    def _checks(self) -> dict[str, Any]:
        assert self.ctx is not None
        s = self.ctx.settings
        checks: dict[str, Any] = {"db": db_check(self.ctx.data_dir / "state.db")}
        if s.dashboard.enabled:
            checks["healthz"] = http_check(f"http://127.0.0.1:{s.dashboard.port}/healthz", httpx_status)
            if s.connectivity.enabled and s.dashboard.public_url:
                checks["tailscale"] = http_check(
                    s.dashboard.public_url.rstrip("/") + "/healthz", httpx_status
                )

        async def agent() -> str | None:  # no model call: the agent object must exist
            return None if self.ctx and self.ctx.agent is not None else "agent not built"

        checks["agent"] = agent
        return checks

    async def _startup(self, stop: asyncio.Event) -> None:
        assert self.cfg is not None
        if not self.cfg.smoke_test:
            return
        try:
            await asyncio.wait_for(stop.wait(), self.cfg.smoke_delay_seconds)
            return
        except TimeoutError:
            pass
        await smoke(self._checks(), self._say)

    async def _disk(self, stop: asyncio.Event) -> None:
        assert self.cfg is not None and self.ctx is not None
        if self.cfg.disk_min_gb <= 0:
            return
        watch = DiskWatch(self.ctx.data_dir, self.cfg.disk_min_gb, self._say, on_low=self._propose_tidy)
        while not stop.is_set():
            try:
                await watch.check()
            except Exception:
                log.exception("disk watch failed")
            try:
                await asyncio.wait_for(stop.wait(), self.cfg.disk_check_minutes * 60)
                return
            except TimeoutError:
                pass

    def background(self) -> list[BackgroundTask]:
        if self.svc is None:
            return []
        return [self._nightly, self._catch_up, self._alerts, self._startup, self._disk, self._tidy_loop]

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        async def last_success() -> Check:
            assert self.svc is not None
            ok, detail = self.svc.healthy()
            return Check(
                "Backup: last success", ok, detail, "" if ok else "/backup now; check backup.dir is writable"
            )

        return {"Backup: last success": last_success} if self.svc else {}
