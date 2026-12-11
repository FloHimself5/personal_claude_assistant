"""SettingsService: read and change the catalog's settings (catalog.py) for one instance.

Server settings change live where the feature supports it (spoken replies: tts modes; quiet hours and
digests: ``app_settings.json``, read by the notice gate on every check) or else in the per-instance overlay
``admin.overrides.yaml`` (instances/overrides.py; a restart applies it). App settings go to the phone as the
``settings.set`` command over the app event stream (connections/commands.CommandQueue) and come back acked
with the new value; when no app is online the answer says so. Logs name the key only, never values."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import catalog
from .catalog import Setting

log = logging.getLogger(__name__)

APP_TIMEOUT_S = 8.0
OK, OFFLINE, REFUSED, INVALID, UNAVAILABLE, FAILED = (
    "ok",
    "offline",
    "refused",
    "invalid",
    "unavailable",
    "failed",
)


@dataclass
class Change:
    """The outcome of a get/set: `state` ok | offline | refused | invalid | unavailable | failed."""

    setting: Setting
    state: str
    old: Any = None
    new: Any = None
    restart: bool = False
    """The change waits for a restart (overlay)."""
    message: str = ""
    had_override: bool = False
    """Overlay only: the key was in the overlay before (undo then restores it instead of removing it)."""

    @property
    def ok(self) -> bool:
        return self.state == OK


def _dig(obj: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else getattr(obj, part, None)
        if obj is None:
            return None
    return obj


class SettingsService:
    def __init__(
        self,
        settings: Any,
        *,
        active: set[str] | None = None,
        tts: Any = None,
        commands: Any = None,
        notice_file: Path | None = None,
        audit: Any = None,
        restart: Callable[[], str] | None = None,
    ) -> None:
        self.settings = settings
        self.active = set(active or ())
        """Names of the active features (a setting with `feature` needs it)."""
        self.tts = tts
        self.commands = commands
        """connections.commands.CommandQueue (None = no phone link)."""
        self.notice_file = notice_file
        self.audit = audit
        """admin_console.audit.AuditLog (None = no console)."""
        self.restart = restart
        """Starts a restart of this instance (admins only); None = not managed / not allowed."""

    # ---- who may do what ------------------------------------------------------------------------
    @property
    def role(self) -> str:
        return str(getattr(getattr(self.settings, "instance", None), "role", "admin") or "admin")

    @property
    def admin_name(self) -> str:
        return str(getattr(getattr(self.settings, "instance", None), "admin_name", "") or "the admin")

    def available(self, s: Setting) -> bool:
        return not s.feature or s.feature in self.active

    def effective_tier(self, s: Setting) -> str:
        """The tier on this instance: admin-only settings are refer-only on a user-role instance."""
        if s.admin_only and self.role == "user":
            return "refer"
        return s.tier

    def why_refer(self, s: Setting, lang: str = "en") -> str:
        de = lang == "de"
        if s.admin_only and self.role == "user":
            return (
                f"Das stellt {self.admin_name} (Admin) ein."
                if de
                else f"Only {self.admin_name} (admin) can change that."
            )
        if s.reason:
            return s.reason
        return "Nur von Hand." if de else "Only by hand."

    # ---- reading --------------------------------------------------------------------------------
    def server_value(self, s: Setting, chat_key: str = "") -> Any:
        if s.store == "tts":
            return self.tts.mode(chat_key) if self.tts is not None else "off"
        if s.store == "notice":
            quiet, digests = self._notice()
            return quiet if s.key == "notifications.quiet" else digests
        if s.store == "overlay":
            from ..instances import overrides

            values = overrides.load(self.base_dir)
            if s.target in values:
                return values[s.target]
            return _dig(self.settings, s.target)
        return None

    @property
    def base_dir(self) -> Path:
        return Path(getattr(self.settings, "base_dir", "."))

    def _notice(self) -> tuple[str, list[str]]:
        from ..core.notice import stored_notifications

        got = stored_notifications(self.notice_file) if self.notice_file else None
        if got is not None:
            return got
        cfg = getattr(self.settings, "notifications", None)
        return str(getattr(cfg, "quiet", "") or ""), list(getattr(cfg, "digests", []) or [])

    async def get(self, s: Setting, chat_key: str = "") -> Change:
        if not self.available(s):
            return Change(s, UNAVAILABLE, message=f"{s.feature} is off on this instance")
        if s.kind == "none":
            return Change(s, REFUSED)
        if s.side == "server":
            return Change(s, OK, new=self.server_value(s, chat_key))
        state, msg, res = await self._phone("settings.get", {"keys": [s.target or s.key]})
        if state != OK:
            return Change(s, state, message=msg)
        return Change(s, OK, new=(res.get("values") or {}).get(s.target or s.key))

    # ---- changing -------------------------------------------------------------------------------
    async def set(
        self,
        s: Setting,
        value: Any,
        chat_key: str = "",
        *,
        actor: str = "chat",
        confirmed: bool = False,
        remove_override: bool = False,
    ) -> Change:
        """Change `s` to `value`. A refer-only setting is refused; an ``ask`` one needs `confirmed`
        (the caller posts the confirm card). `remove_override` (undo) drops the overlay key instead."""
        tier = self.effective_tier(s)
        if tier == "refer":
            return Change(s, REFUSED, message=self.why_refer(s))
        if tier == "ask" and not confirmed:
            return Change(s, REFUSED, message="needs confirmation")
        if not self.available(s):
            return Change(s, UNAVAILABLE, message=f"{s.feature} is off on this instance")
        try:
            clean = catalog.check(s, value)
        except ValueError as e:
            return Change(s, INVALID, message=str(e))
        if s.side == "app":
            ch = await self._set_app(s, clean)
        else:
            ch = self._set_server(s, clean, chat_key, remove_override)
        if ch.ok:
            log.info("settings: %s changed (%s, %s)", s.key, s.side, actor)
            self._audit(s, ch, actor)
        return ch

    def _set_server(self, s: Setting, value: Any, chat_key: str, remove: bool) -> Change:
        old = self.server_value(s, chat_key)
        if s.store == "tts":
            if self.tts is None:
                return Change(s, UNAVAILABLE, message="spoken replies are off on this instance")
            self.tts.set_mode(chat_key, value)
            return Change(s, OK, old, value)
        if s.store == "notice":
            if self.notice_file is None:
                return Change(s, UNAVAILABLE, message="notification settings are not available")
            from ..core.notice import save_app_notifications

            quiet, digests = self._notice()
            if s.key == "notifications.quiet":
                quiet = value
            else:
                digests = value
            q, d = save_app_notifications(self.notice_file, quiet, digests)
            return Change(s, OK, old, q if s.key == "notifications.quiet" else d)
        if s.store == "overlay":
            from ..instances import overrides
            from ..instances.control import restart_needed

            had = s.target in overrides.load(self.base_dir)
            try:
                if remove:
                    overrides.set_values(self.base_dir, {}, remove=(s.target,))
                else:
                    overrides.set_values(self.base_dir, {s.target: value})
            except (OSError, ValueError) as e:
                return Change(s, FAILED, message=str(e))
            try:
                needs = restart_needed(self.settings) if s.restart else False  # live settings never wait
            except Exception:  # noqa: BLE001 - a broken registry only loses the hint
                needs = True
            new = self.server_value(s, chat_key)
            return Change(s, OK, old, new, restart=needs, had_override=had)
        return Change(s, REFUSED)

    async def _set_app(self, s: Setting, value: Any) -> Change:
        state, msg, res = await self._phone("settings.set", {"key": s.target or s.key, "value": value})
        if state != OK:
            return Change(s, state, message=msg)
        return Change(s, OK, res.get("old"), res.get("value", value))

    async def _phone(self, kind: str, payload: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
        """One ephemeral phone command: (state, message, ack result)."""
        if self.commands is None:
            return OFFLINE, "no phone app is linked", {}
        from ..connections.commands import DONE
        from ..connections.commands import FAILED as CMD_FAILED

        res = await self.commands.send(kind, payload, timeout=APP_TIMEOUT_S)
        if res.state == DONE:
            return OK, "", dict(res.result or {})
        if res.state == CMD_FAILED:
            return FAILED, res.error, {}
        return OFFLINE, "the phone app is offline", {}

    def _audit(self, s: Setting, ch: Change, actor: str) -> None:
        """Overlay changes show in the admin console; they get an audit line there."""
        if self.audit is None or s.store != "overlay":
            return
        try:
            name = getattr(getattr(self.settings, "instance", None), "name", "") or self.base_dir.name
            self.audit.record(
                f"{actor}:{self.role}",
                "settings.set",
                name,
                {"key": s.target, "value": ch.new},
                result="restart needed" if ch.restart else "applied",
            )
        except Exception:  # noqa: BLE001 - the audit is a record, never a blocker
            log.exception("settings: audit failed")
