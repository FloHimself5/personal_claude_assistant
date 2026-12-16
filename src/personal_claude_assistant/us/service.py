# ruff: noqa: E501
"""UsService: wall-safe features for a couple (questions with reveal, dates, appreciation notes, surprises).

Privacy: this module only touches ``UsStore`` (filtered by the calling instance) and ``PrivateStore`` (own db).
It never reads another instance's workspace, memory or data folder; nothing from the partner reaches the
model except what the store hands this instance (rows visible to it)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta
from typing import Any

from ..core.interfaces import Card, CardButton, CardSection
from ..core.quiet import QuietHours, parse_hhmm
from . import pool
from .bucket import Bucket
from .dateplan import DatePlanner
from .sinterests import SharedInterests
from .store import PrivateStore, UsStore

log = logging.getLogger(__name__)

Post = Callable[..., Awaitable[Any]]
FREQS = ("daily", "3x", "weekly", "off")
KINDS = ("anniversary", "birthday", "trip", "concert", "other")
YEARLY_KINDS = ("anniversary", "birthday")
GIFT_KINDS = ("anniversary", "birthday")
MAX_TEXT = 1000
MAX_TITLE = 120


def slot_day(freq: str, d: date) -> bool:
    if freq == "daily":
        return True
    if freq == "3x":
        return d.weekday() in (0, 2, 4)
    if freq == "weekly":
        return d.weekday() == 6
    return False


def parse_date(text: str, today: date) -> tuple[int | None, int, int]:
    """(year or None, month, day) from ``YYYY-MM-DD``, ``MM-DD``, ``DD.MM.YYYY`` or ``DD.MM.``."""
    t = text.strip().rstrip(".")
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
    elif m := re.fullmatch(r"(\d{1,2})-(\d{1,2})", t):
        y, mo, d = None, int(m[1]), int(m[2])
    elif m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", t):
        y, mo, d = int(m[3]), int(m[2]), int(m[1])
    elif m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})", t):
        y, mo, d = None, int(m[2]), int(m[1])
    else:
        raise ValueError(f"bad date {text!r}; use YYYY-MM-DD, MM-DD or DD.MM.YYYY")
    try:
        date(y or 2000, mo, d)  # 2000 is a leap year: 02-29 is fine without a year
    except ValueError as e:
        raise ValueError(f"bad date {text!r}") from e
    return y, mo, d


def _on(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError:  # Feb 29 in a common year
        return date(year, 2, 28)


def next_occurrence(row: dict[str, Any], today: date) -> date | None:
    """Next date of an entry on or after `today` (None: a one-off date that is past)."""
    if row["yearly"]:
        this = _on(today.year, row["month"], row["day"])
        return this if this >= today else _on(today.year + 1, row["month"], row["day"])
    y = row["year"] or today.year
    d = _on(y, row["month"], row["day"])
    return d if d >= today else None


class UsService:
    def __init__(
        self,
        store: UsStore,
        private: PrivateStore,
        me: str,
        members: dict[str, str],
        post: Post | None,
        cfg: Any,
        tz: Any = None,
        calendar: Any = None,
        quiet: QuietHours | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.store, self.private, self.me = store, private, me
        self.members = dict(members)
        """Member instance name -> person name (this instance included)."""
        self.person = self.members.get(me) or me.capitalize()
        self.post, self.cfg, self.tz, self.calendar, self.quiet = post, cfg, tz, calendar, quiet
        self._now = now_fn
        self.answering = False
        """The user pressed "Answer": their next message is the answer (`turn_context`)."""
        self.messages: Any = None
        """The messages service (set by the feature; None: no "ask partner")."""
        self.weather: Callable[[], Awaitable[str | None]] | None = None
        """A weather/warning line for today, or None (set by the feature)."""
        self.presence: Any = None
        """us/presence.Presence (set by the feature; None: no presence sharing)."""
        self.bucket = Bucket(store, list(self.members), getattr(cfg, "bucket_match", "yes"))
        self.sint = SharedInterests(store, list(self.members))
        self.interests: Any = None
        """The interests service (set by the feature; None: kinds are guessed, nothing is looked up)."""
        self.oneshot: Any = None
        """(prompt, ref) -> text, the model for idea wording (set by the feature; None: templates only)."""
        self.planner = DatePlanner(self)

    # -- basics --------------------------------------------------------------------------------
    def now(self) -> datetime:
        return self._now() if self._now else datetime.now(self.tz).astimezone(self.tz)

    @property
    def partner(self) -> str | None:
        return next((n for n in self.members if n != self.me), None)

    def person_of(self, name: str) -> str:
        return self.members.get(name) or name.capitalize()

    @property
    def paused(self) -> bool:
        return self.store.setting(self.me, "paused") == "1"

    def set_paused(self, on: bool) -> None:
        self.store.set_setting("paused", "1" if on else "0")

    async def _post(
        self, text: str, actions: Any = None, card: Card | None = None, importance: str = "normal"
    ) -> None:
        if self.post is None:
            return
        await self.post(text, actions, card=card, importance=importance, once=True)

    # -- shared interests (C8) -----------------------------------------------------------------
    def propose_interest(self, name: str, kind: str = "") -> str:
        """Offer an interest as shared; it is shared once the partner confirms too."""
        if not kind and self.interests is not None:
            mine = self.interests.store.find(name)
            kind = mine.kind if mine else ""
        row, shared = self.sint.propose(name, kind, self.now())
        self.sync_interest_scopes()
        if shared:
            return f"{row['name']} is a shared interest now."
        if self.partner:
            self.store.log_cross(self.now(), "interest", f"proposed sharing: {row['name']}", to=self.partner)
        who = self.person_of(self.partner) if self.partner else "the other one"
        if self.lang() == "de":
            return f"Ich frage {who}, ob {row['name']} ein gemeinsames Interesse sein soll."
        return f"I'll ask {who} whether {row['name']} should be a shared interest."

    def sync_interest_scopes(self) -> None:
        """Mirror "shared" into my local interests store (scope us / me); nothing is sent anywhere."""
        if self.interests is not None:
            self.interests.sync_shared({r["key"] for r in self.sint.shared()})

    def shared_overview(self) -> dict[str, Any]:
        """For the app: shared, waiting and declined (name + kind + status only)."""
        self.sync_interest_scopes()

        def rows(src: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [{"key": r["key"], "name": r["name"], "kind": r["kind"]} for r in src]

        return {
            "shared": rows(self.sint.shared()),
            "waiting": rows(self.sint.waiting()),
            "declined": rows(self.sint.declined()),
        }

    async def ask_interest_proposals(self) -> int:
        """Ask me (Yes/No card) about the partner's new proposals; each only once."""
        self.sint.expire(self.now())
        self.sync_interest_scopes()
        n = 0
        for r in self.sint.pending():
            if self.sint.asked(r["key"]):
                continue
            self.sint.mark_asked(r["key"])
            await self._post_interest_card(r)
            n += 1
        return n

    async def _post_interest_card(self, r: dict[str, Any]) -> None:
        de = self.lang() == "de"
        who = self.person_of(r["owner"])
        title = "Gemeinsames Interesse?" if de else "Shared interest?"
        text = (
            f"{who} möchte {r['name']} als gemeinsames Interesse teilen. Nur wenn ihr beide Ja sagt, wird es geteilt."
            if de
            else f"{who} would like to share {r['name']} as a joint interest. It is only shared if you both say yes."
        )
        yes, no = ("Ja", "Nein") if de else ("Yes", "No")

        async def accept() -> None:
            self.sint.confirm(r["key"], self.now())
            self.sync_interest_scopes()
            self.store.log_cross(self.now(), "interest", f"shared interest: {r['name']}", to=r["owner"])
            await self._post("Geteilt." if de else "Shared.")

        async def decline() -> None:
            self.sint.decline(r["key"], self.now())
            self.store.log_cross(self.now(), "interest", f"declined sharing: {r['name']}", to=r["owner"])
            await self._post("Okay, nicht geteilt." if de else "Okay, not shared.")

        card = Card(title=title, subtitle=text, buttons=[CardButton(yes), CardButton(no)])
        await self._post(f"{title} {text}", {yes: accept, no: decline}, card)

    def unshare_interest(self, name: str) -> str:
        hit = self.sint.unshare(name)
        self.sync_interest_scopes()
        de = self.lang() == "de"
        if hit is None:
            return "Dazu habe ich nichts Geteiltes." if de else "No shared interest of yours matches that."
        return f"{hit['name']} wird nicht mehr geteilt." if de else f"{hit['name']} is no longer shared."

    async def gift_ideas_for(self, name: str) -> list[str]:
        """Gift ideas from the shared interests, only for my partner (their consented side); else none."""
        p = self.partner
        if p is None or not name.strip():
            return []
        if name.strip().lower() not in (self.person_of(p).lower(), p.lower()):
            return []
        from ..interests.ideas import gift_idea, polish

        lang = self.lang()
        out = []
        for it in self.sint.shared()[:3]:
            base = gift_idea(it["name"], it["kind"], lang)
            out.append(await polish(self.oneshot, "gift", it["name"], base, lang, f"gift {it['key']}"))
        return out

    # -- important dates (C20) -----------------------------------------------------------------
    def add_date(
        self,
        title: str,
        when: str,
        kind: str = "other",
        yearly: bool | None = None,
        leads: list[int] | None = None,
        shared: bool = False,
    ) -> int:
        title = " ".join(title.split())
        if not title or len(title) > MAX_TITLE:
            raise ValueError("the date needs a short title")
        kind = kind.strip().lower() or "other"
        if kind not in KINDS:
            raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
        year, month, day = parse_date(when, self.now().date())
        yearly = kind in YEARLY_KINDS if yearly is None else yearly
        if not yearly and year is None:
            raise ValueError("a one-off date needs the year (YYYY-MM-DD)")
        leads = sorted(
            {int(x) for x in (leads if leads is not None else self.cfg.lead_days) if int(x) > 0}, reverse=True
        )
        row = {
            "title": title,
            "kind": kind,
            "year": year,
            "month": month,
            "day": day,
            "yearly": yearly,
            "leads": leads,
        }
        return self.store.add_date(row, shared and self.partner is not None, self.now(), self.partner or "")

    def countdowns(self, today: date | None = None, horizon: int = 366) -> list[dict[str, Any]]:
        today = today or self.now().date()
        out = []
        for r in self.store.dates():
            occ = next_occurrence(r, today)
            if occ is None or (occ - today).days > horizon:
                continue
            years = occ.year - r["year"] if r["yearly"] and r["year"] else None
            out.append(
                {
                    "id": r["id"], "title": r["title"], "kind": r["kind"], "date": occ.isoformat(),
                    "days": (occ - today).days, "years": years, "shared": r["visible_to"] == "both",
                    "mine": r["owner"] == self.me,
                }
            )  # fmt: skip
        return sorted(out, key=lambda c: (c["days"], c["id"]))

    @staticmethod
    def countdown_line(c: dict[str, Any]) -> str:
        n = c["days"]
        when = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"
        yrs = f" ({c['years']}.)" if c.get("years") else ""
        return f"{c['title']}{yrs} {when}"

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        if self.paused or self.cfg.today_days <= 0:
            return []
        out = []
        for c in self.countdowns(now.date(), self.cfg.today_days)[:3]:
            out.append(
                {
                    "time": None,
                    "kind": "us",
                    "title": "💛 " + self.countdown_line(c),
                    "detail": c["date"],
                    "done": False,
                }
            )
        return out

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        """Dates coming up on the `days` days from `start` (the app's "This week" card)."""
        if self.paused or days <= 0:
            return []
        return [
            {"date": c["date"], "time": None, "kind": "us",
             "title": "💛 " + c["title"] + (f" ({c['years']}.)" if c.get("years") else ""), "detail": ""}
            for c in self.countdowns(start, days - 1)
        ]  # fmt: skip

    def due_reminders(self, today: date) -> list[tuple[dict[str, Any], int, date]]:
        """(row, lead, occurrence) due today for this instance's person (own dates and shared ones)."""
        out = []
        for r in self.store.dates():
            if r["owner"] != self.me and r["visible_to"] != "both":
                continue
            occ = next_occurrence(r, today)
            if occ is None:
                continue
            n = (occ - today).days
            if (n == 0 or n in r["leads"]) and not self.store.reminded(r["id"], occ.isoformat(), n):
                out.append((r, n, occ))
        return out

    async def remind_dates(self, now: datetime) -> int:
        if now.hour < self.cfg.remind_hour:
            return 0
        sent = 0
        for r, n, occ in self.due_reminders(now.date()):
            if n == 0:
                text = f"🎉 Today: {r['title']}"
            else:
                gift = " Time to think about a gift?" if r["kind"] in GIFT_KINDS else ""
                text = f"📅 {r['title']} in {n} days ({occ:%d.%m.}).{gift}"
            await self._post(text, card=Card(title=text, accent="ok", kind="quiet"), importance="low")
            self.store.mark_reminded(r["id"], occ.isoformat(), n)
            sent += 1
        return sent

    # -- question with reveal (C01) ------------------------------------------------------------
    def freq_of(self, name: str) -> str:
        return self.store.setting(name, "q_freq", "off")

    def set_frequency(self, freq: str, at: str | None = None) -> str:
        freq = freq.lower()
        if freq not in FREQS:
            raise ValueError(f"frequency must be one of: {', '.join(FREQS)}")
        self.store.set_setting("q_freq", freq, shared=True)  # the schedule must be computable by both
        if at:
            parse_hhmm(at)
            self.store.set_setting("q_time", at)
        return freq

    def question_time(self) -> time:
        return parse_hhmm(self.store.setting(self.me, "q_time") or self.cfg.question_time)

    def lang(self) -> str:
        return self.store.setting(self.me, "lang") or self.cfg.language

    def question_due(self, day: date) -> bool:
        """A question is asked on days that fit everyone's frequency (so there is always someone to reveal to)."""
        if len(self.members) < 2:
            return False
        return all(slot_day(self.freq_of(n), day) for n in self.members)

    def _question_text(self, qid: str) -> str:
        q = pool.get(qid)
        return q.text(self.lang()) if q else qid

    async def ask_if_due(self, now: datetime) -> bool:
        day = now.date()
        if not self.question_due(day):
            return False
        qdate = day.isoformat()
        qid = self.store.question_for(qdate)
        if qid is None:
            q = pool.pick(day, self.store.asked_ids(pool.since(day)))
            if q is None:
                return False
            qid = self.store.put_question(qdate, q.id)
        st = self.store.qstate(qdate)
        if st is None:
            if now.time() < self.question_time():
                return False
            await self._post_question(qdate, qid)
            self.store.set_qstate(qdate, "asked", now)
            return True
        if st["state"] == "asked" and not st["reasked"]:
            asked = datetime.fromisoformat(st["asked_at"])
            if now - asked >= timedelta(hours=self.cfg.reask_hours):
                await self._post_question(qdate, qid, again=True)
                self.store.set_qstate(qdate, "asked", now, reasked=1)
                return True
        return False

    async def _post_question(self, qdate: str, qid: str, again: bool = False) -> None:
        text = self._question_text(qid)
        title = "💛 Still thinking about it?" if again else "💛 Question for you two"
        card = Card(title=title, subtitle=text, buttons=[CardButton("Answer"), CardButton("Skip")])

        async def answer() -> None:
            self.answering = True
            await self._post(
                "Just write your answer here; the other one sees it only once you both answered."
            )

        async def skip() -> None:
            self.skip()

        await self._post(f"{title}: {text}", {"Answer": answer, "Skip": skip}, card)

    async def answer(self, text: str) -> str:
        text = text.strip()
        if not text or len(text) > MAX_TEXT:
            raise ValueError(f"the answer needs 1-{MAX_TEXT} characters")
        qdate = self.store.open_question_date()
        if qdate is None:
            raise LookupError("there is no open question right now")
        qid = self.store.question_for(qdate) or ""
        now = self.now()
        self.store.put_answer(qdate, qid, text, now)
        self.store.set_qstate(qdate, "answered", now)
        self.answering = False
        if self.store.reveal_answers(qdate, list(self.members), now):
            await self.announce_reveals()
            return "Saved. You both answered, so the answers are revealed."
        return "Saved. The other one sees it only once they answered as well."

    def skip(self) -> str:
        qdate = self.store.open_question_date()
        self.answering = False
        if qdate is None:
            return "Nothing to skip."
        self.store.set_qstate(qdate, "skipped", self.now())  # silent: the partner never learns
        return "Skipped."

    async def announce_reveals(self) -> int:
        n = 0
        for r in self.store.revealed_unseen():
            lines = [
                f"{self.person_of(o)}: {t}"
                for o, t in sorted(r["answers"].items(), key=lambda kv: kv[0] != self.me)
            ]
            q = self._question_text(r["qid"])
            card = Card(title="💛 You both answered", subtitle=q, sections=[CardSection("Answers", lines)])
            await self._post("💛 You both answered: " + q + "\n" + "\n".join(lines), card=card)
            self.store.mark_seen("reveal", r["qdate"])
            n += 1
        return n

    async def turn_context(self) -> str | None:
        if not self.answering:
            return None
        qdate = self.store.open_question_date()
        if qdate is None:
            self.answering = False
            return None
        q = self._question_text(self.store.question_for(qdate) or "")
        return f'[us: the user is answering "{q}". If their message is the answer call us_question_answer with their words; if they decline call us_question_answer with skip=true.]'

    # -- appreciation notes (C31) --------------------------------------------------------------
    def send_note(self, text: str) -> str:
        text = text.strip()
        if not text or len(text) > MAX_TEXT:
            raise ValueError(f"the note needs 1-{MAX_TEXT} characters")
        partner = self.partner
        if partner is None:
            raise LookupError("there is no partner in the share point")
        now = self.now()
        self.store.add_note(partner, text, now)
        self.store.log_cross(now, "thanks", text, to=partner)
        return f"I will pass it on to {self.person_of(partner)} at a calm moment."

    def _night(self, now: datetime) -> bool:
        return QuietHours(self.cfg.night_start, self.cfg.night_end).active(now)

    async def calm(self, now: datetime) -> bool:
        if self._night(now) or (self.quiet is not None and self.quiet.active(now)):
            return False
        if self.calendar is not None:
            try:
                evs = await self.calendar.events(now, now + timedelta(minutes=5))
                if any(isinstance(e.start, datetime) for e in evs):
                    return False
            except Exception:  # noqa: BLE001 - a calendar outage must not hold back thanks forever
                log.warning("us: calendar check failed")
        return True

    async def deliver_notes(self, now: datetime) -> int:
        n = 0
        for note in self.store.inbox():
            if not await self.calm(now):
                break
            who = self.person_of(note["owner"])
            text = f"💛 from {who}: {note['text']}"
            await self._post(text, card=Card(title=f"💛 from {who}", subtitle=note["text"], accent="ok"))
            self.store.mark_note_delivered(note["id"], now)
            n += 1
        return n

    async def weekly_prompt(self, now: datetime) -> bool:
        if not self.cfg.appreciation_prompt or self.partner is None or now.weekday() != 6:
            return False
        if now.time() < self.question_time():
            return False
        key = f"{now.isocalendar().year}-{now.isocalendar().week}"
        if self.store.is_seen("prompt", key):
            return False
        self.store.mark_seen("prompt", key)
        await self._post(
            f"Anything you appreciated about {self.person_of(self.partner)} this week? Tell me and I will pass it on "
            "at a calm moment, or ignore this.", importance="low"
        )  # fmt: skip
        return True

    # -- surprise mode (C61) -------------------------------------------------------------------
    async def create_surprise(
        self, title: str, reveal_at: str, notes: str = "", event_start: str = "", event_end: str = ""
    ) -> int:
        """Stored only in this instance's private db. A linked calendar event gets ``visibility: private``
        (others see busy, not the title). TODO(expenses): the expenses feature has no "hidden until" field yet;
        once it has one, hold surprise expenses until `reveal_at`. Planner (C10): use `busy_slots()`."""
        title = " ".join(title.split())
        if not title or len(title) > MAX_TITLE:
            raise ValueError("the surprise needs a short title")
        reveal = self._parse_dt(reveal_at)
        events: list[dict[str, str]] = []
        slots: list[list[str]] = []
        if event_start:
            start = self._parse_dt(event_start)
            end = self._parse_dt(event_end) if event_end else start + timedelta(hours=1)
            if end <= start:
                raise ValueError("the event must end after it starts")
            slots.append([start.isoformat(), end.isoformat()])
            if self.calendar is not None:
                cal = await self.calendar.resolve(None)
                body = {
                    "summary": title,
                    "visibility": "private",
                    "transparency": "opaque",
                    "start": {"dateTime": start.isoformat()},
                    "end": {"dateTime": end.isoformat()},
                }
                ev = await self.calendar.create(cal.id, body)
                events.append({"cal": cal.id, "event": ev.id})
        return self.private.add(title, reveal.isoformat(), notes.strip(), events, slots)

    def _parse_dt(self, text: str) -> datetime:
        try:
            dt = datetime.fromisoformat(text.strip())
        except ValueError as e:
            raise ValueError(f"bad time {text!r}; use YYYY-MM-DD or YYYY-MM-DD HH:MM") from e
        return dt if dt.tzinfo else dt.replace(tzinfo=self.now().tzinfo)

    def busy_slots(self) -> list[tuple[datetime, datetime]]:
        """Open surprises' slots: the date-night planner (C10) treats them as busy."""
        return [
            (datetime.fromisoformat(a), datetime.fromisoformat(b))
            for s in self.private.open()
            for a, b in s["slots"]
        ]

    async def check_surprises(self, now: datetime) -> int:
        n = 0
        for s in self.private.open():
            if datetime.fromisoformat(s["reveal_at"]) > now:
                continue
            if s["snooze_until"] and datetime.fromisoformat(s["snooze_until"]) > now:
                continue
            self.private.snooze(
                s["id"], (now + timedelta(hours=2)).isoformat()
            )  # asked again later until decided

            async def reveal(sid: int = s["id"]) -> None:
                await self.reveal_surprise(sid)

            async def later(sid: int = s["id"]) -> None:
                self.private.snooze(sid, (self.now() + timedelta(hours=24)).isoformat())

            card = Card(
                title="🎁 Reveal now?",
                subtitle=s["title"],
                buttons=[CardButton("Reveal now"), CardButton("Later")],
            )
            await self._post(f"🎁 Reveal now? {s['title']}", {"Reveal now": reveal, "Later": later}, card)
            n += 1
        return n

    async def reveal_surprise(self, sid: int) -> str:
        s = self.private.get(sid)
        if s is None or s["revealed_at"]:
            raise LookupError(f"no open surprise #{sid}")
        now = self.now()
        for ev in s["events"]:
            try:
                await self.calendar.update(ev["cal"], ev["event"], {"visibility": "default"})
            except Exception:  # noqa: BLE001 - revealing must not fail on a calendar hiccup
                log.warning("us: could not unhide calendar event")
        self.private.mark_revealed(sid, now.isoformat())
        if self.partner is not None:
            text = f"🎁 Surprise: {s['title']}"
            self.store.add_note(self.partner, text, now, kind="surprise")
            self.store.log_cross(now, "surprise", text, to=self.partner)
        return "Revealed."

    # -- commands ------------------------------------------------------------------------------
    def status(self) -> str:
        p = self.partner
        lines = [
            f"Us: {self.person}" + (f" and {self.person_of(p)}" if p else " (no partner in the share point)"),
            "Paused: " + ("yes (/us pause off)" if self.paused else "no"),
            f"Questions: you {self.freq_of(self.me)}"
            + (f", {self.person_of(p)} {self.freq_of(p)}" if p else ""),
            f"Dates: {len(self.countdowns())} upcoming, surprises: {len(self.private.open())} (only you can see them)",
            f"Notes waiting for you: {len(self.store.inbox())}",
        ]
        if self.presence is not None and p:
            lines.append("Presence: " + self.presence.partner_line() + " (/presence)")
        return "\n".join(lines)

    def log_text(self, limit: int = 15) -> str:
        rows = self.store.crossings(limit)
        if not rows:
            return "Nothing has crossed between you two yet."
        out = []
        for r in rows:
            direction = f"{self.person_of(r['owner'])} -> {self.person_of(r['to_instance'])}"
            out.append(f"{r['at'][:16].replace('T', ' ')} {direction} [{r['kind']}] {r['summary']}")
        return "\n".join(out)

    def dates_text(self) -> str:
        cs = self.countdowns()
        if not cs:
            return "No dates yet. /us date <YYYY-MM-DD or MM-DD> <title> [kind]"
        return "\n".join(f"#{c['id']} {c['date']} {self.countdown_line(c)} [{c['kind']}]" for c in cs)

    async def command(self, _msg: object, arg: str) -> str:
        verb, _, rest = arg.strip().partition(" ")
        rest = rest.strip()
        try:
            if verb == "pause":
                self.set_paused(rest != "off")
                return (
                    "Us: back on."
                    if rest == "off"
                    else "Us is paused: no questions, reminders or notes until /us pause off."
                )
            if verb == "log":
                return self.log_text()
            if verb == "dates":
                return self.dates_text()
            if verb == "date":
                when, _, tail = rest.partition(" ")
                head, _, last = tail.rpartition(" ")
                kind, title = (last.lower(), head) if head and last.lower() in KINDS else ("other", tail)
                i = self.add_date(title, when, kind)
                return f"Saved date #{i}."
            if verb == "remove" and rest.isdigit():
                return "Removed." if self.store.remove_date(int(rest)) else "No such date of yours."
            if verb == "questions":
                f, _, at = rest.partition(" ")
                if not f:
                    return f"Questions: {self.freq_of(self.me)} (daily|3x|weekly|off [HH:MM])"
                return f"Questions: {self.set_frequency(f, at.strip() or None)}."
            if verb == "lang" and rest in ("en", "de"):
                self.store.set_setting("lang", rest)
                return "Language set."
            if verb == "answer":
                return await self.answer(rest)
            if verb == "skip":
                return self.skip()
            if verb == "bucket":
                sub, _, arg2 = rest.partition(" ")
                if sub == "add":
                    return f"Added #{self.bucket.add(arg2, 'try', self.now())}."
                if sub in ("matches", ""):
                    return self.bucket.matches_text()
                if sub == "done":
                    ref, _, note = arg2.partition(" ")
                    item = self.bucket.find(ref)
                    if item is None:
                        return "No such idea."
                    self.bucket.done(item["id"], self.now(), note)
                    return "Ticked off."
                return "/us bucket add <idea> | matches | done <id> [note]"
            if verb == "interest":
                return self.propose_interest(rest) if rest else self.sint.text()
            if verb == "interests":
                return self.sint.text()
            if verb == "unshare":
                return self.unshare_interest(rest)
            if verb in ("thanks", "danke"):
                return self.send_note(rest)
        except (ValueError, LookupError) as e:
            return f"Error: {e}"
        return (
            self.status()
            + "\n\n/us pause [off] | log | dates | date <when> <title> | remove <id> | questions daily|3x|weekly|off [HH:MM] | answer <text> | skip | thanks <text> | interest <name> | interests | unshare <name> | lang en|de"
        )

    # -- background ----------------------------------------------------------------------------
    async def tick(self) -> None:
        if self.presence is not None:  # its own opt-in and pause, independent of /us pause
            try:
                await self.presence.tick()
            except Exception:
                log.exception("us: presence step failed")
        if self.paused:
            return
        now = self.now()
        for step in (
            self.announce_reveals, lambda: self.ask_if_due(now), lambda: self.remind_dates(now),
            lambda: self.deliver_notes(now), lambda: self.check_surprises(now), lambda: self.weekly_prompt(now),
            self.planner.poll, self.ask_interest_proposals,
        ):  # fmt: skip
            try:
                await step()
            except Exception:
                log.exception("us: step failed")

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.cfg.poll_seconds)
            except TimeoutError:
                pass
