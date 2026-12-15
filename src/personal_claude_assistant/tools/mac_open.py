"""Open a (contained) file on the Mac the assistant runs on, plus "Open on Mac" / "Show in Finder" buttons.

Paths are always resolved by the caller's containment check (`SendRoots.resolve_open`) and re-checked on
every click; `open` is run with an argument list, never through a shell."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path

from ..core.interfaces import ActionCallback

log = logging.getLogger(__name__)

OPEN_LABEL = "Open on Mac"
REVEAL_LABEL = "Show in Finder"
DENIED_OPEN_EXTENSIONS = frozenset(
    {
        "app", "command", "sh", "bash", "zsh", "fish", "csh", "py", "pyc", "js", "mjs", "ts", "rb", "pl",
        "php", "applescript", "scpt", "scptd", "workflow", "terminal", "tool", "pkg", "mpkg", "dmg",
        "exe", "bat", "jar", "action", "osax", "prefpane", "webloc", "inetloc", "fileloc", "url",
        "html", "htm", "svg", "xml", "plist", "mobileconfig", "dylib", "so", "bundle", "kext",
    }
)  # fmt: skip
"""Never opened, even if allowed for sending (html/svg run scripts in the browser; the rest execute)."""
BUNDLE_EXTENSIONS = frozenset(
    {"app", "bundle", "framework", "workflow", "pkg", "mpkg", "scptd", "prefpane", "kext", "osax", "action"}
)
"""Folders that are programs: nothing inside them is opened."""
MAX_BUTTON_FILES = 5
"""Files that get their own pair of buttons on one post (Discord rows are limited)."""

Resolver = Callable[[str], Path]
Notify = Callable[[str], Awaitable[None]]


def is_mac() -> bool:
    return sys.platform == "darwin"


def open_denied(path: Path) -> bool:
    """True for scripts, executables, app bundles and anything inside one (by extension, which is what
    `open` dispatches on)."""
    if _ext(path.name) in DENIED_OPEN_EXTENSIONS:
        return True
    return any(_ext(p.name) in BUNDLE_EXTENSIONS for p in path.parents)


def _ext(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


async def run_open(path: Path, reveal: bool = False) -> tuple[int, str]:
    """`open [-R] <path>` (argument list, no shell); returns (exit code, stderr)."""
    args = ["open", "-R", str(path)] if reveal else ["open", str(path)]
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    return proc.returncode or 0, (err or b"").decode(errors="replace").strip()


async def open_on_mac(resolve: Resolver, ref: str, reveal: bool = False) -> str:
    """Resolve `ref` with the containment check and open (or reveal) it; returns a status line."""
    if not is_mac():
        return "Opening files is not available on this platform (it needs macOS)."
    try:
        path = resolve(ref)
    except Exception as err:  # LibraryError and friends: the message is for the user
        return str(err)
    if open_denied(path):
        return f"{path.name}: I don't open programs or scripts."
    try:
        code, err = await run_open(path, reveal)
    except OSError as e:
        return f"Could not open {path.name}: {e}"
    if code != 0:
        return f"Could not open {path.name}: {err or f'exit {code}'}"
    return f"Showed {path.name} in Finder." if reveal else f"Opened {path.name} on the Mac."


def open_actions(
    resolve: Resolver, paths: Iterable[Path], notify: Notify | None = None
) -> dict[str, ActionCallback]:
    """Button label -> callback for each posted file (bound to its resolved path, re-validated on click).
    Failures are passed to `notify`; success is silent (the file just opens)."""
    files = list(dict.fromkeys(paths))[:MAX_BUTTON_FILES]
    many = len(files) > 1
    out: dict[str, ActionCallback] = {}
    for p in files:
        for label, reveal in ((OPEN_LABEL, False), (REVEAL_LABEL, True)):

            async def cb(p: Path = p, reveal: bool = reveal) -> None:
                msg = await open_on_mac(resolve, str(p), reveal)
                if not msg.startswith(("Opened", "Showed")):
                    log.warning("open button: %s", msg)
                    if notify is not None:
                        await notify(msg)

            out[f"{label}: {p.name[:40]}" if many else label] = cb
    return out
