"""Direct commands: `/note <text>` (none: latest notes), `/notes <words>` (search), `/journal [text]`."""

from __future__ import annotations

from ..core.interfaces import CommandHandler, IncomingMessage
from .service import NotesService, snippet


def note_command(svc: NotesService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        text = arg.strip()
        if not text:
            rows = svc.store.list(limit=5)
            return (
                "\n".join(f"#{n.id} {snippet(n)}" for n in rows) or "No notes yet. `/note <text>` saves one."
            )
        return f"Saved note #{svc.add(text).id}."

    return cmd


def notes_command(svc: NotesService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        return svc.search_text(arg) if arg.strip() else "Usage: `/notes <words>` searches notes and journal."

    return cmd


def journal_command(svc: NotesService) -> CommandHandler:
    async def cmd(msg: IncomingMessage, arg: str) -> str:
        if arg.strip():
            svc.journal_add(arg)
            return "Saved to your journal."
        today = svc.store.journal(f"{svc.clock():%Y-%m-%d}")
        return snippet(today, 1000) if today else "Nothing yet today. `/journal <one line>` adds it."

    return cmd
