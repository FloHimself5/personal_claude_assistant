"""The newest companion-app APK on this machine, for ``GET /app/update`` (docs/app-api.md)."""

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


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
        try:
            st = self.path.stat()
            meta = json.loads((self.path.parent / "output-metadata.json").read_text("utf-8"))
            el = next(e for e in meta["elements"] if e.get("outputFile") == self.path.name)
            return {
                "version": str(el["versionName"]),
                "versionCode": int(el["versionCode"]),
                "size": st.st_size,
                "sha256": self._sha256(st.st_mtime, st.st_size),
                "built_at": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(timespec="seconds"),
            }
        except (OSError, ValueError, KeyError, StopIteration, TypeError):
            return None


log = logging.getLogger("assistant")


class ApkWatcher:
    """Tells open app streams (`app_update` event) when the APK's mtime or versionCode changes."""

    def __init__(self, src: ApkSource, channel: Any, every: float = 300.0) -> None:
        self.src, self.channel, self.every = src, channel, every
        self._seen: tuple[float, int | None] | None = None
        self._task: asyncio.Task[None] | None = None

    def signature(self) -> tuple[float, int | None] | None:
        try:
            mtime = self.src.path.stat().st_mtime
        except OSError:
            return None
        try:
            meta = json.loads((self.src.path.parent / "output-metadata.json").read_text("utf-8"))
            code = int(meta["elements"][0]["versionCode"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            code = None
        return mtime, code

    def check(self) -> bool:
        """True when a change was announced. The first look only sets the baseline."""
        refresh = getattr(self.src, "refresh", None)
        if refresh is not None:
            refresh()  # a `major` offer may release a minor bump first
        sig = self.signature()
        if sig is None or sig == self._seen:
            return False
        first = self._seen is None
        self._seen = sig
        if first:
            return False
        self.channel.broadcast("app_update", {"versionCode": sig[1]})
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
