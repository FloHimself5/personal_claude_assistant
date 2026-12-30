"""Route allow-list of the kiosk device role (deny by default).

A kiosk token may call only the (method, route template) pairs below; every other route answers 403.
The check runs in the shared device-auth dependency, so routes added later by features are denied until
they are listed here on purpose. Templates are the registered paths without the `/api/v1` prefix."""

from __future__ import annotations

from fastapi import HTTPException, Request

KIOSK_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/status"),  # device status / ping
        ("POST", "/chat"),  # its own session
        ("POST", "/chat/stop"),  # stops only its own turns
        ("GET", "/events"),  # chat stream, its own chat only
        ("GET", "/messages"),  # its own chat history
        ("GET", "/kitchen/shopping"),
        ("POST", "/kitchen/shopping"),  # add / check / remove
        ("GET", "/home"),  # lights, read
        ("POST", "/home"),  # lights: switch, scene, colour glide (the set-home location form is refused)
        ("GET", "/plugs"),
        ("POST", "/plugs/{name}"),
        ("GET", "/todos"),  # read-only
        ("POST", "/upload"),  # voice message (audio only) into its own chat
        ("GET", "/kiosk/glance"),  # time, weather, next departures: nothing else
        ("GET", "/kiosk/display"),  # host screen brightness, read (off unless kiosk.display_control)
        ("GET", "/kiosk/wifi"),  # guest Wi-Fi + QR (off unless kiosk.guest_wifi; guest network only)
        ("GET", "/kiosk/rooms"),  # room pictures of the lights panel (kiosk/rooms.py)
        ("GET", "/kiosk/rooms/{room}/{picture}"),  # only files a room's manifest lists
        ("GET", "/kiosk/phones"),  # whose phone can be rung (household only, findphone/kiosk_feature.py)
        ("POST", "/kiosk/phones"),  # ask for a ring or stop it: that person's own Jarvis decides
        ("POST", "/kiosk/display"),  # host screen brightness, set 1..100 percent
        ("POST", "/kiosk/screen"),  # a screen agent registers (kiosk/screens.py)
        ("POST", "/kiosk/screen/wake"),  # its wake word: goes to the page on the same screen only
        ("POST", "/kiosk/screen/display"),  # its answer to a brightness request
    }
)

HOUSEHOLD_ROUTES = frozenset({("GET", "/kiosk/phones"), ("POST", "/kiosk/phones")})
"""Those of them that exist on the household's instance only."""


def route_allowed(method: str, template: str, prefix: str) -> bool:
    path = template[len(prefix) :] if template.startswith(prefix) else template
    return (method.upper(), path) in KIOSK_ROUTES


def check_kiosk_request(request: Request, prefix: str) -> None:
    """403 unless the matched route is on the allow-list (no matched route: denied)."""
    route = request.scope.get("route")
    template = getattr(route, "path", "")
    if not template or not route_allowed(request.method, template, prefix):
        raise HTTPException(403, "not available on a kiosk device")
