"""The update canary: weekly `uv lock --upgrade` + tests in a worktree, one Apply / Skip card."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.actions import durable_choices, register_action
from ..core.autonomy_service import autonomy
from ..core.interfaces import Card, CardButton, CardSection, CardStat
from ..core.quiet import parse_hhmm
from ..debugger import git as g
from ..debugger.git import GitError
from ..diagnostics.redact import hide_home, hide_personal, redact
from . import advisory, gitops, lockdiff

if TYPE_CHECKING:
    from ..config import UpdateCanaryConfig

log = logging.getLogger("assistant")

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
Post = Callable[[str, dict[str, Callable[[], Awaitable[None]]] | None, Card], Awaitable[None]]
Exec = Callable[[list[str], Path, float], g.Run]
MAX_LIST = 25
KIND = "update_canary.security_update"


class UpdateCanary:
    def __init__(
        self,
        cfg: UpdateCanaryConfig,
        repo: Path,
        data_dir: Path,
        post: Post,
        *,
        lock: Any,
        execf: Exec = g.run,
        now_fn: Callable[[], datetime] | None = None,
        busy: Callable[[], bool] | None = None,
        osv: advisory.Fetch | None = None,
    ) -> None:
        self.osv = osv or advisory.osv_fetch
        self.cfg, self.repo, self.post, self.lock, self.execf = cfg, repo, post, lock, execf
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self.busy = busy
        self.restart: Callable[[], str] | None = None
        self._state_file = data_dir / "update_canary.json"
        self._state: dict[str, Any] = self._load()
        self._task: asyncio.Task[None] | None = None
        self._register_actions()

    # -- state -----------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **kv: Any) -> None:
        self._state.update(kv)
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(json.dumps(self._state), encoding="utf-8")
        except OSError:
            log.exception("update canary: cannot save state")

    @property
    def last(self) -> dict[str, Any]:
        """{at, result (green|red|none|error), packages}: shown on the admin console."""
        v = self._state.get("last")
        return v if isinstance(v, dict) else {}

    def worktree(self, day: str) -> Path:
        return Path(self.cfg.worktrees_dir).expanduser() / day

    # -- schedule --------------------------------------------------------------------------------
    def due(self, now: datetime) -> bool:
        if DAYS[now.weekday()] != self.cfg.day or now.time() < parse_hhmm(self.cfg.time):
            return False
        return self._state.get("ran") != now.date().isoformat()

    async def tick(self) -> None:
        if self._task is not None and not self._task.done():
            return
        now = self._now()
        if self.busy is not None and self.busy():
            return
        if not self.due(now):
            if self.advisory_due(now):
                self._save(advised_at=now.timestamp())
                self._task = asyncio.create_task(self.advisory_check())
            return
        self._save(ran=now.date().isoformat())
        self._task = asyncio.create_task(self.check())

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("update canary tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self.cfg.poll_seconds)
        if self._task is not None and not self._task.done():
            self._task.cancel()

    # -- the check -------------------------------------------------------------------------------
    async def _step(self, cmd: list[str], cwd: Path, deadline: float) -> g.Run:
        left = deadline - time.monotonic()
        if left <= 0:
            return g.Run(124, "", "runtime cap reached")
        r = await asyncio.to_thread(self.execf, cmd, cwd, left)
        # tool output ends up on the card and in "Show details" (chat): no secrets, no home folder name
        return g.Run(r.code, hide_home(redact(r.out)), hide_home(redact(r.err)))

    # -- out-of-schedule security update ---------------------------------------------------------
    def advisory_due(self, now: datetime) -> bool:
        h = self.cfg.security_hours
        return h > 0 and now.timestamp() - float(self._state.get("advised_at", 0)) >= h * 3600

    async def advisory_check(self) -> str:
        """Look the locked packages up; for a NEW fixable vulnerability run the canary now (`security`
        puts the test result on an ask card). Returns the canary result, or none | error."""
        try:
            text = (self.repo / gitops.LOCK_FILE).read_text(encoding="utf-8")
            found = await advisory.find(text, self.osv)
        except Exception:  # noqa: BLE001
            log.exception("update canary: advisory lookup failed")
            return "error"
        seen = set(self._state.get("advised") or [])
        new = [v for v in found if f"{v.package}|{v.id}" not in seen]
        if not new:
            return "none"
        self._save(advised=sorted(seen | {f"{v.package}|{v.id}" for v in new}))
        return await self.check(security=advisory.to_payload(new))

    async def _security_ask(self, branch: str, security: list[dict[str, str]]) -> bool:
        """Tests are green: one ask card via the autonomy policy (Do it = the canary's Apply). False when
        the policy does not take it (autonomy off / kind off): the normal canary card is posted instead."""
        auto = autonomy()
        if auto is None:
            return False
        names = ", ".join(f"{v['package']} ({v['severity']})" for v in security[:3])
        more = f" +{len(security) - 3} more" if len(security) > 3 else ""
        out = await auto.propose(
            KIND,
            {"branch": branch, "security": security},
            title=f"Security update: {names}{more}. Tested in a worktree: tests green. Apply?",
            source="update_canary",
        )
        return out.state in ("pending", "done")

    async def check(self, security: list[dict[str, str]] | None = None) -> str:
        """One full run. Returns the result: green | red | none | error."""
        if not self.lock.acquire():
            return "error"
        day = self._now().date().isoformat()
        branch, wt, base = gitops.branch_for(day), self.worktree(day), self.cfg.base_branch
        result, cs = "error", []
        try:
            await asyncio.to_thread(self._prune)
            await asyncio.to_thread(gitops.prepare_worktree, self.repo, wt, branch, base)
            deadline = time.monotonic() + self.cfg.max_minutes * 60
            old_lock = await asyncio.to_thread(gitops.show_base_lock, self.repo, base)
            log_parts: list[str] = []
            lock_r = await self._step(self.cfg.lock_command, wt, deadline)
            log_parts.append(f"$ {' '.join(self.cfg.lock_command)}\n{lock_r.out}{lock_r.err}")
            if not lock_r.ok:
                await self._say(
                    f"Update check failed at `uv lock --upgrade`: {(lock_r.err or lock_r.out)[-200:]}"
                )
                return "error"
            cs = lockdiff.changes(old_lock, (wt / gitops.LOCK_FILE).read_text(encoding="utf-8"))
            if not cs:
                result = "none"
                await asyncio.to_thread(gitops.delete_branch, self.repo, branch, wt)
                return result
            ok, failed = True, []
            for cmd in (self.cfg.sync_command, self.cfg.test_command, self.cfg.lint_command):
                r = await self._step(cmd, wt, deadline)
                text = r.out + r.err
                log_parts.append(f"$ {' '.join(cmd)}\n{text[-4000:]}")
                if not r.ok:
                    ok = False
                    failed += lockdiff.failed_tests(text) or [
                        f"`{' '.join(cmd)}` failed: {text.strip()[-120:]}"
                    ]
                    if cmd is self.cfg.sync_command:
                        break
            if self.cfg.gradle_command:
                gr = await self._step(self.cfg.gradle_command, wt / "android", deadline)
                log_parts.append(
                    f"$ {' '.join(self.cfg.gradle_command)} (report only)\n{(gr.out + gr.err)[-3000:]}"
                )
            result = "green" if ok else "red"
            if ok:
                await asyncio.to_thread(gitops.commit_lock, wt, f"Update dependencies ({len(cs)} packages)")
            details = redact("\n\n".join(log_parts) + "\n\nPackages:\n" + "\n".join(c.line() for c in cs))[
                :30000
            ]
            self._save(pending={"branch": branch, "details": details, "green": ok})
            if not (security and ok and await self._security_ask(branch, security)):
                await self._post_card(branch, cs, ok, failed)
            return result
        except (GitError, OSError) as e:
            log.exception("update canary failed")
            await self._say(f"Update check failed: {str(e)[:200]}")
            return "error"
        finally:
            self._save(
                last={"at": self._now().isoformat(timespec="seconds"), "result": result, "packages": len(cs)}
            )
            self.lock.release()

    def card(self, branch: str, cs: list[lockdiff.Change], ok: bool, failed: list[str]) -> Card:
        sections = [CardSection("Packages", [f"- {c.line()}" for c in cs[:MAX_LIST]] + (
            [f"- ... and {len(cs) - MAX_LIST} more"] if len(cs) > MAX_LIST else []))]  # fmt: skip
        buttons = [CardButton("Show details", "details")]
        if ok:
            buttons = [CardButton("Apply", "apply"), CardButton("Skip", "skip"), *buttons]
        else:
            sections.insert(0, CardSection("Failed", [f"- {f}" for f in failed]))
            buttons = [CardButton("Skip", "skip"), *buttons]
        return Card(
            title=lockdiff.headline(cs, ok),
            subtitle=branch,
            accent="success" if ok else "warning",
            kind="report",
            header="UPDATES",
            chip="tests green" if ok else "tests FAILING",
            stats=[CardStat("packages", str(len(cs)))],
            sections=sections,
            buttons=buttons,
            footer="Tested in a separate worktree. Nothing is applied or pushed until you press Apply.",
        )

    async def _post_card(self, branch: str, cs: list[lockdiff.Change], ok: bool, failed: list[str]) -> None:
        card = self.card(branch, cs, ok, failed)
        choices: dict[str, tuple[str, dict[str, Any]]] = {
            "skip": ("update_canary.skip", {"branch": branch}),
            "details": ("update_canary.details", {"branch": branch}),
        }
        if ok:
            choices = {"apply": ("update_canary.apply", {"branch": branch}), **choices}
        await self.post(card.title, durable_choices(choices), card)

    async def _say(self, text: str) -> str:
        """Post a plain line to chat; paths below the home folder and secrets in test or git output are
        masked first. Returns what was posted."""
        text = hide_personal(text)
        await self.post(text, None, Card(title=text, kind="quiet"))
        return text

    # -- buttons ---------------------------------------------------------------------------------
    def _wt_of(self, branch: str) -> Path:
        return self.worktree(branch.removeprefix(gitops.PREFIX))

    async def apply(self, branch: str) -> str:
        pending = self._state.get("pending") or {}
        if (
            not pending.get("green")
            or pending.get("branch") != branch
            or branch not in gitops.branches(self.repo)
        ):
            return await self._reply("Nothing to apply (the update was skipped or is gone).")
        try:
            how = await asyncio.to_thread(gitops.merge_clean, self.repo, branch, self.cfg.base_branch)
            await asyncio.to_thread(gitops.delete_branch, self.repo, branch, self._wt_of(branch))
        except GitError as e:
            return await self._reply(f"Not applied: {e}")
        self._save(pending={})
        text = f"Applied {branch} into {self.cfg.base_branch} ({how}). Nothing pushed. A restart is needed."
        if self.restart is None:
            return await self._reply(text + " Restart the instance when it suits you.")
        restart = self.restart

        async def restart_now() -> None:
            await self._say(await asyncio.to_thread(restart))

        await self.post(text, {"restart": restart_now}, Card(
            title="Dependencies updated", subtitle=text, kind="action",
            buttons=[CardButton("Restart now", "restart")]))  # fmt: skip
        return text

    async def skip(self, branch: str) -> str:
        with contextlib.suppress(GitError):
            await asyncio.to_thread(gitops.delete_branch, self.repo, branch, self._wt_of(branch))
        self._save(pending={})
        return await self._reply(f"Skipped {branch}; worktree removed.")

    async def details(self, branch: str) -> str:
        pending = self._state.get("pending") or {}
        text = str(pending.get("details") or "No details kept for this run.")
        await self._say(text[-6000:])
        return text

    async def _reply(self, text: str) -> str:
        return await self._say(text)

    def _register_actions(self) -> None:
        def reg(name: str, fn: Callable[[str], Awaitable[str]]) -> None:
            async def handler(p: dict[str, Any]) -> None:
                await fn(str(p.get("branch") or ""))

            register_action(f"update_canary.{name}", handler)

        reg("apply", self.apply)
        reg("skip", self.skip)
        reg("details", self.details)

    def _prune(self) -> None:
        """Worktrees and `deps/<date>` branches older than `keep_days` go."""
        for b in gitops.stale_branches(self.repo, self._now().date(), self.cfg.keep_days):
            with contextlib.suppress(GitError):
                gitops.delete_branch(self.repo, b, self._wt_of(b))

    # -- chat ------------------------------------------------------------------------------------
    def status_text(self) -> str:
        last = self.last
        if not last:
            return f"Update canary: no check yet (runs {self.cfg.day} {self.cfg.time})."
        at, res, n = str(last.get("at", "?"))[:16], last.get("result"), last.get("packages", 0)
        return f"Update canary: last check {at} · {res} · {n} package(s)"

    async def command(self, msg: Any, args: str) -> str:
        arg = args.strip().lower()
        if arg == "now":
            if self._task is not None and not self._task.done():
                return "A check is already running."
            self._task = asyncio.create_task(self.check())
            return "Update check started. The card follows when it is done."
        return self.status_text()
