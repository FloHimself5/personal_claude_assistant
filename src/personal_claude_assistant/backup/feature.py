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
from ..doctor.checks import Check
from .offsite import Offsite
from .service import BackupService
from .tidy import KIND as TIDY_KIND
from .tidy import DiskTidy
from .watch import DiskWatch, db_check, http_check, httpx_status, smoke

log = logging.getLogger("assistant")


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
        instance = active_home().name if active_home() else "default"
        dest = Path(cfg.dir).expanduser() if cfg.dir else default_dest(instance)
        sources = [("data", ctx.data_dir)]
        shared = jarvis_root() / "shared"
        if shared.is_dir():
            sources.append(("shared", shared))
        off = Offsite(cfg.offsite) if cfg.offsite else None
        self.svc = BackupService(
            cfg, sources, dest, ctx.data_dir / "backup_state.json", ctx.data_dir, offsite=off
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
                await self._say(f"Off-machine restore test FAILED: {res['detail']}", "safety")
            return f"Off-machine restore test: {'ok' if res['ok'] else 'FAILED'} ({res['detail']})"
        return self.svc.status()

    def commands(self) -> dict[str, CommandHandler]:
        return {"backup": admin_only(self.command)} if self.svc else {}

    async def _nightly(self, stop: asyncio.Event) -> None:
        assert self.svc is not None
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), self.svc.seconds_until())
                return
            except TimeoutError:
                pass
            try:
                await asyncio.to_thread(self.svc.run_sync)
                if self.svc.state.get("failing") and "off-machine" in str(self.svc.state.get("error")):
                    await self._say(f"Backup problem: {self.svc.state['error']}", "safety")
            except Exception:
                log.exception("backup run failed")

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
        return [self._nightly, self._startup, self._disk, self._tidy_loop] if self.svc else []

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        async def last_success() -> Check:
            assert self.svc is not None
            ok, detail = self.svc.healthy()
            return Check(
                "Backup: last success", ok, detail, "" if ok else "/backup now; check backup.dir is writable"
            )

        return {"Backup: last success": last_success} if self.svc else {}
