# ruff: noqa: E501
"""Coarse presence between the two of us (C63 / R55).

Each instance turns its OWN location (zones, latest points) into one of "home", "away", "on_the_way" (+ an
ETA in whole 5-minute steps when it is clearly heading home or to the partner's place) and overwrites one row
in the shared us store. Coordinates, zone names (other than the word "home"), places and history never leave
this module: the store only accepts the state enum, the rounded minutes and timestamps.

Per person: off until the person switches it on (the app's Us screen, `/presence on`); the choice is kept in the
instance's own ``data/us_private.db``. `us.presence.share` in the config is only the starting value: it is taken
over once, afterwards nobody can switch the person's sharing on from the config. Switching off deletes the
shared row at once. Pause with an optional duration (`/presence pause 2h`, the app); a paused person shows as "paused", not as a stale state. A state older than `stale_hours` shows as
"unknown". Every change (own or the partner's) is published on the core bus as ``us.presence_changed``."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, ClassVar

from ..core import events as core_events
from .store import PrivateStore, UsStore

log = logging.getLogger(__name__)

TOPIC = "us.presence_changed"
PAUSE_KEY = "presence_paused_until"
SHARE_KEY = "presence_share"
FOREVER = "forever"
WINDOW_S = 20 * 60
"""Recent points looked at to tell moving from standing and approaching from not."""
HEARTBEAT_S = 10 * 60
"""Rewrite an unchanged state this often (keeps it from going stale while it is still true)."""
ROUTE_EVERY_S = 10 * 60
"""At most one driving route per this many seconds (third-party quota and privacy)."""
MIN_APPROACH_M = 300.0
FALLBACK_KMH = 30.0

LABELS = {
    "en": {"home": "home", "away": "away", "on_the_way": "on the way", "paused": "paused", "unknown": "unknown"},
    "de": {"home": "zu Hause", "away": "unterwegs", "on_the_way": "auf dem Weg", "paused": "pausiert", "unknown": "unbekannt"},
}  # fmt: skip


@dataclass(frozen=True)
class PresenceChanged:
    """Bus event ``us.presence_changed`` (core/events.TOPICS). `person` is the instance name."""

    person: str
    state: str  # home | away | on_the_way | paused | unknown
    eta_min: int | None = None
    mine: bool = True
    topic: ClassVar[str] = TOPIC


def round_eta(minutes: float) -> int:
    """Whole 5-minute steps, at least 5."""
    return max(5, int(5 * round(minutes / 5)))


def label(state: str, eta_min: int | None = None, lang: str = "en") -> str:
    """ "on the way · ~20 min", "home", ..."""
    words = LABELS.get(lang, LABELS["en"])
    text = words.get(state, words["unknown"])
    return f"{text} · ~{eta_min} min" if state == "on_the_way" and eta_min else text


def parse_duration(text: str) -> float | None:
    """Hours from "2h", "30m", "90 min", "1.5", "1d"; None for "" (until resumed). ValueError when unreadable."""
    t = text.strip().lower()
    if not t or t in ("forever", "until resumed"):
        return None
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(h|hr|hrs|hours?|std|m|min|mins|minutes?|d|days?|tage?)?", t)
    if not m:
        raise ValueError(f"bad duration {text!r}; e.g. 2h, 30m, 1d")
    n = float(m[1].replace(",", "."))
    unit = (m[2] or "h")[0]
    hours = n / 60 if unit == "m" else n * 24 if unit in ("d", "t") else n
    if hours <= 0:
        raise ValueError("duration must be positive")
    return hours


def _dist(a: Any, b: Any) -> float:
    from ..location.zones import distance_m

    return distance_m(a.lat, a.lon, b.lat, b.lon)


class Presence:
    def __init__(
        self,
        store: UsStore,
        me: str,
        partner: str | None,
        cfg: Any,
        location: Any = None,
        driving: Any = None,
        now_fn: Callable[[], datetime] | None = None,
        bus: core_events.EventBus | None = None,
        names: dict[str, str] | None = None,
        private: PrivateStore | None = None,
    ) -> None:
        """`private`: the instance's own store, where the person's choice to share is kept."""
        self.private = private
        self._share = bool(cfg.share)
        if private is not None:
            if private.setting(SHARE_KEY) is None:
                private.set_setting(SHARE_KEY, "1" if cfg.share else "0")
            self._share = private.setting(SHARE_KEY) == "1"
        self.store, self.me, self.partner, self.cfg = store, me, partner, cfg
        self.names = dict(names or {})
        """Instance name -> person name."""
        self.location, self.driving = location, driving
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self._bus = bus
        self._route: tuple[str, float, float] | None = None
        """(target, at epoch, minutes) of the last driving route."""
        self._last_partner: tuple[str, int | None] | None = None
        core_events.register_topic(TOPIC, core_events.TOPICS.get(TOPIC, "coarse presence changed"))

    @property
    def bus(self) -> core_events.EventBus:
        return self._bus or core_events.bus()

    def now(self) -> datetime:
        return self._now()

    # -- on / off ------------------------------------------------------------------------------
    @property
    def share(self) -> bool:
        return self._share

    async def set_share(self, on: bool) -> str:
        """The person's own switch. Off: the shared row is gone before this returns, and a running update cannot
        write it again; an old pause is forgotten."""
        self._share = bool(on)
        try:
            if (
                self.private is not None
            ):  # first: a stop right after this line stays off, the start clears the row
                self.private.set_setting(SHARE_KEY, "1" if on else "0")
        finally:
            if not on:  # also when the choice could not be saved
                self.store.clear_presence()
        self.store.set_setting(PAUSE_KEY, "")
        if not on:
            self._route = None
            return f"Presence is off. {self.partner_name()} sees nothing from you."
        await self.update(force=True)
        return f"Presence is on: {self.partner_name()} sees home, away or on the way, never places."

    # -- pause ---------------------------------------------------------------------------------
    def paused_until(self) -> datetime | float | None:
        """A datetime, ``math.inf`` (until resumed) or None (not paused)."""
        raw = self.store.setting(self.me, PAUSE_KEY)
        if not raw:
            return None
        if raw == FOREVER:
            return math.inf
        try:
            until = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return until if until > self.now() else None

    async def pause(self, hours: float | None = None) -> str:
        if hours is not None:
            until = self.now() + timedelta(hours=hours)
            self.store.set_setting(PAUSE_KEY, until.isoformat(timespec="seconds"))
            text = f"Presence paused until {until:%a %H:%M}; {self.partner_name()} sees 'paused'."
        else:
            self.store.set_setting(PAUSE_KEY, FOREVER)
            text = (
                f"Presence paused until you resume (/presence resume); {self.partner_name()} sees 'paused'."
            )
        await self.update(force=True)
        return text

    async def resume(self) -> str:
        self.store.set_setting(PAUSE_KEY, "")
        await self.update(force=True)
        return (
            "Presence sharing resumed."
            if self.share
            else "Presence is not shared. Switch it on in the app (Us) or with /presence on."
        )

    # -- own state -----------------------------------------------------------------------------
    async def compute(self) -> tuple[str, int | None] | None:
        """(state, eta) from the own location; None = nothing fresh to say."""
        loc = self.location
        if loc is None:
            return None
        if any(z.lower() == "home" for z in loc.current_zones()):
            return "home", None
        p = loc.current()
        now = self.now().timestamp()
        if p is None or now - p.ts > self.cfg.stale_hours * 3600:
            return None
        if loc.at_home(p):
            return "home", None
        recent = [q for q in loc.store.between(p.ts - WINDOW_S, p.ts) if p.ts - q.ts >= 60]
        old = recent[0] if recent else None
        moved = _dist(old, p) if old is not None else 0.0
        speed_ms = moved / (p.ts - old.ts) if old is not None else 0.0
        vel_kmh = float(p.vel or 0)
        moving = vel_kmh >= self.cfg.moving_kmh or speed_ms * 3.6 >= self.cfg.moving_kmh
        if not moving or now - p.ts > WINDOW_S:
            return "away", None
        return "on_the_way", await self._eta(p, old, vel_kmh)

    def _targets(self) -> list[tuple[str, Any]]:
        loc = self.location
        out = [("home", loc.home())]
        name = (self.cfg.partner_zone or "").strip()
        if name and name.lower() != "home":
            out.append(("partner", loc.zone(name)))
        return [(k, z) for k, z in out if z is not None]

    async def _eta(self, p: Any, old: Any, vel_kmh: float) -> int | None:
        """Rounded minutes when clearly approaching home or the partner's place, else None."""
        if old is None:
            return None
        for key, z in self._targets():
            d_now, d_old = _dist(p, z), _dist(old, z)
            approach = d_old - d_now
            if approach < max(MIN_APPROACH_M, 0.5 * _dist(old, p)):
                continue
            minutes = await self._route_minutes(key, p, z)
            if minutes is None:
                speed = approach / max(1.0, p.ts - old.ts)  # m/s towards the target
                speed = max(speed, vel_kmh / 3.6 * 0.7, 2.0)
                minutes = d_now / speed / 60
            if minutes > self.cfg.eta_max_minutes:
                return None
            return round_eta(minutes)
        return None

    async def _route_minutes(self, key: str, p: Any, z: Any) -> float | None:
        if self.driving is None or not self.cfg.eta_driving:
            return None
        now = self.now().timestamp()
        if self._route is not None and self._route[0] == key and now - self._route[1] < ROUTE_EVERY_S:
            return max(0.0, self._route[2] - (now - self._route[1]) / 60)
        try:
            r = await self.driving.client.route((p.lat, p.lon), (z.lat, z.lon))
        except Exception as e:  # noqa: BLE001 - no route: the local estimate
            log.info("presence: no driving eta (%s)", type(e).__name__)
            return None
        self._route = (key, now, r.travel_s / 60)
        return r.travel_s / 60

    def mine(self) -> dict[str, Any]:
        """What the partner currently gets from me (own row)."""
        if not self.share:
            return {"state": "off", "eta_min": None, "paused": False, "paused_until": None}
        row = self.store.presence(self.me)
        pu = self.paused_until()
        return {
            "state": row["state"] if row else "unknown",
            "eta_min": row["eta_min"] if row else None,
            "paused": pu is not None,
            "paused_until": None if pu is None or pu == math.inf else pu.isoformat(timespec="seconds"),
        }

    async def update(self, force: bool = False) -> str | None:
        """Write the current coarse state (or remove it when not shared); returns the state written."""
        if not self.share:
            self.store.clear_presence()
            return None
        now = self.now()
        cur = self.store.presence(self.me)
        pu = self.paused_until()
        if pu is not None or (self.location is not None and self.location.is_paused()):
            until = None if pu is None or pu == math.inf else pu.isoformat(timespec="seconds")
            new: tuple[str, int | None] | None = ("paused", None)
        else:
            until = None
            new = await self.compute()
            if not self.share:
                return None  # switched off while the route was looked up
            if self.paused_until() is not None:
                return await self.update(force)
        if new is None:
            return None  # nothing fresh: the old row goes stale on its own
        state, eta = new
        same = cur is not None and (cur["state"], cur["eta_min"], cur["paused_until"]) == (state, eta, until)
        if same and not force:
            age = (now - datetime.fromisoformat(cur["updated_at"])).total_seconds()
            if age < HEARTBEAT_S:
                return state
        self.store.put_presence(state, eta, now, until)
        if cur is None or (cur["state"], cur["eta_min"]) != (state, eta):
            await self.bus.publish(PresenceChanged(self.me, state, eta, True))
        return state

    # -- the partner ---------------------------------------------------------------------------
    def partner_name(self) -> str:
        return self.names.get(self.partner or "", (self.partner or "partner").capitalize())

    def view(self, owner: str | None = None) -> dict[str, Any]:
        """{state, eta_min, updated_at} of `owner` (default: the partner) as it should be shown."""
        owner = owner or self.partner
        row = self.store.presence(owner) if owner else None
        if row is None:
            return {"state": "unknown", "eta_min": None, "updated_at": None}
        now = self.now()
        state, eta = row["state"], row["eta_min"]
        if state == "paused":
            pu = row["paused_until"]
            if pu and datetime.fromisoformat(pu) <= now:
                state = "unknown"  # pause ran out and nothing newer came
        elif (now - datetime.fromisoformat(row["updated_at"])).total_seconds() > self.cfg.stale_hours * 3600:
            state, eta = "unknown", None
        return {
            "state": state,
            "eta_min": eta if state == "on_the_way" else None,
            "updated_at": row["updated_at"],
        }

    def partner_line(self, lang: str = "en") -> str:
        v = self.view()
        return f"{self.partner_name()}: {label(v['state'], v['eta_min'], lang)}"

    async def watch_partner(self) -> bool:
        """Publish ``us.presence_changed`` when the partner's shown state changed; True when it did."""
        if not self.partner:
            return False
        v = self.view()
        key = (v["state"], v["eta_min"])
        if self._last_partner is None:
            self._last_partner = key
            return False
        if key == self._last_partner:
            return False
        self._last_partner = key
        await self.bus.publish(PresenceChanged(self.partner, v["state"], v["eta_min"], False))
        return True

    async def tick(self) -> None:
        await self.update()
        await self.watch_partner()

    def api(self) -> dict[str, Any]:
        """`GET /us/presence`: only coarse states, never places."""
        partner = None
        if self.partner:
            partner = {"name": self.partner_name(), **self.view()}
        return {
            "share": self.share,
            "location": self.location is not None,
            "me": self.mine(),
            "partner": partner,
        }

    # -- /presence -----------------------------------------------------------------------------
    def status(self) -> str:
        m = self.mine()
        if m["state"] == "off":
            mine = "not shared (switch it on in the app under Us, or /presence on)"
        elif m["paused"]:
            mine = "paused" + (
                f" until {m['paused_until'][:16].replace('T', ' ')}" if m["paused_until"] else ""
            )
        else:
            mine = label(m["state"], m["eta_min"])
        return f"You share: {mine}.\n{self.partner_line()}"

    async def command(self, _msg: object, arg: str) -> str:
        verb, _, rest = arg.strip().partition(" ")
        if verb in ("on", "off"):
            return await self.set_share(verb == "on")
        if verb == "pause":
            if not self.share:
                return self.status()
            try:
                return await self.pause(parse_duration(rest))
            except ValueError as e:
                return f"Error: {e}"
        if verb == "resume":
            return await self.resume()
        if verb in ("", "status"):
            return self.status()
        return "/presence status | on | off | pause [2h|30m|1d] | resume"
