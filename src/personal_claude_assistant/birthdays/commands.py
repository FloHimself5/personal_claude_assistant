"""`/birthdays [days]`, `/gift <name>: <idea>`, `/gifts <name>` (direct, no model turn)."""

from __future__ import annotations

from ..core.interfaces import CommandHandler, IncomingMessage
from .service import BirthdayService
from .tools import upcoming_text


def birthdays_command(svc: BirthdayService) -> CommandHandler:
    async def run(msg: IncomingMessage, arg: str) -> str:
        arg = arg.strip()
        return await upcoming_text(svc, int(arg) if arg.isdigit() else 30)

    return run


def gift_command(svc: BirthdayService) -> CommandHandler:
    async def run(msg: IncomingMessage, arg: str) -> str:
        name, sep, idea = arg.partition(":")
        if not sep or not idea.strip():
            return "Usage: /gift <name>: <idea>"
        return svc.add_gift(name, idea)

    return run


def gifts_command(svc: BirthdayService) -> CommandHandler:
    async def run(msg: IncomingMessage, arg: str) -> str:
        return await svc.ideas_text_full(arg) if arg.strip() else "Usage: /gifts <name>"

    return run
