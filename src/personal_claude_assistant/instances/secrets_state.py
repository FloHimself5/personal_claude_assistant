"""Which keys and credentials an instance has (R04): names, set / missing and last-changed time only.

Served on ``POST /ops/control/secrets``. A fixed allow-list of names: .env keys (checked in the process
environment, which the .env was loaded into) and token / credential files (checked on disk). A value is never
read into the answer: a key counts as set when it is non-empty, a file when it exists and is not empty;
"changed" is the modification time of the file (for .env keys: of the .env file)."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("DISCORD_TOKEN", "Discord"),
    ("ANTHROPIC_API_KEY", "Anthropic API"),
    ("BRAVE_API_KEY", "Web search"),
    ("DASHBOARD_TOKEN", "Dashboard"),
    ("ZEPP_EMAIL", "Health (Zepp)"),
    ("ZEPP_PASSWORD", "Health (Zepp)"),
    ("OWNTRACKS_USER", "Location (OwnTracks)"),
    ("OWNTRACKS_PASSWORD", "Location (OwnTracks)"),
    ("TOMTOM_API_KEY", "Driving (TomTom)"),
)
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds") if ts else None


def _file_item(name: str, group: str, path: Path | None) -> dict[str, Any]:
    """A credential file: set when it exists and has content (only size and mtime are looked at)."""
    try:
        st = path.stat() if path is not None else None
    except OSError:
        st = None
    ok = st is not None and st.st_size > 0
    return {
        "name": name,
        "group": group,
        "kind": "file",
        "set": ok,
        "changed": _iso(st.st_mtime) if ok else None,
    }


def _env_item(name: str, group: str, environ: dict[str, str], env_mtime: float | None) -> dict[str, Any]:
    ok = bool((environ.get(name) or "").strip())
    return {
        "name": name,
        "group": group,
        "kind": "env",
        "set": ok,
        "changed": _iso(env_mtime) if ok else None,
    }


def _dir(settings: Any, rel: Path | None, default: str) -> Path:
    base = Path(settings.data_dir)
    if rel is None:
        return base / default
    rel = Path(rel).expanduser()
    return rel if rel.is_absolute() else Path(settings.base_dir) / rel


def collect(
    settings: Any,
    environ: dict[str, str] | None = None,
    lidl_token: Callable[[Path], Path] | None = None,
    console_tokens: Path | None = None,
) -> dict[str, Any]:
    """``{"items": [{name, group, kind, set, changed}], "missing": ["<feature>: <name>", ...]}``."""
    from ..connections.mail import FILE as MAIL_FILE
    from ..lidl.token import _file as lidl_file

    environ = dict(os.environ) if environ is None else environ
    data = Path(settings.data_dir)
    try:
        env_mtime: float | None = (Path(settings.base_dir) / ".env").stat().st_mtime
    except OSError:
        env_mtime = None
    items = [_env_item(n, g, environ, env_mtime) for n, g in ENV_KEYS]
    ml = settings.mail_listener
    for env_name, group in ((ml.user_env, "Mail listener"), (ml.password_env, "Mail listener")):
        if env_name and _ENV_NAME.match(env_name):  # names from config.yaml, never values
            items.append(_env_item(env_name, group, environ, env_mtime))
    google = _dir(settings, settings.calendar.credentials_dir, "google")
    files = [
        ("dashboard_token", "Dashboard", data / "dashboard_token"),
        ("google/token.json", "Google Calendar", google / "token.json"),
        ("google/client_secret.json", "Google Calendar", google / "client_secret.json"),
        ("spotify_token.json", "Spotify", data / "spotify_token.json"),
        (
            "hue credentials",
            "Hue",
            _dir(settings, settings.smarthome.hue.credentials, "hue/credentials.json"),
        ),
        ("mail/credentials.json", "Mail (phone link)", data / MAIL_FILE),
        ("lidl token file", "Lidl", (lidl_token or lidl_file)(data)),
        ("admin_console.db", "Console tokens", console_tokens or data / "admin_console.db"),
    ]
    items += [_file_item(n, g, p) for n, g, p in files]
    items += claude_items(settings)
    have = {i["name"] for i in items if i["set"]}
    missing = missing_for_enabled(settings, have)
    login = next((i for i in items if i["kind"] == "login"), None)
    if login is not None and login["changed"] and not login["set"]:
        missing.append("Claude: not logged in (log in from the app: Server > Claude)")
    return {"items": items, "missing": missing}


def claude_items(settings: Any) -> list[dict[str, Any]]:
    """The Claude login (R09): logged in or not with the last check time (from the status the
    claude_login feature saves: method and plan only), and the long-lived token file if one is stored."""
    from ..claude_login.service import read_state
    from ..claude_login.status import LABELS
    from ..claude_login.token import token_path

    st = read_state(Path(settings.data_dir))
    how = LABELS.get(st.method, "") if st is not None and st.logged_in else ""
    login = {
        "name": f"Claude login ({how})" if how else "Claude login",
        "group": "Claude (subscription)",
        "kind": "login",
        "set": bool(st is not None and st.logged_in),
        "changed": st.checked_at if st is not None else None,
    }
    out = [login]
    tok = token_path(settings)
    if tok.exists():
        out.append(_file_item("claude_oauth_token", "Claude (subscription)", tok))
    return out


def missing_for_enabled(settings: Any, have: set[str]) -> list[str]:
    """A warning per enabled feature whose credentials are missing (feature and key names only)."""
    s, out = settings, []

    def need(feature: str, *names: str, any_of: bool = False) -> None:
        lacking = [n for n in names if n not in have]
        if lacking and (not any_of or len(lacking) == len(names)):
            out.append(f"{feature}: {', '.join(lacking)} missing")

    if s.location.enabled:
        need("location", "OWNTRACKS_USER", "OWNTRACKS_PASSWORD")
    if s.driving.enabled:
        need("driving", "TOMTOM_API_KEY")
    if s.health.enabled and s.health.provider == "zepp":
        need("health", "ZEPP_EMAIL", "ZEPP_PASSWORD")
    if s.calendar.enabled and s.calendar.provider in ("auto", "google"):
        need("calendar", "google/token.json")
    if s.spotify.enabled:
        need("spotify", "spotify_token.json")
    if s.smarthome.enabled:
        need("smarthome", "hue credentials")
    if s.lidl.enabled:
        need("lidl", "lidl token file")
    if s.admin_console.enabled:
        need("admin_console", "admin_console.db")
    if s.mail_listener.enabled:
        names = [n for n in (s.mail_listener.user_env,) if n and _ENV_NAME.match(n)]
        if s.mail_listener.password_env and _ENV_NAME.match(s.mail_listener.password_env):
            names.append(s.mail_listener.password_env)
        if names:
            need("mail_listener", *names)
    return out
