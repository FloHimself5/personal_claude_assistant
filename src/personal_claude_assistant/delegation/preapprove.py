"""Scoped one-shot pre-approvals: a button click the user made stands in for one confirm prompt.

Only used for "move this draft to the Trash" (Discard / Revise of a saved email draft)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

TRASH_NAMES = {"trash", "gelöscht", "geloescht", "papierkorb", "deleted", "deleted items", "deleted messages"}
DRAFT_NAMES = {"drafts", "draft", "entwürfe", "entwuerfe"}


def _leaf(mailbox: Any) -> str:
    return re.split(r"[/.]", str(mailbox or ""))[-1].strip().lower()


def _uids(raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[,\s]+", str(raw or ""))
    return [str(x).strip() for x in items if str(x).strip()]


@dataclass
class TrashDraft:
    """Allows one ``move_messages`` of a single message from a Drafts folder to a Trash folder."""

    uid: str | None = None
    """The draft's uid when known: then only that uid matches."""
    used_key: tuple[str, ...] | None = None
    """Set once consumed; the server's confirm-token repeat of the same move still matches once."""

    def matches(self, tool_name: str, tool_input: dict[str, Any]) -> bool:
        if not tool_name.endswith("__move_messages"):
            return False
        uids = _uids(tool_input.get("uids"))
        ok = (
            len(uids) == 1
            and (self.uid is None or uids[0] == self.uid)
            and _leaf(tool_input.get("destination")) in TRASH_NAMES
            and _leaf(tool_input.get("mailbox")) in DRAFT_NAMES
            and tool_input.get("mode", "move") == "move"
        )
        if not ok:
            return False
        key = (uids[0], str(tool_input.get("mailbox")), str(tool_input.get("destination")))
        if self.used_key is None:
            return True
        return key == self.used_key and bool(tool_input.get("confirm_token"))

    def consume(self, tool_input: dict[str, Any]) -> bool:
        """Mark as used; True when the pre-approval is now spent completely."""
        if self.used_key is None and not tool_input.get("confirm_token"):
            self.used_key = (
                _uids(tool_input.get("uids"))[0],
                str(tool_input.get("mailbox")),
                str(tool_input.get("destination")),
            )
            return False
        return True
