"""Single-instance guard via a non-blocking flock on a pid file."""

from __future__ import annotations

import os
from pathlib import Path
from typing import IO

from ..util.filelock import try_lock, unlock


def acquire_single_instance(lock_path: Path) -> IO[str] | None:
    """Take an exclusive lock and write our pid. Keep the returned handle alive for the process lifetime.

    Returns None if another process already holds the lock.
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+", encoding="ascii")  # noqa: SIM115 - handle must outlive this function
    if not try_lock(fh.fileno()):
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def is_running(lock_path: Path) -> bool:
    """True if some process currently holds the lock."""
    lock_path = Path(lock_path)
    if not lock_path.exists():
        return False
    try:
        with open(lock_path, encoding="ascii") as fh:
            if not try_lock(fh.fileno(), shared=True):
                return True
            unlock(fh.fileno())
            return False
    except OSError:
        return False
