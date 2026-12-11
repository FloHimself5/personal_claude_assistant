"""`ConnectionsService`: status of every linked service, settings, disconnect (with data deletion)."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from datetime import datetime
from typing import Any, Protocol

from . import home as homemod
from . import mail as mailmod
from .commands import CommandQueue
from .hue_pair import HuePairing
from .phone_calendar import PhoneCalendarStore, SyncError
from .source import CalendarSource
from .store import ConnectionsStore

SERVICES = ("calendar", "health", "location", "home", "hue", "mail", "music", "driving", "contacts")


class ExtraConnection(Protocol):
    """A connection another feature owns (e.g. lidl): `status()` -> (state, source, extra settings);
    `disconnect()` deletes its data and returns what was deleted."""

    def status(self) -> tuple[str, str | None, dict[str, Any]]: ...

    async def disconnect(self) -> list[str]: ...


class ConnectionsService:
    def __init__(
        self,
        settings: Any,
        store: ConnectionsStore,
        source: CalendarSource,
        commands: CommandQueue,
        hue: HuePairing,
        nearest_stop: homemod.NearestStop | None = None,
        mail_test: mailmod.LoginTest = mailmod.imap_login_test,
    ) -> None:
        self.settings, self.store, self.source = settings, store, source
        self.phone: PhoneCalendarStore = source.phone
        self.commands, self.hue = commands, hue
        self.nearest_stop, self.mail_test = nearest_stop, mail_test
        self.tz = source.tz
        self.extras: dict[str, ExtraConnection] = {}

    def register(self, name: str, conn: ExtraConnection) -> None:
        """Add a feature-owned connection to /connections (status, last sync, disconnect)."""
        if name in SERVICES:
            raise ValueError(f"{name!r} is a built-in connection")
        self.extras[name] = conn

    def known(self, svc: str) -> bool:
        return svc in SERVICES or svc in self.extras

    def names(self) -> list[str]:
        return [*SERVICES, *self.extras]

    # -- ingest ----------------------------------------------------------------------------------

    def touch(self, svc: str, summary: str) -> None:
        if not self.is_paused(svc):
            self.store.record(svc, summary)

    # -- pause (admin console): the connection keeps its settings and data, takes nothing in ------------

    def is_paused(self, svc: str) -> bool:
        return svc in self.store.paused()

    def pause(self, svc: str) -> dict[str, Any]:
        if not self.known(svc):
            raise KeyError(svc)
        self.store.set_paused(svc, True)
        return self.status_of(svc)

    def resume(self, svc: str) -> dict[str, Any]:
        if not self.known(svc):
            raise KeyError(svc)
        self.store.set_paused(svc, False)
        return self.status_of(svc)

    def sync_calendar(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.is_paused("calendar"):
            raise SyncError("calendar sync is paused by the admin")
        cs = self.store.settings("calendar")
        try:
            res = self.phone.sync(
                payload, notes=bool(cs.get("share_notes")), attendees=bool(cs.get("share_attendees"))
            )
        except SyncError:
            raise
        self.store.record("calendar", f"{res['events']} events")
        self.source.changed()
        return {"ok": True, **res}

    async def set_home(self, data: dict[str, Any]) -> dict[str, Any]:
        out = await homemod.set_home(data, self.settings, self.nearest_stop)
        self.store.record("home", out["home"].get("label") or "home set")
        return out

    async def save_mail(self, data: dict[str, Any]) -> dict[str, Any]:
        acct, password = mailmod.parse(data)
        await mailmod.test_login(self.mail_test, acct, password)
        where = mailmod.store_password(self.settings.data_dir, acct.user, password)
        self.store.set_settings(
            "mail", {"provider": acct.provider, "host": acct.host, "port": acct.port, "user": acct.user}
        )
        self.store.record("mail", "login tested")
        return {"ok": True, "provider": acct.provider, "connected": True, "stored_in": where}

    def mail_status(self) -> dict[str, Any]:
        s = self.store.settings("mail")
        ok = mailmod.load_saved(self.settings.data_dir, s) is not None
        return {"provider": s.get("provider") if ok else None, "connected": ok}

    # -- settings --------------------------------------------------------------------------------

    def save(self, svc: str, data: dict[str, Any]) -> dict[str, Any]:
        if not self.known(svc):
            raise KeyError(svc)
        inner = data.get("settings")
        settings = inner if isinstance(inner, dict) and len(data) == 1 else data
        self.store.set_settings(svc, settings)
        return self.status_of(svc)

    async def disconnect(self, svc: str) -> list[str]:
        """Stop using the service and delete what was stored for it. Returns what was deleted."""
        if not self.known(svc):
            raise KeyError(svc)
        gone = ["settings"]
        if svc in self.extras:
            gone += await self.extras[svc].disconnect()
        if svc == "calendar":
            self.phone.clear()
            self.commands.clear()
            self.source.changed()
            gone.append("phone calendar data")
        elif svc == "health":
            if await asyncio.to_thread(self._wipe_health):
                gone.append("health data")
        elif svc == "location":
            if await asyncio.to_thread(self._wipe_location):
                gone.append("location history")
        elif svc == "mail":
            user = self.store.settings("mail").get("user")
            if user:
                mailmod.delete_password(self.settings.data_dir, str(user))
            gone.append("mail password")
        elif svc == "hue":
            if self.hue.forget():
                gone.append("bridge credentials")
        elif svc == "home":
            if homemod.clear_home(self.settings.data_dir):
                gone.append("home location")
        elif svc == "music":
            for name in list(self.store.aliases()):
                self.store.set_alias(name, None)
            gone.append("playlist aliases")
        self.store.forget(svc)
        return gone

    def _wipe(self, path: Any, tables: tuple[str, ...]) -> bool:
        if not path.exists():
            return False
        db = sqlite3.connect(path, timeout=10)
        try:
            for t in tables:
                try:
                    db.execute(f"DELETE FROM {t}")  # noqa: S608 - fixed table names
                except sqlite3.OperationalError:
                    pass  # table not created yet
            db.commit()
        finally:
            db.close()
        return True

    def _wipe_health(self) -> bool:
        from ..health import ARCHIVE_FILE

        return self._wipe(
            self.settings.data_dir / ARCHIVE_FILE,
            ("days", "sleep_sessions", "exercises", "heart_rate_5min", "spo2"),
        )

    def _wipe_location(self) -> bool:
        return self._wipe(self.settings.data_dir / "state.db", ("locations", "location_events"))

    # -- status ----------------------------------------------------------------------------------

    def _sent(self, svc: str) -> tuple[str | None, str | None]:
        last = self.store.last(svc)
        if not last:
            return None, None
        at = datetime.fromtimestamp(float(last["at"]), self.tz)
        return at.isoformat(timespec="seconds"), f"{at:%H:%M}, {last.get('summary', '')}".rstrip(", ")

    def status_of(self, svc: str) -> dict[str, Any]:
        state, source, extra = (
            self.extras[svc].status() if svc in self.extras else getattr(self, f"_st_{svc}")()
        )
        at, summary = self._sent(svc)
        settings = {**self.store.settings(svc), **extra}
        if self.is_paused(svc):
            state = "paused"
        return {
            "state": state,
            "source": source,
            "last_sync": at,
            "last_sent_summary": summary,
            "settings": settings,
        }

    def status(self) -> dict[str, Any]:
        return {"connections": {svc: self.status_of(svc) for svc in self.names()}}

    def _st_calendar(self) -> tuple[str, str | None, dict[str, Any]]:
        src = self.source
        active = src.active()
        cals = [
            {"id": c.id, "name": c.name, "color": c.color, "account": c.account, "events": c.events}
            for c in self.phone.calendars()
        ]
        extra = {"provider": src.provider, "calendars": cals}
        age = src.phone_age()
        if active == "phone":
            fresh = age is not None and age <= src.fresh_s
            return ("on" if fresh else "basic"), "phone", extra
        if active == "google":
            return "on", "google", extra
        return ("needs_action" if src.provider == "phone" else "off"), None, extra

    def _st_health(self) -> tuple[str, str | None, dict[str, Any]]:
        h = self.settings.health
        if not h.enabled:
            return "off", None, {}
        return "on", "phone" if self.store.last("health") else str(h.provider), {}

    def _st_location(self) -> tuple[str, str | None, dict[str, Any]]:
        if not self.settings.location.enabled:
            return "off", None, {}
        zones_only = bool(self.store.settings("location").get("zones_only"))
        return ("basic" if zones_only else "on"), "phone", {}

    def _st_home(self) -> tuple[str, str | None, dict[str, Any]]:
        h = homemod.load_home(self.settings.data_dir)
        if h is None:
            return "off", None, {}
        keep = {k: h.get(k) for k in ("lat", "lon", "label", "stop_id", "stop_name")}
        return "on", "phone", keep

    def _st_hue(self) -> tuple[str, str | None, dict[str, Any]]:
        st = self.hue.status()
        if st["state"] in ("searching", "waiting_button"):
            return "needs_action", "bridge", {"pairing": st}
        return ("on" if self.hue.paired() else "off"), ("bridge" if self.hue.paired() else None), {}

    def _st_mail(self) -> tuple[str, str | None, dict[str, Any]]:
        m = self.mail_status()
        return ("on" if m["connected"] else "off"), (m["provider"] if m["connected"] else None), {}

    def _st_music(self) -> tuple[str, str | None, dict[str, Any]]:
        s = self.store.settings("music")
        if not s.get("enabled"):
            return "off", None, {}
        if s.get("permission") == "missing":
            return "needs_action", "phone", {}
        return "on", "phone", {}

    def _st_driving(self) -> tuple[str, str | None, dict[str, Any]]:
        if not self.settings.driving.enabled:
            return "off", None, {}
        if os.environ.get("TOMTOM_API_KEY", "").strip():
            return "on", "tomtom", {"live_traffic": True}
        return "basic", "osrm", {"live_traffic": False}

    def _st_contacts(self) -> tuple[str, str | None, dict[str, Any]]:
        return ("on" if self.store.settings("contacts").get("enabled") else "off"), "phone", {}

    def enabled(self, svc: str) -> bool:
        return bool(self.store.settings(svc).get("enabled")) and not self.is_paused(svc)
