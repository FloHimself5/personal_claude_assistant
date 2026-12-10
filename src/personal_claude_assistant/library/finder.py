"""A Finder-friendly symlink (e.g. "~/Jarvis Library") to the library root, created/refreshed on startup."""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


def ensure_finder_link(link: Path, root: Path) -> bool:
    """Point `link` at `root`. Creates it when missing, replaces a dangling symlink, keeps one that already
    points at the library; never touches a real file/folder or a symlink to somewhere else (logs a warning).
    Returns True when the link points at the library afterwards."""
    link = link.expanduser()
    root.mkdir(parents=True, exist_ok=True)
    target = root.resolve()
    if link.is_symlink():
        current = Path(os.readlink(link))
        if not current.is_absolute():
            current = link.parent / current
        try:
            if current.resolve() == target:
                return True
        except (OSError, RuntimeError):
            pass
        if current.exists():
            log.warning("library.finder_link %s is a symlink to somewhere else; left unchanged", link)
            return False
        link.unlink()  # dangling (e.g. the library moved): safe to replace
    elif link.exists():
        log.warning("library.finder_link %s exists and is not a symlink; left unchanged", link)
        return False
    try:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=True)
    except OSError as err:
        log.warning("could not create library.finder_link %s: %s", link, err)
        return False
    log.info("library linked at %s", link)
    return True
