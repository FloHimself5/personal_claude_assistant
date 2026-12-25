"""Security check feature: nightly scan (04:30) + `/security`. Local only, zero tokens."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import SecurityCheckConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext
from ..core.interfaces import Card, CommandHandler, IncomingMessage, admin_only
from ..util.clock import missed, seconds_until, stopped_within
from . import report
from .scan import Finding, Scanner, ScanResult

log = logging.getLogger("assistant")

KEEP_DAYS = 30
MAX_WINDOW = timedelta(days=30)
CATCH_UP_DELAY = 600.0
"""A scan missed while the server was off runs this long after the start (after the missed backup)."""
Post = Callable[[str, dict[str, Any], Card], Awaitable[None]]


class SecurityCheck:
    def __init__(
        self,
        cfg: SecurityCheckConfig,
        scanner: Callable[[], Scanner],
        state_path: Path,
        post: Post | None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.cfg = cfg
        self.scanner = scanner
        self.state_path = state_path
        self.post = post
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.last: dict[str, Any] = self._load().get("last", {})

    # ---- state: {"seen": {key: iso}, "last": {at, files, new}} ----
    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict[str, Any]) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(state), encoding="utf-8")
            self.state_path.chmod(0o600)
        except OSError:
            log.warning("security check: state not saved")

    def check(self) -> tuple[ScanResult, list[Finding]]:
        """Scan; returns (result, findings not reported before). Updates the state."""
        now = self.clock()
        scanner = self.scanner()
        if (last := self.last_run()) is not None:  # after an outage: also the files since the last scan
            scanner.since = min(scanner.since, max(last, now - MAX_WINDOW).timestamp())
        res = scanner.run()
        state = self._load()
        cutoff = (now - timedelta(days=KEEP_DAYS)).isoformat()
        seen: dict[str, str] = {k: v for k, v in state.get("seen", {}).items() if v >= cutoff}
        new = [f for f in res.findings if f.key not in seen]
        for f in res.findings:
            seen[f.key] = now.isoformat()
        self.last = {
            "at": now.isoformat(),
            "files": res.files,
            "new": len(new),
            "findings": len(res.findings),
        }
        self._save({"seen": seen, "last": self.last})
        return res, new

    async def run_once(self) -> str:
        res, new = await asyncio.to_thread(self.check)
        if not new:
            return "clean"
        if self.post is not None:
            await self.post(
                report.text(new, res.files, res.fixed), {}, report.card(new, res.files, res.fixed)
            )
        return "posted"

    async def command(self, msg: IncomingMessage, args: str) -> str:
        res, _new = await asyncio.to_thread(self.check)
        return report.text(res.findings, res.files, res.fixed)  # on demand: also known findings

    def morning_info(self) -> str | None:
        """ "Security check: clean (N files)" for the briefing; None when stale or findings were posted."""
        try:
            at = datetime.fromisoformat(self.last["at"])
        except (KeyError, ValueError):
            return None
        if self.clock() - at > timedelta(hours=36) or self.last.get("new"):
            return None
        return f"Security check: clean ({self.last.get('files', 0)} files)"

    def seconds_until(self) -> float:
        return seconds_until(self.cfg.time, self.clock())

    def last_run(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.last["at"])
        except (KeyError, ValueError, TypeError):
            return None

    async def _run_if_missed(self) -> None:
        if not missed(self.cfg.time, self.clock(), self.last_run()):
            return
        try:
            await self.run_once()
        except Exception:
            log.exception("security check failed")

    async def run(self, stop: asyncio.Event, catch_up_delay: float = CATCH_UP_DELAY) -> None:
        """Nightly; at first the scan of a night the server was off. The first wait may cover the regular
        time as well: then the two are one."""
        if await stopped_within(stop, catch_up_delay):
            return
        await self._run_if_missed()
        while not stop.is_set():
            if await stopped_within(stop, self.seconds_until()):
                return
            await self._run_if_missed()


def make_scanner(settings: Any) -> Callable[[], Scanner]:
    cfg: SecurityCheckConfig = settings.security
    ws = Path(settings.agent.workspace)
    lib = Path(settings.library.dir) if settings.library.dir else settings.data_dir / "library"
    worktrees = [Path(settings.debugger.worktrees_dir), Path(settings.nightshift.worktrees_dir)]
    repo = Path(settings.debugger.repo or settings.base_dir)

    def build() -> Scanner:
        roots = [settings.data_dir, ws, lib, *(w.expanduser() for w in worktrees), repo]
        return Scanner(
            roots,
            data_dir=settings.data_dir,
            executable_roots=[ws, lib],
            repo=repo,
            window_s=cfg.window_hours * 3600,
            ignore=cfg.ignore,
            extra_patterns=cfg.extra_patterns,
            fix_permissions=cfg.fix_permissions,
            max_bytes=int(cfg.max_file_mb * 1024 * 1024),
        )

    return build


class SecurityFeature(Feature):
    name = "security"
    config_model = SecurityCheckConfig
    config_section = "security"

    def __init__(self) -> None:
        self.svc: SecurityCheck | None = None

    def build(self, ctx: FeatureContext, cfg: SecurityCheckConfig) -> Any:
        notify = ctx.notify
        post: Post | None = None
        if notify is not None:

            async def post(text: str, actions: Any, card: Card) -> None:
                await notify.send(
                    text,
                    actions,
                    card=card,
                    importance="alert",
                    kind="safety",
                    open="chat",
                    audience="system",
                )

        self.svc = SecurityCheck(cfg, make_scanner(ctx.settings), ctx.data_dir / "security_state.json", post)
        log.info("security check on (%s, last %g h)", cfg.time, cfg.window_hours)
        return self.svc

    def commands(self) -> dict[str, CommandHandler]:
        return {"security": admin_only(self.svc.command)} if self.svc else {}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []
