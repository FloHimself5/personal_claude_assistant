"""Direct commands: `/idea <text>` saves, `/ideas [words|tag]` lists or searches (`/ideas annoyance`)."""

from __future__ import annotations

from ..core.interfaces import CommandHandler, IncomingMessage
from .service import SAVED, IdeasService


def source_of(channel: str) -> str:
    return "app" if channel == "app" else "chat"


def idea_command(svc: IdeasService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        if not arg.strip():
            return "Usage: `/idea <text>` saves an idea for Jarvis or the app."
        svc.add(arg, source=source_of(getattr(msg, "channel", "")))
        return f"{SAVED}."

    return cmd


def ideas_command(svc: IdeasService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        return svc.list_text(arg)

    return cmd
