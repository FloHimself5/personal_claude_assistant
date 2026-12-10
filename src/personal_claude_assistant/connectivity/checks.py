"""Doctor checks: "Tailscale" (running + serve) and "Location fresh"."""

from __future__ import annotations

from ..doctor.checks import Check
from .service import ConnectivityService

TS_HINT = "open the Tailscale app on the Mac; `tailscale serve --bg <dashboard port>`"
LOC_HINT = "on the phone: open OwnTracks; Battery Unrestricted; Tailscale Always-on VPN (`/phone setup`)"


async def check_tailscale(svc: ConnectivityService) -> Check:
    if svc.tailscale is None:
        return Check("Tailscale", True, "not checked (connectivity off)")
    st = await svc.tailscale.status()
    if not st.supported:
        return Check("Tailscale", True, f"skipped ({st.detail})")
    return Check("Tailscale", st.ok, st.detail, "" if st.ok else TS_HINT)


async def check_location_fresh(svc: ConnectivityService) -> Check:
    name = "Location fresh"
    if svc.location is None:
        return Check(name, True, "location disabled")
    age = svc.location_age()
    if age is None:
        return Check(name, True, "paused")
    if age == float("inf"):
        return Check(name, False, "no point stored yet", LOC_HINT)
    hours = age / 3600
    if hours >= svc.cfg.location_stale_hours:
        return Check(name, False, f"stale: last point {hours:.0f} h ago", LOC_HINT)
    ago = f"{age / 60:.0f} min" if hours < 1 else f"{hours:.1f} h"
    return Check(name, True, f"last point {ago} ago")
