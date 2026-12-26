"""The meal planner: pure functions over plain rows (no I/O, no model).

* `classify_evening`: the admin's own calendar events of one day -> free / busy (quick recipe) / out.
* `Ranker`: scores the user's recipes (use-it-up score from `kitchen.useitup.rank_recipes`, share of the
  ingredients at home, recently cooked, rating) and explains a pick in a few words.
* `plan_week`: one dinner per day: out days first, one leftovers day, then the best recipe per remaining day
  (quick ones on busy evenings). Recipes come only from the collection; a day nothing fits stays "free" and
  counts in `short_by` (the caller suggests adding recipes instead of inventing any).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from ..kitchen.store import Recipe
from ..kitchen.useitup import Expiring, rank_recipes

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
COOKS = ("admin", "partner", "together", "out")
KINDS = ("recipe", "leftovers", "out", "free")
PARTNER_STATES = ("asked", "yes", "no", "away")
OUT_WORDS = (
    "dinner", "abendessen", "restaurant", "essen gehen", "eating out", "teamessen", "team dinner",
    "auswärts", "auswaerts", "pizza", "sushi", "grill", "bbq", "party", "feier",
)  # fmt: skip
"""Title words that make an evening event a meal out."""
EXPIRY_WINDOW = 5
"""Days ahead the use-it-up score looks (a week plan reaches further than the 3-day default)."""


@dataclass
class Evening:
    kind: str = "free"  # free | busy | out
    note: str = ""


def _hm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def classify_evening(
    events: Iterable[Any],
    day: date,
    tz: tzinfo | None,
    dinner_start: str = "18:30",
    dinner_end: str = "20:30",
    busy_after: str = "18:00",
) -> Evening:
    """Events (``title``, aware ``start``/``end`` datetimes; all-day ones are ignored) of one day."""
    ws = datetime.combine(day, _hm(dinner_start), tz)
    we = datetime.combine(day, _hm(dinner_end), tz)
    busy_t = datetime.combine(day, _hm(busy_after), tz)
    window = (we - ws).total_seconds() or 1.0
    busy: Evening | None = None
    for e in events:
        start, end = getattr(e, "start", None), getattr(e, "end", None)
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            continue  # all-day: not an evening appointment
        if start.tzinfo is None and tz is not None:
            start, end = start.replace(tzinfo=tz), end.replace(tzinfo=tz)
        if end <= start or start >= we or end <= ws.replace(hour=0, minute=0):
            continue
        title = str(getattr(e, "title", "") or "").strip()
        overlap = (min(end, we) - max(start, ws)).total_seconds()
        if overlap > 0 and (any(w in title.casefold() for w in OUT_WORDS) or overlap / window >= 0.75):
            return Evening("out", f"Calendar: {title}" if title else "Calendar: evening booked")
        if end > busy_t and busy is None:
            until = end.astimezone(tz).strftime("%H:%M") if tz else end.strftime("%H:%M")
            busy = Evening("busy", f"{title or 'Appointment'} until {until}")
    return busy or Evening()


@dataclass
class Day:
    """One evening of a plan (stored as JSON; derived values like missing items are computed on read)."""

    date: str
    kind: str = "free"
    recipe_id: int | None = None
    cook: str = "admin"
    quick: bool = False
    reasons: list[str] = field(default_factory=list)
    partner: str | None = None
    ask_id: int | None = None
    cooked: bool = False
    leftovers_of: str | None = None
    servings: int | None = None
    nudged: bool = False
    cook_who: str = ""
    """Shared plan only: the instance name behind `cook` admin/partner (`admin` is always the reader)."""
    asked_by: str = ""
    """Shared plan only: whose question `partner` answers (instance name)."""
    options: list[dict[str, Any]] = field(default_factory=list)
    """Other dinners planned for the same evening when two plans were merged: [{id, by, day}]; they stay until
    somebody chooses."""

    def json(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> Day:
        keys = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in keys})

    @property
    def weekday(self) -> int:
        return date.fromisoformat(self.date).weekday()


def weekday_name(iso: str) -> str:
    return WEEKDAY_NAMES[date.fromisoformat(iso).weekday()]


class Ranker:
    """Scores recipes for the plan; `share` = recipe id -> share of the ingredients at home (0..1)."""

    def __init__(
        self,
        recipes: Iterable[Recipe],
        expiring: list[Expiring],
        share: Mapping[int, float],
        today: date,
        avoid: Iterable[int] = (),
    ) -> None:
        self.recipes = [r for r in recipes if r.ingredients]
        self.by_id = {r.id: r for r in self.recipes}
        self.share, self.today, self.avoid = dict(share), today, set(avoid)
        self.uses: dict[int, tuple[float, list[str]]] = {
            s.recipe.id: (s.score, s.uses) for s in rank_recipes(expiring, self.recipes, EXPIRY_WINDOW, None)
        }

    def score(self, r: Recipe) -> float:
        s = self.share.get(r.id, 0.0) + 2.0 * self.uses.get(r.id, (0.0, []))[0]
        if r.last_cooked:
            try:
                ago = (self.today - date.fromisoformat(r.last_cooked)).days
            except ValueError:
                ago = 99
            s -= 1.0 if ago < 7 else 0.4 if ago < 14 else 0.0
        if r.id in self.avoid:
            s -= 1.5
        if r.rating:
            s += 0.1 * (r.rating - 3)
        return s

    @staticmethod
    def is_quick(r: Recipe, quick_max: int) -> bool:
        return r.time_min is not None and r.time_min <= quick_max

    def best(self, exclude: Iterable[int] = (), quick_max: int | None = None, n: int = 1) -> list[Recipe]:
        """The top `n` recipes not in `exclude` (only quick ones when `quick_max` is given), best first."""
        skip = set(exclude)
        pool = [
            r for r in self.recipes if r.id not in skip and (quick_max is None or self.is_quick(r, quick_max))
        ]
        pool.sort(key=lambda r: (-self.score(r), r.title.casefold()))
        return pool[:n]

    def reasons(self, r: Recipe) -> list[str]:
        out: list[str] = []
        uses = self.uses.get(r.id, (0.0, []))[1]
        if uses:
            out.append("uses up " + ", ".join(uses[:2]))
        sh = self.share.get(r.id, 0.0)
        if sh >= 0.999:
            out.append("everything at home")
        return out


def _leftovers_index(evenings: list[Evening], cookable: list[bool]) -> int | None:
    """A day after a cooking day: a busy evening first, else the one nearest the middle of the week."""
    cand = [
        i
        for i in range(1, len(evenings))
        if cookable[i] and cookable[i - 1] and evenings[i - 1].kind != "out"
    ]
    if not cand:
        return None
    busy = [i for i in cand if evenings[i].kind == "busy"]
    mid = len(evenings) // 2
    return (busy or sorted(cand, key=lambda i: (abs(i - mid), i)))[0]


def plan_week(
    dates: list[date],
    evenings: Mapping[date, Evening],
    ranker: Ranker,
    *,
    today: date,
    leftovers: bool = True,
    quick_max: int = 30,
    cooks: Mapping[str, str] | None = None,
    default_cook: str = "admin",
) -> tuple[list[Day], int]:
    """(days, short_by): `short_by` = evenings without a fitting recipe in the collection."""
    cooks = cooks or {}
    evs = [evenings.get(d, Evening()) for d in dates]
    past = [d < today for d in dates]
    cookable = [not past[i] and evs[i].kind != "out" for i in range(len(dates))]
    days: list[Day] = []
    for i, d in enumerate(dates):
        cook = cooks.get(WEEKDAYS[d.weekday()], default_cook)
        if evs[i].kind == "out" and not past[i]:
            days.append(Day(d.isoformat(), "out", cook="out", reasons=[evs[i].note]))
        else:
            days.append(Day(d.isoformat(), "free", cook=cook))
    slots = sum(cookable)
    left_i = _leftovers_index(evs, cookable) if leftovers and slots >= 3 else None
    used: list[int] = []
    short = 0
    for i, day in enumerate(days):
        if not cookable[i] or i == left_i:
            continue
        busy = evs[i].kind == "busy"
        pick = ranker.best(used, quick_max if busy else None)
        if not pick:
            short += 1
            why = "no quick recipe in your collection" if busy and ranker.best(used) else "not enough recipes"
            day.reasons = [*([evs[i].note] if evs[i].note else []), why]
            continue
        r = pick[0]
        used.append(r.id)
        day.kind, day.recipe_id, day.quick = "recipe", r.id, busy
        day.reasons = [*([f"quick: {evs[i].note}"] if busy else []), *ranker.reasons(r)]
    if left_i is not None:
        prev, day = days[left_i - 1], days[left_i]
        if prev.kind == "recipe" and prev.recipe_id is not None:
            r = ranker.by_id[prev.recipe_id]
            prev.servings = r.servings * 2
            prev.reasons.append("cook double for tomorrow")
            day.kind, day.leftovers_of = "leftovers", prev.date
            day.reasons = [f"leftovers from {weekday_name(prev.date)}"]
            if evs[left_i].note:
                day.reasons.append(evs[left_i].note)
        else:
            short += 1
            day.reasons = ["not enough recipes"]
    return days, short


def week_dates(monday: date, n: int) -> list[date]:
    return [monday + timedelta(days=i) for i in range(n)]


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())
