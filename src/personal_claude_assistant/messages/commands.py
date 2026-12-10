"""Direct message commands (no LLM): ``/tell`` lists the members, ``/tell <name> <text>`` sends,
``/todo-for <name> <text>`` adds a todo to that member's list."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from .service import MessageService

Handler = Callable[[Any, str], Awaitable[str]]


def run_tell(svc: MessageService, arg: str) -> str:
    who, _, text = arg.strip().partition(" ")
    if not who:
        return f"Members: {svc.others_text()}\nUsage: /tell <name> <text>"
    if not text.strip():
        return "Usage: /tell <name> <text>"
    try:
        _, confirmation = svc.send(who, text)
    except (ValueError, LookupError) as e:
        return f"Error: {e}"
    return confirmation


def tell_command(svc: MessageService) -> Handler:
    async def handler(_msg: Any, arg: str) -> str:
        return run_tell(svc, arg)

    return handler


def run_todo_for(svc: MessageService, arg: str) -> str:
    who, _, text = arg.strip().partition(" ")
    if not who:
        return f"Members: {svc.others_text()}\nUsage: /todo-for <name> <text>"
    if not text.strip():
        return "Usage: /todo-for <name> <text>"
    try:
        _, confirmation = svc.add_todo_for(who, text)
    except (ValueError, LookupError) as e:
        return f"Error: {e}"
    return confirmation


def todo_for_command(svc: MessageService) -> Handler:
    async def handler(_msg: Any, arg: str) -> str:
        return run_todo_for(svc, arg)

    return handler
