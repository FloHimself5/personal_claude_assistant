"""Non-blocking advisory file locks: ``fcntl.flock`` on macOS/Linux, ``msvcrt.locking`` on Windows.

Windows has no shared locks here; a shared request takes the same exclusive byte lock, which is enough for
the "does someone hold it?" probes this is used for. Closing the descriptor releases the lock on every OS.

A Windows byte lock is mandatory: other handles cannot read or write the locked byte. Some callers lock the
data file itself (the ideas file, the dev inbox) and others read it without a lock, so the locked byte lies
far behind the content (``WINDOWS_LOCK_OFFSET``; locking beyond the end of a file is allowed and does not
grow it). The lock stays advisory that way, as on macOS/Linux."""

from __future__ import annotations

import os

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

WINDOWS_LOCK_OFFSET = 1 << 30
"""Byte that stands for the lock on Windows (1 GiB in: no file locked here gets that large)."""


def _byte_lock(fd: int, *, release: bool) -> None:
    """Lock or unlock the lock byte; the file position is 0 afterwards."""
    import msvcrt

    os.lseek(fd, WINDOWS_LOCK_OFFSET, os.SEEK_SET)
    try:
        mode = msvcrt.LK_UNLCK if release else msvcrt.LK_NBLCK  # type: ignore[attr-defined]
        msvcrt.locking(fd, mode, 1)  # type: ignore[attr-defined]
    finally:
        os.lseek(fd, 0, os.SEEK_SET)


def try_lock(fd: int, *, shared: bool = False) -> bool:
    """Take the lock without waiting; False when another process holds it."""
    try:
        if fcntl is not None:
            fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        else:
            _byte_lock(fd, release=False)
    except OSError:
        return False
    return True


def unlock(fd: int) -> None:
    """Give the lock back (errors ignored: closing the descriptor drops it anyway)."""
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            _byte_lock(fd, release=True)
    except OSError:
        pass
