"""Replace a text file in one step, so that a failed write leaves the old one."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_text(path: Path, text: str) -> None:
    """Like ``path.write_text(text, encoding="utf-8")``, but the old content stays until the new one is
    completely on disk: `write_text` empties the file first, and then a full disk (or text that cannot be
    encoded) leaves nothing. A symlink stays one, and the file keeps its mode (a new one is
    owner-only)."""
    path = path.resolve()
    data = text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
