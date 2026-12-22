"""Quick capture: route a line (local rules first, model only when unsure), file it, remember the undo."""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import CaptureConfig
from ..ideas.store import IdeasStore
from ..tools.memory import append_daily
from ..util import atomic
from ..util.db import connect as locked_connect
from .router import KINDS, Route, route

log = logging.getLogger(__name__)

MAX_TEXT = 1000
Classifier = Callable[[str], Awaitable[str | None]]
"""text -> one of KINDS (None = no answer)."""

LABELS = {"shopping": "shopping", "reminder": "reminder", "idea": "ideas", "todo": "todo", "note": "notes"}


class CaptureService:
    def __init__(
        self,
        cfg: CaptureConfig,
        db: Path,
        workspace: Path,
        todos: Any,
        kitchen: Any = None,
        classify: Classifier | None = None,
        clock: Callable[[], datetime] = datetime.now,
        ideas: IdeasStore | None = None,
    ) -> None:
        self.cfg, self.workspace, self.todos, self.kitchen = cfg, workspace, todos, kitchen
        self.ideas = ideas if ideas is not None else IdeasStore(workspace, clock)
        self.classify, self.clock = classify, clock
        db.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(db)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS captures (token TEXT PRIMARY KEY,"
            " kind TEXT NOT NULL, ref TEXT NOT NULL,"
            " text TEXT NOT NULL, ts REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0)"
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- routing ---------------------------------------------------------------------------------
    async def decide(self, text: str) -> tuple[Route, str]:
        """(route, via) where via is "rules" | "model" | "fallback"."""
        r = route(text, self.clock())
        if r.confidence == "high":
            return r, "rules"
        if self.cfg.use_model and self.classify is not None:
            try:
                kind = await self.classify(r.text)
            except Exception:
                log.exception("capture: the model could not classify")
                kind = None
            if kind in KINDS and kind != "note":
                forced = route(f"{kind}: {r.text}", self.clock())
                if forced.kind == kind:
                    return forced, "model"
                return Route(kind, r.text, rule="model"), "model"
            if kind == "note":
                return Route("note", r.text, rule="model"), "model"
        return r, "fallback"

    async def capture(self, text: str) -> dict[str, Any]:
        text = " ".join(str(text).split())[:MAX_TEXT]
        if not text:
            raise ValueError("empty text")
        r, via = await self.decide(text)
        kind, ref, shown = self._file(r)
        token = secrets.token_urlsafe(9)
        self._db.execute(
            "INSERT INTO captures (token, kind, ref, text, ts) VALUES (?,?,?,?,?)",
            (token, kind, json.dumps(ref), r.text, time.time()),
        )
        self._db.commit()
        self._prune()
        out: dict[str, Any] = {
            "routed_to": kind,
            "label": LABELS[kind],
            "id": ref.get("id") if isinstance(ref, dict) else None,
            "undo_token": token,
            "via": via,
            "summary": shown,
        }
        if via == "model":
            out["note"] = "Rules were unsure, so the model picked the place."
        elif via == "fallback":
            out["note"] = "Not sure where this belongs: saved as a note."
        return out

    # -- filing ----------------------------------------------------------------------------------
    def _file(self, r: Route) -> tuple[str, dict[str, Any], str]:
        kind = r.kind
        if kind == "shopping" and self.kitchen is None:
            kind = "todo"
            r = Route("todo", f"Buy: {r.text}", rule=r.rule)
        if kind == "shopping":
            ids = [self.kitchen.store.shopping_add(n, q, u).id for n, q, u in r.items]
            if not ids:
                raise ValueError("no items")
            return kind, {"ids": ids, "id": ids[0]}, ", ".join(n for n, _, _ in r.items)
        if kind == "reminder":
            t, dup = self.todos.add_checked(r.text, "short", r.due, source="capture")
            return kind, {"id": t.id, "dup": dup}, f"{r.text} · {r.due}"
        if kind == "todo":
            t, dup = self.todos.add_checked(r.text, "short", None, source="capture")
            return kind, {"id": t.id, "dup": dup}, r.text
        if kind == "idea":
            idea = self.ideas.add(r.text, r.tag, "app")  # same inbox, line format and author as chat/voice
            return kind, {"idea_id": idea.id}, r.text
        append_daily(self.workspace, r.text, self.clock())
        return "note", {"line": r.text}, r.text

    # -- undo ------------------------------------------------------------------------------------
    def undo(self, token: str) -> bool:
        row = self._db.execute("SELECT kind, ref, undone FROM captures WHERE token=?", (token,)).fetchone()
        if row is None or row[2]:
            return False
        kind, ref = row[0], json.loads(row[1])
        if kind == "shopping":
            for i in ref["ids"]:
                try:
                    self.kitchen.store.shopping_remove(i)
                except (LookupError, ValueError):
                    pass
        elif kind in ("reminder", "todo"):
            if not ref.get("dup"):  # it was on the list before: nothing of ours to take back
                self.todos.delete(int(ref["id"]))
        elif kind == "idea":
            if "idea_id" in ref:
                self.ideas.delete(ref["idea_id"])
            else:  # token from before the ideas inbox: a raw line in plans/ideas.md
                self._drop_line(self.workspace / "plans" / "ideas.md", lambda ln: ln == ref["line"])
        else:
            self._drop_line(
                self.workspace / "memory" / f"{self.clock():%Y-%m-%d}.md",
                lambda ln: ln.rstrip("\n").endswith(ref["line"]),
            )
        self._db.execute("UPDATE captures SET undone=1 WHERE token=?", (token,))
        self._db.commit()
        return True

    @staticmethod
    def _drop_line(path: Path, match: Callable[[str], bool]) -> None:
        if not path.is_file():
            return
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        for i in range(len(lines) - 1, -1, -1):
            if match(lines[i]):
                del lines[i]
                break
        atomic.write_text(path, "".join(lines))

    def _prune(self) -> None:
        self._db.execute("DELETE FROM captures WHERE ts < ?", (time.time() - self.cfg.keep_days * 86400,))
        self._db.commit()
