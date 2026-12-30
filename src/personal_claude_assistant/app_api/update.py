"""The companion-app APK this machine offers, for ``GET /app/update`` (docs/app-api.md).

Normally that is the app published for the whole machine in ``<JARVIS_ROOT>/shared/app/``
(``scripts/publish_app.py``). Its ``output-metadata.json`` names the APK file, so replacing that one small
file switches every instance to the new app at once and a phone never gets half of one."""

import asyncio
import hashlib
import json
import logging
import os
import re
import stat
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
    m = re.fullmatch(r"\s*v?(\d{1,6})\.(\d{1,6})(?:\.(\d{1,6}))?(?:[-+]\S*)?\s*", text or "")
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def server_can_serve(server: str, needed: str) -> bool:
    """False when the app needs a newer server than this one; an unreadable version blocks as well."""
    have, need = parse_version(server), parse_version(needed)
    return have is not None and need is not None and have >= need


def _is_file(p: Path) -> bool:
    """A regular file, not a link to one."""
    try:
        return stat.S_ISREG(p.lstat().st_mode)
    except OSError:
        return False


def _notes(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    texts = {k: raw[k].strip()[:NOTES_MAX] for k in ("en", "de") if isinstance(raw.get(k), str)}
    return {k: v for k, v in texts.items() if v}


class ApkSource:
    """Reads version info from ``output-metadata.json`` next to the APK; caches the sha256 until the
    file changes. ``published``: neither may be a link, and the metadata must name the file's sha256."""

    def __init__(self, path: Path, published: bool = False) -> None:
        self.path, self.published = path, published
        self._hashed: tuple[tuple[int, ...], int, str] | None = None

    def _sha256(self, st: os.stat_result) -> str:
        # ctime too: the mtime of a swapped file can be set back
        key, size = (st.st_mtime_ns, st.st_ctime_ns, st.st_ino), st.st_size
        if self._hashed and self._hashed[:2] == (key, size):
            return self._hashed[2]
        h = hashlib.sha256()
        with self.path.open("rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        self._hashed = (key, size, h.hexdigest())
        return h.hexdigest()

    def info(self) -> dict[str, Any] | None:
        """What the phone is told. ``min_server`` is the app's own version unless the metadata names one:
        an app is offered once its server runs. None: no readable APK or version, or another file."""
        try:
            if self.published and not (_is_file(self.path) and _is_file(self.path.parent / META)):
                return None
            st = self.path.stat()
            meta = json.loads((self.path.parent / META).read_text("utf-8"))
            el = next(e for e in meta["elements"] if e.get("outputFile") == self.path.name)
            pub = meta.get("published") or {}
            sha = self._sha256(st)
            if pub.get("sha256", None if self.published else sha) != sha:
                return None
            version = str(el["versionName"])
            needed = str(pub.get("min_server", version))
            if parse_version(version) is None or parse_version(needed) is None:
                return None
            info = {
                "version": version,
                "versionCode": int(el["versionCode"]),
                "size": st.st_size,
                "sha256": sha,
                "built_at": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(timespec="seconds"),
                "min_server": needed,
            }
            if notes := _notes(pub.get("notes")):
                info["notes"] = notes
            return info
        except (OSError, ValueError, KeyError, StopIteration, TypeError, AttributeError):
            return None

    def resolve(self) -> tuple[Path, dict[str, Any]] | None:
        """The file together with what was checked about it; None when ``info`` is."""
        info = self.info()
        return (self.path, info) if info else None


class PublishedApk:
    """The app published in ``folder``, else (nothing published there) ``fallback``; quacks like
    ``ApkSource``. The metadata is read on every call, so a new app needs no restart."""

    def __init__(self, folder: Path, fallback: Path | None = None) -> None:
        self.folder = folder
        self.fallback = ApkSource(fallback) if fallback is not None else None
        self._src = ApkSource(folder / "none.apk", published=True)

    def _current(self) -> ApkSource:
        meta = self.folder / META
        if not os.path.lexists(meta) and self.fallback is not None:
            return self.fallback
        try:
            name = str(json.loads(meta.read_text("utf-8"))["elements"][0]["outputFile"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            name = ""
        if not re.fullmatch(r"\w[\w.+-]*\.apk", name):  # a plain file name, never a path
            name = "none.apk"
        if self._src.path.name != name:
            self._src = ApkSource(self.folder / name, published=True)
        return self._src

    @property
    def path(self) -> Path:
        return self._current().path

    def info(self) -> dict[str, Any] | None:
        return self._current().info()

    def resolve(self) -> tuple[Path, dict[str, Any]] | None:
        return self._current().resolve()  # one look at the metadata for both


log = logging.getLogger("assistant")


class ApkWatcher:
    """Tells open app streams (`app_update` event) when the APK's mtime or versionCode changes."""

    def __init__(self, src: ApkSource, channel: Any, every: float = 300.0) -> None:
        self.src, self.channel, self.every = src, channel, every
        self._seen: tuple[str, float, int] | None = None
        self._looked = False
        self._task: asyncio.Task[None] | None = None

    def signature(self) -> tuple[str, float, int] | None:
        found = self.src.resolve()  # None too while this server is too old for the app: nothing to announce
        if found is None:
            return None
        try:
            return found[0].name, found[0].stat().st_mtime, found[1]["versionCode"]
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
