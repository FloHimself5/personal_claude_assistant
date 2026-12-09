"""Single-instance guard via a non-blocking flock on a pid file."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import IO


def acquire_single_instance(lock_path: Path) -> IO[str] | None:
    """Take an exclusive lock and write our pid. Keep the returned handle alive for the process lifetime.

    Returns None if another process already holds the lock.
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+")  # noqa: SIM115 - handle must outlive this function
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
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
        with open(lock_path) as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return False
    except OSError:
        return False
