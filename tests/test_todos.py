from datetime import datetime
from pathlib import Path

import pytest
from test_core import FakeAgent, FakeChannel, msg

from personal_claude_assistant.core.router import Router
from personal_claude_assistant.todos.format import format_compact, format_overview
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.tools.todos import add_todo, create_todo_server, list_todos, update_todo


@pytest.fixture
def store(tmp_path: Path):
    s = TodoStore(tmp_path / "state.db")
    yield s
    s.close()


def test_add_list_ordering(store):
    a = store.add("no date")
    b = store.add("late", due="2026-12-20")
    c = store.add("early", "long", "2026-12-10 09:00")
    assert [t.id for t in store.list()] == [c.id, b.id, a.id]
    assert [t.id for t in store.list(horizon="long")] == [c.id]
    assert store.list(status=None) and store.list("done") == []


@pytest.mark.parametrize("bad", ["12.12.2026", "2026-13-01", "2026-1-5", "2026-12-12 25:00", "x"])
def test_due_validation(store, bad):
    with pytest.raises(ValueError):
        store.add("x", due=bad)
    with pytest.raises(ValueError):
        store.add("x", horizon="mid")


def test_update_done_reopen_clear_delete(store):
    t = store.add("x", due="2026-12-12")
    u = store.update(t.id, status="done")
    assert u and u.status == "done" and u.done_at
    assert store.list() == [] and len(store.list("done")) == 1
    u = store.update(t.id, status="open", text="y", due="")
    assert u and u.done_at is None and u.due is None and u.text == "y"
    u = store.update(t.id, horizon="long")
    assert u and u.horizon == "long" and u.due is None
    assert store.update(99, text="z") is None
    assert store.delete(t.id) and not store.delete(t.id)


def test_format_compact(store):
    t = store.add("call", "long", "2026-12-11 14:00")
    assert format_compact([t]) == f"#{t.id} call [long] (due Fri 11.12. 14:00)"
    assert format_compact([]) == "No todos."


def test_format_overview_groups(store):
    now = datetime(2026, 12, 9, 12, 0)
    store.add("o", due="2026-12-08")
    store.add("o2", due="2026-12-09 08:00")
    store.add("t", due="2026-12-09 18:00")
    store.add("n", due="2026-12-16")
    store.add("l", due="2026-12-17")
    store.add("s")
    store.add("g", "long")
    out = format_overview(store.list(), now)
    heads = [ln for ln in out.splitlines() if ln.startswith("**")]
    assert heads == [
        "**Overdue**",
        "**Today**",
        "**Next 7 days**",
        "**Later**",
        "**No date — short-term**",
        "**No date — long-term**",
    ]
    assert out.index("o2") < out.index("**Today**") < out.index("#3 t")
    assert format_overview([], now) == "No open todos."
    only = format_overview([store.add("z")], now)
    assert only.startswith("**No date — short-term**") and "Overdue" not in only


def test_listing_shows_only_the_latest_done_todos(store):
    from personal_claude_assistant.tools.todos import DONE_SHOWN

    for i in range(DONE_SHOWN + 5):
        store.update(store.add(f"old {i}").id, status="done")
    still_open = store.add("still open")
    for status in ("done", "all"):
        lines = list_todos(store, {"status": status}).splitlines()
        assert lines[-1] == "[5 older done todos not shown]"
        ids = {int(line.split()[0][1:]) for line in lines[:-1]}
        assert ids - {still_open.id} == set(range(6, DONE_SHOWN + 6))  # the latest, not the first
        assert (still_open.id in ids) == (status == "all")
    store.add("x", "long")
    assert "not shown" not in list_todos(store, {"horizon": "long"})
    assert list_todos(store, {"status": "done", "project": "none"}) == "No todos."


def test_tool_functions(store):
    assert add_todo(store, {"text": "a", "due": "2026-12-12"}) == "Added #1."
    assert add_todo(store, {"text": "b", "due": "bad"}).startswith("Error")
    assert "#1 a" in list_todos(store, {})
    assert update_todo(store, {"id": 1, "status": "done"}) == "Updated #1."
    assert list_todos(store, {}) == "No todos."
    assert add_todo(store, {"text": "c"}) == "Added #2."
    assert list_todos(store, {"status": "all"}) == "#1 a (due Sat 12.12.) [done]\n#2 c"  # told apart
    assert update_todo(store, {"id": 2, "status": "deleted"}) == "Deleted #2."
    assert update_todo(store, {"id": 1, "due": "2026-12-13"}) == "Updated #1."
    assert update_todo(store, {"id": 1, "due": ""}) == "Updated #1."
    assert store.get(1).due is None
    assert update_todo(store, {"id": 5, "text": "x"}).startswith("Error")
    assert update_todo(store, {"id": 1, "status": "deleted"}) == "Deleted #1."
    assert update_todo(store, {"id": "q"}).startswith("Error")


def test_server_names(store):
    _, names = create_todo_server(store)
    assert names == ["mcp__todos__add_todo", "mcp__todos__list_todos", "mcp__todos__update_todo"]


async def test_router_todos_and_done(store):
    ch, agent = FakeChannel(), FakeAgent()
    router = Router(agent, {"fake": ch}, {"fake": {"1"}}, todo_store=store)
    await router.handle(msg("/todos"))
    store.add("pay rent")
    await router.handle(msg("/todos"))
    await router.handle(msg("/done 1"))
    await router.handle(msg("/done 1x"))
    await router.handle(msg("/done 9"))
    texts = [m.text for m in ch.sent]
    assert texts[0] == "No open todos."
    assert "pay rent" in ch.actions[0][0]  # the focus card (with a Done button)
    assert texts[1:] == ["Done: pay rent", "Usage: /done <id>", "No such todo."]
    assert agent.prompts == []


async def test_router_without_store_forwards_todos():
    ch, agent = FakeChannel(), FakeAgent()
    router = Router(agent, {"fake": ch}, {"fake": {"1"}})
    await router.handle(msg("/todos"))
    assert agent.prompts
