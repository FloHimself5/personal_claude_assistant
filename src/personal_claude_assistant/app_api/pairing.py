"""Pairing a phone: `/app pair|download|devices|revoke <name>` chat command and the `uv run app-pair` CLI."""

from __future__ import annotations

import argparse
import asyncio
import logging
import secrets
import sys
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..core.interfaces import Channel, IncomingMessage, OutgoingMessage
from .devices import CODE_TTL, DeviceStore
from .download import download_link, download_text

log = logging.getLogger(__name__)

USAGE = (
    "Usage: /app pair | /app download | /app devices | /app revoke <name> | /app updates | "
    "/app release <name> (admin)"
)
APP_CHANNEL = "app"


def pair_link(public_url: str, code: str) -> str:
    return f"jarvis://pair?url={quote(public_url, safe='')}&code={code}"


def pair_text(public_url: str, code: str, expires: float) -> str:
    until = datetime.fromtimestamp(expires).astimezone().strftime("%H:%M")
    lines = [
        f"Pairing code: **{code}** (one-time, valid {int(CODE_TTL // 60)} min, until {until})",
        f"Link: `{pair_link(public_url or '<dashboard.public_url>', code)}`",
        "Scan the QR code in the Jarvis app (or type the code).",
        "No app on the phone yet: `/app download` or `uv run app-pair --download`.",
    ]
    if not public_url:
        lines.insert(0, "Note: dashboard.public_url is empty; set it so the app knows where to connect.")
    return "\n".join(lines)


def devices_text(store: DeviceStore) -> str:
    devices = store.list()
    if not devices:
        return "No paired devices. `/app pair` to add one."

    def ts(v: float | None) -> str:
        return datetime.fromtimestamp(v).astimezone().strftime("%d.%m. %H:%M") if v else "never"

    return "Paired devices:\n" + "\n".join(
        f"- {d.name} (paired {ts(d.created)}, last seen {ts(d.last_seen)})" for d in devices
    )


def app_command(
    store: DeviceStore,
    user_id: str,
    public_url: str,
    channels: Mapping[str, Channel],
    tmp_dir: Path,
    update_label: Callable[[], str] | None = None,
    release: Callable[[str], str] | None = None,
) -> Callable[[IncomingMessage, str], Awaitable[str]]:
    """Router handler for `/app`. Pairing and revoking are refused from the app itself."""

    async def handle(msg: IncomingMessage, arg: str) -> str:
        verb, _, rest = arg.strip().partition(" ")
        verb = verb.lower()
        if verb == "devices":
            return devices_text(store)
        if verb == "updates":
            return update_label() if update_label else "App updates are not configured."
        if verb == "release":  # admin-only: the router refuses it on a user instance
            if release is None or not rest.strip():
                return "Usage: /app release <instance name>"
            try:
                return await asyncio.to_thread(release, rest.strip())
            except (LookupError, ValueError) as e:
                return str(e)
        if verb in ("pair", "revoke") and msg.channel == APP_CHANNEL:
            return "Pair or revoke devices from Discord or `uv run app-pair`."
        if verb == "revoke":
            if not rest.strip():
                return "Usage: /app revoke <name>"
            n = store.revoke(rest)
            return f"Revoked {n} device(s)." if n else "No active device with that name."
        if verb == "download":  # fine from the app too: it only fetches the APK the app can fetch anyway
            code, expires = store.new_download_code()
            text, link = download_text(public_url, code, expires), download_link(public_url, code)
        elif verb == "pair":
            code, expires = store.new_code(user_id)
            text, link = pair_text(public_url, code, expires), pair_link(public_url, code)
        else:
            return USAGE
        if not public_url:
            return text
        from ..util.qr import qr_png

        tmp_dir.mkdir(parents=True, exist_ok=True)
        png = tmp_dir / f"pair-{secrets.token_hex(4)}.png"
        try:
            png.write_bytes(qr_png(link))
            await channels[msg.channel].send(
                OutgoingMessage(msg.chat_id, text, reply_to=msg.message_id, files=[png])
            )
        except Exception:
            log.exception("could not post the QR code")
            return text
        finally:
            png.unlink(missing_ok=True)
        return ""

    return handle


def main(argv: list[str] | None = None) -> None:
    from ..config import load_settings
    from ..util.console import tolerant_stdout
    from ..util.qr import qr_text

    tolerant_stdout()  # block characters of the QR code, device names
    parser = argparse.ArgumentParser(description="Pair the Jarvis phone app (prints a one-time QR code)")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--list", action="store_true", help="list paired devices")
    parser.add_argument("--revoke", metavar="NAME", help="revoke a paired device")
    parser.add_argument("--download", action="store_true", help="QR code for a phone without the app")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.config)
    except FileNotFoundError as e:
        sys.exit(str(e))
    if settings.instance.household and not (args.list or args.revoke):
        sys.exit(
            "The household's Jarvis has no phone app. Pair a display: uv run assistant kiosk create <name>"
        )
    store = DeviceStore(settings.data_dir / "app.db")
    try:
        if args.list:
            print(devices_text(store))
            return
        if args.revoke:
            print(f"Revoked {store.revoke(args.revoke)} device(s).")
            return
        user = owner_id(settings)
        public_url = settings.dashboard.public_url
        if args.download:
            code, expires = store.new_download_code()
            text, link = download_text(public_url, code, expires), download_link(public_url, code)
        else:
            code, expires = store.new_code(user)
            text, link = pair_text(public_url, code, expires), pair_link(public_url, code)
        if not settings.app.enabled:
            print("NOTE: app.enabled is false in config.yaml; set it to true and restart.\n")
        print(text.replace("**", ""))
        if public_url:
            print()
            print(qr_text(link))
    finally:
        store.close()


def owner_id(settings: Any) -> str:
    """The allowlisted user the app speaks as: app.user_id, else the first Discord allowed user."""
    if settings.app.user_id:
        return str(settings.app.user_id)
    users = settings.channels.discord.allowed_users
    return str(users[0]) if users else "owner"


if __name__ == "__main__":
    main()
