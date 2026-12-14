"""IMAP IDLE listener: new mail -> batch -> direct rules.md moves + one email-agent delegation."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..delegation.report import IMPORTANT_SPEC, NEEDS_REPLY_SPEC
from ..diagnostics.redact import redact
from . import jobmail
from .imap import AuthError, Envelope, MailSession, PasswordError
from .rules import SenderRule, match, parse_rules

log = logging.getLogger(__name__)

RENEW_SECONDS = 25 * 60  # servers drop IDLE after ~29 min
POLL_SECONDS = 5.0  # idle_check slice: how fast stop is noticed
SLEEP_JUMP_SECONDS = 60  # wall clock ran this much ahead of the monotonic clock -> the Mac slept
BACKOFF = (5.0, 300.0)
AUTH_BACKOFF = 1800.0  # wrong password / keychain item: retry rarely (avoid an account lockout)
MAX_RETRIES = 3

GOAL = (
    "New mails arrived (uids: {uids}). Sort only these by rules.md as in the nightly sort (no "
    "approval): ads, promotions and unimportant mail -> Trash; important or unclear mail stays in "
    "INBOX. Log moves in log.md. Do not process other mail.\n"
    "Use the same REPORT rules as the nightly sort:\n"
)
REPORT_RULES = (
    NEEDS_REPLY_SPEC + "\n" + IMPORTANT_SPEC + "\nHere junk_count = mails moved to Trash.\n"
    'Job mail (CLAUDE.md "Job application mail"): a mail about one of the user\'s applications (listed '
    "below, if given) stays in INBOX; list each under `items:` before `next:`:\n"
    "- type=job_mail | uid=<uid> | from=<sender> | company=<company> | role=<role> | folder=<folder> | "
    "kind=invite|rejection|question|other | subject=<subject> | summary=<max 20 words>"
)


class UidState:
    """Last processed UID + UIDVALIDITY of the watched folder, persisted in the kv store."""

    def __init__(self, kv: Any, folder: str) -> None:
        self.kv = kv
        self.key = f"mail_listener:{folder}"
        self._lock = threading.Lock()

    def get(self) -> tuple[int, int] | None:
        with self._lock:
            raw = self.kv.get(self.key)
        if not raw:
            return None
        validity, _, uid = raw.partition(":")
        return int(validity), int(uid)

    def set(self, validity: int, uid: int) -> None:
        with self._lock:
            self.kv.set(self.key, f"{validity}:{uid}")

    def advance(self, uid: int) -> None:
        cur = self.get()
        if cur is not None and uid > cur[1]:
            self.set(cur[0], uid)


class Watcher:
    """Sync IDLE loop (run in a thread). Reports UIDs above the high-water mark via ``on_new``."""

    def __init__(
        self,
        connect: Callable[[], MailSession],
        folder: str,
        state: UidState,
        on_new: Callable[[list[int]], None],
        stop: threading.Event,
        *,
        max_backlog: int = 50,
        renew: float = RENEW_SECONDS,
        poll: float = POLL_SECONDS,
        backoff: tuple[float, float] = BACKOFF,
        auth_backoff: float = AUTH_BACKOFF,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.connect = connect
        self.folder = folder
        self.state = state
        self.on_new = on_new
        self.stop = stop
        self.max_backlog = max_backlog
        self.renew = renew
        self.poll = poll
        self.backoff = backoff
        self.auth_backoff = auth_backoff
        self.clock = clock
        self.wall = wall
        saved = state.get()
        self.high: int | None = saved[1] if saved else None
        self.validity: int | None = saved[0] if saved else None
        self.reconnects = 0
        self.last_idle_ok: float | None = None
        self.last_error = ""
        self.connected = False
        self._delay = backoff[0]

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self._session()
            except Exception as e:
                self.connected = False
                if self.stop.is_set():
                    break
                self.reconnects += 1
                # shown by /doctor in chat: a server may quote the account (an address) in its error
                self.last_error = f"{type(e).__name__}: {redact(str(e))[:150]}"
                auth = isinstance(e, (AuthError, PasswordError))
                delay = max(self._delay, self.auth_backoff) if auth else self._delay
                log.warning("mail listener: %s; reconnecting in %.0fs", self.last_error, delay)
                self.stop.wait(delay)
                self._delay = min(self._delay * 2, self.backoff[1])

    def _session(self) -> None:
        s = self.connect()
        try:
            validity = s.select(self.folder, readonly=True)
            self.connected = True
            self._delay = self.backoff[0]
            self._sync(s, validity)
            while not self.stop.is_set():
                if self._idle(s):
                    self._sync(s, validity)
        finally:
            self.connected = False
            s.logout()

    def _sync(self, s: MailSession, validity: int) -> None:
        if self.high is None or self.validity != validity:
            # first run or the folder was rebuilt: start from now, the nightly sort covers the rest
            self.high, self.validity = s.max_uid(), validity
            self.state.set(validity, self.high)
            log.info("mail listener: watching %s from uid %d", self.folder, self.high)
            return
        uids = sorted(u for u in s.uids_above(self.high) if u > self.high)
        if not uids:
            return
        self.high = uids[-1]
        self.on_new(uids[-self.max_backlog :])

    def _idle(self, s: MailSession) -> bool:
        """One IDLE round; True if the server sent something (then re-search)."""
        s.idle_start()
        m0, w0 = self.clock(), self.wall()
        got = False
        while not self.stop.is_set():
            if s.idle_check(self.poll):
                got = True
                break
            dm, dw = self.clock() - m0, self.wall() - w0
            if dw - dm > SLEEP_JUMP_SECONDS:
                raise ConnectionError("system slept; reconnecting")
            if dm >= self.renew:
                break
        s.idle_done()
        self.last_idle_ok = self.wall()
        return got


def _cell(text: str, n: int = 80) -> str:
    return " ".join(text.replace("|", "/").split())[:n]


def log_lines(moves: list[tuple[Envelope, SenderRule, str]], src: str, today: str) -> list[str]:
    """One move-log row per mail, in log.md's table format."""
    return [
        f"| {today} | `{pattern}` | {src} → {rule.folder} | 1 | "
        f"auto (mail listener): {_cell(sender, 60)} — {_cell(subject)} |"
        for (sender, subject), rule, pattern in moves
    ]


def append_log(path: Path, lines: list[str]) -> None:
    if not lines:
        return
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    prefix = "" if not text or text.endswith("\n") else "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(prefix + "\n".join(lines) + "\n")


class MailListener:
    def __init__(
        self,
        cfg: Any,  # config.MailListenerConfig
        connect: Callable[[], MailSession],
        kv: Any,
        manager: Any = None,
        channel: str = "",
        chat_id: str = "",
        now: Callable[[], datetime] = datetime.now,
        notify: Any = None,
        on_new: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.on_new = on_new  # e.g. mail triage: sort now instead of at its next poll
        self.connect = connect
        self.manager = manager
        self.channel = channel
        self.chat_id = chat_id
        self.now = now
        self.notify = notify
        self.replies: list[jobmail.Reply] = []
        self.alerts_saved = 0
        self.state = UidState(kv, cfg.folder)
        self.stop_flag = threading.Event()
        self.watcher = Watcher(connect, cfg.folder, self.state, self._from_thread, self.stop_flag)
        self.pending: set[int] = set()
        self.retries: dict[int, int] = {}
        self.timer: asyncio.Task | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.batches = 0

    @property
    def log_path(self) -> Path | None:
        if self.cfg.log_file is not None:
            return self.cfg.log_file
        return self.cfg.rules_file.parent / "log.md" if self.cfg.rules_file is not None else None

    async def run(self, stop: asyncio.Event) -> None:
        self.loop = asyncio.get_running_loop()
        thread = asyncio.create_task(asyncio.to_thread(self.watcher.run))
        try:
            await stop.wait()
        finally:
            self.stop_flag.set()  # also on cancel: the IDLE thread notices within POLL_SECONDS
            if self.timer is not None:
                self.timer.cancel()  # unprocessed UIDs stay above last_uid and are picked up next start
        await asyncio.wait([thread], timeout=POLL_SECONDS * 2)

    def _from_thread(self, uids: list[int]) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.add, uids)

    def add(self, uids: list[int]) -> None:
        if self.on_new is not None and uids:
            try:
                self.on_new()
            except Exception:  # noqa: BLE001 - a hook must never stop the listener
                log.exception("mail listener: on_new hook failed")
        self.pending.update(uids)
        if self.timer is None or self.timer.done():
            self.timer = asyncio.create_task(self._after_delay())

    async def _after_delay(self) -> None:
        await asyncio.sleep(self.cfg.batch_minutes * 60)
        batch = sorted(self.pending)
        self.pending.clear()
        self.timer = None
        await self.process(batch)

    async def process(self, uids: list[int]) -> None:
        if not uids:
            return
        try:
            rest = await asyncio.to_thread(self._sort, uids)
        except Exception as e:
            log.warning("mail listener: batch %s failed (%s: %s)", uids, type(e).__name__, str(e)[:150])
            retry = [u for u in uids if self.retries.get(u, 0) < MAX_RETRIES]
            for u in retry:
                self.retries[u] = self.retries.get(u, 0) + 1
            if retry:
                self.add(retry)
            return
        self.batches += 1
        replies, self.replies = self.replies, []
        for r in replies:
            await self._post_reply(r)
        for u in uids:
            self.retries.pop(u, None)
        if rest:
            await self._delegate(rest)
        self.state.advance(max(uids))

    def _rules(self) -> list[SenderRule]:
        path = self.cfg.rules_file
        if path is None or not path.exists():
            return []
        return parse_rules(path.read_text(encoding="utf-8"))

    def _sort(self, uids: list[int]) -> list[int]:
        """Moves mail matching a plain rule; returns the UIDs left for the agent (sync, own connection)."""
        s = self.connect()
        try:
            s.select(self.cfg.folder)
            envs = s.envelopes(uids)
            rules = self._rules()
            existing = s.folders() if rules else set()
            by_folder: dict[str, list[tuple[int, Envelope, SenderRule, str]]] = {}
            rest: list[int] = []
            envs = self._job_mail(s, envs)
            for uid in sorted(envs):
                hit = match(rules, envs[uid][0])
                if hit is not None and hit[0].folder in existing and hit[0].folder != self.cfg.folder:
                    by_folder.setdefault(hit[0].folder, []).append((uid, envs[uid], *hit))
                else:
                    rest.append(uid)
            moved: list[tuple[Envelope, SenderRule, str]] = []
            for folder, items in by_folder.items():
                try:
                    s.move([i[0] for i in items], folder)
                except Exception as e:
                    log.warning("mail listener: move to %s failed (%s)", folder, type(e).__name__)
                    rest.extend(i[0] for i in items)
                    continue
                moved.extend((env, rule, pattern) for _uid, env, rule, pattern in items)
        finally:
            s.logout()
        if moved and (path := self.log_path) is not None:
            append_log(path, log_lines(moved, self.cfg.folder, self.now().strftime("%Y-%m-%d")))
        if moved:
            log.info("mail listener: moved %d mail(s) by rules.md", len(moved))
        return sorted(rest)

    def _job_mail(self, s: MailSession, envs: dict[int, Envelope]) -> dict[int, Envelope]:
        """Handles job alerts (drop dir) and tracked-company replies; returns the mails left for sorting."""
        self.replies = []  # a retried batch must not post twice
        al, rp = self.cfg.job_alerts, self.cfg.replies
        if not (al.enabled and al.drop_dir) and not (rp.enabled and rp.tracker_csv):
            return envs
        domains = (
            jobmail.load_tracker_domains(rp.tracker_csv, rp.company_aliases)
            if rp.enabled and rp.tracker_csv
            else {}
        )
        today = self.now().strftime("%Y-%m-%d")
        left: dict[int, Envelope] = {}
        seen: list[int] = []
        for uid, env in envs.items():
            sender, subject = env
            if al.enabled and al.drop_dir and jobmail.is_alert(sender, subject, al.senders, al.subject_hints):
                raw = s.fetch_raw(uid)
                name = jobmail.drop_name(raw, sender, today)
                jobmail.write_drop(al.drop_dir.expanduser(), name, raw)
                self.alerts_saved += 1
                log.info("mail listener: job alert saved (%s)", name)
                seen.append(uid)
                continue
            if domains and (company := jobmail.company_for(sender, domains)):
                body = jobmail.body_text(s.fetch_raw(uid))
                if kind := jobmail.classify(subject, body):
                    self.replies.append(
                        jobmail.Reply(company, kind, subject, body[: jobmail.SNIPPET_CHARS], today)
                    )
                    continue  # stays in INBOX, not sorted, not sent to the agent
            left[uid] = env
        if seen and al.mark_read:
            try:
                s.mark_seen(seen)
            except Exception as e:
                log.warning("mail listener: mark read failed (%s)", type(e).__name__)
        return left

    async def _post_reply(self, r: jobmail.Reply) -> None:
        if self.notify is None:
            return
        from ..core.interfaces import Card, CardButton

        update, ignore = "Update tracker", "Ignore"
        title = f"📬 Reply from {r.company}: looks like {r.kind}"

        async def on_update() -> None:
            await self._start_status(r)

        async def on_ignore() -> None:
            return None

        card = Card(
            title=title,
            subtitle=r.subject,
            accent="attention" if r.kind == "rejection" else "ok",
            buttons=[CardButton(update), CardButton(ignore)],
        )
        await self.notify.send(title, {update: on_update, ignore: on_ignore}, card=card, once=True)

    async def _start_status(self, r: jobmail.Reply) -> None:
        m, rp = self.manager, self.cfg.replies
        if m is None or rp.agent not in getattr(m, "registry", {}):
            log.warning("mail listener: agent %s unavailable for tracker update", rp.agent)
            return
        from ..delegation.manager import DelegationError

        try:
            job = await m.start(rp.agent, jobmail.reply_goal(r), self.channel, self.chat_id, mode=rp.mode)
        except DelegationError as e:
            log.warning("mail listener: tracker update not started: %s", e)
            return
        if on_started := getattr(m.events, "on_started", None):
            await on_started(job)

    async def _delegate(self, uids: list[int]) -> None:
        m = self.manager
        if m is None or self.cfg.agent not in getattr(m, "registry", {}):
            log.info("mail listener: %d mail(s) left for the nightly sort (no email agent)", len(uids))
            return
        from ..delegation.exports import with_context
        from ..delegation.manager import DelegationError

        goal = GOAL.format(uids=", ".join(map(str, uids))) + REPORT_RULES
        try:
            job = await m.start(
                self.cfg.agent,
                with_context(goal, m.registry, self.cfg.context_exports),
                self.channel,
                self.chat_id,
            )
        except DelegationError as e:
            log.warning("mail listener: delegation not started: %s", e)
            return
        if on_started := getattr(m.events, "on_started", None):
            await on_started(job)

    async def doctor_check(self) -> Any:
        from ..doctor.checks import Check

        w = self.watcher
        ago = None if w.last_idle_ok is None else time.time() - w.last_idle_ok
        detail = (
            f"IDLE ok {ago / 60:.0f} min ago" if ago is not None else "no IDLE round yet"
        ) + f" · {w.reconnects} reconnect(s)"
        ok = w.connected or (ago is not None and ago < RENEW_SECONDS + 300)
        if not ok and w.last_error:
            detail += f" · {w.last_error}"
        return Check("Mail listener", ok, detail, "" if ok else "check IMAP host/keychain item and network")


def make_connect(cfg: Any, user: str, password: Callable[[], str]) -> Callable[[], MailSession]:
    """Session factory; the password is fetched once on first connect and kept only in memory."""
    cache: list[str] = []

    def connect() -> MailSession:
        from .imap import ImapSession

        if not cache:
            cache.append(password())
        if getattr(cfg, "imap_via", "native") == "system_python":
            from .bridge_client import BridgeSession

            return BridgeSession(cfg.host, cfg.port, user, cache[0], python=cfg.system_python)
        return ImapSession(cfg.host, cfg.port, user, cache[0])

    return connect
