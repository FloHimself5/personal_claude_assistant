# ruff: noqa: E501
"""Date-night planner (R51). Fits the requesting person's OWN calendar (never the partner's), a warning hint,
a budget hint and the bucket list matches. "Ask partner" goes through the messages share point. Bookings are
hand-off links only: nothing is ever booked."""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import quote_plus

from ..core.interfaces import Card, CardButton
from .store import PrivateStore

log = logging.getLogger(__name__)

SURPRISE_TEXT = "Keep {day} evening free 😊"
DATE_REPLIES = ("Yes", "Other day", "No")


def hand_off_link(item: dict[str, Any] | None) -> str:
    """The item's own link, else a map search. A link to open, never a booking."""
    if item is None:
        return ""
    return item.get("link") or "https://www.google.com/maps/search/?api=1&query=" + quote_plus(item["title"])


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def overlaps(a0: datetime, a1: datetime, b0: Any, b1: Any, tz: Any) -> bool:
    """Does the event [b0, b1) touch [a0, a1)? All-day events (dates) block the whole day."""
    if not isinstance(b0, datetime):
        b0 = datetime.combine(b0, time(0), tzinfo=a0.tzinfo)
        b1 = datetime.combine(b1, time(0), tzinfo=a0.tzinfo)
    return b0 < a1 and b1 > a0


class DatePlans:
    """Plans of this instance (own db): proposal -> asked -> answered -> added to the calendar."""

    def __init__(self, private: PrivateStore) -> None:
        self.db = private._db
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS dateplans (id INTEGER PRIMARY KEY AUTOINCREMENT, start TEXT NOT NULL, "
            "end TEXT NOT NULL, title TEXT NOT NULL, item_id INTEGER, link TEXT NOT NULL DEFAULT '', "
            "surprise INTEGER NOT NULL DEFAULT 0, msg_id INTEGER, state TEXT NOT NULL, created TEXT NOT NULL)"
        )
        self.db.commit()

    def add(self, p: dict[str, Any], state: str, now: datetime, msg_id: int | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO dateplans (start, end, title, item_id, link, surprise, msg_id, state, created) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (p["start"], p["end"], p["title"], p.get("item_id"), p.get("link", ""), int(p.get("surprise", 0)),
             msg_id, state, now.isoformat()),
        )  # fmt: skip
        self.db.commit()
        return int(cur.lastrowid)

    def get(self, pid: int) -> dict[str, Any] | None:
        rows = self.rows("id=?", (pid,))
        return rows[0] if rows else None

    def rows(self, where: str = "1", args: tuple = ()) -> list[dict[str, Any]]:
        cur = self.db.execute(f"SELECT * FROM dateplans WHERE {where} ORDER BY id", args)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    def set(self, pid: int, **kw: Any) -> None:
        for k, v in kw.items():
            if k not in ("state", "msg_id"):
                raise ValueError(k)
            self.db.execute(f"UPDATE dateplans SET {k}=? WHERE id=?", (v, pid))
        self.db.commit()


class DatePlanner:
    def __init__(self, svc: Any) -> None:
        self.svc = svc
        self.plans = DatePlans(svc.private)

    # -- proposals -----------------------------------------------------------------------------
    async def propose(self, limit: int = 3) -> list[dict[str, Any]]:
        """Up to `limit` evenings that are free in my own calendar (and not blocked by my surprises)."""
        svc = self.svc
        cfg = svc.cfg
        now = svc.now()
        a, _, b = cfg.date_evening.partition("-")
        t0, t1 = _hhmm(a), _hhmm(b)
        horizon = now + timedelta(days=cfg.date_days + 1)
        events = []
        if svc.calendar is not None:
            events = await svc.calendar.events(now, horizon)
        busy = [(e.start, e.end) for e in events] + svc.busy_slots()
        warning = await self._warning()
        items = svc.bucket.matches()
        ideas = await self._interest_ideas()
        out: list[dict[str, Any]] = []
        for i in range(cfg.date_days + 1):
            day = now.date() + timedelta(days=i)
            start = datetime.combine(day, t0, tzinfo=now.tzinfo)
            end = datetime.combine(day, t1, tzinfo=now.tzinfo)
            if start <= now:
                continue
            if any(overlaps(start, end, b0, b1, now.tzinfo) for b0, b1 in busy):
                continue
            out.append(self._proposal(day, start, end, i, items, warning, ideas))
        out.sort(key=lambda p: (p["weekday"] not in (4, 5), p["start"]))  # Fri/Sat first
        return out[:limit]

    def _proposal(
        self, day: date, start: datetime, end: datetime, i: int, items: list, warning: str | None,
        ideas: list[str] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        item = items[i % len(items)] if items else None
        idea = None
        if ideas and (item is None or i % 2 == 1):
            idea, item = ideas[i % len(ideas)], None  # a shared-interest idea instead of the bucket pick
        bad_weather = bool(warning) and i == 0
        if item is not None and bad_weather and item["kind"] in ("activity", "trip"):
            indoor = next((x for x in items if x["kind"] in ("restaurant", "try")), None)
            item = indoor or item
        title = item["title"] if item else (idea or "Dinner out")
        if idea is None and (item is None or item["kind"] == "restaurant"):
            title += "" if bad_weather else " + walk"
        hints = [self.svc.cfg.date_budget] if self.svc.cfg.date_budget else []
        if warning and i == 0:
            hints.append(f"weather: {warning}")
        return {
            "start": start.isoformat(), "end": end.isoformat(), "weekday": day.weekday(), "day": day.strftime("%A"),
            "title": title, "item_id": item["id"] if item else None, "link": hand_off_link(item),
            "hints": hints, "weather_warning": warning if i == 0 else None,
        }  # fmt: skip

    async def _interest_ideas(self) -> list[str]:
        """Date ideas from the interests both said yes to (template, or model wording when allowed)."""
        from ..interests.ideas import date_idea, polish

        svc, lang = self.svc, self.svc.lang()
        out = []
        for it in svc.sint.shared()[:4]:
            base = date_idea(it["name"], it["kind"], lang)
            out.append(await polish(svc.oneshot, "date night", it["name"], base, lang, f"date {it['key']}"))
        return out

    async def _warning(self) -> str | None:
        fn = getattr(self.svc, "weather", None)
        if fn is None:
            return None
        try:
            return await fn()
        except Exception:  # noqa: BLE001 - weather is a hint, never a blocker
            return None

    def text(self, props: list[dict[str, Any]]) -> str:
        if not props:
            return "No free evening found in your calendar in the next days."
        lines = []
        for n, p in enumerate(props, 1):
            extra = (" (" + "; ".join(p["hints"]) + ")") if p["hints"] else ""
            link = f"\n   {p['link']}" if p["link"] else ""
            lines.append(f"{n}. {p['day']} {p['start'][11:16]}: {p['title']}{extra}{link}")
        return "\n".join(lines)

    # -- ask the partner -----------------------------------------------------------------------
    async def ask(self, proposal: dict[str, Any], surprise: bool = False) -> str:
        svc = self.svc
        messages = getattr(svc, "messages", None)
        if messages is None or svc.partner is None:
            raise ValueError("there is no partner to ask (messages share point)")
        now = svc.now()
        start = datetime.fromisoformat(proposal["start"])
        day = start.strftime("%A")
        if surprise:
            msg, _ = messages.send(svc.partner, SURPRISE_TEXT.format(day=day))
            await svc.create_surprise(
                proposal["title"], proposal["start"], "", proposal["start"], proposal["end"]
            )  # private event: the partner's planner sees busy only
            self.plans.add({**proposal, "surprise": 1}, "surprise", now, msg.id)
            return f"Kept {day} evening free for you both; {svc.person_of(svc.partner)} only got the 'keep it free' note."
        msg = messages.ask_date(svc.partner, f"Date {day}? {proposal['title']}")
        self.plans.add(proposal, "asked", now, msg.id)
        return f"Asked {svc.person_of(svc.partner)}: {day}?"

    async def poll(self) -> int:
        """Apply the partner's answers: tell the requester, offer the calendar entry on a yes."""
        svc = self.svc
        messages = getattr(svc, "messages", None)
        if messages is None:
            return 0
        n = 0
        for p in self.plans.rows("state='asked'"):
            replies = [m for m in messages.store.replies(p["msg_id"]) if m.from_instance != messages.me]
            if not replies:
                continue
            answer = replies[0].text.strip()
            who = svc.person_of(svc.partner or "")
            if answer == "Yes":
                self.plans.set(p["id"], state="yes")
                await self._offer_calendar(p, who)
            else:
                self.plans.set(p["id"], state="other" if answer == "Other day" else "no")
                text = (
                    f"{who} would like another day. Want new proposals?"
                    if answer == "Other day"
                    else f"{who} can't make it."
                )
                await svc._post(text)
            n += 1
        return n

    async def _offer_calendar(self, p: dict[str, Any], who: str) -> None:
        async def add() -> None:
            await self.add_to_calendar(p["id"])

        text = (
            f"{who} said yes: {p['title']} on {p['start'][:10]} {p['start'][11:16]}. Add it to your calendar?"
        )
        card = Card(title="Date night: yes!", subtitle=text, buttons=[CardButton("Add to calendar")])
        await self.svc._post(text, {"Add to calendar": add}, card)

    async def add_to_calendar(self, pid: int) -> str:
        p = self.plans.get(pid)
        svc = self.svc
        if p is None or p["state"] != "yes":
            raise LookupError("this date has not been confirmed by your partner")
        if svc.calendar is None:
            raise ValueError("no calendar connected")
        cal = await svc.calendar.resolve(None)
        body = {
            "summary": f"Date night: {p['title']}",
            "start": {"dateTime": p["start"]},
            "end": {"dateTime": p["end"]},
        }
        if p["link"]:
            body["description"] = p["link"]
        await svc.calendar.create(cal.id, body)
        self.plans.set(pid, state="added")
        return "Added to your calendar."
