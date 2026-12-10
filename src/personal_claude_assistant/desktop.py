"""Jarvis desktop app: native window around the dashboard; starts the bot if it is not running."""

from __future__ import annotations

import html
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from . import desktop_menu
from .config import load_settings
from .dashboard.app import resolve_token

REPO = Path(__file__).resolve().parents[2]
WAIT_SECONDS = 45.0
ICON_PATH = REPO / "assets" / "icons" / "jarvis.icns"  # rendered by scripts/make_icons.py

_STYLE = (
    "body{font-family:-apple-system,system-ui;background:#14161c;color:#e8e8ec;display:flex;"
    "align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}"
    "code{background:#252833;padding:2px 6px;border-radius:4px}"
    ".s{width:28px;height:28px;border:3px solid #444;border-top-color:#8ab4ff;border-radius:50%;"
    "margin:0 auto 16px;animation:r 1s linear infinite}@keyframes r{to{transform:rotate(360deg)}}"
)


def _page(body: str) -> str:
    head = f"<!doctype html><meta charset=utf-8><title>Jarvis</title><style>{_STYLE}</style>"
    return f"{head}<body><div>{body}</div>"


def loading_page() -> str:
    return _page("<div class=s></div><h2>Starting Jarvis…</h2>")


def error_page(message: str, log_path: Path | None = None) -> str:
    extra = f"<p>Log: <code>{html.escape(str(log_path))}</code></p>" if log_path else ""
    return _page(f"<h2>Jarvis could not start</h2><p>{html.escape(message)}</p>{extra}")


def base_url(host: str, port: int) -> str:
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    return f"http://{host}:{port}"


def healthy(url: str, timeout: float = 1.5) -> bool:
    try:
        r = httpx.get(f"{url}/healthz", timeout=timeout)
        return r.status_code == 200 and r.json().get("ok") is True
    except (httpx.HTTPError, ValueError):
        return False


def login_path(token: str) -> str:
    return f"/login?token={quote(token, safe='')}"


def start_bot(repo: Path, log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        return subprocess.Popen(
            ["uv", "run", "assistant"],
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )


def wait_healthy(url: str, timeout: float = WAIT_SECONDS, interval: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if healthy(url):
            return True
        time.sleep(interval)
    return False


def set_dock_icon(path: Path = ICON_PATH) -> None:
    """Show the Jarvis icon in the Dock while running from source (a bundled .app uses its own .icns)."""
    if sys.platform != "darwin" or not path.exists():
        return
    try:
        from AppKit import NSApplication, NSImage  # pyobjc ships with pywebview on macOS

        image = NSImage.alloc().initByReferencingFile_(str(path))
        NSApplication.sharedApplication().setApplicationIconImage_(image)
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def main() -> None:
    import webview

    set_dock_icon()

    try:
        from .instances.home import active_home

        # JARVIS_HOME (inherited by the `uv run assistant` child) selects an instance; else the repo
        settings = load_settings((active_home() or REPO) / "config.yaml")
    except Exception as e:  # noqa: BLE001 - shown to the user
        webview.create_window("Jarvis", html=error_page(f"Config error: {e}"), width=520, height=300)
        webview.start()
        return

    url = base_url(settings.dashboard.host, settings.dashboard.port)
    log_path = settings.data_dir / "logs" / "bot.log"
    window = webview.create_window("Jarvis", html=loading_page(), width=1200, height=800, min_size=(800, 560))

    def boot() -> None:
        if not healthy(url):
            try:
                start_bot(REPO, log_path)
            except OSError as e:
                window.load_html(error_page(f"Could not start the bot ({e}). Is uv installed?", log_path))
                return
            if not wait_healthy(url):
                msg = f"The dashboard did not come up within {WAIT_SECONDS:.0f}s."
                window.load_html(error_page(msg, log_path))
                return
        token = resolve_token(settings.data_dir) if not _no_token(settings.data_dir) else ""
        if not token:
            window.load_html(
                error_page(f"No dashboard token found ({settings.data_dir / 'dashboard_token'}).", log_path)
            )
            return
        window.load_url(url + login_path(token))

    use_bar = desktop_menu.should_enable(settings.desktop.menu_bar)
    if use_bar:
        _keep_alive_on_close(window)

    def started() -> None:
        boot()
        if use_bar:
            _attach_menu_bar(window, url, settings)

    webview.start(started)


def _keep_alive_on_close(window) -> None:
    """Closing the window hides it (app stays in the menu bar) instead of ending the process."""

    def on_closing() -> bool:
        window.hide()
        return False  # cancel the close

    window.events.closing += on_closing


_MENU_BARS: list = []


def _attach_menu_bar(window, url: str, settings) -> None:
    token = resolve_token(settings.data_dir)

    def show() -> None:
        window.show()
        try:
            from AppKit import NSApplication

            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except ImportError:
            pass

    def ask() -> None:
        show()
        window.evaluate_js(
            "(document.querySelector('#chat-input, textarea, input[type=text]')||{focus(){}}).focus()"
        )

    def approvals() -> None:
        show()
        window.load_url(url + "/#tasks")

    def quit_app() -> None:
        window.events.closing.clear()
        window.destroy()

    bar = desktop_menu.MenuBar(
        url, token, {"open": show, "ask": ask, "approvals": approvals, "quit": quit_app}
    )
    _MENU_BARS.append(
        bar
    )  # keep a strong reference: a collected MenuBar releases its NSStatusItem (icon vanishes)
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(bar.start)  # status items must be created on the main thread
    except ImportError:
        return


def _no_token(data_dir: Path) -> bool:
    """True when neither DASHBOARD_TOKEN nor a token file exists (resolve_token would invent one)."""
    import os

    return not os.environ.get("DASHBOARD_TOKEN", "").strip() and not (data_dir / "dashboard_token").exists()


if __name__ == "__main__":
    sys.exit(main())
