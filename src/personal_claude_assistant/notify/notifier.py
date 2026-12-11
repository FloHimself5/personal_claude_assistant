"""Notifier: fan a notification out to every subscribed device. Never raises."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from typing import Any

from .store import PushStore

log = logging.getLogger(__name__)

DEFAULT_KINDS = ("reminder", "plan_alert", "task_finished", "task_question", "approval")


def _webpush(**kw: Any) -> Any:
    from pywebpush import webpush

    return webpush(**kw)


class Notifier:
    def __init__(
        self,
        store: PushStore,
        vapid: Any,
        public_key: str,
        subject: str = "mailto:admin@localhost",
        kinds: list[str] | tuple[str, ...] = DEFAULT_KINDS,
        sender: Callable[..., Any] | None = None,
    ) -> None:
        self.store, self.vapid, self.public_key, self.subject = store, vapid, public_key, subject
        self.kinds = set(kinds)
        self._send = sender or _webpush
        self.skip_when: Callable[[], bool] | None = None
        """Web push is the fallback: skipped while this says True (an app device is paired)."""

    async def notify(self, kind: str, title: str, body: str, url: str = "/") -> int:
        """Push to all devices if `kind` is enabled ("test" always is). Returns how many were delivered."""
        if kind != "test" and kind not in self.kinds:
            return 0
        if kind != "test" and self.skip_when is not None and self.skip_when():
            return 0
        try:
            return await asyncio.to_thread(self._send_all, kind, title, body, url)
        except Exception:
            log.exception("push notify failed")
            return 0

    def _send_all(self, kind: str, title: str, body: str, url: str) -> int:
        tag = f"{kind}-{hashlib.sha1(f'{title}|{body}'.encode()).hexdigest()[:8]}"
        payload = json.dumps({"title": title, "body": body[:300], "url": url, "tag": tag})
        ok = 0
        for sub in self.store.list():
            ep = sub["endpoint"]
            try:
                self._send(
                    subscription_info={"endpoint": ep, "keys": sub["keys"]},
                    data=payload,
                    vapid_private_key=self.vapid,
                    vapid_claims={"sub": self.subject},
                    ttl=86400,
                )
                self.store.mark_ok(ep)
                ok += 1
            except Exception as e:
                resp = getattr(e, "response", None)
                status = getattr(resp, "status_code", None)
                detail = (getattr(resp, "text", "") or str(e))[:300].replace("\n", " ")
                host = ep.split("/")[2] if "://" in ep else "?"
                if status in (404, 410):
                    self.store.remove(ep)
                    log.warning("push subscription gone (%s from %s); removed: %s", status, host, detail)
                else:
                    self.store.mark_failed(ep)
                    log.warning("push failed (%s from %s): %s", status, host, detail)
        return ok
