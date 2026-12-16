"""Ideas service: what chat tools, commands, the fast path and the app API share."""

from __future__ import annotations

import re

from .store import Idea, IdeasStore, format_ideas

IDEA_PREFIX = re.compile(r"^\s*(?:idea|idee)\s*:\s*(?P<t>.+)$", re.I | re.S)
ANNOY_PREFIX = re.compile(
    r"^\s*(?:annoying|annoys\s+me|nervt|ärgert\s+mich|stört\s+mich)\s*:\s*(?P<t>.+)$", re.I | re.S
)
ANNOYANCE = "annoyance"
SAVED = "Saved to your ideas list"


def author_name(settings: object) -> str:
    """Display name stamped as `by`: the instance's person, else its capitalised name."""
    inst = getattr(settings, "instance", None)
    return (getattr(inst, "person", "") or getattr(inst, "name", "").capitalize()) if inst else ""


class IdeasService:
    def __init__(self, store: IdeasStore) -> None:
        self.store = store

    def add(self, text: str, tag: str = "", source: str = "chat", by: str = "") -> Idea:
        return self.store.add(text, tag, source, by)

    def list_text(self, query: str = "", n: int = 10) -> str:
        found = self.store.search(query, n) if query.strip() else self.store.recent(n)
        return format_ideas(found, "Nothing found." if query.strip() else "No ideas saved yet.")
