"""IMAP IDLE listener that sorts new mail shortly after it arrives."""

from __future__ import annotations

import logging
import os
from typing import Any

from .imap import resolve_password
from .rules import SenderRule, match, parse_rules
from .service import MailListener, make_connect

__all__ = ["MailListener", "SenderRule", "make_listener", "match", "parse_rules"]

log = logging.getLogger(__name__)


def _saved_account(settings: Any):
    """(account, password) saved by POST /api/v1/connections/mail, else None."""
    try:
        from ..connections.mail import load_saved
        from ..connections.store import ConnectionsStore

        store = ConnectionsStore(settings.data_dir / "connections.json")
        return load_saved(settings.data_dir, store.settings("mail"))
    except Exception:  # noqa: BLE001 - never block the listener on the optional app link
        return None


def make_listener(
    settings: Any, kv: Any, manager: Any, channel: str, chat_id: str, notify: Any = None
) -> MailListener | None:
    cfg = settings.mail_listener
    user = os.environ.get(cfg.user_env, "")
    password = lambda: resolve_password(cfg)  # noqa: E731
    if not cfg.host and (saved := _saved_account(settings)) is not None:  # linked from the app (M01)
        acct, pw = saved
        cfg = cfg.model_copy(update={"host": acct.host, "port": acct.port})
        user, password = acct.user, lambda: pw
    if not cfg.host or not user:
        log.warning("mail_listener enabled but host or $%s is missing", cfg.user_env)
        return None
    return MailListener(
        cfg,
        make_connect(cfg, user, password),
        kv,
        manager,
        channel,
        chat_id,
        notify=notify,
    )
