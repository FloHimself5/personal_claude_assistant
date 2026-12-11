"""Soft failures (R05): turns that did not raise an error but still went wrong.

Found locally in the app chat log by the nightly self-check: Jarvis said it could not do something, a tool
error reached the user, or the user repeated / rephrased the same request within a few minutes. Request and
reply are redacted (``hide_personal``) before they are stored; the weekly review shows them with a proposed
fix. Nothing is applied automatically."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ..diagnostics.redact import hide_personal

REPEAT_WINDOW = 300.0
"""Seconds: the same request again within this time counts as "did not work"."""
SIMILAR = 0.6
KEEP_DAYS = 14
MAX_KEPT = 200
CLIP = 300

FIX_MISSING = "missing tool"
FIX_WRONG = "wrong tool chosen"
FIX_OFF = "feature off"

_CANT = re.compile(
    r"\bi (?:can(?:'|’)?t|cannot|am unable|(?:'|’)m unable|don(?:'|’)t have (?:a |any )?(?:access|tool))"
    r"|\bnot available\b|\bunable to\b|\bich kann(?: \w+){0,3} (?:nicht|kein)"
    r"|\bnicht verfügbar\b|\bkeinen zugriff\b|\bleider nicht möglich\b|\bnot possible\b",
    re.IGNORECASE,
)
_TOOL_ERROR = re.compile(
    r"\b(?:tool|mcp)\b.{0,40}\b(?:error|failed|failure|fehler|fehlgeschlagen)\b"
    r"|\btraceback\b|\bexception\b|\bfehlgeschlagen\b|\bfehler (?:beim|bei)\b|\bfailed to\b"
    r"|\bsomething went wrong\b|\berror occurred\b",
    re.IGNORECASE,
)
_OFF = re.compile(
    r"\bnot (?:enabled|turned on|switched on|set up|configured)\b|\bis (?:off|disabled)\b|\bdisabled\b"
    r"|\bnicht (?:aktiviert|eingeschaltet|eingerichtet|konfiguriert)\b|\bausgeschaltet\b|\bdeaktiviert\b",
    re.IGNORECASE,
)


@dataclass
class SoftFailure:
    message_id: int
    kind: str
    """``cant`` | ``tool_error`` | ``repeat``"""
    fix: str
    request: str
    reply: str
    at: float

    def line(self) -> str:
        return f"{self.kind} · proposed: {self.fix} · asked: {self.request} → answered: {self.reply}"


def _clip(text: str, n: int = CLIP) -> str:
    text = " ".join(hide_personal(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def classify(reply: str) -> tuple[str, str] | None:
    """(kind, proposed fix) when the reply says it could not do it, else None."""
    if _TOOL_ERROR.search(reply):
        return "tool_error", FIX_WRONG
    if _CANT.search(reply):
        return "cant", FIX_OFF if _OFF.search(reply) else FIX_MISSING
    return None


def similar(a: str, b: str) -> bool:
    a, b = " ".join(a.lower().split()), " ".join(b.lower().split())
    return bool(a) and bool(b) and (a == b or SequenceMatcher(None, a, b).ratio() >= SIMILAR)


def find(turns: list[dict[str, Any]], window: float = REPEAT_WINDOW) -> list[SoftFailure]:
    """``turns``: app-log messages (id, chat_id, role, text, created), oldest first. One item per request."""
    out: dict[int, SoftFailure] = {}
    by_chat: dict[str, list[dict[str, Any]]] = {}
    for t in turns:
        by_chat.setdefault(str(t.get("chat_id", "")), []).append(t)
    for msgs in by_chat.values():
        last_user: dict[str, Any] | None = None
        pending: dict[str, Any] | None = None  # the user message whose reply is still to come
        replies: dict[int, dict[str, Any]] = {}
        for m in msgs:
            if m.get("role") == "user":
                if (
                    last_user is not None
                    and m["created"] - last_user["created"] <= window
                    and similar(last_user["text"], m["text"])
                ):
                    uid = int(last_user["id"])
                    reply = replies.get(uid)
                    out.setdefault(
                        uid,
                        SoftFailure(
                            int(reply["id"]) if reply else uid,
                            "repeat",
                            FIX_WRONG,
                            _clip(last_user["text"]),
                            _clip(reply["text"]) if reply else "",
                            float(last_user["created"]),
                        ),
                    )
                last_user = pending = m
            elif m.get("role") == "assistant" and pending is not None:
                replies[int(pending["id"])] = m
                if (found := classify(m.get("text", ""))) is not None:
                    out[int(pending["id"])] = SoftFailure(
                        int(m["id"]), found[0], found[1], _clip(pending["text"]), _clip(m["text"]),
                        float(m["created"]),
                    )  # fmt: skip
                pending = None
    return sorted(out.values(), key=lambda f: f.at)


class SoftFailureStore:
    """``soft_failures.json`` in the data dir: redacted items only, newest ``KEEP_DAYS`` days."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock

    def load(self) -> list[SoftFailure]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return [SoftFailure(**r) for r in raw if isinstance(r, dict)]
        except (OSError, ValueError, TypeError):
            return []

    def add(self, items: list[SoftFailure]) -> int:
        old = self.load()
        have = {f.message_id for f in old}
        fresh = [f for f in items if f.message_id not in have]
        cutoff = self.clock() - KEEP_DAYS * 86400
        keep = [f for f in [*old, *fresh] if f.at >= cutoff][-MAX_KEPT:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(f) for f in keep]), encoding="utf-8")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass
        return len(fresh)

    def since(self, ts: float) -> list[SoftFailure]:
        return [f for f in self.load() if f.at >= ts]


def collect(applog: Any, store: SoftFailureStore, hours: float = 26.0) -> int:
    """Scan the last ``hours`` of the app chat log; returns how many new soft failures were stored."""
    if applog is None:
        return 0
    since = store.clock() - hours * 3600
    return store.add(find(applog.turns_since(since)))
