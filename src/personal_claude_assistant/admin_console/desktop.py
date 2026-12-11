"""``jarvis-admin``: the Mac admin app. A client only: it never starts a Jarvis, it opens the admin
instance's ``/admin`` console (here, on the tailnet, or later on a Raspberry Pi) in a pywebview window and
puts a status item with a popover in the macOS menu bar (live via ``/admin/events``).

    uv run jarvis-admin pair <pair link>     # from /console in chat or the dashboard's /admin/pairing
    uv run jarvis-admin                      # window + menu bar (unpaired: pairs itself with an admin
                                             # Jarvis on this Mac, else asks for the pair link)
    uv run jarvis-admin install-app          # ~/Applications/Jarvis Admin.app (Dock, no Terminal)
    uv run jarvis-admin status               # the menu-bar text in the terminal

The console token is kept in a 0600 file in the user's app-support folder and is never printed."""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import shlex
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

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


def window_url(cfg: dict[str, str], post: Callable[..., Any] = httpx.post, to: str = "") -> str | None:
    """A one-time login link for the window (the token itself never goes into a URL)."""
    try:
        r = post(f"{cfg['url']}/admin/api/v1/session", headers=_auth(cfg["token"]), timeout=5)
        r.raise_for_status()
        return cfg["url"] + str(r.json()["path"]) + (f"&{urlencode({'next': to})}" if to else "")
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


def restart_path(name: str) -> str:
    """The console page that asks for the typed confirmation of a restart (the popover never restarts)."""
    return f"/admin/restart/{quote(name, safe='')}"


def popover_model(payload: dict[str, Any] | None) -> dict[str, Any]:
    """What the menu-bar popover shows: one row per instance (status, spend today), what needs the admin."""
    title, _ = menu_lines(payload)
    if payload is None:
        return {"title": title, "headline": "Admin instance not reachable", "instances": [], "needs": [],
                "reachable": False}  # fmt: skip
    rows = []
    for i in payload.get("instances") or []:
        cap = i.get("cap")
        spend = f"${float(i.get('spend') or 0):.2f}" + (f" of ${float(cap):.2f}" if cap else "")
        rows.append({"name": str(i.get("name", "?")), "role": str(i.get("role", "")),
                     "status": str(i.get("status", "?")), "spend": spend,
                     "restart_needed": bool(i.get("restart_needed"))})  # fmt: skip
    up, total = payload.get("up", 0), payload.get("total", 0)
    spent = float(payload.get("spend_usd") or 0)
    return {
        "title": title,
        "headline": f"{up} of {total} up · ${spent:.2f} today",
        "instances": rows,
        "needs": [str(n) for n in payload.get("needs") or []],
        "reachable": True,
    }


def sse_events(lines: Any) -> Any:
    """Event names from a server-sent-events line stream (comments and pings are skipped)."""
    name = ""
    for raw in lines:
        line = raw.rstrip("\r")
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line == "":
            if name:
                yield name
            name = ""


def watch(
    cfg: dict[str, str],
    on_change: Callable[[], None],
    stop: threading.Event,
    stream: Callable[..., Any] = httpx.stream,
    retry_s: float = POLL_SECONDS,
) -> None:
    """Refresh on every ``overview`` event of ``/admin/events``; when the stream is unavailable (older
    console, network gone), fall back to polling every `retry_s` seconds and try the stream again."""
    on_change()
    while not stop.is_set():
        try:
            with stream("GET", f"{cfg['url']}/admin/events", headers=_auth(cfg["token"]),
                        timeout=httpx.Timeout(10, read=90)) as r:  # fmt: skip
                if r.status_code != 200:
                    raise httpx.HTTPError(f"status {r.status_code}")
                for name in sse_events(r.iter_lines()):
                    if stop.is_set():
                        return
                    if name == "overview":
                        on_change()
        except httpx.HTTPError:
            pass
        if stop.wait(retry_s):
            return
        on_change()


# ---- macOS UI (not unit-tested: AppKit / pywebview) ------------------------------------------------

STATUS_COLORS = {"up": (0.18, 0.62, 0.35), "down": (0.86, 0.27, 0.24), "disabled": (0.55, 0.57, 0.6)}


class ConsolePopover:
    """NSStatusItem with a popover: each instance's status and spend today, what needs the admin,
    Open console and Quit. Refreshed live from ``/admin/events`` (polling as the fallback)."""

    WIDTH = 300

    def __init__(self, cfg: dict[str, str], actions: dict[str, Callable[..., None]]) -> None:
        self.cfg, self.actions = cfg, actions
        self._stop = threading.Event()
        self._item: Any = None
        self._handler: Any = None
        self._pop: Any = None
        self._vc: Any = None
        self._model: dict[str, Any] = popover_model(None)

    def start(self) -> bool:
        try:
            import objc
            from AppKit import NSObject, NSPopover, NSStatusBar, NSViewController
            from PyObjCTools import AppHelper
        except ImportError:
            return False
        owner = self

        class JarvisAdminPopoverHandler(NSObject):
            @objc.typedSelector(b"v@:@")
            def toggle_(self, sender):  # noqa: N802 - Cocoa selector
                owner.toggle()

            @objc.typedSelector(b"v@:@")
            def fire_(self, sender):  # noqa: N802 - Cocoa selector
                owner.close()
                ident = str(sender.identifier())
                if ident.startswith("restart:"):
                    fn = owner.actions.get("restart")
                    if fn:
                        fn(ident[8:])
                    return
                fn = owner.actions.get(ident)
                if fn:
                    fn()

        self._handler = JarvisAdminPopoverHandler.alloc().init()
        self._item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
        button = self._item.button()
        button.setTarget_(self._handler)
        button.setAction_("toggle:")
        self._pop = NSPopover.alloc().init()
        self._pop.setBehavior_(1)  # transient: closes on a click elsewhere
        self._pop.setAnimates_(True)
        self._vc = NSViewController.alloc().init()
        self._pop.setContentViewController_(self._vc)
        self._call_after = AppHelper.callAfter
        self._apply(None)
        refresh = lambda: self._call_after(self._apply, fetch_menubar(self.cfg))  # noqa: E731
        threading.Thread(target=watch, args=(self.cfg, refresh, self._stop), daemon=True,
                         name="admin-menubar").start()  # fmt: skip
        return True

    def toggle(self) -> None:
        if self._pop.isShown():
            self.close()
            return
        self._render()
        button = self._item.button()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except ImportError:
            pass
        self._pop.showRelativeToRect_ofView_preferredEdge_(button.bounds(), button, 1)  # below the item

    def close(self) -> None:
        if self._pop is not None and self._pop.isShown():
            self._pop.performClose_(None)

    def _apply(self, payload: dict[str, Any] | None) -> None:
        self._model = popover_model(payload)
        self._item.button().setTitle_(self._model["title"])
        if self._pop.isShown():
            self._render()

    def _render(self) -> None:
        from AppKit import NSButton, NSColor, NSFont, NSStackView, NSTextField

        m = self._model
        inner = self.WIDTH - 28

        def label(text: str, size: float = 12, bold: bool = False, muted: bool = False, wrap: bool = False):
            t = NSTextField.wrappingLabelWithString_(text) if wrap else NSTextField.labelWithString_(text)
            t.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
            if muted:
                t.setTextColor_(NSColor.secondaryLabelColor())
            if wrap:
                t.setPreferredMaxLayoutWidth_(inner)
            return t

        def hstack(views: list) -> Any:
            h = NSStackView.stackViewWithViews_(views)
            h.setOrientation_(0)
            h.setSpacing_(6)
            return h

        views = [label("Jarvis Admin", 13, bold=True), label(m["headline"], 11, muted=True)]
        for i in m["instances"]:
            dot = label("●", 11)
            r, g, b = STATUS_COLORS.get(i["status"], STATUS_COLORS["disabled"])
            dot.setTextColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1.0))
            views.append(hstack([dot, label(f"{i['name']} ({i['role']})", 12, bold=True),
                                 label(f"{i['status']} · {i['spend']}", 12, muted=True)]))  # fmt: skip
        views.append(label("Needs you" if m["needs"] else "Nothing needs you", 11, bold=bool(m["needs"]),
                           muted=not m["needs"]))  # fmt: skip
        views += [label(f"• {n}", 11, wrap=True) for n in m["needs"]]
        buttons = []
        for key, title in (("open", "Open console"), ("quit", "Quit")):
            btn = NSButton.buttonWithTitle_target_action_(title, self._handler, "fire:")
            btn.setIdentifier_(key)
            buttons.append(btn)
        buttons[0].setKeyEquivalent_("\r")
        views.append(hstack(buttons))
        for i in m["instances"]:
            if i["restart_needed"]:  # opens the console's confirm page; nothing restarts from here
                btn = NSButton.buttonWithTitle_target_action_(
                    f"Restart {i['name']} to apply", self._handler, "fire:"
                )
                btn.setIdentifier_(f"restart:{i['name']}")
                views.insert(-1, btn)
        stack = NSStackView.stackViewWithViews_(views)
        stack.setOrientation_(1)  # vertical
        stack.setAlignment_(1)  # leading
        stack.setSpacing_(6)
        stack.setEdgeInsets_((12, 14, 12, 14))
        stack.widthAnchor().constraintEqualToConstant_(self.WIDTH).setActive_(True)
        self._vc.setView_(stack)
        stack.layoutSubtreeIfNeeded()
        self._pop.setContentSize_(stack.fittingSize())


# ---- pairing without Terminal ----------------------------------------------------------------------


def local_admin(root: Path | None = None) -> tuple[str, str] | None:
    """(console url, dashboard token) of the admin instance on this Mac (``instances.yaml``), else None.
    The dashboard token is only sent to that instance's loopback port to get a console token."""
    try:
        from ..instances.home import instance_dir
        from ..instances.registry import admin_instance
    except ImportError:
        return None
    try:
        inst = admin_instance(root)
        if inst is None or not inst.enabled:
            return None
        token = (instance_dir(inst.name, root) / "data" / "dashboard_token").read_text().strip()
    except (OSError, ValueError):
        return None
    return (f"http://127.0.0.1:{inst.port}", token) if token else None


def pair_local(
    path: Path,
    name: str = "Mac app",
    post: Callable[..., Any] = httpx.post,
    found: tuple[str, str] | None = None,
) -> dict[str, str] | None:
    """Pair with the admin Jarvis running on this Mac (loopback + its dashboard token): no code to type."""
    found = found or local_admin()
    if found is None:
        return None
    url, dash_token = found
    try:
        r = post(f"{url}/admin/api/v1/pair/local", headers=_auth(dash_token), json={"name": name}, timeout=5)
        if r.status_code != 200:
            return None
        token = str(r.json()["token"])
    except (httpx.HTTPError, ValueError, KeyError):
        return None
    save_config(path, url, token)
    return {"url": url, "token": token}


_STYLE = (
    "body{font-family:-apple-system,system-ui;background:#14161c;color:#e8e8ec;display:flex;"
    "align-items:center;justify-content:center;height:100vh;margin:0}main{max-width:30rem;padding:1rem}"
    "input{width:100%;box-sizing:border-box;padding:.55rem;border-radius:6px;border:1px solid #3a3f4c;"
    "background:#1d2029;color:inherit;font-size:14px}button{margin-top:.8rem;padding:.5rem 1rem;"
    "border-radius:6px;border:0;background:#8ab4ff;color:#111;font-weight:600}p.m{color:#9aa0ac}"
    "#err{color:#ff8a8a;min-height:1.2em}code{background:#252833;padding:2px 6px;border-radius:4px}"
)


def _page(body: str) -> str:
    head = f"<!doctype html><meta charset=utf-8><title>Jarvis Admin</title><style>{_STYLE}</style>"
    return f"{head}<main>{body}</main>"


def pair_page() -> str:
    """Shown when this Mac is not paired and no admin Jarvis runs here: paste the pair link."""
    return _page(
        "<h2>Pair this Mac</h2><p class=m>Send <code>/console</code> to Jarvis (or open "
        "<code>/admin/pairing</code> on the admin dashboard) and paste the pair link here.</p>"
        "<input id=link placeholder='https://…/admin/pair?code=ABCD-EFGH' autofocus>"
        "<button onclick=go()>Pair</button><p id=err></p><script>"
        "async function go(){const e=document.getElementById('err');e.textContent='Pairing…';"
        "e.textContent=await window.pywebview.api.pair(document.getElementById('link').value)}"
        "document.getElementById('link').addEventListener('keydown',k=>{if(k.key==='Enter')go()})"
        "</script>"
    )


def problem_page(url: str) -> str:
    return _page(
        f"<h2>Console not reachable</h2><p class=m>{html.escape(url)} did not answer, or this Mac was "
        "revoked.</p><button onclick='window.pywebview.api.retry()'>Try again</button> "
        "<button onclick='window.pywebview.api.unpair()'>Pair again</button>"
    )


class Bridge:
    """``window.pywebview.api`` of the pair / problem pages (methods run on a pywebview worker thread)."""

    def __init__(self, path: Path, on_paired: Callable[[dict[str, str]], None]) -> None:
        self._path, self._on_paired = path, on_paired

    def pair(self, link: str) -> str:
        try:
            line = pair(str(link), "Mac app", self._path)
        except ValueError as e:
            return str(e)
        cfg = load_config(self._path)
        if cfg is None:
            return line
        self._on_paired(cfg)
        return "Paired. Opening the console…"

    def retry(self) -> None:
        cfg = load_config(self._path)
        if cfg is not None:
            self._on_paired(cfg)

    def unpair(self) -> None:
        self._path.unlink(missing_ok=True)
        self._on_paired({})


# ---- macOS UI (not unit-tested: AppKit / pywebview) ------------------------------------------------

_KEEP: list = []
ICON = Path(__file__).resolve().parents[3] / "assets" / "icons" / "jarvis.icns"


def _app_identity() -> None:
    """Name and icon in the Dock and app menu when not started from the bundle (``uv run jarvis-admin``)."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        info = NSBundle.mainBundle().infoDictionary()
        if info is not None and info.get("CFBundleIdentifier") is None:
            info["CFBundleName"] = "Jarvis Admin"
        if ICON.exists():
            image = NSImage.alloc().initByReferencingFile_(str(ICON))
            NSApplication.sharedApplication().setApplicationIconImage_(image)
    except Exception:  # noqa: BLE001 - cosmetic only
        log.debug("app identity not set", exc_info=True)


def _flag_quit(state: dict[str, Any]) -> None:
    """Mark the app as quitting (Cmd-Q, app menu, Dock "Quit") before pywebview asks the window to close, so
    only the window's own close button hides it to the menu bar."""
    try:
        import objc
        from webview.platforms import cocoa

        delegate = cocoa.BrowserView.AppDelegate
        original = delegate.applicationShouldTerminate_

        def should_terminate(self, app):
            state["quitting"] = True
            return original(self, app)

        delegate.applicationShouldTerminate_ = objc.selector(
            should_terminate, selector=b"applicationShouldTerminate:", signature=original.signature
        )
    except Exception:  # noqa: BLE001 - then only the menu bar's Quit ends the app
        log.debug("quit hook not installed", exc_info=True)


def _on_reopen(callback: Callable[[], None]) -> None:
    """Call back when the Dock icon or the .app is clicked again while running (``reopen`` Apple event)."""
    try:
        import objc
        from webview.platforms import cocoa

        def should_reopen(self, app, has_visible):
            callback()
            return True

        cocoa.BrowserView.AppDelegate.applicationShouldHandleReopen_hasVisibleWindows_ = objc.selector(
            should_reopen, selector=b"applicationShouldHandleReopen:hasVisibleWindows:", signature=b"Z@:@Z"
        )
    except Exception:  # noqa: BLE001 - then the menu bar's "Open console" shows the window
        log.debug("reopen hook not installed", exc_info=True)


def open_app(cfg: dict[str, str] | None, path: Path) -> None:
    import webview

    _app_identity()
    on_mac = sys.platform == "darwin"
    if cfg is None:
        cfg = pair_local(path)  # the admin Jarvis on this Mac: paired without a code
    state: dict[str, Any] = {"cfg": cfg, "menu": None, "hidden": False, "quitting": False}

    def first_content(c: dict[str, str] | None) -> dict[str, str]:
        if not c:
            return {"html": pair_page()}
        url = window_url(c)
        return {"url": url} if url else {"html": problem_page(c["url"])}

    window = webview.create_window(
        "Jarvis Admin", **first_content(cfg), js_api=None, width=1180, height=780, min_size=(820, 560)
    )

    def show(to: str = "") -> None:
        c = state["cfg"]
        fresh = window_url(c, to=to) if c else None
        if fresh:
            window.load_url(fresh)  # a fresh one-time login (the cookie may have expired)
        window.show()
        state["hidden"] = False
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except ImportError:
            pass

    def restart_page(name: str) -> None:
        show(restart_path(name))

    def quit_app() -> None:
        window.events.closing.clear()
        window.destroy()

    def start_menu() -> None:
        if not on_mac or state["menu"] is not None or not state["cfg"]:
            return
        menu = ConsolePopover(state["cfg"], {"open": show, "quit": quit_app, "restart": restart_page})
        state["menu"] = menu
        _KEEP.append(menu)  # a collected status item vanishes from the menu bar
        try:
            from PyObjCTools import AppHelper

            AppHelper.callAfter(menu.start)
        except ImportError:
            pass

    def paired(c: dict[str, str]) -> None:
        state["cfg"] = c or None
        content = first_content(state["cfg"])
        if "url" in content:
            window.load_url(content["url"])
        else:
            window.load_html(content["html"])
        start_menu()

    window.expose(*(getattr(Bridge(path, paired), m) for m in ("pair", "retry", "unpair")))

    if on_mac:
        _flag_quit(state)
        _on_reopen(lambda: state["hidden"] and threading.Thread(target=show, daemon=True).start())

        def on_closing() -> bool:
            if state["quitting"]:
                return True
            window.hide()  # stays in the menu bar; the Dock icon or the .app shows it again
            state["hidden"] = True
            return False

        window.events.closing += on_closing

    def started() -> None:
        if not on_mac:
            return
        try:
            from AppKit import NSApplication
            from PyObjCTools import AppHelper

            AppHelper.callAfter(NSApplication.sharedApplication().activateIgnoringOtherApps_, True)
        except ImportError:
            pass
        start_menu()

    webview.start(started)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jarvis-admin", description="Jarvis admin console (Mac client)")
    p.add_argument("--app", action="store_true", help=argparse.SUPPRESS)  # started by the .app bundle
    sub = p.add_subparsers(dest="cmd")
    pp = sub.add_parser("pair", help="pair this Mac with the admin instance")
    pp.add_argument("link", help="the pair link from /console or the dashboard's /admin/pairing")
    pp.add_argument("--name", default="Mac", help="name shown in the console's device list")
    sub.add_parser("status", help="print the menu-bar status")
    sub.add_parser("forget", help="remove the stored console token from this Mac")
    ip = sub.add_parser("install-app", help="create ~/Applications/Jarvis Admin.app (Dock, Launchpad)")
    ip.add_argument("--dest", type=Path, help="bundle path (default ~/Applications/Jarvis Admin.app)")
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
    if args.cmd == "install-app":
        return install_app(args.dest)
    cfg = load_config(path)
    if args.cmd == "status":
        if cfg is None:
            print("Not paired yet: open the app (it pairs itself with a Jarvis on this Mac) or run: "
                  "uv run jarvis-admin pair <link>")  # fmt: skip
            return 1
        title, lines = menu_lines(fetch_menubar(cfg))
        print("\n".join([title, *lines]))
        return 0
    try:
        import webview  # noqa: F401
    except ImportError:
        print("The window needs the desktop extra: uv sync --extra desktop")
        return 1
    open_app(cfg, path)
    return 0


def install_app(dest: Path | None) -> int:
    from . import macapp

    if sys.platform != "darwin":
        print("install-app builds a macOS .app; on other systems run: uv run jarvis-admin")
        return 1
    repo = Path(__file__).resolve().parents[3]
    if not (repo / "pyproject.toml").exists():
        print("install-app needs a source checkout (it runs the repo's `uv run jarvis-admin`).")
        return 1
    try:
        app = macapp.install(repo, dest=dest)
    except (FileNotFoundError, FileExistsError, OSError) as e:
        print(f"Not installed: {e}")
        return 1
    print(f"Installed {app}. Open it from Launchpad/Spotlight or: open {shlex.quote(str(app))}")
    print("Keep it in the Dock: right-click its icon > Options > Keep in Dock.")
    return 0


def run() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    run()
