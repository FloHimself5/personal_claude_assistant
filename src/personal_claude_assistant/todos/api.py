"""``/api/v1/todos`` for the companion app (mounted by ``app_api.api.app_api_router``, same auth).
No `from __future__ import annotations`: FastAPI reads the (runtime) ``authed`` annotation."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .format import group_todos
from .store import UNSET, Todo, TodoStore

ReadJson = Callable[[Request, int], Awaitable[dict[str, Any]]]


def _flags(rows: list[Todo]) -> dict[int, str]:
    return {t.id: g for g, ts in group_todos(rows, datetime.now()).items() for t in ts}


def todo_json(t: Todo, flags: dict[int, str]) -> dict[str, Any]:
    g = flags.get(t.id)
    return {
        "id": t.id,
        "text": t.text,
        "horizon": t.horizon,
        "due": t.due,
        "done": t.status == "done",
        "overdue": g == "Overdue",
        "today": g == "Today",
    }


def add_todo_routes(router: APIRouter, store: TodoStore, authed: Any, read_json: ReadJson, cap: int) -> None:
    def listing(status: str | None = "open") -> dict[str, Any]:
        rows = store.list(status)
        return {"items": [todo_json(t, _flags(rows)) for t in rows], "open": len(store.list("open"))}

    def one(t: Todo) -> dict[str, Any]:
        return todo_json(t, _flags([t]))

    @router.get("/todos")
    async def get_todos(device: authed, status: str = "open") -> dict[str, Any]:
        """`{items: [{id, text, horizon, due, done, overdue, today}], open}`; `status` open, done or all."""
        if status not in ("open", "done", "all"):
            raise HTTPException(400, "status must be open, done or all")
        return listing(None if status == "all" else status)

    @router.post("/todos")
    async def post_todo(request: Request, device: authed) -> dict[str, Any]:
        """`{text, due?: "YYYY-MM-DD[ HH:MM]", horizon?: short|long}` -> `{ok, todo, items, open}`."""
        data = await read_json(request, cap)
        try:
            t = store.add(str(data.get("text", "")), str(data.get("horizon") or "short"), data.get("due"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"ok": True, "todo": one(t), **listing()}

    @router.patch("/todos/{todo_id}")
    async def patch_todo(todo_id: int, request: Request, device: authed) -> dict[str, Any]:
        """`{done?: bool, text?, due? (null clears), horizon?}` -> `{ok, todo, items, open}`."""
        data = await read_json(request, cap)
        done = data.get("done")
        if done is not None and not isinstance(done, bool):
            raise HTTPException(400, "done must be a boolean")
        try:
            t = store.update(
                todo_id,
                text=data.get("text"),
                horizon=data.get("horizon"),
                due=data["due"] if "due" in data else UNSET,
                status=None if done is None else ("done" if done else "open"),
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if t is None:
            raise HTTPException(404, "no such todo")
        return {"ok": True, "todo": one(t), **listing()}

    @router.delete("/todos/{todo_id}")
    async def delete_todo(todo_id: int, device: authed) -> dict[str, Any]:
        if not store.delete(todo_id):
            raise HTTPException(404, "no such todo")
        return {"ok": True, **listing()}
