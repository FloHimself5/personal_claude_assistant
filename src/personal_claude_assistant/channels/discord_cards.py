"""Render a core `Card` as a Discord Components V2 message (`ui.LayoutView`).

Pure construction, no network: the channel sends the view and wires the button callback. Returns None
when the card would break Discord's limits, so the caller falls back to the plain text."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

import discord
from discord import ui

from ..core.interfaces import SAY_PREFIX, Card, CardButton

ACCENTS = {"default": 0x5865F2, "attention": 0xF0B232, "ok": 0x23A55A, "error": 0xF23F43}
MAX_COMPONENTS = 40
MAX_TEXT = 4000
ROW_SIZE = 5
LABEL_MAX = 80

ButtonHandler = Callable[[CardButton, discord.Interaction], Awaitable[None]]


def card_buttons(card: Card, actions: Iterable[str] = ()) -> list[CardButton]:
    """The card's buttons that can work (links, say-buttons, or ones whose action was sent along), then
    the sent actions the card does not place itself."""
    available = list(actions)
    placed = [b for b in card.buttons if b.url or b.key.startswith(SAY_PREFIX) or b.key in available]
    keys = {b.key for b in placed}
    return placed + [CardButton(a) for a in available if a not in keys]


def _texts(card: Card) -> list[str]:
    head = f"## {card.title}" + (f"\n{card.subtitle}" if card.subtitle else "")
    out = [head]
    out += [f"-# {s.heading.upper()}\n" + "\n".join(s.lines) for s in card.sections if s.lines]
    if card.footer:
        out.append(f"-# {card.footer}")
    return out


def component_count(card: Card, buttons: list[CardButton]) -> int:
    texts = _texts(card)
    sections = len([s for s in card.sections if s.lines])
    rows = -(-len(buttons) // ROW_SIZE)
    # container + texts + a separator before each section and before the buttons + rows + buttons
    return 1 + len(texts) + sections + (1 if buttons else 0) + rows + len(buttons)


def fits(card: Card, buttons: list[CardButton]) -> bool:
    return component_count(card, buttons) <= MAX_COMPONENTS and sum(len(t) for t in _texts(card)) <= MAX_TEXT


def build_view(
    card: Card,
    buttons: list[CardButton],
    on_click: ButtonHandler | None = None,
    timeout: float | None = 86400,
) -> ui.LayoutView | None:
    """One accent-coloured container: header, sections between separators, button rows, footer."""
    if not fits(card, buttons):
        return None
    texts = _texts(card)
    container: ui.Container = ui.Container(accent_colour=ACCENTS.get(card.accent, ACCENTS["default"]))
    container.add_item(ui.TextDisplay(texts[0]))
    body = texts[1 : len(texts) - (1 if card.footer else 0)]
    for text in body:
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(text))
    if buttons:
        container.add_item(ui.Separator())
        for i in range(0, len(buttons), ROW_SIZE):
            container.add_item(ui.ActionRow(*(_button(b, on_click) for b in buttons[i : i + ROW_SIZE])))
    if card.footer:
        container.add_item(ui.TextDisplay(texts[-1]))
    view = ui.LayoutView(timeout=timeout)
    try:
        view.add_item(container)
    except ValueError:
        return None
    if view.content_length() > MAX_TEXT:
        return None
    return view


def _button(b: CardButton, on_click: ButtonHandler | None) -> ui.Button:
    if b.url:
        return ui.Button(label=b.label[:LABEL_MAX], style=discord.ButtonStyle.link, url=b.url)
    style = discord.ButtonStyle.primary if b.key.startswith(SAY_PREFIX) else discord.ButtonStyle.secondary
    button: ui.Button = ui.Button(label=b.label[:LABEL_MAX], style=style)
    if on_click is not None:

        async def cb(interaction: discord.Interaction) -> None:
            await on_click(b, interaction)

        button.callback = cb  # type: ignore[method-assign]
    return button


def disable_buttons(view: ui.LayoutView) -> None:
    for item in view.walk_children():
        if isinstance(item, ui.Button) and not item.url:  # links keep working
            item.disabled = True
