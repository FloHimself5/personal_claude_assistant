"""Mail events on the core bus (core/events.py), published by the triage sync for automations (mail_auto/).

They carry store ids and folder names only; listeners read what they need from the triage store."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MailArrived:
    """New mail was sorted: the triage store ids of the new entries."""

    ids: tuple[int, ...]
    topic: str = "mail.arrived"


@dataclass(frozen=True)
class MailMoved:
    """A sorted mail showed up in another watched folder (moved by you, a mail rule or the email agent)."""

    mail_id: int
    sender: str
    src: str
    dst: str
    topic: str = "mail.moved"
