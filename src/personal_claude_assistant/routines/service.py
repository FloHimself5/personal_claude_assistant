"""Routine loop: built-in messages (briefing, evening, weekly, Trash review) and chat-defined routines.

Each routine runs at most once per scheduled slot (last slot is stored before running); a slot missed
while the bot was down still runs if it is at most MAX_LATE old (memory upkeep: CATCH_UP).
A one-time chat routine missed by more than that is not run: the user gets one message, then it is removed."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from ..config import DelegationRoutineConfig, RoutinesConfig
from ..core.interfaces import ActionCallback, CardButton, OutgoingMessage, send_with_actions
from ..core.limits import retry_delay
from ..core.notice import make_notice, t
from ..core.usage_gate import usage_gate
from ..delegation.exports import with_context
from ..delegation.manager import DelegationError, JobManager
from ..delegation.report import IMPORTANT_SPEC, NEEDS_REPLY_SPEC, Report, parse_report
from ..delegation.store import ACTIVE
from ..diagnostics.redact import hide_personal
from ..todos.parse import parse_when
from .brief import Action
from .brief_prefs import MODES, SECTIONS, BriefPrefs
from .brief_sections import SWITCHES, resolve_switches
from .brief_service import BRIEF, Brief2Mixin
from .collectors import CHIEF_ONLY, CollectCtx, collect
from .compose import (
    OneShot,
    build_card,
    compose,
    join_prose,
    lead_sentence,
    render_template,
    split_prose,
    top_items,
)
from .drafts import DRAFT_MODE, MAX_BUTTONS, busy_blocks, button_label, draft_task
from .memory_upkeep import run_upkeep
from .schedule import Schedule, parse_schedule
from .store import Routine, RoutineStore
from .todos_review import compose_review
from .tools import describe

log = logging.getLogger(__name__)

TOP_KEY = "briefing:top"
MAX_LATE = timedelta(hours=2)
CATCH_UP = timedelta(hours=24)
MISSED_RETRY = timedelta(minutes=10)
"""How long to wait before a "missed" message that no channel took is tried again."""
"""How late a routine marked `catch_up` (maintenance, no message) may still run ..."""
CATCH_UP_AFTER = timedelta(minutes=10)
"""... and how long after the start: a missed backup goes first."""
TICK_SECONDS = 30


def store_top(kv: Any, items: list[str], now: datetime) -> None:
    if not items:
        return
    try:
        kv.set(TOP_KEY, json.dumps({"date": now.date().isoformat(), "at": now.isoformat(), "items": items}))
    except Exception:  # a widget extra must never break the briefing
        log.exception("briefing: could not store the top items")


def _esc(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")


MAIL_TASK = (
    'Nightly automatic sort (rules: CLAUDE.md "Automatic sorting & Trash" + rules.md). The user '
    "approved fully automatic moves: do not ask for approval.\n"
    "1. Sort INBOX mail received since {since}: ads, promotions and unimportant mail -> Trash; "
    "important or unclear mail stays in INBOX. Log moves in log.md.\n"
    "2. Move mails in Trash dated more than 14 days ago to Gelöscht.\n"
    "Then summarize what stayed in INBOX by kind (max 8 lines, senders only for personal/important).\n"
    + _esc(NEEDS_REPLY_SPEC)
    + "\n"
    + _esc(IMPORTANT_SPEC)
    + "\nHere junk_count = mails moved to Trash; also add aged_out=<mails moved Trash -> Gelöscht>.\n"
    'Job mail (CLAUDE.md "Job application mail"): a mail about one of the user\'s applications (listed '
    "below, if given) stays in INBOX; list each under `items:` before `next:`:\n"
    "- type=job_mail | uid=<uid> | from=<sender> | company=<company> | role=<role> | folder=<folder> | "
    "kind=invite|rejection|question|other | subject=<subject> | summary=<max 20 words>"
)
MAIL_REVIEW_TASK = (
    'Weekly Trash review (CLAUDE.md "Automatic sorting & Trash"). Check Trash by sender + subject '
    "only (open a body only if truly ambiguous). Move anything possibly important (a real person, "
    "bills, appointments, account/security, job applications, replies to the user) back to INBOX. "
    "In the REPORT, before `next:`, list each under `items:` (none if none):\n"
    "- type=review | id=<its INBOX uid> | from=<sender> | subject=<subject> | why=<max 12 words>\n"
    "In `counts:` include reviewed=<n>, rescued=<n>.\n"
    "Then learn from edits: compare this week's drafts (drafts.md) with the versions the user actually "
    "sent (Sent folder) and update style.md with concrete differences; report what changed in style.md "
    "(or that nothing did)."
)


def mail_facts(summary: str, report: Report | None) -> dict[str, Any]:
    """Briefing mail facts: the summary plus, when the report has them, important mails, mails
    needing a reply and the junk count (older reports without them still work)."""
    out: dict[str, Any] = {"summary": summary}
    if report is None or not report.structured:
        return out
    keep = ("from", "subject", "why")
    if report.important:
        out["important"] = [{k: i[k] for k in keep if i.get(k)} for i in report.important]
    if report.needs_reply:
        out["needs_reply"] = [{k: i[k] for k in keep if i.get(k)} for i in report.needs_reply]
    junk = report.counts.get("junk_count") or report.counts.get("junk")
    if junk is not None and junk.strip().isdigit():
        out["junk_count"] = int(junk.strip())
    return out


class RoutineAgent(OneShot, Protocol):
    async def run(self, session_key: str, prompt: str) -> Any: ...
    def reset(self, session_key: str) -> None: ...


class RoutineChannel(Protocol):
    """A chat channel; optional extras: ``wait_ready()`` and ``find_text_channel(chat_id, name)``
    (named sub-channels like #routines; without it everything goes to the main chat)."""

    name: str

    async def send(self, msg: OutgoingMessage) -> list[str]: ...


@dataclass
class Builtin:
    key: str
    label: str
    when: str
    schedule: Schedule
    run: Callable[[], Awaitable[None]]
    hidden: bool = False
    catch_up: bool = False
    """Maintenance that is still worth it hours later; messages are not (they would be stale)."""


class RoutineService(Brief2Mixin):
    def __init__(
        self,
        cfg: RoutinesConfig,
        store: RoutineStore,
        channel: RoutineChannel,
        main_chat_id: str,
        base_ctx: CollectCtx,
        agent: RoutineAgent,
        manager: JobManager | None = None,
        compose_model: str | None = None,
        now_fn: Callable[[], datetime] | None = None,
        poll_seconds: float = 5,
    ) -> None:
        self.cfg, self.store, self.channel, self.main_chat_id = cfg, store, channel, main_chat_id
        self.base_ctx, self.agent, self.manager, self.compose_model = base_ctx, agent, manager, compose_model
        tz = ZoneInfo(cfg.timezone) if cfg.timezone else None
        self._now = now_fn or (lambda: datetime.now(tz).replace(tzinfo=None))
        self.poll_seconds = poll_seconds
        self._tasks: set[asyncio.Task[None]] = set()
        self._missing: set[str] = set()
        self._first_tick: datetime | None = None
        self.budget: Any = None
        """core.limits.DailyBudget (set by the wiring): once reached, model runs are skipped."""
        self.language = "de"
        """Language of the fixed texts (`notifications.language`, set by the wiring)."""
        self.quiet_now: Callable[[], bool] = lambda: False
        """Quiet hours of the notice gate (set by the wiring): "missed" messages wait until they end."""
        self._missed_next: dict[int, datetime] = {}
        self._prefs: BriefPrefs | None = None
        self.report_url: Callable[[str], str | None] | None = None
        """Job id -> link of its report (set by the wiring when the dashboard is on)."""
        from .calm_morning import register as register_calm

        register_calm(self)

    # --- definitions --------------------------------------------------------------------------

    def _mail_agent(self) -> str | None:
        name = self.cfg.mail_summary.agent
        return name if name and self.manager and name in self.manager.registry else None

    def builtins(self) -> list[Builtin]:
        c = self.cfg
        out: list[Builtin] = []
        if c.briefing.enabled:
            wake = self.wake_enabled()
            b = c.briefing
            at_weekday, at_weekend = (b.latest(0), b.latest(5)) if wake else (b.weekdays, b.weekends)
            sched = parse_schedule(f"weekdays {at_weekday}; weekends {at_weekend}")
            if wake:  # B11: prepared early, delivered on wake; the latest time is the fallback
                prep = parse_schedule(f"daily {b.prepare_at}")
                out.append(
                    Builtin("briefing_prepare", "Briefing preparation", "", prep, self._prepare, hidden=True)
                )
            if self._mail_agent():
                out.append(
                    Builtin(
                        "briefing_mail",
                        "mail prefetch",
                        "",
                        parse_schedule(f"daily {b.prepare_at}")
                        if wake
                        else sched.shifted(c.mail_summary.lead_minutes),
                        self._prefetch_mail,
                        hidden=True,
                    )
                )
            when = f"weekdays {at_weekday}, weekends {at_weekend}" + (
                " (latest; on wake earlier)" if wake else ""
            )
            out.append(Builtin("briefing", "Morning briefing", when, sched, lambda: self._report("briefing")))
        if c.evening.enabled:
            out.append(
                Builtin(
                    "evening",
                    "Evening wrap-up",
                    f"daily {c.evening.time}",
                    parse_schedule(f"daily {c.evening.time}"),
                    self._evening_run,
                )
            )
        if c.weekly_review.enabled:
            w = c.weekly_review
            out.append(
                Builtin(
                    "weekly",
                    "Weekly review",
                    f"{w.day} {w.time}",
                    parse_schedule(f"{w.day} {w.time}"),
                    lambda: self._report("weekly"),
                )
            )
        if c.todos_review.enabled:
            r = c.todos_review
            out.append(
                Builtin(
                    "todos_review",
                    "To-do review",
                    f"{r.day} {r.time}",
                    parse_schedule(f"{r.day} {r.time}"),
                    self._todos_review,
                )
            )
        if c.memory_upkeep.enabled and getattr(self.base_ctx, "workspace", None) is not None:
            out.append(
                Builtin(
                    "memory_upkeep",
                    "Memory upkeep",
                    f"daily {c.memory_upkeep.time}",
                    parse_schedule(f"daily {c.memory_upkeep.time}"),
                    self._memory_upkeep,
                    catch_up=True,
                )
            )
        if c.mail_review.enabled and self.manager and c.mail_review.agent in self.manager.registry:
            m = c.mail_review
            out.append(
                Builtin(
                    "mailreview",
                    "Trash review",
                    f"{m.day} {m.time}",
                    parse_schedule(f"{m.day} {m.time}"),
                    self._mail_review,
                )
            )
        for d in c.delegations:
            if d.enabled and self.manager and d.agent in self.manager.registry:
                sched = f"{d.days} {d.time}"
                run = lambda d=d: self._delegate(d)  # noqa: E731
                out.append(Builtin(d.name, f"Task: {d.agent}", sched, parse_schedule(sched), run))
        return out

    # --- loop ---------------------------------------------------------------------------------

    async def run(self, stop: asyncio.Event) -> None:
        if (wait_ready := getattr(self.channel, "wait_ready", None)) is not None:
            await wait_ready()
        try:
            while not stop.is_set():
                try:
                    self.tick(self._now())
                except Exception:
                    log.exception("routine tick failed")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), TICK_SECONDS)
        finally:
            for t in list(self._tasks):
                t.cancel()

    def _due(
        self,
        key: str,
        sched: Schedule,
        now: datetime,
        not_before: datetime | None = None,
        catch_up: bool = False,
    ) -> bool:
        slot = sched.last_slot(now)
        if slot is None or (not_before and slot < not_before):
            return False
        last = self.store.last_slot(key)
        if now - slot > MAX_LATE:
            up = now - (self._first_tick or now)
            if not catch_up or last is None or now - slot > CATCH_UP or up < CATCH_UP_AFTER:
                return False
        if last is not None and last >= slot:
            return False
        self.store.set_last_slot(key, slot)  # before running: never twice, even after a restart
        return True

    def tick(self, now: datetime) -> None:
        """Start every routine whose slot is due (each in its own task)."""
        self._first_tick = self._first_tick or now
        bridge = self.manager.events if self.manager is not None else None
        if getattr(bridge, "hold", None) is not None and bridge.hold.held and not bridge.quiet_now():
            self._spawn("release_held", bridge.release_held())
        for b in self.builtins():
            if self._due(f"builtin:{b.key}", b.schedule, now, catch_up=b.catch_up):
                self._spawn(b.key, b.run())
        self.tick_brief(now)
        for r in self.store.list():
            sched, created = parse_schedule(r.schedule), datetime.fromisoformat(r.created_at)
            if self._due(f"chat:{r.id}", sched, now, created):
                self._spawn(f"chat:{r.id}", self._chat(r))
            elif sched.once is not None and self._missed(r, sched.once, now, created):
                self._missed_next[r.id] = datetime.max  # one attempt at a time
                self._spawn(f"missed:{r.id}", self._report_missed(r, sched.once))

    def _missed(self, r: Routine, slot: datetime, now: datetime, created: datetime) -> bool:
        """A one-time routine that never started and is too late now, and whose message may go out."""
        if now - slot <= MAX_LATE or slot < created or now < self._missed_next.get(r.id, now):
            return False
        return self.store.last_slot(f"chat:{r.id}") is None and not self.quiet_now()

    async def _report_missed(self, r: Routine, slot: datetime) -> None:
        """Tell the user once (no model call). Removing the routine is what keeps it from being told again."""
        ids: list[str] = []
        try:
            ids = await self._post(t(self.language, "routine_missed", name=r.name, when=slot), r.channel_name)
        finally:
            if not ids:  # no channel took it
                self._missed_next[r.id] = self._now() + MISSED_RETRY
        if ids:
            self.store.remove(r.id)

    def _spawn(self, name: str, coro: Awaitable[None]) -> None:
        async def guarded() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("routine %s failed", name)

        task = asyncio.create_task(guarded(), name=f"routine:{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for running routines (tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # --- posting ------------------------------------------------------------------------------

    async def target(self, name: str | None = None) -> str:
        return (await self._find(name)) or self.main_chat_id

    async def _find(self, name: str | None) -> str | None:
        find = getattr(self.channel, "find_text_channel", None)
        if find is None:  # e.g. the app: one chat
            return None
        name = name or self.cfg.channel_name
        found = await find(self.main_chat_id, name)
        if found is None and name not in self._missing:  # once per name (the app has no sub-channels)
            self._missing.add(name)
            log.warning("routines: text channel #%s not found; using the main channel", name)
        return found

    async def _post(self, text: str, channel_name: str | None = None, label: str = "") -> list[str]:
        """Post to #`channel_name` (default the routines channel); where the channel has no such
        sub-channel the text goes to the main chat, prefixed with `label` when given."""
        found = await self._find(channel_name)
        if found is None and label and channel_name:
            text = f"**{label}**\n{text}"
        return await self.channel.send(OutgoingMessage(chat_id=found or self.main_chat_id, text=text)) or []

    # --- routines -----------------------------------------------------------------------------

    async def _over_budget(self, name: str) -> bool:
        """Daily budget reached: True (skip the model run); posts the notice once per day."""
        b = self.budget
        if b is None or not b.reached():
            return False
        log.info("routine %s: daily budget reached, skipping the model run", name)
        if b.once("routines"):
            await self._post(b.notice())
        return True

    async def _evening_run(self) -> None:
        if self.cfg.briefing.style == "brief2":
            return await self._evening2()
        await self._report("evening")

    async def _report(self, kind: str, manual: bool = False) -> None:
        if kind == "briefing" and self.cfg.briefing.style == "brief2":
            return await self._brief2(manual)
        now = self._now()
        if kind == "briefing" and (
            release := getattr(getattr(self.manager, "events", None), "release_held", None)
        ):
            await release(force=True)  # held night results come first, the briefing follows
        agent = None if await self._over_budget(kind) else self.agent  # template text, no model
        ctx = replace(
            self.base_ctx, now=now, mail=(lambda: self._mail_facts(manual)) if kind == "briefing" else None
        )
        facts = await collect(kind, ctx)
        style = self.cfg.briefing.style if kind in ("briefing", "evening") else "classic"
        if style == "classic":
            facts = {k: v for k, v in facts.items() if k not in CHIEF_ONLY}
        raw = await compose(kind, facts, now, agent, self.compose_model, style)
        phrased = raw != render_template(kind, facts, now)
        if kind == "briefing":
            self._remember_top(raw, now)
        body, prose = split_prose(raw) if phrased else (raw, {})
        text = join_prose(body, prose)
        actions = self._draft_actions() if kind == "briefing" else {}
        report = self._mail_report() if kind == "briefing" else None
        card = build_card(
            kind,
            facts,
            now,
            needs_reply=len(report.needs_reply) if report else 0,
            buttons=[CardButton(label) for label in actions],
            lead=lead_sentence(body, kind) if phrased else "",
            prose=prose,
        )
        chat = await self.target()
        await send_with_actions(
            self.channel,  # type: ignore[arg-type]
            chat,
            text,
            actions,
            card=card,
            importance="normal",  # a routine report, not an alert, even with an attention accent
            notice=make_notice("report", "for_you", "today"),
        )

    @property
    def prefs(self) -> BriefPrefs:
        if self._prefs is None:
            self._prefs = BriefPrefs(self.base_ctx.kv)
        return self._prefs

    # --- brief2 (routines/brief.py) -------------------------------------------------------------

    async def _absorb_held(self) -> list[dict[str, str]]:
        """Held overnight results: finished ones without a decision go into the "while you slept" block,
        the rest (failed, needs an answer) are released as their own cards."""
        bridge = getattr(self.manager, "events", None)
        hold = getattr(bridge, "hold", None)
        if hold is None or not hold.held:
            return []
        out: list[dict[str, str]] = []
        for job_id in hold.take_all():
            job = self.manager.store.get(job_id) if self.manager is not None else None
            if job is None:
                continue
            report = Report.from_json(job.report_json) or parse_report(job.report or job.summary or "")
            if job.status == "done" and not report.needs_user and not report.draft:
                bridge.released.add(job.id)
                text = (report.headline or job.summary or "done")[:90]
                out.append({"job": job.id, "agent": job.agent, "text": text})
            else:
                bridge.released.add(job.id)
                await bridge.on_finished(job, held=False)
        return out

    def _brief_actions(self, specs: list[Action], one: dict[str, Any] | None) -> dict[str, ActionCallback]:
        out: dict[str, ActionCallback] = {}
        for a in specs:
            if a.kind == "block":
                out[a.label] = lambda a=a: self._block(a.data)
            elif a.kind == "add_todo":
                out[a.label] = lambda a=a: self._add_todo(a.data["text"])
            elif a.kind in ("todo_move", "todo_accept", "todo_drop"):
                out[a.label] = lambda a=a: self._todo_action(a.kind, a.data)
            elif a.kind == "goal":
                out[a.label] = lambda a=a: self._add_goal(a.data["text"])
            elif a.kind == "drop":
                out[a.label] = lambda a=a: self._drop(a.data["section"], a.data.get("person", "default"))
        return out

    async def _block(self, d: dict[str, str]) -> None:
        """ "Block it": a calendar block for the one thing in the best free slot."""
        cal = self.base_ctx.calendar
        if cal is None:
            return
        day = self._now().date()

        def at(hhmm: str) -> str:
            h, m = map(int, hhmm.split(":"))
            return datetime(day.year, day.month, day.day, h, m, tzinfo=cal.tz).isoformat()

        try:
            c = await cal.resolve(None)
            await cal.create(
                c.id,
                {
                    "summary": d["title"],
                    "start": {"dateTime": at(d["from"])},
                    "end": {"dateTime": at(d["to"])},
                },
            )
        except Exception as e:
            await self._post(f"Could not block the time: {type(e).__name__}")
            return
        self._opened("today")
        await self._post(f"Blocked {d['from']}–{d['to']}: {d['title']}")

    async def _add_todo(self, text: str) -> None:
        self.base_ctx.todos.add(text, source="routine")
        self._opened("todos")
        await self._post(f"Added to your list: {text}")

    async def _todos_review(self) -> None:
        """The opt-in weekly to-do review: one template message with reschedule / keep / archive buttons."""
        review = compose_review(
            self.base_ctx.todos, self._now().replace(tzinfo=None), self.cfg.todos_review.language
        )
        if review is None:
            return
        text, specs = review
        await send_with_actions(
            self.channel,
            await self.target(),
            text,
            self._brief_actions(specs, None),
            importance="normal",
            notice=BRIEF,
        )

    async def _todo_action(self, kind: str, d: dict[str, Any]) -> None:
        """Brief buttons for slipped to-dos (reschedule / drop) and inbox items (keep / drop)."""
        todos = self.base_ctx.todos
        try:
            if kind == "todo_move":
                due, k = parse_when(d["when"], self._now().replace(tzinfo=None))
                t = todos.reschedule(int(d["id"]), due, k)
                msg = f"Moved to {d['when']}: {t.text}" if t else "That to-do is gone."
            elif kind == "todo_accept":
                t = todos.accept(int(d["id"]))
                msg = f"Kept on your list: {t.text}" if t else "That to-do is gone."
            else:
                t = todos.drop(int(d["id"]))
                msg = f"Dropped: {t.text}" if t else "That to-do is gone."
        except ValueError as e:
            msg = f"Could not do that: {e}"
        self._opened("todos")
        await self._post(msg)

    async def _drop(self, section: str, person: str) -> None:
        self.prefs.set(section, "off", person)
        await self._post(f"Dropped {section} from your briefing (/brief on {section} brings it back).")

    def _opened(self, section: str) -> None:
        try:
            self.prefs.opened(section)
        except Exception:
            log.exception("briefing: could not count an open")

    def _remember_leads(self, leads: list[str], now: datetime) -> None:
        """The lead lines are the app widget's "what matters" items."""
        store_top(self.base_ctx.kv, leads[:3], now)

    def brief_prefs(self, person: str = "default") -> dict[str, Any]:
        return {
            "sections": list(SECTIONS),
            "modes": list(MODES),
            "prefs": self.prefs.get(self.person(person)),
            "switch_keys": list(SWITCHES),
            "switches": resolve_switches(
                self.cfg.briefing.sections, self.prefs.switches(self.person(person))
            ),
        }

    def set_brief_prefs(
        self, prefs: dict[str, str] | None, person: str = "default", switches: dict[str, bool] | None = None
    ) -> dict[str, Any]:
        if prefs is not None:
            self.prefs.put(prefs, self.person(person))
        if switches:
            self.prefs.put_switches(switches, self.person(person))
        return self.brief_prefs(person)

    def brief_command(self, arg: str, person: str = "default") -> str:
        """``/brief tomorrow <text>`` | ``/brief less|notable|off|on <section>`` | ``/brief prefs``."""
        verb, _, rest = arg.strip().partition(" ")
        verb, rest = verb.lower(), rest.strip()
        person = self.person(person)
        if verb == "goal" and rest:
            goals = self.prefs.add_goal(rest, self._now().date())
            return "Goals this week: " + " · ".join(goals)
        if verb == "tomorrow" and rest:
            day = self.prefs.set_tomorrow(rest, self._now())
            return f"Noted for the briefing on {day}."
        modes = {"less": "less", "notable": "notable", "off": "off", "on": "normal"}
        key = rest.lower()
        if verb in ("on", "off") and key in SWITCHES:  # the sectioned brief's switches (money, chat, ...)
            self.prefs.put_switches({key: verb == "on"}, person)
            if key in SECTIONS:
                self.prefs.set(key, modes[verb], person)
            return f"{key}: {verb}."
        if verb in modes and key in SECTIONS:
            self.prefs.set(key, modes[verb], person)
            return f"{key}: {modes[verb]}."
        if verb in ("", "prefs"):
            cur = self.prefs.get(person)
            return "Sections: " + ", ".join(f"{k}{'=' + cur[k] if k in cur else ''}" for k in SECTIONS)
        return (
            "Usage: /brief tomorrow <text> · /brief goal <text> · /brief less|notable|off|on <section> · "
            "/brief prefs "
            f"(sections: {', '.join(SECTIONS)}; on/off also: {', '.join(SWITCHES)})"
        )

    def _remember_top(self, text: str, now: datetime) -> None:
        """Keeps the "What matters today" items for the app's briefing widget."""
        store_top(self.base_ctx.kv, top_items(text), now)

    def briefing_today(self) -> dict[str, Any]:
        """{items, at, next_at}: today's stored top items (empty before the briefing) and the planned time."""
        now = self._now()
        out: dict[str, Any] = {"items": [], "at": None, "next_at": self.briefing_time(now)}
        try:
            data = json.loads(self.base_ctx.kv.get(TOP_KEY) or "{}")
        except ValueError:
            return out
        if data.get("date") == now.date().isoformat():
            out["items"], out["at"] = list(data.get("items") or []), data.get("at")
        return out

    def briefing_time(self, now: datetime) -> str | None:
        b = self.cfg.briefing
        if not b.enabled:
            return None
        if b.style == "brief2" and b.wake_delivery:
            return b.latest(now.weekday())
        return b.weekdays if now.weekday() < 5 else b.weekends

    UPKEEP_RETRIES = 3

    async def _sleep(self, delay: timedelta) -> None:
        await asyncio.sleep(delay.total_seconds())

    async def _memory_upkeep(self, attempt: int = 0) -> None:
        """Nightly: silent unless it fails (or the budget is reached: skipped, logged). A failure is
        retried (after the usage limit resets when known, else in 30 min) up to 3 times; the error
        card is posted only after the last failure."""
        ws = self.base_ctx.workspace
        if ws is not None and attempt < self.UPKEEP_RETRIES:  # not when run by hand
            await usage_gate().wait("memory_upkeep")  # A32: nightly, not urgent
        if ws is None or (self.budget is not None and self.budget.reached()):
            log.info("memory upkeep skipped (no workspace or daily budget reached)")
            return
        try:
            log.info(
                await run_upkeep(
                    ws, self._now(), self.agent, self.compose_model, self.cfg.memory_upkeep.keep_days
                )
            )
        except Exception as e:
            log.exception("memory upkeep failed (attempt %d)", attempt + 1)
            if attempt >= self.UPKEEP_RETRIES:
                # chat: an OSError names a file under the home folder, an HTTP error may quote a URL
                await self._post(hide_personal(f"Memory upkeep failed: {type(e).__name__}: {e}"))
                return
            delay = retry_delay(getattr(self.agent, "rate_limit_store", None))
            log.info("memory upkeep: retry %d/%d in %s", attempt + 1, self.UPKEEP_RETRIES, delay)
            self._spawn("memory_upkeep_retry", self._upkeep_later(delay, attempt + 1))

    async def _upkeep_later(self, delay: timedelta, attempt: int) -> None:
        await self._sleep(delay)
        await self._memory_upkeep(attempt)

    # --- proactive drafts -----------------------------------------------------------------------

    def _mail_report(self) -> Report | None:
        jid = self.base_ctx.kv.get(f"mailjob:{self._now().date().isoformat()}")
        job = self.manager.store.get(jid) if self.manager is not None and jid else None
        if job is None or job.status != "done":
            return None
        return Report.from_json(job.report_json) or parse_report(job.report or job.summary)

    def _draft_actions(self) -> dict[str, ActionCallback]:
        """One "Draft reply" button per needs_reply item of today's mail summary (max 3)."""
        report = self._mail_report()
        if report is None:
            return {}
        actions: dict[str, ActionCallback] = {}
        for item in report.needs_reply[:MAX_BUTTONS]:
            label = button_label(item)
            while label in actions:
                label += "·"
            actions[label] = lambda item=item: self.start_draft(item)
        return actions

    async def start_draft(self, item: dict[str, str]) -> str | None:
        """Delegate a draft job for one needs_reply item (once per uid). Returns the job id."""
        agent = self._mail_agent()
        if agent is None or self.manager is None:
            return None
        key = f"draftjob:{item['uid']}"
        if jid := self.base_ctx.kv.get(key):
            return jid
        busy = await busy_blocks(self.base_ctx.calendar, self._now())
        mode = DRAFT_MODE if DRAFT_MODE in self.manager.registry[agent].models else None
        try:
            job = await self.manager.start(
                agent, draft_task(item, busy), self.channel.name, await self.target(), mode=mode
            )
        except DelegationError as e:
            await self._post(f"Draft not started: {e}")
            return None
        self.base_ctx.kv.set(key, job.id)
        on_started = getattr(self.manager.events, "on_started", None)
        if on_started:
            await on_started(job)
        return job.id

    async def _chat(self, r: Routine) -> None:
        key = f"routine:{r.id}"
        if await self._over_budget(r.name):
            if parse_schedule(r.schedule).once is not None:
                self.store.remove(r.id)
            return
        try:
            reply = await self.agent.run(key, f'Scheduled routine "{r.name}": {r.instruction}')
        finally:
            self.agent.reset(key)  # stateless: never grows
        await self._post(reply.text, r.channel_name, label=r.name)
        if parse_schedule(r.schedule).once is not None:
            self.store.remove(r.id)

    async def _prefetch_mail(self) -> None:
        await self._start_mail()

    async def _start_mail(self) -> str | None:
        agent = self._mail_agent()
        if agent is None or self.manager is None:
            return None
        now = self._now()
        key = f"mailjob:{now.date().isoformat()}"
        if jid := self.base_ctx.kv.get(key):
            return jid
        h, m = map(int, self.cfg.mail_summary.since.split(":"))
        since = datetime.combine(now.date() - timedelta(days=1), time(h, m))
        try:
            job = await self.manager.start(
                agent,
                with_context(
                    MAIL_TASK.format(since=f"{since:%Y-%m-%d %H:%M}"),
                    self.manager.registry,
                    self.cfg.mail_summary.context_exports,
                ),
                self.channel.name,
                await self.target(),
                quiet=True,
            )
        except DelegationError as e:
            log.warning("mail summary not started: %s", e)
            return None
        self.base_ctx.kv.set(key, job.id)
        return job.id

    async def _mail_facts(self, manual: bool) -> dict[str, Any] | None:
        """Report of today's nightly mail-sort job (started now if the scheduler has not); waits for it."""
        unavailable = {"note": "mail summary unavailable"} if manual else None
        if self.manager is None or self._mail_agent() is None:
            return unavailable
        key = f"mailjob:{self._now().date().isoformat()}"
        jid = self.base_ctx.kv.get(key) or await self._start_mail()
        if not jid:
            return unavailable
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.cfg.mail_summary.wait_minutes * 60
        while True:
            job = self.manager.store.get(jid)
            if job is None:
                return None
            if job.status not in ACTIVE:
                break
            if loop.time() >= deadline:
                return {"note": "mail summary not ready"}
            await asyncio.sleep(self.poll_seconds)
        if job.status == "done" and job.summary:
            return mail_facts(job.summary, Report.from_json(job.report_json) or parse_report(job.report))
        return {"note": "mail summary failed"}

    async def _mail_review(self) -> None:
        assert self.manager
        if await self._over_budget("mailreview"):
            return
        chat = await self.target()
        agent = self.cfg.mail_review.agent
        try:
            job = await self.manager.start(agent, MAIL_REVIEW_TASK, self.channel.name, chat)
        except DelegationError as e:
            await self._post(f"Trash review not started: {e}")
            return
        on_started = getattr(self.manager.events, "on_started", None)
        if on_started:
            await on_started(job)

    async def _delegate(self, d: DelegationRoutineConfig) -> None:
        """Start a scheduled delegation as a normal (announced, relayed) job."""
        assert self.manager
        if d.deferrable:  # A32: waits while the 5-hour window is nearly used up
            await usage_gate().wait(f"delegation:{d.name}")
        if await self._over_budget(d.name):
            return
        spec = self.manager.registry[d.agent]
        mode = d.mode if d.mode in spec.models else None
        chat = await self.target()
        try:
            goal = with_context(d.goal, self.manager.registry, d.context_exports)
            job = await self.manager.start(d.agent, goal, self.channel.name, chat, mode=mode)
        except DelegationError as e:
            await self._post(f"{d.name} not started: {e}")
            return
        if mark := getattr(self.manager.events, "mark_scheduled", None):
            mark(job)  # results finishing in quiet hours are held (notify.quiet_hours)
        on_started = getattr(self.manager.events, "on_started", None)
        if on_started:
            await on_started(job)

    # --- commands -----------------------------------------------------------------------------

    def overview(self) -> str:
        now = self._now()
        lines = []
        for b in self.builtins():
            if b.hidden:
                continue
            nxt = b.schedule.next_run(now)
            lines.append(
                f"{b.key}: {b.label} — {b.when} — next {nxt:%a %d.%m. %H:%M}"
                if nxt
                else f"{b.key}: {b.label}"
            )
        lines += [describe(r, now) for r in self.store.list()]
        return "\n".join(lines) or "No routines."

    async def run_now(self, name: str) -> str:
        name = name.strip().lower().lstrip("#")
        if name == "briefing":
            await self._report("briefing", manual=True)
        elif name == "evening":
            await self._evening_run()
        elif name == "weekly":
            await self._report(name)
        elif name == "memory_upkeep":
            if self.base_ctx.workspace is None:
                return "Memory upkeep is not available (no workspace)."
            await self._memory_upkeep(self.UPKEEP_RETRIES)  # manual: no retries
        elif name == "todos_review":
            await self._todos_review()
        elif name == "mailreview":
            if not any(b.key == "mailreview" for b in self.builtins()):
                return "Trash review is not available (needs delegation and the configured agent)."
            await self._mail_review()
        elif d := next((d for d in self.cfg.delegations if d.name == name), None):
            if not any(b.key == d.name for b in self.builtins()):
                return f"{d.name} is not available (needs delegation and agent '{d.agent}')."
            await self._delegate(d)
        elif name.isdigit() and (r := self.store.get(int(name))):
            await self._chat(r)
        else:
            return "Usage: /routine run <id|briefing|evening|weekly|memory_upkeep|mailreview>"
        return "Done."
