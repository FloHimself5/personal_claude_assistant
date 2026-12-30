"""The companion-app APK this machine offers, for ``GET /app/update`` (docs/app-api.md).

Normally that is the app published for the whole machine in ``<JARVIS_ROOT>/shared/app/``
(``scripts/publish_app.py``). Its ``output-metadata.json`` names the APK file, so replacing that one small
file switches every instance to the new app at once and a phone never gets half of one."""

import asyncio
import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

META = "output-metadata.json"
NOTES_MAX = 600
DEFAULT_APK = Path("android/app/build/outputs/apk/debug/app-debug.apk")
"""Gradle's output in a checkout: offered only while nothing is published on this machine."""


def published_dir(root: Path | None = None) -> Path:
    """The one place per machine for the published app."""
    from ..instances.home import jarvis_root

    return (root or jarvis_root()) / "shared" / "app"


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def server_can_serve(server: str, needed: str) -> bool:
    """False when the app needs a newer server than this one (an unreadable version never blocks)."""
    have, need = parse_version(server), parse_version(needed)
    return have is None or need is None or have >= need


def _notes(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    texts = {k: raw[k].strip()[:NOTES_MAX] for k in ("en", "de") if isinstance(raw.get(k), str)}
    return {k: v for k, v in texts.items() if v}


class ApkSource:
    """Reads version info from ``output-metadata.json`` next to the APK; caches the sha256 by mtime."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._hashed: tuple[float, int, str] | None = None

    def _sha256(self, mtime: float, size: int) -> str:
        if self._hashed and self._hashed[:2] == (mtime, size):
            return self._hashed[2]
        h = hashlib.sha256()
        with self.path.open("rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        self._hashed = (mtime, size, h.hexdigest())
        return h.hexdigest()

    def info(self) -> dict[str, Any] | None:
        """What the phone is told. ``min_server`` is the app's own version unless the metadata names one:
        an app is offered once its server runs. None: no readable APK, or not the file that was published."""
        try:
            st = self.path.stat()
            meta = json.loads((self.path.parent / META).read_text("utf-8"))
            el = next(e for e in meta["elements"] if e.get("outputFile") == self.path.name)
            pub = meta.get("published") or {}
            sha = self._sha256(st.st_mtime, st.st_size)
            if pub.get("sha256", sha) != sha:
                return None
            version = str(el["versionName"])
            info = {
                "version": version,
                "versionCode": int(el["versionCode"]),
                "size": st.st_size,
                "sha256": sha,
                "built_at": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(timespec="seconds"),
                "min_server": str(pub.get("min_server") or version),
            }
            if notes := _notes(pub.get("notes")):
                info["notes"] = notes
            return info
        except (OSError, ValueError, KeyError, StopIteration, TypeError, AttributeError):
            return None


class PublishedApk:
    """The app published in ``folder``, else (nothing published there) ``fallback``; quacks like
    ``ApkSource``. The metadata is read on every call, so a new app needs no restart."""

    def __init__(self, folder: Path, fallback: Path | None = None) -> None:
        self.folder = folder
        self.fallback = ApkSource(fallback) if fallback is not None else None
        self._src = ApkSource(folder / "none.apk")

    def _current(self) -> ApkSource:
        meta = self.folder / META
        if not meta.exists() and self.fallback is not None:
            return self.fallback
        try:
            name = str(json.loads(meta.read_text("utf-8"))["elements"][0]["outputFile"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            name = ""
        if not re.fullmatch(r"\w[\w.+-]*\.apk", name):  # a plain file name, never a path
            name = "none.apk"
        if self._src.path.name != name:
            self._src = ApkSource(self.folder / name)
        return self._src

    @property
    def path(self) -> Path:
        return self._current().path

    def info(self) -> dict[str, Any] | None:
        return self._current().info()


log = logging.getLogger("assistant")


class ApkWatcher:
    """Tells open app streams (`app_update` event) when the APK's mtime or versionCode changes."""

    def __init__(self, src: ApkSource, channel: Any, every: float = 300.0) -> None:
        self.src, self.channel, self.every = src, channel, every
        self._seen: tuple[str, float, int] | None = None
        self._looked = False
        self._task: asyncio.Task[None] | None = None

    def signature(self) -> tuple[str, float, int] | None:
        info = self.src.info()  # None too while this server is too old for the app: nothing to announce
        if info is None:
            return None
        try:
            path = self.src.path
            return path.name, path.stat().st_mtime, info["versionCode"]
        except OSError:
            return None

    def check(self) -> bool:
        """True when a change was announced. The first look only sets the baseline (also "no app yet")."""
        sig = self.signature()
        first, self._looked = not self._looked, True
        if sig is None or sig == self._seen:
            return False
        self._seen = sig
        if first:
            return False
        self.channel.broadcast("app_update", {"versionCode": sig[2]})
        return True

    def ensure_started(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.check)
            except Exception:
                log.exception("apk watcher failed")
            await asyncio.sleep(self.every)
