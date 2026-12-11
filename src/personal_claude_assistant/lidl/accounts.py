"""Which Jarvis instance has which Lidl account connected (a duplicate would import receipts twice).

Each managed instance notes a fingerprint of its Lidl account (a salted SHA-256 of the id token's subject,
never the account itself) in one small file under the shared dir: ``<root>/shared/lidl/accounts.json`` =
``{instance: {"fp": ..., "since": epoch}}``. When the same fingerprint shows up on another instance, both
show a warning and the instance that connected later skips its sync."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("assistant")

FILE = "accounts.json"
WARNING = "This Lidl account is also connected on another Jarvis; receipts would be imported twice."
SKIPPED = "Lidl sync skipped: this Lidl account was connected on another Jarvis first."


def fingerprint(id_token: Any) -> str | None:
    """Stable, non-reversible id of the Lidl account in an id token (subject, else e-mail or phone)."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        return None
    try:
        part = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except ValueError:
        return None
    if not isinstance(claims, dict):
        return None
    for key in ("sub", "email", "phone_number", "preferred_username"):
        if isinstance(claims.get(key), str) and claims[key]:
            raw = claims[key].strip().casefold()
            return hashlib.sha256(f"jarvis-lidl:{raw}".encode()).hexdigest()[:24]
    return None


class AccountRegistry:
    """`path` None (not a managed instance): no one else to compare with, every call is a no-op."""

    def __init__(self, path: Path | None, me: str, clock: Callable[[], float] = time.time) -> None:
        self.path, self.me, self.clock = path, me, clock

    def _read(self) -> dict[str, dict[str, Any]]:
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("lidl: could not write the shared account list: %s", e)

    def claim(self, fp: str | None, since: float | None = None) -> None:
        """Note this instance's account; an unchanged account keeps its first `since`."""
        if self.path is None or not fp:
            return
        data = self._read()
        mine = data.get(self.me) or {}
        if mine.get("fp") == fp and isinstance(mine.get("since"), int | float):
            return
        data[self.me] = {"fp": fp, "since": float(since if since is not None else self.clock())}
        self._write(data)

    def release(self) -> None:
        if self.path is None:
            return
        data = self._read()
        if data.pop(self.me, None) is not None:
            self._write(data)

    def others(self) -> list[str]:
        """Other instances with the same account as this one."""
        data = self._read()
        mine = data.get(self.me) or {}
        fp = mine.get("fp")
        return sorted(k for k, v in data.items() if k != self.me and fp and v.get("fp") == fp)

    def is_later(self) -> bool:
        """True when another instance connected the same account first (that one keeps syncing)."""
        data = self._read()
        mine = data.get(self.me) or {}
        key = (float(mine.get("since") or 0), self.me)
        with contextlib.suppress(TypeError, ValueError):
            return any((float(data[o].get("since") or 0), o) < key for o in self.others())
        return False
