"""`/dev <text>` (hint), `/dev task <text>`, `/dev status`."""

from __future__ import annotations

from pathlib import Path

from ..core.interfaces import CommandHandler, IncomingMessage
from .store import DevInbox, status_text

USAGE = "Usage: `/dev <hint>` · `/dev task <text>` · `/dev status`"


def dev_command(inbox: DevInbox, workspace: Path | str | None = None) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        arg = arg.strip()
        if not arg:
            return USAGE
        word, _, rest = arg.partition(" ")
        if word.lower() == "status" and not rest.strip():
            return status_text(inbox, workspace)
        kind, text = ("task", rest) if word.lower() == "task" else ("hint", arg)
        by = "app" if getattr(msg, "channel", "") == "app" else "jarvis"
        try:
            e = inbox.add(kind, text, by=by)
        except (ValueError, OSError, TimeoutError) as err:
            return f"Error: {err}"
        return f"Saved to the dev inbox ({e['kind']} {e['id']})."

    return cmd
