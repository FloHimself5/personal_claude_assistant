"""macOS menu-bar item for the desktop app (NSStatusItem); no-op off macOS or without AppKit."""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

ICONS = Path(__file__).resolve().parents[2] / "assets" / "icons"
POLL_SECONDS = 30.0


def parse_status(payload: Any) -> tuple[int, int]:
    """(running, waiting) from the /api/menubar payload; garbage counts as idle."""
    if not isinstance(payload, dict):
        return 0, 0
    out = []
    for key in ("running", "waiting"):
        v = payload.get(key, 0)
        out.append(v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0)
    return out[0], out[1]


def status_text(running: int, waiting: int) -> str:
    if not running and not waiting:
        return "Idle"
    parts = []
    if running:
        parts.append(f"Running: {running} helper{'s' if running != 1 else ''}")
    if waiting:
        parts.append(f"{waiting} approval{'s' if waiting != 1 else ''} waiting")
    return " · ".join(parts)


def is_busy(running: int, waiting: int) -> bool:
    return running > 0 or waiting > 0


def icon_name(busy: bool) -> str:
    return "jarvisMenuBusyTemplate.png" if busy else "jarvisMenuTemplate.png"


def should_enable(menu_bar: bool, platform: str = sys.platform) -> bool:
    return menu_bar and platform == "darwin"


def fetch_status(url: str, token: str, timeout: float = 3.0) -> tuple[int, int] | None:
    try:
        r = httpx.get(f"{url}/api/menubar", cookies={"dashboard_token": token}, timeout=timeout)
        r.raise_for_status()
        return parse_status(r.json())
    except (httpx.HTTPError, ValueError):
        return None


class MenuBar:
    """Thin AppKit wrapper. Create/attach on the main thread (e.g. webview.start(func=...))."""

    def __init__(self, url: str, token: str, actions: dict[str, Callable[[], None]]) -> None:
        self.url, self.token, self.actions = url, token, actions
        self._item: Any = None
        self._status_item: Any = None
        self._images: dict[bool, Any] = {}
        self._handler: Any = None
        self._stop = threading.Event()

    def start(self) -> bool:
        """Create the status item and start polling; False when AppKit is unavailable."""
        try:
            from AppKit import NSMenu, NSMenuItem, NSObject, NSStatusBar
            from PyObjCTools import AppHelper
        except ImportError:
            return False
        try:
            actions = self.actions

            class Handler(NSObject):
                def fire_(self, sender):  # noqa: N802 - Cocoa selector
                    fn = actions.get(str(sender.representedObject()))
                    if fn:
                        fn()

            self._handler = Handler.alloc().init()
            for busy in (False, True):
                # SF Symbol first: our template PNG and a code-drawn glyph both rendered as an empty slot
                self._images[busy] = _symbol(busy) or _draw_orb(busy)
            self._item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
            if self._images.get(False) is not None:
                self._item.button().setImage_(self._images[False])
            else:
                self._item.button().setTitle_("◉")  # visible fallback instead of an empty slot
            menu = NSMenu.alloc().init()

            def add(title: str, key: str | None) -> Any:
                mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    title, "fire:" if key else None, ""
                )
                if key:
                    mi.setTarget_(self._handler)
                    mi.setRepresentedObject_(key)
                menu.addItem_(mi)
                return mi

            add("Open Jarvis", "open")
            add("Ask…", "ask")
            menu.addItem_(NSMenuItem.separatorItem())
            self._status_item = add("Idle", None)
            add("Approvals…", "approvals")
            menu.addItem_(NSMenuItem.separatorItem())
            add("Quit", "quit")
            self._item.setMenu_(menu)
            self._call_after = AppHelper.callAfter
        except Exception:  # noqa: BLE001 - never break the app over a menu item
            log.exception("menu bar setup failed")
            return False
        threading.Thread(target=self._poll, daemon=True, name="menubar-poll").start()
        return True

    def _poll(self) -> None:
        while not self._stop.is_set():
            st = fetch_status(self.url, self.token)
            if st is not None:
                self._call_after(self._apply, *st)
            self._stop.wait(POLL_SECONDS)

    def _apply(self, running: int, waiting: int) -> None:
        self._status_item.setTitle_(status_text(running, waiting))
        img = self._images.get(is_busy(running, waiting))
        if img is not None:
            self._item.button().setImage_(img)

    def stop(self) -> None:
        self._stop.set()


def _draw_orb(busy: bool):
    """The N02 pulse-orb glyph as an 18 pt template image (centre dot + two rings; busy adds a corner dot)."""
    from AppKit import NSBezierPath, NSColor, NSImage, NSMakeRect

    img = NSImage.alloc().initWithSize_((18, 18))
    img.lockFocus()
    NSColor.blackColor().set()
    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(6.2, 6.2, 5.6, 5.6)).fill()
    for r, w, alpha in ((5.6, 1.5, 0.85), (8.2, 1.1, 0.5)):
        NSColor.colorWithCalibratedWhite_alpha_(0.0, alpha).set()
        ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(9 - r, 9 - r, 2 * r, 2 * r))
        ring.setLineWidth_(w)
        ring.stroke()
    if busy:
        NSColor.blackColor().set()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(13.2, 13.2, 4.6, 4.6)).fill()
    img.unlockFocus()
    img.setTemplate_(True)
    return img


def _symbol(busy: bool):
    """macOS SF Symbol close to the pulse orb: dot in a ring (filled while busy); None if unavailable."""
    try:
        from AppKit import NSImage

        name = "smallcircle.filled.circle.fill" if busy else "smallcircle.filled.circle"
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "Jarvis")
        if img is None:
            return None
        img.setTemplate_(True)
        return img
    except Exception:  # noqa: BLE001 - older macOS without SF Symbols
        return None
