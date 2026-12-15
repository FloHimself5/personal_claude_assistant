# ruff: noqa: E501
"""The lists feature: named checklists (packing list, films to watch, gift ideas, gym plan).

Chat tools, `/list`, the fast path ("add socks to the packing list") and `/api/v1/lists*` for the app. Private
lists live in `lists.db` per instance; a list can be shared with the partner through the `us` share point
(`<root>/shared/us/lists.db`), only on an explicit "share" and undoable. The shopping list stays in the kitchen."""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import ListsConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler

log = logging.getLogger("assistant")

SHARED_DB = "lists.db"


class ListsFeature(Feature):
    name = "lists"
    config_model = ListsConfig
    config_section = "lists"
    app_capability = "lists"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: ListsConfig) -> Any:
        from .service import ListsService
        from .store import ListStore

        settings = ctx.settings
        me = settings.base_dir.name
        shared = None
        names: dict[str, str] = {me: me.capitalize()}
        if settings.instance.managed:
            from ..instances.registry import load
            from ..instances.shared import members, shared_dir

            folder = shared_dir("us", me)
            if folder is not None:
                try:
                    people = {i.name: i.display_name for i in load()}
                except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
                    people = {}
                names = {n: people.get(n) or n.capitalize() for n in members("us") or [me]}
                shared = ListStore(folder / SHARED_DB, me)
        self.svc = ListsService(ListStore(ctx.data_dir / "lists.db", me), shared, me, names)
        return self.svc

    def prompt(self) -> str:
        from .tools import PROMPT

        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_lists_server

        return {"lists": create_lists_server(self.svc)} if self.svc else {}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import list_command

        return {"list": list_command(self.svc)} if self.svc else {}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import SMALL_BODY, read_json
        from .service import ListError

        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        def guard(fn, *a, **kw):
            try:
                return fn(*a, **kw)
            except ListError as e:
                code = 404 if "Unknown list" in str(e) else 400
                raise HTTPException(code, str(e)) from e

        @router.get("/lists")
        async def lists_all(device: Authed, archived: bool = False) -> dict[str, Any]:
            """`{lists: [{id, name, emoji, archived, shared, owner_name, mine, count, done}], can_share, partner}`.
            `id` is `l<n>` (private) or `s<n>` (shared with the partner)."""
            return {"lists": svc.all(archived), "can_share": svc.can_share, "partner": svc.partner()}

        @router.post("/lists")
        async def lists_create(request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            return {
                "ok": True,
                "list": guard(svc.create, str(data.get("name", "")), str(data.get("emoji", ""))),
            }

        @router.get("/lists/{ref}")
        async def lists_get(ref: str, device: Authed) -> dict[str, Any]:
            return {"list": guard(svc.view, ref)}

        @router.patch("/lists/{ref}")
        async def lists_patch(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            out = guard(svc.view, ref)
            if "name" in data or "emoji" in data:
                guard(svc.rename, ref, data.get("name"), data.get("emoji"))
            if "archived" in data:
                guard(svc.archive, ref, bool(data["archived"]))
            out = guard(svc.view, ref)
            return {"ok": True, "list": out}

        @router.delete("/lists/{ref}")
        async def lists_delete(ref: str, device: Authed) -> dict[str, Any]:
            guard(svc.delete, ref)
            return {"ok": True}

        @router.post("/lists/{ref}/share")
        async def lists_share(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{shared: true|false}` moves the list to / from the partner share point; the id changes."""
            data = await read_json(request, SMALL_BODY)
            v = guard(svc.set_shared, ref, bool(data.get("shared", True)))
            return {"ok": True, "list": guard(svc.view, v["id"])}

        @router.post("/lists/{ref}/items")
        async def items_add(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{text}` or `{texts: []}`, optional `client_id` (a repeat returns the first result)."""
            data = await read_json(request, SMALL_BODY * 4)
            texts = data.get("texts") if isinstance(data.get("texts"), list) else [data.get("text", "")]
            cid = data.get("client_id")
            items = guard(svc.add, ref, [str(t) for t in texts], cid if isinstance(cid, str) else None)
            return {"ok": True, "items": items}

        @router.put("/lists/{ref}/items/by-client/{client_id}")
        async def items_upsert(ref: str, client_id: str, request: Request, device: Authed) -> dict[str, Any]:
            """The phone's offline add/tick by its `client_id`: `{text?, done?}`; creates the item once."""
            if not client_id.strip() or len(client_id) > 64:
                raise HTTPException(400, "bad client_id")
            data = await read_json(request, SMALL_BODY)
            done = data.get("done")
            text = data.get("text")
            item = guard(
                svc.upsert_item,
                ref,
                client_id,
                None if text is None else str(text),
                None if done is None else bool(done),
            )
            return {"ok": True, "item": item}

        @router.patch("/lists/{ref}/items/{item_id}")
        async def items_patch(ref: str, item_id: int, request: Request, device: Authed) -> dict[str, Any]:
            data = await read_json(request, SMALL_BODY)
            out = None
            if "text" in data:
                out = guard(svc.edit_item, ref, item_id, str(data["text"]))
            if "done" in data:
                out = guard(svc.tick, ref, item_id, bool(data["done"]))
            if out is None:
                raise HTTPException(400, "done or text required")
            return {"ok": True, "item": out}

        @router.delete("/lists/{ref}/items/{item_id}")
        async def items_delete(ref: str, item_id: int, device: Authed) -> dict[str, Any]:
            guard(svc.remove, ref, item_id)
            return {"ok": True}

        @router.post("/lists/{ref}/order")
        async def items_order(ref: str, request: Request, device: Authed) -> dict[str, Any]:
            """`{items: [id, ...]}`: the new order (unlisted items follow)."""
            data = await read_json(request, SMALL_BODY * 4)
            items = data.get("items", [])
            if not isinstance(items, list):
                raise HTTPException(400, "items must be a list of ids")
            ids = [i for i in items if isinstance(i, int)]
            guard(svc.reorder, ref, ids)
            return {"ok": True, "list": guard(svc.view, ref)}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.close()
