"""Calendar and travel automations on the autonomy framework. Defaults: all "tell" (do it, one line, Undo).

- ``travel.block`` (A19): an own calendar event with a place away from home gets a "Travel" block before it
  (duration from the car route, else the next connections; buffer on top). Moved event: the block moves with
  it. Never on shared or other people's calendars. Undo deletes the block (or moves it back).
- ``travel.commute_check`` (A21): on workdays shortly before the usual leave time, one line only when the
  commute is off (traffic, train delay) with an earlier leave time. Silent when normal. Nothing to undo.
- ``travel.trip_prep`` (A23): a multi-day event away -> ~3 days before, a packing list (template + weather)
  and a few todos (check-in, documents). Undo removes the list and the todos.
- ``birthdays.gift_prep`` (A24): ~10 days before a birthday, a todo with gift ideas: saved ideas, notes and
  memory first (local); one small generic model call only when ideas are missing and the budget allows.

Payloads and titles hold event ids, times and names from your own data; nothing is sent out except the
optional generic gift-idea prompt (no name, no personal notes)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from ..commute.service import day_matches
from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from .store import TravelStore

log = logging.getLogger(__name__)

BLOCK = "travel.block"
COMMUTE = "travel.commute_check"
TRIP = "travel.trip_prep"
GIFT = "birthdays.gift_prep"

KINDS = {
    BLOCK: ActionKind(BLOCK, reversible=True, max_level="tell", default_level="tell",
                      title="Travel blocks before events away", max_per_day=20),
    COMMUTE: ActionKind(COMMUTE, reversible=False, harmless=True, max_level="tell", default_level="tell",
                        title="Morning commute check", max_per_day=2),
    TRIP: ActionKind(TRIP, reversible=True, max_level="tell", default_level="tell",
                     title="Trip prep: packing list and todos", max_per_day=5),
    GIFT: ActionKind(GIFT, reversible=True, max_level="tell", default_level="tell",
                     title="Birthday gift ideas as a todo", max_per_day=10),
}  # fmt: skip

TRAVEL_PREFIX = "Travel"
_NOT_PLACE = re.compile(
    r"https?://|zoom|teams|meet\.|webex|skype|online|video|call|remote|home|zuhause", re.I
)
_TRIP_WORDS = re.compile(
    r"\b(trip|flight|flug|hotel|vacation|holiday|urlaub|reise|journey|weekend away|city break|camping)\b",
    re.I,
)
_GIFT_WORDS = re.compile(r"gift|geschenk|present|idea|idee|wish|wunsch|birthday|geburtstag", re.I)
GIFT_PROMPT = (
    "Suggest {n} short gift ideas (max 8 words each) for an adult's birthday, mixed budget. "
    "One idea per line, no numbering, no extra text."
)
Oneshot = Callable[[str, str], Awaitable[str]]
WeatherFn = Callable[[], Awaitable[dict[str, Any] | None]]


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


def _stamp(d: datetime, tz: Any) -> str:
    return (d.astimezone(tz) if tz else d).strftime("%Y-%m-%d %H:%M")


def _day(x: datetime | date) -> date:
    return x.date() if isinstance(x, datetime) else x


class TravelAuto:
    def __init__(
        self,
        cfg: Any,  # config.TravelAutoConfig
        store: TravelStore,
        *,
        calendar: Any = None,
        driving: Any = None,
        transit: Any = None,
        commute: Any = None,
        todos: Any = None,
        lists: Any = None,
        birthdays: Any = None,
        notes: Any = None,
        warnings: Any = None,
        weather: WeatherFn | None = None,
        memory_search: Callable[[str], list[str]] | None = None,
        oneshot: Oneshot | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.cfg, self.store = cfg, store
        self.calendar, self.driving, self.transit, self.commute = calendar, driving, transit, commute
        self.todos, self.lists, self.birthdays, self.notes = todos, lists, birthdays, notes
        self.warnings, self.weather, self.memory_search, self.oneshot = (
            warnings,
            weather,
            memory_search,
            oneshot,
        )
        self._now = now or (lambda: datetime.now().astimezone())
        for name, (do, undo) in {
            BLOCK: (self._block_do, self._block_undo),
            COMMUTE: (self._noop, None),
            TRIP: (self._trip_do, self._trip_undo),
            GIFT: (self._gift_do, self._gift_undo),
        }.items():
            register_kind(KINDS[name], do, undo)

    # ---- helpers -----------------------------------------------------------------------------
    @staticmethod
    def _on(kind: str) -> bool:
        auto = autonomy()
        return auto is not None and auto.policy.level_of(kind) != "off"

    @staticmethod
    async def _propose(kind: str, payload: dict[str, Any], title: str, source: str) -> Any:
        auto = autonomy()
        return await auto.propose(kind, payload, title=title, source=source) if auto else None

    @property
    def tz(self) -> Any:
        return getattr(self.calendar, "tz", None) or self._now().tzinfo

    def now(self) -> datetime:
        n = self._now()
        return n if n.tzinfo else n.astimezone()

    async def _own_cal_id(self) -> str | None:
        """The user's own (primary) calendar; None when it can't be told (then nothing is written)."""
        resolve = getattr(self.calendar, "resolve", None)
        if resolve is None:
            return None
        try:
            return str((await resolve(None)).id)
        except Exception:  # noqa: BLE001
            return None

    async def _own_events(self, start: datetime, end: datetime) -> list[Any]:
        own = await self._own_cal_id()
        if own is None or self.calendar is None:
            return []
        try:
            events = await self.calendar.events(start, end)
        except Exception as e:  # noqa: BLE001 - calendar down: next round
            log.info("travel auto: calendar unavailable (%s)", type(e).__name__)
            return []
        return [e for e in events if e.calendar_id == own]

    # ---- A19 travel blocks -----------------------------------------------------------------------
    async def _minutes_to(self, place: str, arrive: datetime) -> int | None:
        """Travel minutes (car first, then the next connection), None = unknown or at home."""
        if self.driving is not None:
            try:
                _, res = await self.driving.drive_time(place, "", arrive.strftime("%Y-%m-%dT%H:%M"))
            except Exception as e:  # noqa: BLE001
                log.info("travel auto: car route failed (%s)", type(e).__name__)
                res = None
            if res is not None:
                if res.route.length_m < 500:
                    return None
                return max(1, round(res.route.travel_s / 60))
        t = self.transit
        if t is not None:
            try:
                origin, dest = await t.origin(), await t.resolve(place)
                if origin is not None and dest is not None:
                    for j in await t.client.journeys(origin, dest, arrival=arrive, departure=None, results=1):
                        if j.departure and j.arrival and not j.cancelled:
                            return max(1, round((j.arrival - j.departure).total_seconds() / 60))
            except Exception as e:  # noqa: BLE001
                log.info("travel auto: transit failed (%s)", type(e).__name__)
        return None

    async def travel_blocks(self) -> int:
        """Propose a block for each upcoming own event away from home (new, or moved). Returns proposals."""
        if self.calendar is None or not self._on(BLOCK):
            return 0
        now = self.now()
        sent = 0
        for e in await self._own_events(now, now + timedelta(hours=self.cfg.travel_lookahead_hours)):
            loc = (e.location or "").strip()
            if e.all_day or not loc or _NOT_PLACE.search(loc) or e.title.startswith(TRAVEL_PREFIX):
                continue
            if e.start <= now:
                continue
            start = e.start.isoformat()
            rec = self.store.get(f"block:{e.id}")
            if rec and rec.get("event_start") == start:
                continue
            if not self.store.mark(f"asked:{e.id}|{start}"):
                continue
            mins = await self._minutes_to(loc, e.start)
            if mins is None:
                self.store.delete(f"asked:{e.id}|{start}")  # try again next round
                continue
            mins += self.cfg.travel_buffer_min
            if mins < self.cfg.travel_min_minutes:
                continue
            mins = -(-mins // 5) * 5
            payload: dict[str, Any] = {
                "event_id": e.id, "event_start": start, "title": f"{TRAVEL_PREFIX}: {e.title}",
                "start": _stamp(e.start - timedelta(minutes=mins), self.tz), "end": _stamp(e.start, self.tz),
            }  # fmt: skip
            if rec:
                payload.update(block_id=rec["block_id"], old_start=rec["start"], old_end=rec["end"],
                               old_event_start=rec["event_start"])  # fmt: skip
                title = f"{e.title} moved: travel block moved to {payload['start'][11:]} ({mins} min)"
            else:
                title = f"Travel block {payload['start'][11:]}-{payload['end'][11:]} before {e.title}"
            await self._propose(BLOCK, payload, title, f"calendar:{e.id}")
            sent += 1
        return sent

    async def _block_do(self, p: dict[str, Any]) -> dict[str, Any]:
        from ..tools.calendar import calendar_add, calendar_update

        if p.get("block_id"):
            out = await calendar_update(
                self.calendar,
                {"id": p["block_id"], "start": p["start"], "end": p["end"], "confirm": True},
                None,
            )
            if out.startswith("Error"):
                raise RuntimeError(out)
            block_id = p["block_id"]
            undo = {"update": True, "block_id": block_id, "event_id": p["event_id"], "start": p["old_start"],
                    "end": p["old_end"], "event_start": p["old_event_start"]}  # fmt: skip
        else:
            out = await calendar_add(
                self.calendar,
                {"title": p["title"], "start": p["start"], "end": p["end"], "confirm": True},
                None,
            )  # own (default) calendar, never guests
            m = re.search(r"\[([^\]]+)\]", out)
            if out.startswith("Error") or not m:
                raise RuntimeError(out)
            block_id = m.group(1)
            undo = {"block_id": block_id, "event_id": p["event_id"]}
        self.store.set(
            f"block:{p['event_id']}",
            {"block_id": block_id, "start": p["start"], "end": p["end"], "event_start": p["event_start"]},
        )
        return {"undo": undo}

    async def _block_undo(self, p: dict[str, Any]) -> None:
        from ..tools.calendar import calendar_delete, calendar_update

        if p.get("update"):
            out = await calendar_update(
                self.calendar,
                {"id": p["block_id"], "start": p["start"], "end": p["end"], "confirm": True},
                None,
            )
            if not out.startswith("Error"):
                self.store.set(
                    f"block:{p['event_id']}",
                    {"block_id": p["block_id"], "start": p["start"], "end": p["end"],
                     "event_start": p["event_start"]},
                )  # fmt: skip
        else:
            out = await calendar_delete(self.calendar, {"id": p["block_id"], "confirm": True}, None)
            if not out.startswith("Error"):
                self.store.delete(f"block:{p['event_id']}")
        if out.startswith("Error"):
            raise RuntimeError(out)

    # ---- A21 morning commute check ---------------------------------------------------------------
    def _leave_dt(self, now: datetime) -> datetime:
        h, m = _hm(self.cfg.commute_leave)
        return now.replace(hour=h, minute=m, second=0, microsecond=0)

    async def commute_check(self) -> bool:
        """One line when the commute is off, in the window before the usual leave time. True = line made."""
        c = self.commute
        if c is None or not self._on(COMMUTE) or not day_matches(c.cfg.days, self.now()):
            return False
        now = self.now()
        leave = self._leave_dt(now)
        if not leave - timedelta(minutes=self.cfg.commute_lead_min) <= now < leave:
            return False
        day = now.date().isoformat()
        if self.store.get(f"commute:{day}") == "sent":
            return False
        last = self.store.get(f"commute_at:{day}")
        if last and now.timestamp() - float(last) < 600:
            return False
        self.store.set(f"commute_at:{day}", now.timestamp())
        try:
            snap = await c.snapshot()
        except Exception as e:  # noqa: BLE001
            log.info("travel auto: commute check failed (%s)", type(e).__name__)
            return False
        issues, extra = [], 0
        car = snap.get("car") or {}
        if (car.get("traffic_min") or 0) >= self.cfg.commute_delay_min:
            issues.append(f"+{car['traffic_min']} min traffic on the drive")
            extra = max(extra, int(car["traffic_min"]))
        trains = snap.get("trains") or []
        if trains and (trains[0].get("delay_min") or 0) >= max(5, self.cfg.commute_delay_min // 2):
            issues.append(f"the {trains[0]['dep']} train is {trains[0]['delay_min']} min late")
            extra = max(extra, int(trains[0]["delay_min"]))
        if not issues:
            return False
        earlier = leave - timedelta(minutes=-(-extra // 5) * 5)
        title = f"Commute: {' and '.join(issues)}. Leave around {earlier:%H:%M} instead of {leave:%H:%M}."
        out = await self._propose(COMMUTE, {"day": day}, title, "commute")
        if out is not None and out.state in ("done", "pending"):
            self.store.set(f"commute:{day}", "sent")
            return True
        return False

    async def _noop(self, p: dict[str, Any]) -> None:
        return None

    # ---- A23 trip prep ---------------------------------------------------------------------------
    @staticmethod
    def _is_trip(e: Any) -> bool:
        days = (_day(e.end) - _day(e.start)).days
        if e.all_day:
            multi = days >= 2
        else:
            multi = days >= 1 and (e.end - e.start) >= timedelta(hours=20)
        if not multi:
            return False
        loc = (e.location or "").strip()
        return (bool(loc) and not _NOT_PLACE.search(loc)) or bool(_TRIP_WORDS.search(e.title))

    async def _weather_items(self) -> list[str]:
        out: list[str] = []
        w = None
        if self.weather is not None:
            try:
                w = await self.weather()
            except Exception:  # noqa: BLE001
                w = None
        if w:
            if (w.get("rain_pct") or 0) >= 50:
                out.append("Umbrella / rain jacket")
            if w.get("max") is not None and w["max"] >= 24:
                out.append("Sunscreen and sunglasses")
            if w.get("min") is not None and w["min"] <= 8:
                out.append("Warm jacket, hat and gloves")
        if self.warnings is not None:
            try:
                line = await self.warnings.briefing()
            except Exception:  # noqa: BLE001
                line = None
            if line:
                out.append(f"Check weather warnings: {line}"[:140])
        return out

    async def trip_prep(self) -> int:
        if self.calendar is None or not self._on(TRIP):
            return 0
        now = self.now()
        horizon = now + timedelta(days=self.cfg.trip_lead_days + 1)
        sent = 0
        for e in await self._own_events(now, horizon):
            if not self._is_trip(e) or not 0 <= (_day(e.start) - now.date()).days <= self.cfg.trip_lead_days:
                continue
            if not self.store.mark(f"trip:{e.id}|{_day(e.start).isoformat()}"):
                continue
            start = _day(e.start)
            items = [*self.cfg.packing_template, *await self._weather_items()]
            name = f"Packing: {e.title}"[:60]
            todos = [
                (f"Check in / confirm bookings for {e.title}", start - timedelta(days=1)),
                (f"Check documents and tickets for {e.title}", start - timedelta(days=2)),
            ]
            payload = {
                "name": f"{name} ({start:%d.%m.})", "items": items,
                "todos": [{"text": t, "due": max(d, now.date()).isoformat()} for t, d in todos],
            }  # fmt: skip
            title = f"Trip {e.title} {start:%a %d %b}: packing list ({len(items)} items), {len(todos)} todos"
            await self._propose(TRIP, payload, title, f"calendar:{e.id}")
            sent += 1
        return sent

    def _trip_do(self, p: dict[str, Any]) -> dict[str, Any]:
        if self.lists is None or self.todos is None:
            raise RuntimeError("lists and todos are needed")
        ref = self.lists.create(p["name"], "🧳")["id"]
        ids: list[int] = []
        try:
            self.lists.add(ref, list(p["items"]))
            for t in p["todos"]:
                todo, dup = self.todos.add_checked(t["text"], due=t["due"], source="travel_auto")
                ids += [] if dup else [todo.id]  # one that was there before is not ours to take back
        except Exception:
            self.lists.delete(ref)
            for i in ids:
                self.todos.delete(i)
            raise
        return {"undo": {"list": ref, "todos": ids}}

    def _trip_undo(self, p: dict[str, Any]) -> None:
        try:
            self.lists.delete(p["list"])
        except Exception:  # noqa: BLE001 - already gone
            log.info("travel auto: packing list already gone")
        for i in p.get("todos", []):
            self.todos.delete(int(i))

    # ---- A24 birthday gift prep ------------------------------------------------------------------
    def _local_ideas(self, name: str) -> list[str]:
        ideas = [g["idea"] for g in self.birthdays.store.gifts(name)] if self.birthdays else []
        if self.notes is not None:
            try:
                for n in self.notes.search(name, 10):
                    if _GIFT_WORDS.search(n.text):
                        ideas.append(" ".join(n.text.split())[:80])
            except Exception:  # noqa: BLE001
                log.info("travel auto: notes search failed")
        if self.memory_search is not None:
            try:
                ideas += [t[:80] for t in self.memory_search(name) if _GIFT_WORDS.search(t)]
            except Exception:  # noqa: BLE001
                log.info("travel auto: memory search failed")
        return list(dict.fromkeys(i.strip() for i in ideas if i.strip()))

    async def _model_ideas(self, n: int) -> list[str]:
        auto = autonomy()
        if self.oneshot is None or auto is None or auto.policy.model_blocked():
            return []
        try:
            answer = await self.oneshot(GIFT_PROMPT.format(n=n), "gift ideas")
        except Exception as e:  # noqa: BLE001
            log.info("travel auto: gift idea call failed (%s)", type(e).__name__)
            return []
        lines = (re.sub(r"^[-*\d.)\s]+", "", ln).strip() for ln in (answer or "").splitlines())
        return [ln[:80] for ln in lines if ln][:n]

    async def gift_prep(self) -> int:
        if self.birthdays is None or self.todos is None or not self._on(GIFT):
            return 0
        now = self.now()
        sent = 0
        for p, on, left in self.birthdays.upcoming(self.cfg.birthday_lead_days, now.date()):
            if left < 1 or not self.store.mark(f"gift:{p['name'].casefold()}|{on.isoformat()}"):
                continue
            want = self.cfg.gift_ideas
            ideas = self._local_ideas(p["name"])[:want]
            if len(ideas) < want:
                ideas += await self._model_ideas(want - len(ideas))
            text = f"Gift for {p['name']} ({on:%d.%m.}): " + (
                "; ".join(ideas) if ideas else "pick an idea (none saved yet; /gift saves one)"
            )
            payload = {"text": text, "due": max(on - timedelta(days=3), now.date()).isoformat()}
            title = f"{p['name']}'s birthday is {on:%a %d %b}: gift todo with {len(ideas)} idea(s)"
            await self._propose(GIFT, payload, title, "birthdays")
            sent += 1
        return sent

    def _gift_do(self, p: dict[str, Any]) -> dict[str, Any]:
        t, dup = self.todos.add_checked(p["text"], due=p["due"], source="travel_auto")
        return {"undo": {"todo": 0 if dup else t.id}}

    def _gift_undo(self, p: dict[str, Any]) -> None:
        self.todos.delete(int(p["todo"]))

    # ---- loop ----------------------------------------------------------------------------------
    async def tick(self) -> None:
        for step in (self.travel_blocks, self.commute_check, self.trip_prep, self.gift_prep):
            try:
                await step()
            except Exception:  # noqa: BLE001 - one automation never stops the others
                log.exception("travel auto: %s failed", step.__name__)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.cfg.check_minutes * 60)
            except TimeoutError:
                pass
