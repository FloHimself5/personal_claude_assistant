"""`/files [query] [category:<name>]` chat command: up to 10 library files, each with "Send" and (on a Mac)
"Open" buttons. Paths are re-resolved through the containment checks (`SendRoots`) on every click."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from ..core.interfaces import (
    ActionCallback,
    Card,
    CardButton,
    CardSection,
    Channel,
    OutgoingMessage,
    send_with_actions,
)
from .store import Entry, LibraryError, LibraryStore

log = logging.getLogger(__name__)

MAX_FILES = 10
CATEGORY_PREFIX = "category:"
OpenFn = Callable[[str, bool], Awaitable[str]]
"""(ref, reveal) -> status line (`open_on_mac` bound to the containment check)."""
SendFn = Callable[[Channel, str, str], Awaitable[None]]
"""(channel, chat_id, ref) -> upload the library file into that chat."""


def parse_args(arg: str) -> tuple[str, str | None]:
    """ "tax 2025 category:receipts" -> ("tax 2025", "receipts")."""
    words, category = [], None
    for w in arg.split():
        if w.lower().startswith(CATEGORY_PREFIX):
            category = w[len(CATEGORY_PREFIX) :] or None
        else:
            words.append(w)
    return " ".join(words), category


def file_line(e: Entry) -> str:
    return f"#{e.id} {e.title} · {e.category} · {e.created_at[:10]}"


def find_files(
    library: LibraryStore, query: str, category: str | None, limit: int = MAX_FILES
) -> list[Entry]:
    """Same matching as file_find; no query -> newest first."""
    return library.find(query, category, limit) if query.strip() else library.list(category, limit)


def files_card(
    entries: list[Entry], query: str, category: str | None, can_open: bool, link: str = ""
) -> Card:
    scope = " · ".join(x for x in (f'"{query}"' if query else "", category or "") if x)
    buttons = [CardButton(f"Send #{e.id}") for e in entries]
    if can_open:
        buttons += [CardButton(f"Open #{e.id}") for e in entries]
    if link:
        buttons.append(CardButton("Dashboard: Files", url=link))
    return Card(
        title="Library" + (f" · {scope}" if scope else ""),
        sections=[CardSection("Files", [file_line(e) for e in entries])],
        buttons=buttons,
    )


def files_command(
    library: LibraryStore,
    channels: Mapping[str, Channel],
    send: SendFn,
    open_file: OpenFn | None = None,
    dashboard_url: str = "",
) -> Callable[[Any, str], Awaitable[str]]:
    """Router command handler; posts its own reply (a card with buttons) and returns ""."""
    link = f"{dashboard_url.rstrip('/')}/files" if dashboard_url else ""

    async def handle(msg: Any, arg: str) -> str:
        query, category = parse_args(arg)
        entries = find_files(library, query, category)
        if not entries:
            return "No matching files." if query or category else "The library is empty."
        channel = channels[msg.channel]
        chat_id = msg.chat_id

        async def notify(text: str) -> None:
            await channel.send(OutgoingMessage(chat_id, text))

        actions: dict[str, ActionCallback] = {}
        for e in entries:
            ref = f"#{e.id}"

            async def do_send(ref: str = ref) -> None:
                try:
                    await send(channel, chat_id, ref)
                except LibraryError as err:
                    await notify(str(err))

            actions[f"Send {ref}"] = do_send
            if open_file is not None:

                async def do_open(ref: str = ref) -> None:
                    status = await open_file(ref, False)
                    if not status.startswith("Opened"):
                        await notify(status)

                actions[f"Open {ref}"] = do_open
        card = files_card(entries, query, category, open_file is not None, link)
        text = "\n".join(file_line(e) for e in entries)
        await send_with_actions(channel, chat_id, text, actions, msg.message_id, card=card)
        return ""

    return handle
