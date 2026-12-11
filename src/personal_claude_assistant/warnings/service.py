"""DWD weather warnings via Bright Sky (https://brightsky.dev, free, no key). No model calls.

Briefing: one line with the active warnings at or above ``min_severity``. Background: a new warning at or
above ``notify_severity`` gets one Discord note (dedupe by alert id; nothing when it ends)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

import httpx

from ..config import WarningsConfig

log = logging.getLogger(__name__)

ALERTS_URL = "https://api.brightsky.dev/alerts"
COORD_DECIMALS = 2
"""Position sent to the API, rounded to ~1 km: warnings are per municipality, the exact spot stays local."""
SEVERITIES = ("minor", "moderate", "severe", "extreme")
SEEN_KEY = "warnings:seen"

Locate = Callable[[], Awaitable[tuple[float, float] | None]]
Send = Callable[[str], Awaitable[None]]


def rank(severity: str) -> int:
    s = severity.lower()
    return SEVERITIES.index(s) if s in SEVERITIES else -1


@dataclass(frozen=True)
class Alert:
    id: str
    event: str
    severity: str
    headline: str
    onset: datetime | None
    expires: datetime | None
    description: str = ""
    instruction: str = ""


def _dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_alerts(data: dict[str, Any]) -> list[Alert]:
    out: list[Alert] = []
    for a in data.get("alerts") or []:
        aid = a.get("alert_id") or a.get("id")
        if aid is None:
            continue
        event = a.get("event_en") or a.get("event_de") or "weather warning"
        out.append(
            Alert(
                id=str(aid),
                event=str(event).strip().capitalize(),
                severity=str(a.get("severity") or "minor").lower(),
                headline=str(a.get("headline_en") or a.get("headline_de") or event).strip(),
                onset=_dt(a.get("onset") or a.get("effective")),
                expires=_dt(a.get("expires")),
                description=str(a.get("description_en") or a.get("description_de") or "").strip(),
                instruction=str(a.get("instruction_en") or a.get("instruction_de") or "").strip(),
            )
        )
    return out


def active(alerts: list[Alert], now: datetime, min_severity: str = "minor") -> list[Alert]:
    """Not yet expired, at or above `min_severity`, most severe first."""
    keep = [
        a for a in alerts if rank(a.severity) >= rank(min_severity) and (a.expires is None or a.expires > now)
    ]
    return sorted(keep, key=lambda a: (-rank(a.severity), a.onset or now))


def _until(a: Alert, now: datetime, tz: tzinfo | None) -> str:
    if a.expires is None:
        return ""
    e = a.expires.astimezone(tz)
    same_day = e.date() == now.astimezone(tz).date()
    return f"until {e:%H:%M}" if same_day else f"until {e:%a %H:%M}"


def describe(a: Alert, now: datetime, tz: tzinfo | None) -> str:
    until = _until(a, now, tz)
    return f"{a.event} ({a.severity}{', ' + until if until else ''})"


def briefing_line(alerts: list[Alert], now: datetime, tz: tzinfo | None) -> str | None:
    if not alerts:
        return None
    return "⚠️ DWD: " + "; ".join(describe(a, now, tz) for a in alerts[:3])


class WarningsService:
    def __init__(
        self,
        cfg: WarningsConfig,
        kv: Any,
        locate: Locate | None = None,
        send: Send | None = None,
        tz: tzinfo | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        now_fn: Callable[[], datetime] | None = None,
        here: Callable[[], tuple[float, float] | None] | None = None,
    ) -> None:
        """here: the phone's fresh position (location service), preferred over the configured place."""
        self.cfg, self.kv, self._locate, self.send, self.tz = cfg, kv, locate, send, tz
        self._here = here
        self.send_minor: Send | None = None
        """Where warnings below "severe" go (a digest-grade report); None = `send`."""
        self.transport = transport
        self._now = now_fn or (lambda: datetime.now(tz).astimezone())

    async def where(self) -> tuple[float, float] | None:
        if self._here is not None and (pos := self._here()) is not None:
            return pos
        if self.cfg.lat is not None and self.cfg.lon is not None:
            return self.cfg.lat, self.cfg.lon
        return await self._locate() if self._locate else None

    async def fetch(self) -> list[Alert]:
        """All current alerts for the location (raises on network/API errors)."""
        loc = await self.where()
        if loc is None:
            return []
        async with httpx.AsyncClient(timeout=10, transport=self.transport) as c:
            params = {"lat": round(loc[0], COORD_DECIMALS), "lon": round(loc[1], COORD_DECIMALS)}
            r = await c.get(ALERTS_URL, params=params)
            r.raise_for_status()
        return parse_alerts(r.json())

    async def briefing(self) -> str | None:
        try:
            alerts = await self.fetch()
        except Exception as e:
            log.warning("weather warnings unavailable: %s", type(e).__name__)
            return None
        now = self._now()
        return briefing_line(active(alerts, now, self.cfg.min_severity), now, self.tz)

    async def status(self) -> str:
        """Tool text: every active warning (all severities) with headline and advice."""
        try:
            alerts = active(await self.fetch(), self._now())
        except Exception as e:
            return f"Weather warnings unavailable ({type(e).__name__})."
        if not alerts:
            return "No active DWD weather warnings for your location."
        now = self._now()
        lines = []
        for a in alerts:
            lines.append(f"- {describe(a, now, self.tz)}: {a.headline}")
            if a.instruction:
                lines.append(f"  {a.instruction[:300]}")
        return "\n".join(lines)

    def _seen(self) -> set[str]:
        raw = self.kv.get(SEEN_KEY)
        try:
            return set(json.loads(raw)) if raw else set()
        except ValueError:
            return set()

    async def tick(self) -> list[str]:
        """Send one note per new warning at/above notify_severity; returns the texts sent."""
        alerts = await self.fetch()
        now = self._now()
        current = active(alerts, now, self.cfg.notify_severity)
        seen = self._seen()
        sent: list[str] = []
        for a in current:
            if a.id in seen:
                continue
            text = f"⚠️ Weather warning: {a.headline} — {describe(a, now, self.tz)}"
            if a.instruction:
                text += f"\n{a.instruction[:300]}"
            if self.send is not None:
                severe = rank(a.severity) >= rank("severe")
                await (self.send_minor if self.send_minor is not None and not severe else self.send)(text)
            seen.add(a.id)
            sent.append(text)
        # Keep only ids that are still active: ended warnings are forgotten quietly.
        self.kv.set(SEEN_KEY, json.dumps(sorted(seen & {a.id for a in current})))
        return sent

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await self.tick()
            except Exception as e:
                log.warning("weather warning check failed: %s", type(e).__name__)
            try:
                await asyncio.wait_for(stop_event.wait(), self.cfg.check_minutes * 60)
            except TimeoutError:
                pass
