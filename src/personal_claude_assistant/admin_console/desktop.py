"""``jarvis-admin``: the Mac admin app. A client only: it never starts a Jarvis, it opens the admin
instance's ``/admin`` console (here, on the tailnet, or later on a Raspberry Pi) in a pywebview window and
puts a status menu in the macOS menu bar.

    uv run jarvis-admin pair <pair link>     # from /console in chat or the dashboard's /admin/pairing
    uv run jarvis-admin                      # window + menu bar
    uv run jarvis-admin status               # the menu-bar text in the terminal

The console token is kept in a 0600 file in the user's app-support folder and is never printed."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

log = logging.getLogger(__name__)
POLL_SECONDS = 30.0


def config_path(platform: str = sys.platform, home: Path | None = None) -> Path:
    home = home or Path.home()
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Jarvis Admin" / "console.json"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "jarvis-admin" / "console.json"


def parse_pair_link(link: str) -> tuple[str, str]:
    """(base url, code) from ``https://host[:port]/admin/pair?code=XXXX``; ValueError otherwise."""
    parts = urlsplit(link.strip())
    code = (parse_qs(parts.query).get("code") or [""])[0].strip()
    if parts.scheme not in ("http", "https") or not parts.netloc or not code:
        raise ValueError("expected the pair link, like https://<host>/admin/pair?code=ABCD-EFGH")
    return f"{parts.scheme}://{parts.netloc}", code


def save_config(path: Path, url: str, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"url": url, "token": token}, f)
    path.chmod(0o600)


def load_config(path: Path) -> dict[str, str] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and data.get("url") and data.get("token"):
        return {"url": str(data["url"]).rstrip("/"), "token": str(data["token"])}
    return None


def pair(link: str, name: str, path: Path, post: Callable[..., Any] = httpx.post) -> str:
    url, code = parse_pair_link(link)
    try:
        r = post(f"{url}/admin/api/v1/pair", json={"code": code, "name": name}, timeout=10)
    except httpx.HTTPError as e:
        return f"Could not reach {url} ({type(e).__name__})."
    if r.status_code != 200:
        return "Pairing refused: the code is wrong, used or expired (or this network is not allowed)."
    save_config(path, url, r.json()["token"])
    return f"Paired as {r.json().get('device', name)!r} with {url}. Start the app with: uv run jarvis-admin"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def fetch_menubar(cfg: dict[str, str], get: Callable[..., Any] = httpx.get) -> dict[str, Any] | None:
    try:
        r = get(f"{cfg['url']}/admin/api/v1/menubar", headers=_auth(cfg["token"]), timeout=5)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def window_url(cfg: dict[str, str], post: Callable[..., Any] = httpx.post) -> str | None:
    """A one-time login link for the window (the token itself never goes into a URL)."""
    try:
        r = post(f"{cfg['url']}/admin/api/v1/session", headers=_auth(cfg["token"]), timeout=5)
        r.raise_for_status()
        return cfg["url"] + str(r.json()["path"])
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def menu_lines(payload: dict[str, Any] | None) -> tuple[str, list[str]]:
    """(status-item title, menu lines) for the menu-bar item; the title stays short."""
    if payload is None:
        return "Jarvis ?", ["Admin instance not reachable"]
    up, total, issues = payload.get("up", 0), payload.get("total", 0), payload.get("issues", 0)
    title = f"Jarvis {up}/{total}" + (f" · {issues}!" if issues else "")
    lines = []
    for i in payload.get("instances") or []:
        cap = f" / {i['cap']:.2f}" if i.get("cap") else ""
        lines.append(
            f"{i.get('name', '?')} ({i.get('role', '')}): {i.get('status', '?')}"
            f" · ${i.get('spend', 0):.2f}{cap}"
        )
    needs = payload.get("needs") or []
    if needs:
        lines.append("Needs you:")
        lines += [f"  {n}" for n in needs]
    else:
        lines.append("Nothing needs you")
    return title, lines


# ---- macOS UI (not unit-tested: AppKit / pywebview) ------------------------------------------------


class ConsoleMenu:
    """NSStatusItem whose menu lists each instance, what needs the admin, Open console and Quit."""

    def __init__(self, cfg: dict[str, str], actions: dict[str, Callable[[], None]]) -> None:
        self.cfg, self.actions = cfg, actions
        self._stop = threading.Event()
        self._item: Any = None
        self._handler: Any = None

    def start(self) -> bool:
        try:
            from AppKit import NSObject, NSStatusBar
            from PyObjCTools import AppHelper
        except ImportError:
            return False
        actions = self.actions

        class Handler(NSObject):
            def fire_(self, sender):  # noqa: N802 - Cocoa selector
                fn = actions.get(str(sender.representedObject()))
                if fn:
                    fn()

        self._handler = Handler.alloc().init()
        self._item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
        self._call_after = AppHelper.callAfter
        self._apply(None)
        threading.Thread(target=self._poll, daemon=True, name="admin-menubar").start()
        return True

    def _poll(self) -> None:
        while not self._stop.is_set():
            self._call_after(self._apply, fetch_menubar(self.cfg))
            self._stop.wait(POLL_SECONDS)

    def _apply(self, payload: dict[str, Any] | None) -> None:
        from AppKit import NSMenu, NSMenuItem

        title, lines = menu_lines(payload)
        self._item.button().setTitle_(title)
        menu = NSMenu.alloc().init()

        def add(text: str, key: str | None = None) -> None:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(text, "fire:" if key else None, "")
            if key:
                mi.setTarget_(self._handler)
                mi.setRepresentedObject_(key)
            menu.addItem_(mi)

        for line in lines:
            add(line)
        menu.addItem_(NSMenuItem.separatorItem())
        add("Open console", "open")
        add("Quit", "quit")
        self._item.setMenu_(menu)


_KEEP: list = []


def open_app(cfg: dict[str, str]) -> None:
    import webview

    url = window_url(cfg)
    if url is None:
        print(f"Could not open a console session at {cfg['url']} (not reachable, or this Mac was revoked).")
        return
    window = webview.create_window("Jarvis Admin", url, width=1180, height=780, min_size=(820, 560))
    on_mac = sys.platform == "darwin"

    def show() -> None:
        fresh = window_url(cfg)
        if fresh:
            window.load_url(fresh)
        window.show()

    def quit_app() -> None:
        window.events.closing.clear()
        window.destroy()

    if on_mac:

        def on_closing() -> bool:
            window.hide()  # stays in the menu bar
            return False

        window.events.closing += on_closing

    def started() -> None:
        if not on_mac:
            return
        menu = ConsoleMenu(cfg, {"open": show, "quit": quit_app})
        _KEEP.append(menu)  # a collected status item vanishes from the menu bar
        try:
            from PyObjCTools import AppHelper

            AppHelper.callAfter(menu.start)
        except ImportError:
            pass

    webview.start(started)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jarvis-admin", description="Jarvis admin console (Mac client)")
    sub = p.add_subparsers(dest="cmd")
    pp = sub.add_parser("pair", help="pair this Mac with the admin instance")
    pp.add_argument("link", help="the pair link from /console or the dashboard's /admin/pairing")
    pp.add_argument("--name", default="Mac", help="name shown in the console's device list")
    sub.add_parser("status", help="print the menu-bar status")
    sub.add_parser("forget", help="remove the stored console token from this Mac")
    args = p.parse_args(argv)
    path = config_path()
    if args.cmd == "pair":
        try:
            print(pair(args.link, args.name, path))
        except ValueError as e:
            print(e)
            return 2
        return 0
    if args.cmd == "forget":
        path.unlink(missing_ok=True)
        print("Removed. Revoke the device on the dashboard's /admin/pairing page too.")
        return 0
    cfg = load_config(path)
    if cfg is None:
        print("Not paired yet: send /console to Jarvis, then run: uv run jarvis-admin pair <link>")
        return 1
    if args.cmd == "status":
        title, lines = menu_lines(fetch_menubar(cfg))
        print("\n".join([title, *lines]))
        return 0
    open_app(cfg)
    return 0


def run() -> None:
    raise SystemExit(main())
