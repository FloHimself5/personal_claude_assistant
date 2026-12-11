"""Files feature: the unified Files library for the phone app (`/api/v1/library`, docs/app-api.md "Files") and
the Jarvis tools `files_find`, `files_move`, `files_rename`, `files_delete`.

Jarvis only proposes changes: autonomy kind `files.manage` is capped at "ask" (one confirm card), every
change is undoable and shows up in "Jarvis did". Vault items: names only, never content; deleting one
(`files.vault_remove`) cannot be undone, so it always asks."""

import asyncio
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from ..config import LibraryConfig
from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import Attachment
from .files import KINDS, FilesError, FilesService, Item

MANAGE = "files.manage"
VAULT_REMOVE = "files.vault_remove"
SMALL_BODY = 8 * 1024
ASK_TEXT_MAX = 2000
DEFAULT_ASK = "Please look at this file and tell me what it is and what I need to do, if anything."


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def item_line(i: Item) -> str:
    """How Jarvis sees one file: id, title, kind and date; vault items by name only."""
    mark = "🔒 " if i.locked else ""
    who = f" · {i.sender}" if i.sender else ""
    return f"{mark}{i.id} {i.title} ({i.kind}{who}, {i.date})"


def register_kinds(svc: FilesService) -> None:
    def do(p: dict[str, Any]) -> dict[str, Any]:
        inverse = svc.apply(str(p["op"]), **{k: v for k, v in p.items() if k != "op"})
        return {"undo": inverse} if inverse else {}

    def undo(p: dict[str, Any]) -> None:
        svc.apply(str(p["op"]), **{k: v for k, v in p.items() if k != "op"})

    register_kind(
        ActionKind(
            MANAGE,
            reversible=True,
            max_level="ask",
            default_level="ask",
            title="Rename, move or trash a file (you confirm)",
        ),
        do=do,
        undo=undo,
    )
    register_kind(
        ActionKind(
            VAULT_REMOVE,
            reversible=False,
            max_level="ask",
            default_level="ask",
            title="Remove a vault item for good (you confirm)",
        ),
        do=lambda p: svc.apply("delete", id=p["id"]),
    )


class FilesFeature(Feature):
    name = "files"
    config_model = LibraryConfig
    config_section = "library"
    app_capability = "files"
    after = ("paperwork", "contracts", "lidl", "vault")

    def __init__(self) -> None:
        self.svc: FilesService | None = None
        self.inbox: Path | None = None

    def enabled(self, cfg: LibraryConfig) -> bool:
        return bool(cfg.enabled)

    def build(self, ctx: FeatureContext, cfg: LibraryConfig) -> Any | None:
        library = ctx.get("library")
        if library is None:
            return None
        self.inbox = ctx.data_dir / "inbox"
        self.svc = FilesService(
            library,
            ctx.data_dir,
            paperwork=ctx.get("paperwork"),
            contracts=ctx.get("contracts"),
            lidl=ctx.get("lidl"),
        )
        register_kinds(self.svc)
        return self.svc

    def prompt(self) -> str | None:
        return (
            "Files (files_* tools): `files_find` searches every file (library, scanned letters, receipts, "
            "vault names) including their text. `files_rename`, `files_move` (kind: Letters, Receipts, "
            "Contracts, Reports, Photos, Documents, Learning, Other) and `files_delete` only PROPOSE: the "
            "user confirms with a card, and every change can be undone (deleted files go to the trash). "
            "Vault items (🔒): names only; you may propose renaming or removing one by its name, never "
            "read, open or send it."
        )

    # ---- Jarvis tools ------------------------------------------------------------------------

    def mcp_servers(self) -> dict[str, McpServer]:
        from claude_agent_sdk import create_sdk_mcp_server, tool

        svc = self.svc
        if svc is None:
            return {}

        ref = {
            "id": {
                "type": "string",
                "description": "file id from files_find (lib:12, letter:3, vault:ab12cd34)",
            },
            "name": {"type": "string", "description": "vault items only: the item's name instead of an id"},
        }

        def locate(args: dict[str, Any]) -> Item:
            name = str(args.get("name") or "").strip()
            if name and not args.get("id"):
                v = svc.library.vault.by_name(name) if svc.library.vault else None
                if v is None:
                    raise FilesError(f"No vault item named {name!r}.", 404)
                return svc.get(f"vault:{v.id}")
            return svc.get(str(args.get("id") or ""))

        async def propose(kind: str, payload: dict[str, Any], title: str) -> dict[str, Any]:
            auto = autonomy()
            if auto is None:
                return _text("Changing files needs the autonomy feature (it asks you first); it is off.")
            out = await auto.propose(kind, payload, title=title, source="files")
            if out.state == "pending":
                return _text(f"Asked the user to confirm: {title}. Nothing has changed yet.")
            if out.state == "done":
                return _text(f"Done: {title}. It is in 'Jarvis did' and can be undone.")
            if out.state == "failed":
                return _text(f"That failed: {title}.")
            reason = out.decision.reason if out.decision else "not allowed right now"
            return _text(f"Not done ({reason}).")

        @tool(
            "files_find",
            "Search all of the user's files (library, letters, receipts, contracts, vault names), also "
            "inside their text. Optional kind filter. Returns ids to use with files_rename / files_move / "
            "files_delete. Vault items (🔒) show names only.",
            {"type": "object", "properties": {"query": {"type": "string"}, "kind": {"type": "string"}}},
        )
        async def files_find(args: dict[str, Any]) -> dict[str, Any]:
            q = str(args.get("query") or "")
            res = await asyncio.to_thread(
                svc.list, str(args.get("kind") or ""), "", None, "", q, "date", "", 0, 15
            )
            lines = [item_line(svc.get(r["id"])) for r in res["items"]]
            return _text("\n".join(lines) or "No matching files.")

        @tool(
            "files_rename",
            "Propose a new title for a file (the user confirms). Undoable.",
            {"type": "object", "properties": {**ref, "title": {"type": "string"}}, "required": ["title"]},
        )
        async def files_rename(args: dict[str, Any]) -> dict[str, Any]:
            try:
                it = locate(args)
                title = " ".join(str(args.get("title") or "").split())[:120]
                if not title:
                    return _text("Give a new title.")
                return await propose(
                    MANAGE, {"op": "rename", "id": it.id, "title": title}, f'Rename "{it.title}" to "{title}"'
                )
            except FilesError as err:
                return _text(str(err))

        @tool(
            "files_move",
            f"Propose moving a file to another kind ({', '.join(KINDS[:-2] + KINDS[-1:])}); "
            "the user confirms. Undoable. Vault items and scanned letters can't be moved.",
            {"type": "object", "properties": {**ref, "kind": {"type": "string"}}, "required": ["kind"]},
        )
        async def files_move(args: dict[str, Any]) -> dict[str, Any]:
            try:
                it = locate(args)
                kind = str(args.get("kind") or "")
                if it.locked:
                    return _text("Vault items can't be moved.")
                return await propose(
                    MANAGE, {"op": "move", "id": it.id, "kind": kind}, f'Move "{it.title}" to {kind}'
                )
            except FilesError as err:
                return _text(str(err))

        @tool(
            "files_delete",
            "Propose deleting a file: it goes to the trash and can be restored (the user confirms). A vault "
            "item is removed for good and cannot be undone, so the user must confirm that explicitly.",
            {"type": "object", "properties": ref},
        )
        async def files_delete(args: dict[str, Any]) -> dict[str, Any]:
            try:
                it = locate(args)
                if it.locked:
                    return await propose(
                        VAULT_REMOVE, {"id": it.id}, f'Remove "{it.title}" from the vault for good'
                    )
                return await propose(MANAGE, {"op": "delete", "id": it.id}, f'Move "{it.title}" to the trash')
            except FilesError as err:
                return _text(str(err))

        server = create_sdk_mcp_server(
            name="files", tools=[files_find, files_rename, files_move, files_delete]
        )
        return {
            "files": (
                server,
                [f"mcp__files__{n}" for n in ("files_find", "files_rename", "files_move", "files_delete")],
            )
        }

    # ---- phone API ---------------------------------------------------------------------------

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc
        assert svc is not None
        inbox = self.inbox

        def fail(err: FilesError) -> HTTPException:
            return HTTPException(err.status, str(err))

        async def run(fn: Any, *a: Any) -> Any:
            try:
                return await asyncio.to_thread(fn, *a)
            except FilesError as err:
                raise fail(err) from None

        @router.get("/library")
        async def files_list(
            device: Authed,
            kind: str = "",
            sender: str = "",
            year: int | None = None,
            tag: str = "",
            q: str = "",
            sort: str = "date",
            order: str = "",
            offset: int = 0,
            limit: int = 30,
        ) -> dict[str, Any]:
            return await run(svc.list, kind, sender, year, tag, q, sort, order, offset, limit)

        @router.get("/library/search")
        async def files_search(device: Authed, q: str = "", limit: int = 30) -> dict[str, Any]:
            """Full text over names, tags and file text; each hit may carry a `snippet`."""
            return await run(svc.list, "", "", None, "", q, "date", "", 0, limit)

        @router.get("/library/facets")
        async def files_facets(device: Authed) -> dict[str, Any]:
            return await run(svc.facets)

        @router.get("/library/recents")
        async def files_recents(device: Authed, limit: int = 20) -> dict[str, Any]:
            return {"items": await run(svc.recents, limit)}

        @router.get("/library/attention")
        async def files_attention(device: Authed) -> dict[str, Any]:
            return {"items": await run(svc.attention)}

        @router.get("/library/storage")
        async def files_storage(device: Authed) -> dict[str, Any]:
            return await run(svc.storage)

        @router.get("/library/trash")
        async def files_trash(device: Authed) -> dict[str, Any]:
            return {"items": await run(svc.trash)}

        @router.post("/library/trash/empty")
        async def files_trash_empty(device: Authed) -> dict[str, Any]:
            return {"ok": True, "removed": await run(svc.empty_trash)}

        @router.get("/library/{item_id}")
        async def files_get(item_id: str, device: Authed) -> dict[str, Any]:
            return (await run(svc.get, item_id)).json()

        @router.get("/library/{item_id}/download")
        async def files_download(item_id: str, device: Authed) -> FileResponse:
            it, path = await run(svc.path_of, item_id)
            svc.seen(it.id)
            return FileResponse(
                path,
                media_type=it.mime or "application/octet-stream",
                filename=it.filename or path.name,
                content_disposition_type="inline",
            )

        @router.get("/library/{item_id}/thumbnail")
        async def files_thumbnail(item_id: str, device: Authed) -> FileResponse:
            thumb = await run(svc.thumbnail, item_id)
            if thumb is None:
                raise HTTPException(404, "no thumbnail for this file")
            return FileResponse(
                thumb, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
            )

        @router.post("/library/{item_id}/seen")
        async def files_seen(item_id: str, device: Authed) -> dict[str, Any]:
            await run(svc.seen, item_id)
            return {"ok": True}

        @router.patch("/library/{item_id}")
        async def files_patch(item_id: str, request: Request, device: Authed) -> dict[str, Any]:
            """{title?, tags?, kind? | category?}: returns the item and `undo` (a PATCH body to revert)."""
            data = await read_json(request, SMALL_BODY)

            def apply() -> dict[str, Any]:
                undo: dict[str, Any] = {}
                if "title" in data:
                    inv = svc.rename(item_id, str(data["title"]))
                    undo["title"] = inv["title"] if inv else None
                if "tags" in data:
                    if not isinstance(data["tags"], list):
                        raise FilesError("tags must be a list of strings.")
                    undo["tags"] = svc.retag(item_id, [str(t) for t in data["tags"]])["tags"]
                if data.get("kind") or data.get("category"):
                    inv = svc.move(item_id, str(data.get("kind") or ""), str(data.get("category") or ""))
                    undo["category"] = inv["category"]
                if not undo:
                    raise FilesError("Nothing to change: give title, tags, kind or category.")
                return {"item": svc.get(item_id).json(), "undo": undo}

            return await run(apply)

        @router.delete("/library/{item_id}")
        async def files_delete(item_id: str, device: Authed) -> dict[str, Any]:
            """Library files go to the trash (`undo`: POST /files/{id}/restore); vault items are removed for
            good (`permanent: true`, no undo)."""
            inv = await run(svc.delete, item_id)
            return {"ok": True, "permanent": inv is None, "undo": {"restore": item_id} if inv else None}

        @router.post("/library/{item_id}/restore")
        async def files_restore(item_id: str, device: Authed) -> dict[str, Any]:
            await run(svc.restore, item_id)
            return {"ok": True, "item": (await run(svc.get, item_id)).json()}

        @router.post("/library/{item_id}/ask")
        async def files_ask(item_id: str, request: Request, device: Authed) -> dict[str, Any]:
            """Start a chat turn about this one file ({text?}); only this file is attached."""
            data = await read_json(request, SMALL_BODY)
            text = data.get("text") or DEFAULT_ASK
            if not isinstance(text, str) or len(text) > ASK_TEXT_MAX:
                raise HTTPException(400, f"text must be a string (max {ASK_TEXT_MAX} chars)")
            channel = deps.channel
            if channel is None or inbox is None:
                raise HTTPException(404, "chat is not available")
            if not channel.ready:
                raise HTTPException(503, "assistant is not ready")
            it, path = await run(svc.path_of, item_id)
            name = re.sub(r"[^\w.\- ]", "_", it.filename or path.name)[:100] or "file"
            inbox.mkdir(parents=True, exist_ok=True)
            dest = inbox / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}_{name}"
            await asyncio.to_thread(shutil.copyfile, path, dest)
            att = Attachment(name, "", it.mime, dest.stat().st_size, path=str(dest))
            msg = await channel.incoming(device.user_id, text, None, [att])
            return {"message": msg}
