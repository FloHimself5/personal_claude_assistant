"""Debugger flow: investigate (bundle + diagnose) → Prepare fix (worktree) → Apply (merge, restart)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import bootguard
from ..core.interfaces import ActionCallback, Card, CardSection, OutgoingMessage
from ..delegation.manager import DelegationError
from ..delegation.registry import AgentSpec, ModeLimit
from ..delegation.report import Report
from ..delegation.store import ACTIVE, Job
from ..diagnostics.redact import hide_home, redact
from . import git
from .git import GitError

if TYPE_CHECKING:
    from ..config import DebuggerConfig
    from ..delegation.bridge import ChatBridge
    from ..delegation.manager import JobManager

log = logging.getLogger(__name__)

DIAGNOSIS_MODES = ("diagnose", "deep")
TEST_CMD = ["uv", "run", "pytest", "-q"]
SECTION_NAMES = ("cause", "evidence", "fix", "risk")

DIAGNOSE_TASK = (
    "Mode {mode}: diagnose a problem of the personal assistant (this repo). Follow docs/debugger.md "
    "(diagnose). Read-only: change no files. Masked debug bundle: {bundle} (start there).{extra}"
)
FIX_TASK = (
    "Mode fix: fix the problem diagnosed below. This folder is a git worktree of the assistant repo "
    "(branch {branch}); edit only here. Follow docs/debugger.md (fix): smallest change that removes the "
    "cause plus a regression test; run `uv run pytest -q` and `uv run ruff check . --fix` / "
    "`uv run ruff format .`. Do NOT commit (Jarvis commits after re-running the tests). "
    "Debug bundle: {bundle}.\n\nDiagnosis (task {diag}):\n{report}"
)


def confidence_of(report: Report, text: str = "") -> tuple[str, bool]:
    """(confidence low|medium|high, needs_opus) from the REPORT counts, else from the text."""
    counts = {k.lower(): v.strip().lower() for k, v in report.counts.items()}
    conf = counts.get("confidence", "")
    opus = counts.get("needs_opus", "")
    if not conf and (m := re.search(r"confidence\W{0,3}\s*(low|medium|high)", text, re.I)):
        conf = m.group(1).lower()
    if not opus and (m := re.search(r"needs_opus\W{0,3}\s*(yes|no|true|false)", text, re.I)):
        opus = m.group(1).lower()
    conf = conf if conf in ("low", "medium", "high") else "low"
    return conf, opus in ("yes", "true", "1")


def diagnosis_sections(details: str) -> list[CardSection]:
    """Cause / Evidence / Fix / Risk from the text before the REPORT block (``## Cause`` or ``Cause:``)."""
    found: dict[str, list[str]] = {}
    current: str | None = None
    for line in details.splitlines():
        m = re.match(r"^\s*(?:#+\s*|\*\*)?(cause|evidence|fix|risk)\b\**\s*:?\**\s*(.*)$", line, re.I)
        if m:
            current = m.group(1).lower()
            found.setdefault(current, [])
            if m.group(2).strip():
                found[current].append(m.group(2).strip())
            continue
        if re.match(r"^\s*#+\s", line):
            current = None
        elif current and line.strip():
            found[current].append(line.strip())
    return [CardSection(n.capitalize(), found[n][:8]) for n in SECTION_NAMES if found.get(n)]


BUNDLE_DIR = ".debug"


def place_bundle(bundle: Path, worktree: Path) -> str:
    """Copy the bundle to <worktree>/.debug/bundle.md (self-ignoring dir); returns the relative path."""
    dest_dir = worktree / BUNDLE_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    (dest_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    shutil.copy2(bundle, dest_dir / "bundle.md")
    return f"{BUNDLE_DIR}/bundle.md"


def commit_message(headline: str, fix_id: str) -> str:
    first = (headline or "").strip().splitlines()[0] if (headline or "").strip() else "debugger fix"
    head = " ".join(first.split())[:72].rstrip(".")
    return f"fix: {head} (debugger {fix_id})"


def restart_command(label: str, platform: str = sys.platform) -> list[str]:
    """Service-manager command that restarts us: launchd on macOS, the systemd user unit on Linux."""
    if platform == "darwin":
        return ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"]
    if platform.startswith("linux"):
        from ..instances.home import unit_for_label

        return ["systemctl", "--user", "restart", unit_for_label(label)]
    raise RuntimeError("no service manager on this OS: restart the assistant by hand")


WINDOWS_RESTART = (
    "import sys; "
    "from personal_claude_assistant.instances.taskscheduler import TaskSchedulerService; "
    "sys.exit(1 if TaskSchedulerService(name=sys.argv[1] or None).restart() else 0)"
)
"""Helper process on Windows: end the task (which is us), wait until it stopped, run it again."""


def windows_restart_args(label: str) -> list[str]:
    """The detached helper that restarts our Task Scheduler task (``label``: launchd label or task name)."""
    from ..instances.home import instance_for_label

    try:
        name = instance_for_label(label)
    except ValueError as e:
        raise RuntimeError(f"{e}: restart the assistant by hand") from None
    return [sys.executable, "-c", WINDOWS_RESTART, name or ""]


async def launchd_restart(
    label: str, platform: str = sys.platform, popen: Callable[..., Any] = subprocess.Popen
) -> None:
    """Restart our service (this process is killed when it is the service). Windows has no restart
    command: ending the task ends us, so a helper outside the task's job does it (tested with fakes, not
    yet run on Windows)."""
    if platform == "win32":
        from ..instances.ops import detach_kwargs

        try:
            popen(
                windows_restart_args(label),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **detach_kwargs(platform),
            )
        except OSError as e:
            raise RuntimeError(f"restart helper failed to start ({e})") from e
        return
    cmd = restart_command(label, platform)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(f"{cmd[0]} restart failed: {err.decode(errors='replace').strip()[:200]}")


# --- applied-fix guard (survives the restart) --------------------------------------------------


@dataclass
class Applied:
    id: str
    prev_head: str
    merge_head: str
    channel: str
    chat_id: str
    boots: int = 0
    """Starts counted by bootguard (before the app is imported)."""
    max_boots: int = 3
    state: str = "pending"
    """pending → (healthy: flag removed) | rolled_back | rollback_failed."""
    reason: str = ""


class ApplyGuard:
    """The applied-fix flag (a JSON file read by `bootguard` before the app starts); after a restart
    the app confirms readiness or reverts the merge."""

    def __init__(
        self,
        repo: Path,
        restart: Callable[[], Awaitable[None]] | None,
        max_boots: int = 3,
        ready_timeout: float = 180,
        flag: Path | None = None,
    ) -> None:
        self.repo = repo
        self.flag = flag or bootguard.flag_path(repo)  # the app passes <data_dir>/<FLAG_NAME>
        self.restart = restart
        self.max_boots = max_boots
        self.ready_timeout = ready_timeout

    def load(self) -> Applied | None:
        data = bootguard.load(self.flag)
        if data is None:
            return None
        try:
            return Applied(**{k: v for k, v in data.items() if k in Applied.__dataclass_fields__})
        except TypeError:
            bootguard.clear(self.flag)
            return None

    def save(self, a: Applied) -> None:
        bootguard.save(self.flag, {**asdict(a), "repo": str(self.repo)})

    def clear(self) -> None:
        bootguard.clear(self.flag)

    async def rollback(self, reason: str) -> None:
        """Revert the applied merge (`git revert -m 1`), remember the outcome, restart."""
        a = self.load()
        if a is None:
            return
        ok, err = await asyncio.to_thread(bootguard.revert, self.repo, a.merge_head)
        a.state, a.reason = ("rolled_back", reason) if ok else ("rollback_failed", f"{reason}; {err}")
        self.save(a)
        log.warning("applied fix %s: %s (%s)", a.id, a.state, a.reason)
        if a.state == "rolled_back" and self.restart is not None:
            await self.restart()

    async def after_start(
        self, ready: Callable[[], Awaitable[Any]], send: Callable[[str, str, str], Awaitable[Any]]
    ) -> str | None:
        """Once channels started: mark a pending fix healthy (ready in time) or roll it back; report
        earlier rollbacks. `send(channel, chat_id, text)`. Returns the outcome (for logs/tests)."""
        a = self.load()
        if a is None:
            return None
        if a.state in ("rolled_back", "rollback_failed"):
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ready(), self.ready_timeout)
            self.clear()
            if a.state == "rolled_back":
                await send(a.channel, a.chat_id, f"Fix {a.id} rolled back ❌ ({a.reason})")
                return "reported_rollback"
            await send(a.channel, a.chat_id, f"⚠️ Fix {a.id}: {a.reason}. Please check the repo by hand.")
            return "reported_failure"
        try:
            await asyncio.wait_for(ready(), self.ready_timeout)
        except Exception:
            await self.rollback(f"chat not connected within {self.ready_timeout:.0f}s")
            return "rollback"
        self.clear()  # healthy
        await send(a.channel, a.chat_id, f"Fix {a.id} applied ✅")
        return "ok"


# --- the service ----------------------------------------------------------------------------


@dataclass
class Fix:
    id: str
    worktree: Path
    branch: str
    channel: str
    chat_id: str
    bundle: str = ""
    headline: str = ""
    committed: bool = False
    done: bool = False
    job_id: str | None = None


@dataclass
class _Clicks:
    seen: set[str] = field(default_factory=set)

    def first(self, key: str) -> bool:
        if key in self.seen:
            return False
        self.seen.add(key)
        return True


class DebuggerService:
    def __init__(
        self,
        cfg: DebuggerConfig,
        manager: JobManager,
        bridge: ChatBridge,
        guard: ApplyGuard,
        repo: Path,
        bundle_writer: Callable[..., Path],
        patch_dir: Path,
        test_cmd: list[str] | None = None,
    ) -> None:
        self.cfg = cfg
        self.agent = cfg.agent
        self.manager = manager
        self.bridge = bridge
        self.guard = guard
        self.repo = repo
        self.bundle_writer = bundle_writer
        self.patch_dir = patch_dir
        self.test_cmd = list(test_cmd or TEST_CMD)
        self.fixes: dict[str, Fix] = {}
        self._bundles: dict[str, Path] = {}
        """diagnosis job id -> the bundle file it was given (copied into each worktree)."""
        self._clicks = _Clicks()
        self.silent: set[str] = set()
        """Job/fix ids run unattended by the nightly check: no per-job cards (it posts one summary)."""
        self._finished: set[str] = set()
        self.hints: Any = None
        """Optional `DebuggerHints` (admin instance): unused hints join the next diagnosis task as data."""
        bridge.finish_hooks.append(self.on_finished)
        apply_mode_limits(self.spec, cfg.budgets, cfg.max_turns)

    @property
    def spec(self) -> AgentSpec:
        return self.manager.registry[self.agent]

    def busy(self) -> Job | None:
        return next((j for j in self.manager.store.list(active_only=True) if j.agent == self.agent), None)

    async def say(self, channel: str, chat_id: str, text: str) -> None:
        ch = self.bridge.channels.get(channel)
        if ch is not None:
            await ch.send(OutgoingMessage(chat_id=chat_id, text=text))

    # ---- diagnose ------------------------------------------------------------------------

    async def investigate(
        self,
        channel: str,
        chat_id: str,
        error_id: int | None = None,
        job_id: str | None = None,
        description: str = "",
    ) -> str:
        """Fresh focused bundle + diagnose job in a detached worktree. Returns a short status line."""
        job, text = await self.start_investigation(channel, chat_id, error_id, job_id, description)
        return text

    async def start_investigation(
        self,
        channel: str,
        chat_id: str,
        error_id: int | None = None,
        job_id: str | None = None,
        description: str = "",
        silent: bool = False,
    ) -> tuple[Job | None, str]:
        """Like `investigate`, but returns the started job too (None + reason when it could not start)."""
        if (running := self.busy()) is not None:
            return None, f"The debugger is already working on task {running.id}; one at a time."
        try:
            path = await asyncio.to_thread(
                self.bundle_writer, error_id=error_id, job_id=job_id, description=description
            )
        except Exception as e:
            log.exception("could not write the debug bundle")
            return None, hide_home(redact(f"Could not write the debug bundle: {e}"))
        focus = []
        if error_id is not None:
            focus.append(f"error #{error_id}")
        if job_id:
            focus.append(f"task {job_id}")
        extra = f" Focus: {', '.join(focus)} (see the bundle's Focus section)." if focus else ""
        if description.strip():
            extra += f"\nUser's description: {description.strip()[:1000]}"
        if self.hints is not None:
            from .hints import hints_block

            extra += await asyncio.to_thread(lambda: hints_block(self.hints.take(job_id)))
        try:
            job = await self._start_diagnosis("diagnose", Path(path), extra, channel, chat_id)
        except (DelegationError, GitError, OSError) as e:
            return None, f"Could not start the debugger: {e}"
        if silent:
            self.silent.add(job.id)
        else:
            await self.bridge.on_started(job)
        return job, f"Investigating (task {job.id})."

    async def _start_diagnosis(self, mode: str, bundle: Path, extra: str, channel: str, chat_id: str) -> Job:
        """Detached worktree of HEAD (no private files) with the bundle in .debug/, then the job in it."""
        wt = self.cfg.worktrees_dir.expanduser() / f"diag-{secrets.token_hex(4)}"
        await asyncio.to_thread(git.add_detached_worktree, self.repo, wt)
        try:
            rel = place_bundle(bundle, wt)
            job = await self.manager.start(
                self.agent,
                DIAGNOSE_TASK.format(mode=mode, bundle=rel, extra=extra),
                channel,
                chat_id,
                mode=mode,
                workdir=str(wt),
            )
        except BaseException:
            await asyncio.to_thread(git.remove_worktree, self.repo, wt, None)
            raise
        self._bundles[job.id] = bundle
        return job

    async def investigate_error(self, channel: str, chat_id: str, error_id: int) -> None:
        """The error note's Investigate button."""
        if not self._clicks.first(f"err:{error_id}"):
            return
        reply = await self.investigate(channel, chat_id, error_id=error_id)
        if not reply.startswith("Investigating"):
            self._clicks.seen.discard(f"err:{error_id}")
        await self.say(channel, chat_id, f"🔎 error #{error_id}: {reply}")

    async def on_finished(self, job: Job) -> None:
        if job.agent != self.agent:
            return
        try:
            if job.mode == "fix":
                await self._fix_finished(job)
            elif job.mode in DIAGNOSIS_MODES:
                await self._drop_diag_worktree(job)
                if job.status == "done" and job.id not in self.silent:
                    await self._post_diagnosis(job)
        finally:
            self._finished.add(job.id)

    async def wait_finished(self, job_id: str, poll: float = 2.0, timeout: float = 3600.0) -> Job | None:
        """Until the job's finish handling is done (diagnosis worktree dropped, fix tested/committed)."""
        waited = 0.0
        while job_id not in self._finished and waited < timeout:
            await asyncio.sleep(poll)
            waited += poll
        return self.manager.store.get(job_id)

    async def _no_post(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def _drop_diag_worktree(self, job: Job) -> None:
        """A diagnosis worktree is removed when its job ends (a fix gets its own worktree from HEAD)."""
        if job.workdir and Path(job.workdir).name.startswith("diag-"):
            try:
                await asyncio.to_thread(git.remove_worktree, self.repo, Path(job.workdir), None)
            except Exception:
                log.exception("could not remove diagnosis worktree of task %s", job.id)

    async def _post_diagnosis(self, job: Job) -> None:
        report = self.bridge.report_of(job)
        conf, opus = confidence_of(report, job.report or "")
        actions: dict[str, ActionCallback] = {}
        if report.status != "failed":
            actions["Prepare fix"] = lambda: self.prepare_fix(job.id)
        if job.mode != "deep" and (conf == "low" or opus):
            actions["Retry with Opus"] = lambda: self.retry_deep(job.id)
        actions["Dismiss"] = lambda: self._dismiss(job.id)
        card = Card(
            title=f"🔎 {report.headline or 'Diagnosis'}",
            subtitle=f"confidence {conf}" + (" · Opus suggested" if opus else ""),
            accent="attention" if conf == "low" else "default",
            sections=diagnosis_sections(report.details),
            footer=f"{self.agent} · {job.id} · {job.mode}",
        )
        await self.bridge.post(job, f"diagnosis · confidence {conf}", "result", actions=actions, card=card)

    async def _dismiss(self, diag_id: str) -> None:
        if not self._clicks.first(f"diag:{diag_id}"):
            return
        self._bundles.pop(diag_id, None)
        job = self.manager.store.get(diag_id)
        if job is not None:
            await self.bridge.post(job, "dismissed.")

    async def retry_deep(self, diag_id: str) -> None:
        job = self.manager.store.get(diag_id)
        if job is None or not self._clicks.first(f"diag:{diag_id}"):
            return
        if (running := self.busy()) is not None:
            self._clicks.seen.discard(f"diag:{diag_id}")
            await self.bridge.post(job, f"debugger busy with task {running.id}; try again later.")
            return
        bundle = self._bundles.get(diag_id)
        extra = f"\nA first diagnosis (task {diag_id}) was unsure; check it critically:\n{job.report or ''}"
        try:
            if bundle is None:
                raise DelegationError("the bundle of this diagnosis is gone")
            new = await self._start_diagnosis(
                "deep", bundle, extra[:6000], job.origin_channel, job.origin_chat_id
            )
        except (DelegationError, GitError, OSError) as e:
            self._clicks.seen.discard(f"diag:{diag_id}")
            await self.bridge.post(job, f"could not start: {e}")
            return
        await self.bridge.on_started(new)

    # ---- fix -----------------------------------------------------------------------------

    def _worktree(self, fix_id: str) -> Path:
        return self.cfg.worktrees_dir.expanduser() / f"fix-{fix_id}"

    async def prepare_fix(self, diag_id: str) -> str:
        """Worktree `fix/<id>` from HEAD outside the repo, then a fix job running in it."""
        job = self.manager.store.get(diag_id)
        if job is None:
            return "Unknown diagnosis."
        if not self._clicks.first(f"diag:{diag_id}"):
            return "Already handled."

        async def refuse(text: str) -> str:
            self._clicks.seen.discard(f"diag:{diag_id}")
            await self.bridge.post(job, text)
            return text

        if (running := self.busy()) is not None:
            return await refuse(f"debugger busy with task {running.id}; try again later.")
        fix = Fix(
            id=diag_id,
            worktree=self._worktree(diag_id),
            branch=f"fix/{diag_id}",
            channel=job.origin_channel,
            chat_id=job.origin_chat_id,
            headline=self.bridge.report_of(job).headline,
        )
        try:
            await asyncio.to_thread(git.add_worktree, self.repo, fix.worktree, fix.branch)
        except GitError as e:
            return await refuse(f"could not create the worktree: {e}")
        bundle = self._bundles.get(diag_id)
        if bundle is not None and bundle.is_file():
            try:
                fix.bundle = place_bundle(bundle, fix.worktree)
            except OSError:
                log.exception("could not copy the bundle into the worktree")
        try:
            new = await self.manager.start(
                self.agent,
                FIX_TASK.format(
                    branch=fix.branch,
                    bundle=fix.bundle or "(none)",
                    diag=diag_id,
                    report=(job.report or job.summary or "")[:8000],
                ),
                job.origin_channel,
                job.origin_chat_id,
                mode="fix",
                workdir=str(fix.worktree),
            )
        except DelegationError as e:
            await asyncio.to_thread(git.remove_worktree, self.repo, fix.worktree, fix.branch)
            return await refuse(f"could not start: {e}")
        fix.job_id = new.id
        self.fixes[fix.id] = fix
        await self.bridge.on_started(new)
        return f"Fix task {new.id} started in {fix.worktree.name}."

    def fix_for_job(self, job: Job) -> Fix | None:
        fix = next((f for f in self.fixes.values() if f.job_id == job.id), None)
        if fix is None and job.workdir:
            name = Path(job.workdir).name
            if name.startswith("fix-"):
                fid = name[4:]
                fix = self.fixes[fid] = Fix(
                    fid,
                    Path(job.workdir),
                    f"fix/{fid}",
                    job.origin_channel,
                    job.origin_chat_id,
                    job_id=job.id,
                )
        return fix

    async def _fix_finished(self, job: Job) -> None:
        fix = self.fix_for_job(job)
        if fix is None:
            return
        post = self._no_post if fix.id in self.silent else self.bridge.post
        if job.status != "done":
            await self._cleanup(fix)
            await post(job, f"fix {job.status}; worktree removed.")
            return
        try:
            changed = await asyncio.to_thread(git.has_changes, fix.worktree)
        except GitError as e:
            changed = False
            log.warning("fix %s: git status failed: %s", fix.id, e)
        if not changed:
            await self._cleanup(fix)
            await post(job, "the fix task changed nothing; worktree removed.")
            return
        tests = await asyncio.to_thread(git.run, self.test_cmd, fix.worktree, self.cfg.test_timeout_s)
        if not tests.ok:
            # goes to chat: no secrets, no home folder name (pytest prints absolute paths)
            tail = hide_home(redact("\n".join((tests.out + tests.err).strip().splitlines()[-15:])))
            await post(
                job,
                f"❌ tests fail in the worktree; nothing committed.\n```\n{tail[-1500:]}\n```",
                "result",
                actions={"Discard": lambda: self.discard(fix.id)},
            )
            return
        report = self.bridge.report_of(job)
        fix.headline = report.headline or fix.headline
        try:
            await asyncio.to_thread(git.commit_all, fix.worktree, commit_message(fix.headline, fix.id))
            stat = await asyncio.to_thread(git.diff_stat, fix.worktree)
            text = await asyncio.to_thread(git.patch, fix.worktree)
        except GitError as e:
            await post(
                job, f"could not commit: {e}", "result", actions={"Discard": lambda: self.discard(fix.id)}
            )
            return
        fix.committed = True
        self.patch_dir.mkdir(parents=True, exist_ok=True)
        patch = self.patch_dir / f"fix-{fix.id}.patch"
        patch.write_text(text, encoding="utf-8")
        card = Card(
            title=f"🛠 Fix ready: {fix.headline or fix.id}",
            subtitle=f"branch {fix.branch} · tests pass · not merged yet",
            accent="ok",
            sections=[CardSection("Changes", ["```", *stat.splitlines()[-12:], "```"])],
            footer=f"{self.agent} · {job.id} · fix {fix.id}",
        )
        await post(
            job,
            f"fix ready ({fix.branch})\n{stat}",
            "result",
            actions={"Apply": lambda: self.apply(fix.id), "Discard": lambda: self.discard(fix.id)},
            card=card,
            files=[patch],
        )

    async def _cleanup(self, fix: Fix) -> None:
        fix.done = True
        try:
            await asyncio.to_thread(git.remove_worktree, self.repo, fix.worktree, fix.branch)
        except Exception:
            log.exception("could not remove worktree of fix %s", fix.id)
        self.fixes.pop(fix.id, None)

    async def discard(self, fix_id: str) -> str:
        fix = self.fixes.get(fix_id)
        if fix is None or not self._clicks.first(f"fix:{fix_id}"):
            return "Unknown or already handled fix."
        await self._cleanup(fix)
        await self.say(fix.channel, fix.chat_id, f"🗑 fix {fix_id} discarded (worktree and branch removed).")
        return "Discarded."

    async def apply(self, fix_id: str) -> str:
        """Merge the fix branch, remember it, restart. Refuses with local changes or running jobs."""
        fix = self.fixes.get(fix_id)
        if fix is None or not fix.committed:
            return "Unknown or uncommitted fix."
        if not self._clicks.first(f"fix:{fix_id}"):
            return "Already handled."

        async def refuse(text: str) -> str:
            self._clicks.seen.discard(f"fix:{fix_id}")
            await self.say(fix.channel, fix.chat_id, f"⛔ fix {fix_id} not applied: {text}")
            return text

        active = [j for j in self.manager.store.list(active_only=True) if j.status in ACTIVE]
        if active:
            return await refuse(f"{len(active)} task(s) still running ({', '.join(j.id for j in active)}).")
        try:
            if await asyncio.to_thread(git.is_dirty, self.repo):
                return await refuse("the repo has uncommitted changes.")
            prev = await asyncio.to_thread(git.head, self.repo)
            merged = await asyncio.to_thread(
                git.merge, self.repo, fix.branch, f"Merge {fix.branch} (debugger {fix_id})"
            )
        except GitError as e:
            return await refuse(f"git: {e}")
        self.guard.save(
            Applied(fix_id, prev, merged, fix.channel, fix.chat_id, max_boots=self.guard.max_boots)
        )
        await self._cleanup(fix)
        await self.say(fix.channel, fix.chat_id, f"🔀 fix {fix_id} merged ({merged[:8]}); restarting…")
        if self.guard.restart is None:
            await self.say(fix.channel, fix.chat_id, "No service restart configured; restart by hand.")
            return "Merged."
        try:
            await self.guard.restart()
        except Exception as e:
            log.exception("restart after fix %s failed", fix_id)
            await self.say(fix.channel, fix.chat_id, f"Restart failed ({e}); restart by hand.")
        return "Merged."


def apply_mode_limits(spec: AgentSpec, budgets: dict[str, float], turns: dict[str, int]) -> None:
    """Config budgets / max_turns per mode become the agent's mode limits (config wins)."""
    for mode in set(budgets) | set(turns):
        cur = spec.mode_limits.get(mode) or ModeLimit()
        spec.mode_limits[mode] = ModeLimit(
            max_budget_usd=budgets.get(mode, cur.max_budget_usd),
            max_turns=turns.get(mode, cur.max_turns),
        )
