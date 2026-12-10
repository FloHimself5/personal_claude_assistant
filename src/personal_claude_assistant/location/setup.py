"""`uv run owntracks-setup`: make sure OwnTracks credentials exist in .env and print the app settings.

The password goes to this terminal only (print, never the logging system / log files)."""

from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

import yaml
from dotenv import dotenv_values

USER_KEY, PASSWORD_KEY = "OWNTRACKS_USER", "OWNTRACKS_PASSWORD"
DEFAULT_USER = "jarvis"


def ensure_credentials(env_path: Path) -> tuple[str, str, bool]:
    """(user, password, created): reads .env, appends missing keys (strong random password)."""
    values = dotenv_values(env_path) if env_path.exists() else {}
    user = (values.get(USER_KEY) or "").strip()
    password = (values.get(PASSWORD_KEY) or "").strip()
    add: list[str] = []
    if not user:
        user = DEFAULT_USER
        add.append(f"{USER_KEY}={user}")
    if not password:
        password = secrets.token_urlsafe(24)
        add.append(f"{PASSWORD_KEY}={password}")
    if add:
        text = env_path.read_text() if env_path.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        env_path.write_text(text + "\n".join(add) + "\n")
        env_path.chmod(0o600)
    return user, password, bool(add)


def instructions(public_url: str, user: str, password: str, enabled: bool) -> str:
    url = f"{public_url.rstrip('/')}/owntracks" if public_url else "<dashboard.public_url>/owntracks"
    lines = [
        "OwnTracks setup (phone app → Settings / Preferences)",
        "",
        "  Connection → Mode:    HTTP",
        f"  Connection → URL:     {url}",
        "  Identification → Authentication: on",
        f"    UserID:             {user}",
        f"    Password:           {password}",
        "  TLS:                  on (the URL is https via Tailscale serve)",
        "  Device ID / Tracker ID: anything short, e.g. 'phone'",
        "",
        "iOS: allow location access 'Always' (Settings → OwnTracks → Location → Always, Precise on).",
        "Battery: use monitoring mode 'Significant changes' (tap the mode icon on the map);",
        "  'Move' mode is precise but drains the battery.",
        "Regions defined in the app (Regions) are sent as waypoints and give arrive/leave events.",
        "Test: tap the 'publish now' arrow on the map, then ask Jarvis 'where am I?'.",
    ]
    if not public_url:
        lines.insert(0, "WARNING: dashboard.public_url is empty: set it to your Tailscale https URL.\n")
    elif not public_url.startswith("https://"):
        lines.insert(0, "WARNING: dashboard.public_url is not https; the password would travel in clear.\n")
    if not enabled:
        lines.insert(0, "NOTE: location.enabled is false in config.yaml; set it to true and restart.\n")
    lines.append("Restart the assistant after the first setup so it reads the new .env values.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Print OwnTracks settings (creates credentials if missing)")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args(argv)
    config = Path(args.config).expanduser().resolve()
    if not config.exists():
        sys.exit(f"{config} not found")
    raw = yaml.safe_load(config.read_text()) or {}
    public_url = str((raw.get("dashboard") or {}).get("public_url") or "").strip()
    enabled = bool((raw.get("location") or {}).get("enabled"))
    user, password, created = ensure_credentials(config.parent / ".env")
    if created:
        print(f"Added OwnTracks credentials to {config.parent / '.env'}.\n")
    print(instructions(public_url, user, password, enabled))


if __name__ == "__main__":
    main()
