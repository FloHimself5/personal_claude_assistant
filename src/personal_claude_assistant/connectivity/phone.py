"""`/phone setup`: Android checklist so OwnTracks keeps reaching the dashboard over Tailscale."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

STALE_STEPS = (
    "• Open OwnTracks once (it resumes sending)\n"
    "• Battery → Unrestricted for OwnTracks **and** Tailscale\n"
    "• Tailscale: Always-on VPN (Settings → Network & internet → VPN → Tailscale ⚙)\n"
    "Full checklist: `/phone setup`"
)


def owntracks_url(public_url: str) -> str:
    return f"{public_url.rstrip('/')}/owntracks" if public_url else "<dashboard.public_url>/owntracks"


def setup_text(public_url: str) -> str:
    return (
        "**Android phone setup** (Tailscale + OwnTracks)\n"
        "1. Tailscale Always-on VPN: Settings → Network & internet → VPN → Tailscale ⚙ → "
        '**Always-on VPN** on ("Block connections without VPN" can stay off)\n'
        "2. Battery **Unrestricted** for Tailscale: Settings → Apps → Tailscale → Battery\n"
        "3. Battery **Unrestricted** for OwnTracks: Settings → Apps → OwnTracks → Battery\n"
        "4. OwnTracks location permission: **Allow all the time** "
        "(Apps → OwnTracks → Permissions → Location)\n"
        "5. OwnTracks monitoring mode: **Significant** or **Move** (toolbar icon on the map)\n"
        f"6. OwnTracks Preferences → Connection: mode HTTP, URL `{owntracks_url(public_url)}`, "
        "user/password from `uv run owntracks-setup`\n"
        "Test: OwnTracks → publish location now, then `/location status`."
    )


def phone_command(public_url: str) -> Callable[[Any, str], Awaitable[str]]:
    """Router handler for `/phone [setup]`."""

    async def handle(msg: Any, arg: str) -> str:
        if arg.strip().lower() not in ("", "setup"):
            return "Usage: /phone setup"
        return setup_text(public_url)

    return handle
