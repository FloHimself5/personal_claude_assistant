"""``/api/v1/todos`` for the companion app (mounted by ``app_api.api.app_api_router``, same auth).
No `from __future__ import annotations`: FastAPI reads the (runtime) ``authed`` annotation."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..app_api.dedupe import ClientIds
from .format import group_todos
from .parse import parse_quick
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
        "project": t.project,
        "priority": t.priority,
        "repeat": t.repeat,
        "remind_at": t.remind_at,
    }


def todo_dicts(rows: list[Todo]) -> list[dict[str, Any]]:
    flags = _flags(rows)
    return [todo_json(t, flags) for t in rows]


TEXT_FIELDS = ("text", "horizon", "due", "project", "priority", "repeat", "remind_at")


def _texts(data: dict[str, Any]) -> None:
    """The store expects text (or null) in these fields; a list or number from a client is a 400."""
    for key in TEXT_FIELDS:
        if data.get(key) is not None and not isinstance(data[key], str):
            raise HTTPException(400, f"{key} must be text")


def add_todo_routes(router: APIRouter, store: TodoStore, authed: Any, read_json: ReadJson, cap: int) -> None:
    seen = ClientIds(getattr(store, "_db", None))
    added: dict[str, int] = {}

    def replay(cid: Any) -> dict[str, Any] | None:
        """A repeated `client_id` (an offline add the phone re-sent) returns the first result."""
        if seen.first_time("todo", cid):
            return None
        old = store.get(added[cid]) if isinstance(cid, str) and cid in added else None
        return {"ok": True, "duplicate": True, "todo": one(old) if old else None, **listing()}

    def remember(cid: Any, t: Todo) -> None:
        if isinstance(cid, str) and cid.strip():
            added[cid] = t.id

    def listing(status: str | None = "open", project: str | None = None) -> dict[str, Any]:
        return {"items": todo_dicts(store.list(status, project=project)), "open": len(store.list("open"))}

    def one(t: Todo) -> dict[str, Any]:
        return todo_json(t, _flags([t]))

    def result(t: Todo) -> dict[str, Any]:
        nxt = store.last_spawned
        return {"ok": True, "todo": one(t), "next": one(nxt) if nxt else None, **listing()}

    @router.get("/todos")
    async def get_todos(device: authed, status: str = "open", project: str | None = None) -> dict[str, Any]:
        """`{items: [todo], open}`; `status` open, done or all; `project` filters by name (any case)."""
        if status not in ("open", "done", "all"):
            raise HTTPException(400, "status must be open, done or all")
        return listing(None if status == "all" else status, project)

    @router.get("/todos/projects")
    async def get_projects(device: authed) -> dict[str, Any]:
        """`{projects: [{name, open}], none_open}`: projects with open todos."""
        projects = store.projects()
        return {"projects": projects, "none_open": len(store.list("open")) - sum(p["open"] for p in projects)}

    @router.post("/todos/quick")
    async def post_quick(request: Request, device: authed) -> dict[str, Any]:
        """`{text: "buy milk tomorrow 18:00 !high every week #errands"}` -> `{ok, todo, items, open}`."""
        data = await read_json(request, cap)
        if (dup := replay(data.get("client_id"))) is not None:
            return dup
        try:
            p = parse_quick(str(data.get("text", "")), datetime.now())
            t = store.add(
                p["text"], "short", p["due"], p["project"], p["priority"], p["repeat"], p["remind_at"]
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        remember(data.get("client_id"), t)
        return {"ok": True, "todo": one(t), **listing()}

    @router.post("/todos")
    async def post_todo(request: Request, device: authed) -> dict[str, Any]:
        """`{text, due?, horizon?, project?, priority?, repeat?, remind_at?}` -> `{ok, todo, items, open}`."""
        data = await read_json(request, cap)
        if (dup := replay(data.get("client_id"))) is not None:
            return dup
        _texts(data)
        try:
            t = store.add(
                str(data.get("text") or ""),
                str(data.get("horizon") or "short"),
                data.get("due"),
                data.get("project"),
                data.get("priority"),
                data.get("repeat"),
                data.get("remind_at"),
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        remember(data.get("client_id"), t)
        return {"ok": True, "todo": one(t), **listing()}

    @router.patch("/todos/{todo_id}")
    async def patch_todo(todo_id: int, request: Request, device: authed) -> dict[str, Any]:
        """`{done?, text?, due?, horizon?, project?, priority?, repeat?, remind_at?}` (null clears
        due, project, remind_at) -> `{ok, todo, next, items, open}`; `next`: the repeat occurrence."""
        data = await read_json(request, cap)
        done = data.get("done")
        if done is not None and not isinstance(done, bool):
            raise HTTPException(400, "done must be a boolean")
        _texts(data)
        try:
            t = store.update(
                todo_id,
                text=data.get("text"),
                horizon=data.get("horizon"),
                due=data["due"] if "due" in data else UNSET,
                status=None if done is None else ("done" if done else "open"),
                project=data["project"] if "project" in data else UNSET,
                priority=data.get("priority"),
                repeat=data.get("repeat"),
                remind_at=data["remind_at"] if "remind_at" in data else UNSET,
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if t is None:
            raise HTTPException(404, "no such todo")
        return result(t)

    @router.delete("/todos/{todo_id}")
    async def delete_todo(todo_id: int, device: authed) -> dict[str, Any]:
        if not store.delete(todo_id):
            raise HTTPException(404, "no such todo")
        return {"ok": True, **listing()}
