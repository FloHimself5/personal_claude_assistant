"""The newest companion-app APK on this machine, for ``GET /app/update`` (docs/app-api.md)."""

import hashlib
import json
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
