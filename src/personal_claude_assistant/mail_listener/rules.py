"""Conservative parser for the email agent's rules.md sender -> folder table.

Only rows that need no judgement are used: the Exceptions column is empty or a dash, the folder is a
single name, and every sender pattern is a plain address or domain (no prose, wildcards or notes).
Everything else is left to the email agent."""

from __future__ import annotations

import re
from dataclasses import dataclass

_ADDR = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}")
_DOMAIN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}")
_FOLDER = re.compile(r"[A-Za-z0-9_-]+")
_NO_EXCEPTIONS = {"", "-", "–", "—"}
_NOT_FOLDERS = {"inbox", "folder", "stay"}


@dataclass(frozen=True)
class SenderRule:
    patterns: tuple[str, ...]
    """Lower-case addresses (``a@b.de``) or domains (``b.de``, also matches subdomains)."""
    folder: str

    @property
    def label(self) -> str:
        return ", ".join(f"`{p}`" for p in self.patterns)


def _patterns(cell: str) -> tuple[str, ...] | None:
    out: list[str] = []
    for part in cell.split(","):
        p = part.strip().strip("`").strip().lower()
        if not (_ADDR.fullmatch(p) or _DOMAIN.fullmatch(p)):
            return None
        out.append(p)
    return tuple(out) or None


def parse_rules(text: str) -> list[SenderRule]:
    rules: list[SenderRule] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != 3:
            continue
        sender, folder, exceptions = cells
        if exceptions not in _NO_EXCEPTIONS:
            continue
        if not _FOLDER.fullmatch(folder) or folder.lower() in _NOT_FOLDERS:
            continue
        if (patterns := _patterns(sender)) is not None:
            rules.append(SenderRule(patterns, folder))
    return rules


def match(rules: list[SenderRule], address: str) -> tuple[SenderRule, str] | None:
    """(rule, matched pattern) for a sender address: exact address rules win over domain rules,
    longer domains over shorter ones."""
    addr = address.strip().lower()
    if "@" not in addr:
        return None
    host = addr.rpartition("@")[2]
    best: tuple[int, SenderRule, str] | None = None
    for r in rules:
        for p in r.patterns:
            if "@" in p:
                score = 10_000 if addr == p else -1
            else:
                score = len(p) if host == p or host.endswith("." + p) else -1
            if score >= 0 and (best is None or score > best[0]):
                best = (score, r, p)
    return (best[1], best[2]) if best else None
