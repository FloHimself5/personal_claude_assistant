"""The household instance: a Jarvis without a person, for the shared display (docs/instances.md "Household").

``role: household`` in ``instances.yaml`` makes one. It is a profile, not a set of switches: whatever its
``config.yaml`` or the admin console says, `profile` keeps only the settings a display needs, `FEATURES` is
the list of features that may be built and `HouseholdOnly` the list of paths it answers. All three deny by
default, so a feature added later stays off here until somebody puts it on the list on purpose.

Everywhere else it counts as an instance with the role ``user`` (no admin rights) that is nobody: it is not a
member of anything between people (every share point but ``SHARES``), whatever ``instances.yaml`` says."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from ..util.db import read_only_uri

SHARES = ("kitchen", "home", "wall", "ring")
"""The only share points a household instance can belong to."""

KEEP: dict[str, tuple[str, ...] | None] = {
    "instance": ("name", "color", "household"),
    "data_dir": None,
    "secrets": None,
    "agent": (
        "workspace", "model", "models", "max_turns", "max_budget_usd_per_message", "daily_budget_usd",
        "timeout_seconds", "daily_reset_hour", "idle_reset_minutes", "max_turns_per_session",
        "stream_replies",
    ),
    "dashboard": ("host", "port", "public_url"),
    "app": ("rate_per_minute", "max_upload_mb", "keep_events"),
    "notifications": ("language",),
    "logging": ("dir", "keep_days", "level", "stdout_level"),
    "routines": ("timezone", "weather"),
    "transit": (
        "enabled", "provider", "efa_url", "api_url", "home", "home_stop_id", "products", "rate_per_minute",
    ),
    "smarthome": ("hue", "aliases", "glide"),
    "plugs": ("devices", "timeout_seconds"),
    "kiosk": None,
    "kitchen": ("open_food_facts", "nonfood_keywords"),
    "party": None,
    "backup": ("dir", "time", "keep_daily", "keep_weekly", "offsite", "smoke_delay_seconds"),
    "media": None,
    "tts": None,
}  # fmt: skip
"""Config section -> the keys that count (None: all of it). Everything else is ignored."""

FEATURES = frozenset(
    {
        "tts",
        "kiosk_wake",
        "kiosk_rooms",
        "device_actions",
        "smarthome_groups",
        "smarthome_glide",
        "plugs",
        "party",
        "wall_todos",
        "kiosk_ring",
        "backup",
    }  # fmt: skip
)
"""Registered features a household instance may build."""

_COPIED = ("notifications", "routines", "transit", "smarthome", "plugs", "kiosk", "party", "media", "tts")
PLACE = {**{k: KEEP[k] for k in _COPIED}, "agent": ("model", "models")}
"""What ``new --household --like <name>`` copies from an instance: the home's equipment, where it is, and
the model that answers at its kiosk today."""


def _pick(raw: dict[str, Any], keep: dict[str, tuple[str, ...] | None]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for section, keys in keep.items():
        value = raw.get(section)
        if value is None:
            continue
        if keys is None:
            out[section] = value
        elif isinstance(value, dict) and (kept := {k: value[k] for k in keys if k in value}):
            out[section] = kept
    return out


def profile(raw: dict[str, Any], sections: dict[str, Any]) -> dict[str, Any]:
    """The config a household instance runs with. ``sections`` = ``Settings.model_fields``: every section with
    an ``enabled`` switch that is not needed here is switched off, whatever its default."""
    out = _pick(raw, KEEP)
    transit, plugs = out.get("transit") or {}, out.get("plugs") or {}
    weather = (out.get("routines") or {}).get("weather") or {}
    stop = transit.get("home") or transit.get("home_stop_id") or (transit.get("enabled") and "lat" in weather)
    on = {
        "dashboard": True,
        "app": True,
        "kitchen": True,
        "smarthome": True,
        "device_actions": True,
        "backup": True,  # the nightly copy, and the start check the updater waits for
        "transit": bool(stop) and transit.get("enabled") is not False,
        "plugs": bool(plugs.get("devices")),
    }
    for name, info in sections.items():
        if "enabled" not in getattr(info.annotation, "model_fields", {}):
            continue
        if name in on:
            out[name] = {**(out.get(name) or {}), "enabled": on[name]}
        elif name not in KEEP:
            out[name] = {"enabled": False}
    out["routines"] = {**(out.get("routines") or {}), "enabled": False}
    out["channels"] = {"discord": {"enabled": False}}
    out["notify"] = {"target": "app"}
    out["agent"] = {
        **(out.get("agent") or {}),
        "web": {"enabled": False},
        "builtin_tools": [],
        "glance": False,
    }
    out["app"] |= {"user_id": "household", "app_update": {"enabled": False}}
    # switching only: the log of readings, rules and alerts stay with the instance that has them
    out["plugs"] |= {"readings_interval_seconds": 0, "weekly_line": False}
    out["logging"] = {**(out.get("logging") or {}), "notify_errors": False}
    return out


def tailor(name: str, service: Any, data_dir: Path) -> None:
    """Narrow a feature that was just built. The backup normally takes the whole shared folder along (money,
    contracts, "Us"): here only this instance's own folder, with the room pictures as its documents. The
    shared folder is in the backup of every person."""
    if name == "backup":
        from ..kiosk.rooms import FOLDER

        service.sources = [("data", data_dir)]
        service.library = data_dir / FOLDER


# ---- web: which paths it answers -----------------------------------------------------------------------


def _paths() -> list[tuple[str, re.Pattern[str]]]:
    from ..app_api.kiosk_routes import KIOSK_ROUTES

    api = [
        *KIOSK_ROUTES,
        ("POST", "/pair"),  # a kiosk code (assistant kiosk create)
        ("POST", "/kiosk/pair/local"),  # only with kiosk.auto_pair_local
        ("GET", "/files/{id}"),  # signed links: the spoken answers of its own chat
    ]
    own = [
        ("GET", "/healthz"),
        ("GET", "/kiosk"),
        ("GET", "/kiosk/"),
        ("GET", "/kiosk/{file}"),
        ("GET", "/ops/summary"),  # counts only, with the token the admin's instance reads on this machine
        ("POST", "/ops/control/{action}"),
    ]

    def pattern(template: str) -> re.Pattern[str]:
        return re.compile("[^/]+".join(re.escape(p) for p in re.split(r"\{[^}]+\}", template)))

    return [(m, pattern("/api/v1" + p)) for m, p in api] + [(m, pattern(p)) for m, p in own]


class HouseholdOnly:
    """ASGI middleware: 404 for every path a display does not need (dashboard, phone app, anything a feature
    adds later), before any login is looked at."""

    def __init__(self, app: Any) -> None:
        self.app, self.paths = app, _paths()

    def allows(self, method: str, path: str) -> bool:
        method = "GET" if method == "HEAD" else method
        return any(m == method and p.fullmatch(path) for m, p in self.paths)

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[Any]],
        send: Callable[[Any], Awaitable[None]],
    ) -> None:
        if scope["type"] == "http" and not self.allows(scope["method"], scope["path"]):
            from starlette.responses import JSONResponse

            await JSONResponse({"detail": "Not Found"}, 404)(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await self.app(scope, receive, send)


# ---- creating one --------------------------------------------------------------------------------------

TEMPLATE = """\
# The household's Jarvis: no person, only what a shared display needs (docs/instances.md "Household").
# Most settings of a normal config.yaml are ignored here on purpose. Everything below but the first entry
# is optional.
"""

DEFAULTS: dict[str, Any] = {
    "instance": {"household": True},
    "notifications": {"language": "en"},
    "routines": {"timezone": "Europe/Berlin", "weather": {"city": ""}},
    "transit": {"home": ""},
}
HINTS = {
    "instance": "keep this line",
    "notifications": "language of notices: de or en",
    "routines": "weather on the display: a city, or lat and lon",
    "transit": "departures: the name of your stop (empty: none)",
    "plugs": "smart plugs (devices), as in config.example.yaml",
    "kiosk": "guest_wifi, display_control, auto_pair_local, wake_word (docs/kiosk.md)",
}


def _load(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _json(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _saved_home(db: Path) -> dict[str, Any] | None:
    """Where the home is, when it was only saved as the place "home": that one row, nothing about where
    anybody was. The departures at the person's own kiosk start there."""
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(read_only_uri(db), uri=True, timeout=5)
        try:
            row = con.execute(
                "SELECT lat, lon FROM location_zones WHERE name='home' COLLATE NOCASE"
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return {"lat": row[0], "lon": row[1]} if row else None


def like(home: Path, port: int) -> dict[str, Any]:
    """The home's equipment from another instance's folder: its config with the admin console's changes and
    "Set home here" (weather place, stop) applied. No name, account or anything else about its person."""
    from ..connections.home import load_home
    from . import overrides

    raw = overrides.merge(_load(home / "config.yaml"), overrides.load(home))
    out = _pick(raw, PLACE)
    lang = _json(home / "data" / "app_settings.json").get("language")  # chosen in the app: beats the config
    if lang in ("de", "en"):
        out["notifications"] = {"language": lang}
    place = load_home(home / "data")
    if place is None and (raw.get("location") or {}).get("enabled"):
        place = _saved_home(home / "data" / "state.db")
    if place:
        weather = dict((out.get("routines") or {}).get("weather") or {})
        weather |= {"lat": place["lat"], "lon": place["lon"]}
        if place.get("label"):
            weather["city"] = place["label"]
        out["routines"] = {**(out.get("routines") or {}), "weather": weather}
        if place.get("stop_id"):
            out["transit"] = {**(out.get("transit") or {}), "home_stop_id": place["stop_id"]}
    for section in ("transit", "plugs"):
        if not (raw.get(section) or {}).get("enabled"):
            out.pop(section, None)
    url = urlsplit(str((raw.get("dashboard") or {}).get("public_url") or ""))
    if url.hostname:
        out["dashboard"] = {"public_url": f"{url.scheme}://{url.hostname}:{port}"}
    return out


def config_text(values: dict[str, Any]) -> str:
    out = TEMPLATE
    for key in dict.fromkeys([*DEFAULTS, *HINTS, *values]):
        hint = f"# {HINTS[key]}\n" if key in HINTS else ""
        value = values.get(key) or DEFAULTS.get(key)
        body = yaml.safe_dump({key: value}, sort_keys=False, allow_unicode=True) if value else f"# {key}:\n"
        out += f"\n{hint}{body}"
    return out


def _plug_logins(values: dict[str, Any], env: Path) -> str:
    """The lines of ``env`` the plugs' own logins need (their config names the variables); nothing else."""
    devices = [d for d in (values.get("plugs") or {}).get("devices") or [] if isinstance(d, dict)]
    names = {str(d[k]) for d in devices for k in ("user_env", "password_env") if d.get(k)}
    if not names or not env.is_file():
        return ""
    lines = env.read_text(encoding="utf-8").splitlines()
    return "".join(f"{ln}\n" for ln in lines if ln.partition("=")[0].strip() in names)


def create(home: Path, port: int, source: Path | None = None) -> list[str]:
    """The folder of a new household instance; ``source`` = the folder of the instance to be like. Returns
    what was made. Owner only (0700), like every instance folder; the config may hold the guest Wi-Fi."""
    from ..kiosk.rooms import FOLDER

    values = like(source, port) if source is not None else {}
    home.mkdir(parents=True)
    home.chmod(0o700)
    config = home / "config.yaml"
    config.touch(mode=0o600)
    config.write_text(config_text(values), encoding="utf-8")
    (home / "workspace").mkdir()
    (home / "data").mkdir()
    made = ["config.yaml", "workspace/", "data/"]
    if source is None:
        return made
    if (rooms := source / "data" / FOLDER).is_dir():
        shutil.copytree(rooms, home / "data" / FOLDER)
        made.append(f"data/{FOLDER}/")
    if logins := _plug_logins(values, source / ".env"):
        (home / ".env").touch(mode=0o600)
        (home / ".env").write_text(logins, encoding="utf-8")
        made.append(".env (plug logins)")
    return made


def listens(home: Path) -> bool:
    """Its config has the wake word listener on (copied: the other instance hears the same microphone)."""
    kiosk = _load(home / "config.yaml").get("kiosk") or {}
    return bool((kiosk.get("wake_word") or {}).get("enabled"))


def join_existing(name: str, root: Path) -> list[str]:
    """Join the ``kitchen`` and ``home`` share points that exist already. Only the registry changes: a new
    folder has nothing to bring along, and the other members' files stay where they are."""
    from .registry import load, load_shared, save

    shared = load_shared(root)
    joined = [p for p in ("kitchen", "home") if shared.get(p)]
    for p in joined:
        shared[p] = [*dict.fromkeys([*shared[p], name])]
    if joined:
        save(load(root), root, shared=shared)
    return joined
