"""``POST /help-request``: a user-role app asks its admin for help. Pure message building and validation;
the route in ``api.py`` sends the result with the messages service."""

from __future__ import annotations

from typing import Any

TOPICS = ("App", "Kitchen", "Money", "Learning", "Lidl", "Calendar", "Other")
MAX_TEXT = 1000


class HelpRequestError(ValueError):
    """Bad request body (shown as a 400)."""


def parse(data: dict[str, Any]) -> tuple[str, str]:
    """``(topic, text)`` from the body. An empty body (older apps) gives ``("", "")``: status note only."""
    topic, text = data.get("topic"), data.get("text")
    if topic is None and text is None:
        return "", ""
    if not isinstance(text, str) or not text.strip():
        raise HelpRequestError("text required")
    text = " ".join(text.split())  # one line, so it reads as one clear message
    if len(text) > MAX_TEXT:
        raise HelpRequestError(f"text too long (max {MAX_TEXT} chars)")
    if topic is None:
        topic = "Other"
    if not isinstance(topic, str) or topic not in TOPICS:
        raise HelpRequestError("topic must be one of: " + ", ".join(TOPICS))
    return topic, text


def build(topic: str, text: str, app: str, server: str, online: bool = True) -> str:
    status = f"App {app.strip() or '?'}, server {server.strip() or '?'}, " + (
        "connected" if online else "not connected"
    )
    if not text:
        return f"\U0001f198 Help request · {status}"
    return f"\U0001f198 Help request — {topic}: {text} · {status}"
