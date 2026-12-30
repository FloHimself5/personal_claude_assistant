"""``/api/v1/todos`` for the companion app (mounted by ``app_api.api.app_api_router``, same auth).
No `from __future__ import annotations`: FastAPI reads the (runtime) ``authed`` annotation."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..util.clock import written_at
from .format import group_todos, is_slipped
from .kiosk_view import kiosk_todos
from .parse import parse_quick, parse_when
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
        "source": t.source,
        "kind": t.kind,
        "show_from": t.show_from,
        "archived": t.archived_at is not None,
        "slipped": is_slipped(t, datetime.now()),
    }


def todo_dicts(rows: list[Todo]) -> list[dict[str, Any]]:
    flags = _flags(rows)
    return [todo_json(t, flags) for t in rows]


TEXT_FIELDS = ("text", "horizon", "due", "project", "priority", "repeat", "remind_at", "show_from", "kind")
APP_SOURCES = ("app", "kiosk")


def _source(data: dict[str, Any]) -> str:
    """`app` unless the client names itself `kiosk` (any other value is ignored)."""
    return data["source"] if data.get("source") in APP_SOURCES else "app"


def _texts(data: dict[str, Any]) -> None:
    """The store expects text (or null) in these fields; a list or number from a client is a 400."""
    for key in TEXT_FIELDS:
        if data.get(key) is not None and not isinstance(data[key], str):
            raise HTTPException(400, f"{key} must be text")


def add_todo_routes(
    router: APIRouter,
    store: TodoStore,
    authed: Any,
    read_json: ReadJson,
    cap: int,
    wall: Callable[[], dict[str, Any]] | None = None,
) -> None:
    """`wall`: what a kiosk gets on the household's instance (`wall.WallReader.view`, everybody's to-dos)."""

    def replay(cid: Any) -> dict[str, Any] | None:
        """A repeated `client_id` (an offline add the phone re-sent) returns the first result; the id is kept
        in the database, so it survives a restart."""
        if not isinstance(cid, str) or not cid.strip():
            return None
        known = store.client_todo(cid)
        if known is None:
            return None
        old = store.get(known)
        return {"ok": True, "duplicate": True, "todo": one(old) if old else None, **listing()}

    def remember(cid: Any, t: Todo, dup: bool) -> None:
        if isinstance(cid, str) and cid.strip():
            store.remember_client(cid, t.id, created=not dup)

    def listing(
        status: str | None = "open", project: str | None = None, hidden: bool = False
    ) -> dict[str, Any]:
        rows = store.list(status, project=project, include_hidden=hidden)
        return {
            "items": todo_dicts(rows),
            "open": len(store.list("open")),
            "inbox": len(store.list(inbox=True)),
        }

    def one(t: Todo) -> dict[str, Any]:
        return todo_json(t, _flags([t]))

    def result(t: Todo) -> dict[str, Any]:
        nxt = store.last_spawned
        return {"ok": True, "todo": one(t), "next": one(nxt) if nxt else None, **listing()}

    @router.get("/todos")
    async def get_todos(
        device: authed,
        status: str = "open",
        project: str | None = None,
        hidden: bool = False,
        inbox: bool = False,
    ) -> dict[str, Any]:
        """`{items: [todo], open, inbox}`; `status` open, done, archived or all; `project` filters by name;
        snoozed items (`show_from` in the future) are left out unless `hidden=true`; `inbox=true` lists the
        automation items waiting to be accepted instead. A kiosk device gets the household-safe selection
        (`kiosk_view.kiosk_todos`: due today / overdue, max 7, plus `today`, `slipped`, `slipped_items`)."""
        if getattr(device, "is_kiosk", False):
            if wall is not None:
                return wall()
            return kiosk_todos(store.list("open"), datetime.now())
        if inbox:
            return {**listing(), "items": todo_dicts(store.list(inbox=True))}
        if status not in ("open", "done", "all", "archived"):
            raise HTTPException(400, "status must be open, done, archived or all")
        return listing(None if status == "all" else status, project, hidden)

    @router.get("/todos/projects")
    async def get_projects(device: authed) -> dict[str, Any]:
        """`{projects: [{name, open}], none_open}`: projects with open todos."""
        projects = store.projects()
        return {"projects": projects, "none_open": len(store.list("open")) - sum(p["open"] for p in projects)}

    @router.post("/todos/quick")
    async def post_quick(request: Request, device: authed) -> dict[str, Any]:
        """`{text: "buy milk tomorrow 18:00 !high every week #errands", at?}` -> `{ok, todo, items, open}`;
        `at` = epoch seconds when it was typed (offline), "tomorrow" counts from then."""
        data = await read_json(request, cap)
        if (dup := replay(data.get("client_id"))) is not None:
            return dup
        try:
            p = parse_quick(str(data.get("text", "")), written_at(data.get("at"), datetime.now()))
            t, dup = store.add_checked(
                p["text"],
                "short",
                p["due"],
                p["project"],
                p["priority"],
                p["repeat"],
                p["remind_at"],
                _source(data),
                p.get("kind"),
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        remember(data.get("client_id"), t, dup)
        return {"ok": True, **({"duplicate": True} if dup else {}), "todo": one(t), **listing()}

    @router.post("/todos")
    async def post_todo(request: Request, device: authed) -> dict[str, Any]:
        """`{text, due?, horizon?, project?, priority?, repeat?, remind_at?}` -> `{ok, todo, items, open}`."""
        data = await read_json(request, cap)
        if (dup := replay(data.get("client_id"))) is not None:
            return dup
        _texts(data)
        try:
            t, dup = store.add_checked(
                str(data.get("text") or ""),
                str(data.get("horizon") or "short"),
                data.get("due"),
                data.get("project"),
                data.get("priority"),
                data.get("repeat"),
                data.get("remind_at"),
                _source(data),
                data.get("kind"),
                data.get("show_from"),
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        remember(data.get("client_id"), t, dup)
        return {"ok": True, **({"duplicate": True} if dup else {}), "todo": one(t), **listing()}

    @router.patch("/todos/{todo_id}")
    async def patch_todo(todo_id: int, request: Request, device: authed) -> dict[str, Any]:
        """`{done?, text?, due?, horizon?, project?, priority?, repeat?, remind_at?, show_from?, kind?,
        archived?}` (null clears due, project, remind_at, show_from, kind) -> `{ok, todo, next, items, open}`;
        `next`: the repeat occurrence."""
        data = await read_json(request, cap)
        done = data.get("done")
        if done is not None and not isinstance(done, bool):
            raise HTTPException(400, "done must be a boolean")
        _texts(data)
        archived = data.get("archived")
        if archived is not None and not isinstance(archived, bool):
            raise HTTPException(400, "archived must be a boolean")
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
                kind=data["kind"] if "kind" in data else UNSET,
                show_from=data["show_from"] if "show_from" in data else UNSET,
                archived=archived,
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if t is None:
            raise HTTPException(404, "no such todo")
        return result(t)

    @router.post("/todos/{todo_id}/reschedule")
    async def reschedule_todo(todo_id: int, request: Request, device: authed) -> dict[str, Any]:
        """`{when}`: tomorrow, next week, someday, a weekday, `in 3 days` or `YYYY-MM-DD[ HH:MM]` (also
        `{due}` as a date string). Moves `due`, clears a snooze; `someday` clears the date."""
        data = await read_json(request, cap)
        when = data.get("when", data.get("due"))
        if not isinstance(when, str) or not when.strip():
            raise HTTPException(400, "when must be text")
        try:
            due, kind = parse_when(when, datetime.now())
            t = store.reschedule(todo_id, due, kind)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        if t is None:
            raise HTTPException(404, "no such todo")
        return result(t)

    @router.post("/todos/{todo_id}/accept")
    async def accept_todo(todo_id: int, device: authed) -> dict[str, Any]:
        """Take an Inbox item (an automation's to-do) onto the list."""
        t = store.accept(todo_id)
        if t is None:
            raise HTTPException(404, "no such todo")
        return result(t)

    @router.post("/todos/{todo_id}/drop")
    async def drop_todo(todo_id: int, device: authed) -> dict[str, Any]:
        """Archive an Inbox item (never a hard delete)."""
        t = store.drop(todo_id)
        if t is None:
            raise HTTPException(404, "no such todo")
        return result(t)

    @router.delete("/todos/by-client/{client_id}")
    async def cancel_todo(client_id: str, device: authed) -> dict[str, Any]:
        """Takes back an add whose answer the phone never saw: removes the to-do that add created (not one
        that was there before) and ignores the add should it still arrive."""
        store.cancel_client(client_id)
        return {"ok": True, **listing()}

    @router.delete("/todos/{todo_id}")
    async def delete_todo(todo_id: int, device: authed) -> dict[str, Any]:
        if not store.delete(todo_id):
            raise HTTPException(404, "no such todo")
        return {"ok": True, **listing()}
