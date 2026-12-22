"""The night shift state machine: start/stop triggers, session loop, usage-limit waits, morning report."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card, CardButton, CardSection, CardStat, IncomingMessage
from ..core.notice import t
from ..core.quiet import QuietHours, parse_hhmm
from ..core.usage_gate import usage_gate
from ..debugger.git import GitError
from ..diagnostics.logsetup import open_private
from ..diagnostics.redact import hide_personal, redact
from . import gitops
from .cli import CliResult, CliRunner, cli_args, is_max_turns, parse_limit, result_text

if TYPE_CHECKING:
    from ..config import NightShiftConfig

log = logging.getLogger("assistant")

LOCK_NAME = "nightshift.lock"
FOCI = ("portability", "privacy", "efficiency")
LIMIT_MARGIN = timedelta(minutes=2)
_GOOD_NIGHT = re.compile(r"^\s*(?:good\s*night|gute\s+nacht|nacht[e]?|gn8?)\b", re.I)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ASK_ID = "nightshift:ask"
STATUS_COMMITS = 8
PROMPT_FILE = Path(__file__).with_name("prompt.md")

Post = Callable[[str, dict[str, Callable[[], Awaitable[None]]] | None, Card], Awaitable[None]]


def lock_path(data_dir: Path) -> Path:
    from ..debugger.nightly import lock_path as _lp

    return _lp(data_dir).with_name(LOCK_NAME)


class NightShift:
    def __init__(
        self,
        cfg: NightShiftConfig,
        repo: Path,
        data_dir: Path,
        log_dir: Path,
        post: Post,
        *,
        runner: CliRunner,
        lock: Any,
        slots: Any = None,
        now_fn: Callable[[], datetime] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        diff_url: str = "",
        post_ask: Post | None = None,
        lang: str | None = None,
    ) -> None:
        self.cfg, self.repo, self.log_dir = cfg, repo, log_dir
        self.post, self.runner, self.lock, self.slots, self.diff_url = post, runner, lock, slots, diff_url
        self.post_ask, self.lang = post_ask or post, lang
        self._state_file = data_dir / "nightshift.json"
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self._sleep = sleep or self._real_sleep
        self.window = QuietHours(cfg.start, cfg.end)
        self.morning = QuietHours(cfg.wake_from, cfg.end)
        self.state = "idle"  # idle | starting | running | waiting_limit | paused | finishing
        self.detail = ""
        self.limit_until: datetime | None = None
        self.sessions = 0
        self.key = ""
        self._go = False
        self._stop_req = asyncio.Event()
        self._session_stop: asyncio.Event | None = None
        self._yield = False
        self._shutdown = False
        self._resume_limit: datetime | None = None
        self._register_actions()
        self._paused_until: datetime | None = None
        self._task: asyncio.Task[None] | None = None
        self._saved: dict[str, str] = self._load()
        self.fold_card: Callable[[], bool] | None = None
        """Set by the routines when the morning briefing brings the night's result ("While you slept"):
        returning True keeps the shift's own morning card back (a failing test run still posts it)."""

    # -- persistence / helpers -----------------------------------------------------------------
    def _load(self) -> dict[str, str]:
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            return {k: str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **kv: str) -> None:
        self._saved.update(kv)
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(json.dumps(self._saved), encoding="utf-8")
        except OSError:
            log.exception("nightshift: cannot save state")

    async def _real_sleep(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stop_req.wait(), seconds)

    def night_key(self, now: datetime) -> str:
        """Date label of the night `now` belongs to (a night spans midnight; it ends at `end`)."""
        d = now.date() if now.time() >= parse_hhmm(self.cfg.end) else now.date() - timedelta(days=1)
        return d.isoformat()

    def stop_time(self, now: datetime) -> datetime:
        end = parse_hhmm(self.cfg.end)
        t = now.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)

    @property
    def active(self) -> bool:
        """A night is in progress (running, paused or waiting for a usage-limit reset)."""
        return self.running

    def _resume_state(self, key: str) -> dict[str, Any]:
        """Persisted progress of tonight's unfinished night (empty when there is none)."""
        try:
            data = json.loads(self._saved.get("resume", ""))
        except ValueError:
            return {}
        return data if isinstance(data, dict) and data.get("key") == key else {}

    def _save_resume(self, key: str) -> None:
        until = self.limit_until.isoformat() if self.limit_until else ""
        self._save(resume=json.dumps({"key": key, "sessions": self.sessions, "limit_until": until}))

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _note(self, text: str) -> None:
        line = redact(f"{self._now().isoformat(timespec='seconds')} {text}")
        log.info("nightshift: %s", line)
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with open_private(self.log_dir / f"nightshift-{self.key or 'idle'}.log") as f:
                f.write(line + "\n")
        except OSError:
            pass

    # -- triggers --------------------------------------------------------------------------------
    async def tick(self) -> None:
        now = self._now()
        if self.cfg.mode == "ask":
            await self._ask_tick(now)
        if self.running:
            return
        if not (self._go or self.window.active(now)):
            return
        key = self.night_key(now)
        if not self._go and not self._auto_ok(key):
            return
        if self._saved.get("done") == key or (self._saved.get("skip") == key and not self._go):
            self._go = False
            return
        self._go = False
        stop_at = self.stop_time(now)
        resume = self._resume_state(key)
        if not resume and now >= stop_at - timedelta(minutes=self.cfg.reserve_morning_minutes):
            return
        self.key = key
        self._stop_req = asyncio.Event()
        self._yield, self._paused_until, self._shutdown = False, None, False
        self.sessions = int(resume.get("sessions", 0) or 0)
        self._resume_limit = None
        if resume.get("limit_until"):
            try:
                self._resume_limit = datetime.fromisoformat(str(resume["limit_until"]))
            except ValueError:
                pass
        self.state = "starting"
        self._task = asyncio.create_task(self._night(key, stop_at))

    def _auto_ok(self, key: str) -> bool:
        """May the shift start by itself tonight? auto: yes; ask: only after a yes tonight; off: never."""
        if self.cfg.mode == "auto":
            return True
        return (
            self.cfg.mode == "ask"
            and self._saved.get("asked") == key
            and self._saved.get("ask_answer") == "yes"
        )

    # -- the weekly question (mode "ask") ------------------------------------------------------------
    def _pending(self) -> bool:
        return bool(self._saved.get("asked")) and not self._saved.get("ask_answer")

    async def _ask_tick(self, now: datetime) -> None:
        s, today = self._saved, now.date().isoformat()
        if self._pending() and (self.window.active(now) or self.running or s.get("asked") != today):
            self._save(ask_answer="expired")  # no answer by the start time: no shift tonight
        if s.get("asked") == today or self.running or self.window.active(now):
            return
        if WEEKDAYS[now.weekday()] not in self.cfg.ask_weekday:
            return
        if now.time() < parse_hhmm(self.cfg.ask_time):
            return
        self._save(asked=today, ask_answer="")  # before posting: a restart never asks twice
        if self.cfg.skip_if_unmerged and await asyncio.to_thread(self._unmerged_branch):
            self._save(ask_answer="skipped")
            await self._say(t(self.lang, "ask_waiting"))
            return
        text = t(self.lang, "ask_title") + " " + self._ask_body()
        card = Card(title=t(self.lang, "ask_title"), subtitle=self._ask_body(), kind="quiet")
        actions = durable_choices(
            {
                t(self.lang, "ask_yes"): ("nightshift.ask", {"answer": "yes"}),
                t(self.lang, "ask_no"): ("nightshift.ask", {"answer": "no"}),
            }
        )
        await self.post_ask(text, actions, card)

    def _unmerged_branch(self) -> bool:
        try:
            found = gitops.branches(self.repo)
            if not found:
                return False
            return not gitops.is_merged(self.repo, found[0], self.cfg.base_branch) and bool(
                gitops.commits(self.repo, self.cfg.base_branch, found[0])
            )
        except GitError:
            return False

    def _ask_body(self) -> str:
        try:
            info = json.loads(self._saved.get("info", ""))
            commits = int(info.get("commits") or 0) if isinstance(info, dict) else 0
        except (ValueError, TypeError):
            commits = 0
        sessions = int(self._saved.get("last_sessions", "0") or 0)
        return t(self.lang, "ask_body", commits=commits, sessions=sessions)

    def inbox_items(self) -> list[dict[str, Any]]:
        if self.cfg.mode != "ask" or not self._pending():
            return []
        return [
            {
                "id": ASK_ID,
                "kind": "nightshift",
                "title": t(self.lang, "ask_title"),
                "body": self._ask_body(),
                "open": "chat",
                "urgency": "normal",
                "answer": {
                    "kind": "approve_deny",
                    "approve_label": t(self.lang, "ask_yes"),
                    "deny_label": t(self.lang, "ask_no"),
                    "options": [],
                },
            }
        ]

    async def answer_ask(self, yes: bool) -> str:
        """Answer the weekly question (chat button or inbox). Returns the label, or "" when none is open."""
        if not self._pending():
            return ""
        self._save(ask_answer="yes" if yes else "no")
        if yes:
            await self.tick()  # after the start time the shift begins at once
        return t(self.lang, "ask_yes" if yes else "ask_no")

    async def inbox_answer(self, item_id: str, answer: dict[str, Any]) -> str | None:
        if item_id != ASK_ID:
            return None
        kind = answer.get("kind")
        if kind not in ("approve", "deny"):
            raise ValueError("answer approve or deny")
        return await self.answer_ask(kind == "approve") or None

    async def on_incoming(self, msg: IncomingMessage) -> None:
        now = self._now()
        if _GOOD_NIGHT.match(msg.text or ""):
            key = self.night_key(now)
            if not self._auto_ok(key):
                return
            if not self.running and key not in (self._saved.get("done"), self._saved.get("skip")):
                self._go = True
            return
        if not self.running:
            return
        if self.morning.active(now):
            self._note("first morning message: stopping")
            self.request_stop()
        elif self.slots is not None and self._session_stop is not None and not self._yield:
            probe = self.slots.try_acquire()  # no free slot left: the owner's turn would have to wait
            if probe is None:
                self._yield = True
                self._session_stop.set()
                self._note("owner's turn needs the run slot: yielding")
            else:
                probe.release()

    def request_stop(self) -> None:
        self._stop_req.set()
        if self._session_stop is not None:
            self._session_stop.set()

    # -- the night -------------------------------------------------------------------------------
    def worktree(self, key: str) -> Path:
        return Path(self.cfg.worktrees_dir).expanduser() / key

    async def _night(self, key: str, stop_at: datetime) -> None:
        keep_open = False
        if not self.lock.acquire():
            self.state, self.detail = "idle", "another night shift holds the lock"
            self._saved["done"] = key
            self._note(self.detail)
            return
        try:
            branch, wt = gitops.branch_for(key), self.worktree(key)
            try:
                await asyncio.to_thread(gitops.prepare_worktree, self.repo, wt, branch, self.cfg.base_branch)
            except GitError as e:
                self.state, self.detail = "idle", f"cannot prepare the worktree: {e}"
                self._note(self.detail)
                await self._say(f"Night shift: {self.detail}")
                return
            verb = f"resumes after {self.sessions} session(s)" if self._saved.get("resume") else "starts"
            self._note(f"night {key} {verb} on {branch}, until {stop_at:%H:%M}")
            await self._sessions(key, wt, stop_at)
            if self._shutdown:  # the service is going down: the next start continues this night
                keep_open = True
                self._save_resume(key)
                self._note("service stopping: night kept open for a resume")
                return
            self.state = "finishing"
            await self._finish(key, branch, wt)
        except asyncio.CancelledError:
            keep_open = True
            self._save_resume(key)
            raise
        except Exception:
            log.exception("nightshift failed")
            self.detail = "crashed (see the log)"
        finally:
            if not keep_open:
                self._saved.pop("resume", None)
                self._saved["done"] = key
                self._save(done=key, last=key, last_sessions=str(self.sessions))
            self.state = "idle"
            self.lock.release()

    async def _sessions(self, key: str, wt: Path, stop_at: datetime) -> None:
        cfg, fails, n = self.cfg, 0, self.sessions
        reserve = timedelta(minutes=cfg.reserve_morning_minutes)
        if (pending := self._resume_limit) is not None and pending > self._now():
            self._resume_limit = None
            self._note(f"resuming: usage limit until {pending:%H:%M}")
            if not await self._wait_limit(pending - LIMIT_MARGIN, stop_at - reserve, key):
                return
        while n < cfg.session_cap and not self._stop_req.is_set():
            now = self._now()
            if now >= stop_at - reserve:
                self._note("no time left for another session")
                break
            if self._paused_until and now < self._paused_until:
                self.state = "paused"
                await self._sleep(cfg.poll_seconds)
                continue
            gate = usage_gate()
            if gate.deferring():  # A32: leave the rest of the 5-hour window to chat
                resets = gate.resets_at()
                self._note("5-hour window nearly used: waiting for the reset")
                reset_at = datetime.fromtimestamp(resets, now.tzinfo) if resets else None
                if not await self._wait_limit(reset_at, stop_at - reserve, key):
                    break
                continue
            slot = None
            if self.slots is not None:
                slot = self.slots.try_acquire()
                if slot is None:
                    self.state, self.detail = "paused", "waiting for a free run slot"
                    await self._sleep(cfg.poll_seconds)
                    continue
            self.state, self.detail = "running", f"session {n + 1}"
            try:
                res = await self._one_session(key, wt, n, stop_at)
            finally:
                if slot is not None:
                    slot.release()
            if self._yield:
                self._yield = False
                self._paused_until = self._now() + timedelta(minutes=cfg.yield_minutes)
                continue
            hit = parse_limit(res, self._now())
            if hit is not None:
                self._note(f"usage limit: {hit.message}")
                if not await self._wait_limit(hit.reset, stop_at - reserve, key):
                    break
                continue
            self.sessions = n = n + 1
            self._save_resume(key)
            if is_max_turns(res):
                self._note(f"session {n} used all {cfg.max_turns} turns: continuing in the next session")
                fails = 0
            elif res.code != 0 and not res.interrupted:
                fails += 1
                self._note(f"session failed (exit {res.code}): {res.stderr.strip()[:200]}")
                if fails >= 3:
                    break
                await self._sleep(300)
            else:
                fails = 0

    async def _wait_limit(self, reset: datetime | None, deadline: datetime, key: str = "") -> bool:
        """Sleep until the limit resets (+2 min; fallback: the retry interval). False = no use waiting."""
        now = self._now()
        until = reset + LIMIT_MARGIN if reset else now + timedelta(minutes=self.cfg.limit_retry_minutes)
        if until >= deadline:
            self._note(f"limit lasts until {until:%H:%M}: too late for another session")
            return False
        self.state, self.limit_until = "waiting_limit", until
        self.detail = f"usage limit, continuing at {until:%H:%M}"
        if key:
            self._save_resume(key)
        while self._now() < until and not self._stop_req.is_set():
            await self._sleep(min(self.cfg.poll_seconds, (until - self._now()).total_seconds()))
        self.limit_until = None
        return not self._stop_req.is_set()

    def build_prompt(self, key: str, n: int, stop_at: datetime) -> str:
        focus = FOCI[(date.fromisoformat(key).toordinal() + n) % len(FOCI)]
        try:
            base = PROMPT_FILE.read_text(encoding="utf-8")
        except OSError:
            base = "Improve the repository in small, tested commits."
        left = max(0, int((stop_at - self._now()).total_seconds() // 60))
        return (
            f"{base}\n\n---\nTonight: {key} (branch {gitops.branch_for(key)}). Session {n + 1}. "
            f"Focus this session: {focus}. About {left} minutes remain. Start by reading "
            f"{gitops.REPORT_FILE} (if present) and `git log {self.cfg.base_branch}..HEAD`."
        )

    async def _one_session(self, key: str, wt: Path, n: int, stop_at: datetime) -> CliResult:
        stop = self._session_stop = asyncio.Event()
        if self._stop_req.is_set():
            stop.set()
        left = (stop_at - self._now()).total_seconds()
        timeout = max(1.0, min(self.cfg.session_timeout_minutes * 60, left))
        try:
            res = await self.runner.run(
                cli_args(self.cfg.model, self.cfg.max_turns),
                wt,
                self.build_prompt(key, n, stop_at),
                stop,
                float(self.cfg.grace_seconds),
                timeout,
            )
        except Exception as e:
            log.exception("nightshift: CLI start failed")
            res = CliResult(127, "", str(e))
        finally:
            self._session_stop = None
        self._note(f"session {n + 1}: exit {res.code}{' (interrupted)' if res.interrupted else ''}")
        with contextlib.suppress(OSError):
            self.log_dir.mkdir(parents=True, exist_ok=True)
            out = redact(result_text(res) + "\n" + res.stderr)[:20000]
            # what the session said about the code and the machine: owner-only, like the other logs
            with open_private(self.log_dir / f"nightshift-{key}-session{n + 1}.txt", mode="w") as f:
                f.write(out)
        return res

    # -- morning ---------------------------------------------------------------------------------
    async def summary(self, key: str, run_tests: bool = True) -> gitops.Summary:
        branch, wt, base = gitops.branch_for(key), self.worktree(key), self.cfg.base_branch
        s = gitops.Summary(branch)
        s.commits = await asyncio.to_thread(gitops.commits, self.repo, base, branch)
        if not s.commits:
            return s
        s.stat = await asyncio.to_thread(gitops.diffstat, self.repo, base, branch)
        s.short = await asyncio.to_thread(gitops.shortstat, self.repo, base, branch)
        with contextlib.suppress(OSError):
            s.questions = gitops.open_questions((wt / gitops.REPORT_FILE).read_text(encoding="utf-8"))
        if run_tests and wt.exists():
            s.tests_ok, s.tests_tail = await asyncio.to_thread(
                gitops.run_tests, wt, self.cfg.test_command, self.cfg.test_timeout_s
            )
        return s

    def card(self, s: gitops.Summary) -> Card:
        tests = {True: "tests green", False: "tests FAILING", None: "tests not run"}[s.tests_ok]
        sections = [CardSection("Commits", [f"- {c}" for c in s.commits[:15]])]
        if s.stat:
            sections.append(CardSection("Diffstat", s.stat.splitlines()[-8:]))
        if s.questions:
            sections.append(CardSection("Open questions", [f"- {q}" for q in s.questions]))
        buttons = [CardButton("Merge", "merge"), CardButton("Discard", "discard")]
        if self.diff_url:
            buttons.insert(0, CardButton("Show diff", url=f"{self.diff_url.rstrip('/')}/nightshift"))
        return Card(
            title=f"Night shift: {s.branch}",
            subtitle=s.short,
            accent="success" if s.tests_ok else "warning",
            kind="report",
            header="NIGHT SHIFT",
            chip=tests,
            stats=[CardStat("commits", str(len(s.commits)))],
            sections=sections,
            buttons=buttons,
            footer="Nothing was pushed. Merge happens locally in the repo.",
        )

    def morning_info(self) -> dict[str, Any] | None:
        """{branch, commits, tests_ok, questions}: last night's result (None: no commits or another night)."""
        try:
            info = json.loads(self._saved.get("info", ""))
        except ValueError:
            return None
        today = self._now().date()
        fresh = {today.isoformat(), (today - timedelta(days=1)).isoformat()}  # last night, seen next morning
        if not isinstance(info, dict) or info.get("key") not in fresh or not info.get("commits"):
            return None
        return {k: info.get(k) for k in ("branch", "commits", "tests_ok", "questions", "sessions")}

    async def _finish(self, key: str, branch: str, wt: Path) -> None:
        s = await self.summary(key)
        info = {
            "key": key, "branch": branch, "commits": len(s.commits), "tests_ok": s.tests_ok,
            "questions": list(s.questions), "sessions": self.sessions,
        }  # fmt: skip
        self._save(info=json.dumps(info))
        if s.commits and s.tests_ok is not False and self.fold_card is not None and self.fold_card():
            self._note("result folded into the morning briefing")
        elif not s.commits:
            await asyncio.to_thread(gitops.delete_branch, self.repo, branch, wt)
            await self._say("Night shift: nothing to show this morning (no commits).")
        else:
            card = self.card(s)
            await self.post(
                f"Night shift done: {len(s.commits)} commit(s) on {branch}, {card.chip}.",
                durable_choices(
                    {
                        "merge": ("nightshift.merge", {"branch": branch}),
                        "discard": ("nightshift.discard", {"branch": branch}),
                    }
                ),
                card,
            )
        await self._prune()

    async def _say(self, text: str) -> str:
        """Post a plain line to chat. Test output and git errors quote paths below the home folder (the
        account name) and whatever a failing test printed: masked first. Returns what was posted."""
        text = hide_personal(text)
        await self.post(text, None, Card(title=text, kind="quiet"))
        return text

    def latest(self) -> str | None:
        try:
            found = gitops.branches(self.repo)
        except GitError:
            return None
        return found[0] if found else None

    async def merge(self, branch: str | None = None) -> str:
        branch = branch or self.latest()
        if not branch:
            return "No night branch."
        key = branch.removeprefix(gitops.PREFIX)
        wt = self.worktree(key)
        try:
            if wt.exists():
                ok, tail = await asyncio.to_thread(
                    gitops.run_tests, wt, self.cfg.test_command, self.cfg.test_timeout_s
                )
                if not ok:
                    return await self._reply(f"Not merged: tests fail on {branch}.\n{tail}")
            how = await asyncio.to_thread(gitops.merge_branch, self.repo, branch, self.cfg.base_branch)
            await asyncio.to_thread(gitops.delete_branch, self.repo, branch, wt)
        except GitError as e:
            return await self._reply(f"Not merged: {e}")
        return await self._reply(f"Merged {branch} into {self.cfg.base_branch} ({how}). Nothing pushed.")

    async def discard(self, branch: str | None = None) -> str:
        branch = branch or self.latest()
        if not branch:
            return "No night branch."
        try:
            await asyncio.to_thread(
                gitops.delete_branch, self.repo, branch, self.worktree(branch.removeprefix(gitops.PREFIX))
            )
        except GitError as e:
            return await self._reply(f"Not discarded: {e}")
        return await self._reply(f"Discarded {branch}.")

    def _register_actions(self) -> None:
        """Durable Merge / Discard of the morning card (core/actions.py): they survive a restart."""

        async def merge(p: dict[str, Any]) -> None:
            await self.merge(str(p.get("branch") or "") or None)

        async def discard(p: dict[str, Any]) -> None:
            await self.discard(str(p.get("branch") or "") or None)

        async def ask(p: dict[str, Any]) -> None:
            await self.answer_ask(p.get("answer") == "yes")

        register_action("nightshift.ask", ask)
        register_action("nightshift.merge", merge)
        register_action("nightshift.discard", discard)

    async def _reply(self, text: str) -> str:
        return await self._say(text)

    async def _prune(self) -> None:
        """Keep the newest `keep_branches`; old merged ones go silently, old unmerged ones after asking."""
        try:
            old = gitops.branches(self.repo)[self.cfg.keep_branches :]
            stale = []
            for b in old:
                if gitops.is_merged(self.repo, b, self.cfg.base_branch):
                    gitops.delete_branch(self.repo, b, self.worktree(b.removeprefix(gitops.PREFIX)))
                else:
                    stale.append(b)
        except GitError:
            return
        if not stale:
            return

        async def prune() -> None:
            for b in stale:
                with contextlib.suppress(GitError):
                    gitops.delete_branch(self.repo, b, self.worktree(b.removeprefix(gitops.PREFIX)))
            await self._say(f"Deleted {len(stale)} old night branch(es).")

        async def keep() -> None:
            return None

        text = (
            f"{len(stale)} unmerged night branch(es) are older than the last {self.cfg.keep_branches}: "
            + ", ".join(stale)
        )
        await self.post(
            text,
            {"prune": prune, "keep": keep},
            Card(
                title="Old night branches",
                sections=[CardSection("Unmerged", stale)],
                buttons=[CardButton("Delete them", "prune"), CardButton("Keep", "keep")],
            ),
        )

    # -- chat / status ---------------------------------------------------------------------------
    def status_text(self) -> str:
        now = self._now()
        key = self.night_key(now)
        parts = [f"Night shift: {self.state}" + (f" ({self.detail})" if self.detail else "")]
        if self.running:
            parts.append(f"night {self.key}, {self.sessions} session(s) done")
        if self.limit_until:
            parts.append(f"usage limit until {self.limit_until:%H:%M}")
        if self._saved.get("skip") == key:
            parts.append("skipped tonight (/night to start anyway)")
        elif not self.running:
            when = {
                "auto": f"starts at {self.cfg.start} or on /night",
                "ask": f"asks {'/'.join(self.cfg.ask_weekday)} {self.cfg.ask_time}, then {self.cfg.start}",
                "off": "only on /night",
            }[self.cfg.mode]
            parts.append(f"{when}; model {self.cfg.model}")
        if latest := self.latest():
            parts.append(f"latest branch: {latest}")
            done: list[str] = []
            with contextlib.suppress(GitError):
                done = gitops.commits(self.repo, self.cfg.base_branch, latest)
            parts += [f"- {c}" for c in done[:STATUS_COMMITS]]
            if len(done) > STATUS_COMMITS:
                parts.append(f"… +{len(done) - STATUS_COMMITS} more (/night diff)")
        return "\n".join(parts)

    async def command(self, msg: IncomingMessage, args: str) -> str:
        arg = args.strip().lower()
        now = self._now()
        key = self.night_key(now)
        if arg in ("", "start", "now", "on"):
            if self.running:
                return "The night shift is already running."
            self._saved.pop("skip", None)
            self._saved.pop("done", None)
            self._go = True
            await self.tick()
            return (
                "Night shift starts now. I stop at " + f"{self.cfg.end} or with your first morning message."
            )
        if arg == "off":
            self._save(skip=key)
            if self.running:
                self.request_stop()
            return "No night shift tonight."
        if arg == "stop":
            if not self.running:
                return "The night shift is not running."
            self.request_stop()
            return "Stopping (the current step finishes first)."
        if arg == "status":
            return self.status_text()
        if arg == "merge":
            return await self.merge()
        if arg == "discard":
            return await self.discard()
        if arg == "diff":
            latest = self.latest()
            return (
                "\n".join(await asyncio.to_thread(self._diffstat, latest)) if latest else "No night branch."
            )
        return "Usage: /night [start|off|stop|status|diff|merge|discard]"

    def _diffstat(self, branch: str) -> list[str]:
        return [branch, *gitops.diffstat(self.repo, self.cfg.base_branch, branch).splitlines()[-12:]]

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("nightshift tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self.cfg.poll_seconds)
        if self.running and self._task is not None:
            self._shutdown = True
            self.request_stop()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(self._task), self.cfg.grace_seconds + 30)
            self._task.cancel()
