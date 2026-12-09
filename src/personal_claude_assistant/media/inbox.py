"""Download attachments into the inbox folder (size-capped) and purge old files."""

from __future__ import annotations

import logging
import re
import time
import uuid
from pathlib import Path

import httpx

from ..core.interfaces import Attachment

log = logging.getLogger(__name__)


class TooLarge(Exception):
    """The attachment exceeds the size cap."""


def _safe_name(name: str) -> str:
    name = re.sub(r"[^\w.\-]+", "_", Path(name).name).strip("._") or "file"
    return name[-80:]


async def download(
    att: Attachment, inbox: Path, max_bytes: int, client: httpx.AsyncClient | None = None
) -> Path:
    """Save `att` to `inbox`; raises TooLarge (declared or actual size) or httpx errors."""
    if att.size and att.size > max_bytes:
        raise TooLarge(att.filename)
    inbox.mkdir(parents=True, exist_ok=True)
    dest = inbox / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}_{_safe_name(att.filename)}"
    own = client is None
    client = client or httpx.AsyncClient(timeout=60, follow_redirects=True)
    try:
        total = 0
        async with client.stream("GET", att.url) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise TooLarge(att.filename)
                    fh.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        if own:
            await client.aclose()
    return dest


def purge_inbox(inbox: Path, retention_days: float, now: float | None = None) -> int:
    """Delete files in `inbox` older than `retention_days`; returns how many."""
    if not inbox.is_dir():
        return 0
    cutoff = (now if now is not None else time.time()) - retention_days * 86400
    removed = 0
    for f in inbox.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink()
                removed += 1
        except OSError:
            log.warning("could not purge %s", f)
    return removed
