"""The notes feature: quick notes (#tags, pin), an optional daily journal line, full-text search.

`note: ...` (fast path), `/note`, `/notes`, `/journal`, tools `notes_search`/`note_add`/`journal_day`, and
`/api/v1/notes*` + `/api/v1/journal*` for the app. Local only (`notes.db`), per instance."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import NotesConfig
from ..core.feature import ApiDeps, BackgroundTask, Feature, FeatureContext, Intercept, McpServer
from ..core.interfaces import CommandHandler

log = logging.getLogger("assistant")


class NotesFeature(Feature):
    name = "notes"
    config_model = NotesConfig
    config_section = "notes"
    app_capability = "notes"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: NotesConfig) -> Any:
        from .service import NotesService
        from .store import NotesStore

        notify = ctx.notify
        post = None
        if notify is not None:

            async def post(text: str, title: str) -> None:
                # a nudge in the "for you" tier; quiet hours, digests and driving hold apply in the gate
                await notify.send(text, None, kind="nudge", tier="for_you", open="chat", title=title)

        lang = getattr(getattr(ctx.settings, "notifications", None), "language", "en")
        self.svc = NotesService(
            NotesStore(ctx.data_dir / "notes.db"),
            post,
            journal_enabled=cfg.journal_enabled,
            journal_time=cfg.journal_time,
            window_hours=cfg.answer_window_hours,
            lang=lang,
        )
        return self.svc

    def prompt(self) -> str:
        from .tools import PROMPT

        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_notes_server

        return {"notes": create_notes_server(self.svc)} if self.svc else {}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import journal_command, note_command, notes_command

        if not self.svc:
            return {}
        return {
            "note": note_command(self.svc),
            "notes": notes_command(self.svc),
            "journal": journal_command(self.svc),
        }

    def intercepts(self) -> list[Intercept]:
        return [self.svc.intercept] if self.svc and self.svc.journal_enabled else []

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc and self.svc.journal_enabled else []

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc
        from ..app_api.dedupe import ClientIds

        seen = ClientIds(getattr(svc.store, "db", None))
        added: dict[str, int] = {}

        def text_of(data: dict[str, Any]) -> str:
            t = data.get("text")
            if not isinstance(t, str) or not t.strip():
                raise HTTPException(400, "text required")
            return t

        @router.get("/notes")
        async def notes_list(device: Authed, q: str = "", tag: str = "", limit: int = 100) -> dict[str, Any]:
            """Notes, pinned first then newest; `q` = full-text search (notes only), `tag` filters."""
            limit = max(1, min(limit, 500))
            if q.strip():
                rows = svc.store.search(q, limit, kind="note")
                if tag:
                    rows = [n for n in rows if tag.lstrip("#").lower() in n.tags]
            else:
                rows = svc.store.list(tag, limit)
            return {"notes": [n.as_dict() for n in rows]}

        @router.post("/notes")
        async def notes_add(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, 16 * 1024)
            text, cid = text_of(data), data.get("client_id")
            if not seen.first_time("note", cid):
                old = svc.store.get(added[cid]) if isinstance(cid, str) and cid in added else None
                return {"ok": True, "duplicate": True, "note": old.as_dict() if old else None}
            note = svc.add(text)
            if isinstance(cid, str):
                added[cid] = note.id
            return {"ok": True, "note": note.as_dict()}

        @router.post("/notes/{note_id}/pin")
        async def notes_pin(note_id: int, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            if not svc.store.pin(note_id, bool(data.get("pinned", True))):
                raise HTTPException(404, "no such note")
            return {"ok": True, "note": svc.store.get(note_id).as_dict()}  # type: ignore[union-attr]

        @router.patch("/notes/{note_id}")
        async def notes_edit(note_id: int, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, 16 * 1024)
            note = svc.store.update_text(note_id, text_of(data))
            if note is None:
                raise HTTPException(404, "no such note")
            return {"ok": True, "note": note.as_dict()}

        @router.delete("/notes/{note_id}")
        async def notes_delete(note_id: int, device: Authed) -> dict[str, Any]:
            if not svc.store.delete(note_id):
                raise HTTPException(404, "no such note")
            return {"ok": True}

        @router.get("/notes/search")
        async def notes_search(device: Authed, q: str = "", limit: int = 30) -> dict[str, Any]:
            """Full-text over notes and journal: `{results: [{id, kind, day, text, tags, pinned}]}`."""
            return {"results": [n.as_dict() for n in svc.search(q, max(1, min(limit, 100)))]}

        @router.get("/journal")
        async def journal_list(device: Authed, limit: int = 60) -> dict[str, Any]:
            """Journal entries, newest day first: `{days: [{day, text, ...}], prompt: bool}`."""
            rows = svc.store.journal_days(max(1, min(limit, 400)))
            return {"days": [n.as_dict() for n in rows], "prompt": svc.journal_enabled}

        @router.put("/journal/{day}")
        async def journal_put(day: str, request: Request, device: Authed) -> dict[str, Any]:
            import re

            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise HTTPException(400, "day must be YYYY-MM-DD")
            data = await read_json(request, 16 * 1024)
            text, base, now = text_of(data), data.get("base"), svc.store.journal(day)
            if (
                isinstance(base, str)
                and now is not None
                and now.text.strip() not in (base.strip(), text.strip())
            ):
                # the day changed elsewhere since the app read it (e.g. written offline): keep both
                text = now.text if text.strip() in now.text else f"{now.text}\n{text}"
            svc.store.journal_set(day, text, svc.clock().timestamp(), append=False)
            return {"ok": True, "entry": svc.store.journal(day).as_dict()}  # type: ignore[union-attr]

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
