"""To-do lifecycle (wave 1): migration, guards, dedupe, slipped, snooze, expiry, clean-up script."""

import importlib.util
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.todos.format import is_slipped
from personal_claude_assistant.todos.parse import parse_quick, parse_when
from personal_claude_assistant.todos.store import TodoRejected, TodoStore, dedupe_key
from personal_claude_assistant.tools.todos import add_todo, list_todos, update_todo

NOW = datetime(2026, 12, 16, 10, 0)  # a Wednesday
OLD_SCHEMA = """CREATE TABLE todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL,
    horizon TEXT NOT NULL CHECK (horizon IN ('short','long')), due TEXT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done')),
    created_at TEXT, done_at TEXT, project TEXT NULL, priority TEXT NOT NULL DEFAULT 'none',
    repeat TEXT NOT NULL DEFAULT 'none', remind_at TEXT NULL)"""


@pytest.fixture
def store(tmp_path):
    s = TodoStore(tmp_path / "state.db")
    yield s
    s.close()


def _age(store: TodoStore, todo_id: int, **cols: str) -> None:
    sets = ", ".join(f"{c}=?" for c in cols)
    store._db.execute(f"UPDATE todos SET {sets} WHERE id=?", (*cols.values(), todo_id))
    store._db.commit()


def _ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")


# --- B2 migration -----------------------------------------------------------------------------------


def test_migration_keeps_rows_and_is_idempotent(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute(OLD_SCHEMA)
    db.execute(
        "INSERT INTO todos (text, horizon, created_at) VALUES ('Call the plumber', 'short', ?)", (_ago(2),)
    )
    db.commit()
    db.close()
    for _ in range(2):  # opening twice must not fail or change anything
        s = TodoStore(path)
        t = s.get(1)
        assert t and t.text == "Call the plumber" and t.source is None and t.archived_at is None
        assert t.dedupe_key == "call the plumber" and t.updated_at == t.created_at
        s.close()
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(todos)")}
    assert {"source", "kind", "show_from", "archived_at", "dedupe_key", "updated_at"} <= cols


def test_source_and_kind_stored_and_updated_at_moves(store):
    t = store.add("Water the plants", source=" Chat ", kind="chore")
    assert (t.source, t.kind) == ("chat", "chore")
    _age(store, t.id, updated_at="2020-01-01T00:00:00+00:00")
    assert store.update(t.id, text="Water the plants daily").updated_at > "2020"  # type: ignore[union-attr]
    with pytest.raises(ValueError):
        store.add("Another thing", kind="nonsense")


# --- B1 guards --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Check the SSL error #12 on the server", "error"),
        ("Fix Traceback (most recent call last)", "error"),
        ("ValueError: bad thing", "error"),
        ("HTTP 502 from the api", "error"),
        ('File "x.py", line 3 broke', "error"),
        ("Idea: a lamp that talks", "idea"),
        ("Idee - eine Lampe", "idea"),
        ("Test step 3: tap the button", "test"),
        ("Test: kiosk tile", "test"),
        ("ab", "short"),
    ],
)
def test_guards_reject(store, text, code):
    with pytest.raises(TodoRejected) as e:
        store.add(text, source="chat")
    assert e.value.code == code
    assert store.list("all") == []


def test_guards_let_real_todos_through(store):
    for text in ("Test drive the new car", "Call the landlord", "Pay invoice Visa error-free card"):
        assert store.add(text, source="chat").id
    assert store.add("Test step 1: dev check", source="dev").id  # dev items are allowed


def test_tool_add_returns_clear_messages_and_sets_source(store):
    assert add_todo(store, {"text": "Idea: robot"}).startswith("Not added (idea)")
    assert "idea_add" in add_todo(store, {"text": "Idea: robot"})
    assert "investigate" in add_todo(store, {"text": "error #5 in service"})
    assert add_todo(store, {"text": "Buy milk"}) == "Added #1."
    assert store.get(1).source == "chat"  # type: ignore[union-attr]
    assert add_todo(store, {"text": "buy MILK!"}).startswith("Already on the list as #1")


# --- B4 dedupe --------------------------------------------------------------------------------------


def test_dedupe_key_normalises():
    assert dedupe_key("Pay rent, 01.01.2027 18:00!") == dedupe_key("pay RENT")
    assert dedupe_key("Pay rent 2027-01-01") == "pay rent"


def test_dedupe_open_30_days_and_due(store):
    a, dup = store.add_checked("Pay rent", due="2026-12-20")
    b, dup_b = store.add_checked("pay rent!", due="2026-12-20 09:00")
    assert (dup, dup_b, b.id) == (False, True, a.id)
    c, dup_c = store.add_checked("Pay rent", due="2027-01-20")  # another month: a new todo
    assert not dup_c and c.id != a.id
    store.update(a.id, status="done")
    assert not store.add_checked("Pay rent", due="2026-12-20")[1]  # done rows do not block
    old = store.add("Clean the gutters")
    _age(store, old.id, created_at=_ago(31))
    assert store.add_checked("Clean the gutters")[0].id != old.id  # older than 30 days
    arch = store.add("Sort the cellar")
    store.update(arch.id, archived=True)
    assert store.add_checked("Sort the cellar")[0].id != arch.id


def test_repeat_spawn_not_blocked_by_dedupe(store):
    t = store.add("Take out the bins", due="2026-12-10", repeat="weekly", source="app")
    store.update(t.id, status="done")
    assert store.last_spawned and store.last_spawned.source == "app"


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    yield ch, devices, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


def client(parts, **kw) -> httpx.AsyncClient:
    ch, devices, _ = parts
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_client_id_survives_restart(parts, tmp_path):
    auth = parts[2]
    body = {"text": "Book the dentist", "client_id": "td-1"}
    async with client(parts, todos=TodoStore(tmp_path / "state.db")) as c:
        first = (await c.post("/api/v1/todos", json=body, headers=auth)).json()
        assert first["todo"]["source"] == "app" and "duplicate" not in first
    # a new process: new store, new router, same files
    async with client(parts, todos=TodoStore(tmp_path / "state.db")) as c:
        again = (await c.post("/api/v1/todos", json=body, headers=auth)).json()
        assert again["duplicate"] is True and again["todo"]["id"] == first["todo"]["id"]
        assert len(again["items"]) == 1


async def test_api_same_text_without_client_id_dedupes_and_rejects(parts, tmp_path):
    auth = parts[2]
    async with client(parts, todos=TodoStore(tmp_path / "state.db")) as c:
        a = (await c.post("/api/v1/todos", json={"text": "Call mum"}, headers=auth)).json()
        b = (await c.post("/api/v1/todos/quick", json={"text": "call mum"}, headers=auth)).json()
        assert b["duplicate"] is True and b["todo"]["id"] == a["todo"]["id"]
        bad = await c.post("/api/v1/todos", json={"text": "Idea: x-ray lamp"}, headers=auth)
        assert bad.status_code == 400 and "idea_add" in bad.json()["detail"]


# --- B5 slipped / reschedule ------------------------------------------------------------------------


def test_slipped_after_three_days_bills_exempt(store):
    t3 = store.add("Water plants", due="2026-12-13")
    t4 = store.add("Sort mail", due="2026-12-12")
    bill = store.add("Pay power bill", due="2026-11-01", kind="bill")
    undated = store.add("Think about it")
    assert [is_slipped(t, NOW) for t in (t3, t4, bill, undated)] == [False, True, False, False]


async def test_api_flags_and_reschedule(parts, tmp_path):
    auth = parts[2]
    store = TodoStore(tmp_path / "state.db")
    old = (datetime.now() - timedelta(days=9)).strftime("%Y-%m-%d")
    t = store.add("Renew the passport", due=old)
    async with client(parts, todos=store) as c:
        item = (await c.get("/api/v1/todos", headers=auth)).json()["items"][0]
        assert item["slipped"] is True and item["overdue"] is True
        r = await c.post(f"/api/v1/todos/{t.id}/reschedule", json={"when": "next week"}, headers=auth)
        todo = r.json()["todo"]
        assert (
            todo["slipped"] is False
            and todo["due"] > old
            and datetime.fromisoformat(todo["due"]).weekday() == 0
        )
        r = await c.post(f"/api/v1/todos/{t.id}/reschedule", json={"when": "someday"}, headers=auth)
        assert r.json()["todo"]["due"] is None and r.json()["todo"]["kind"] == "someday"
        r = await c.post(f"/api/v1/todos/{t.id}/reschedule", json={"when": "2099-01-05"}, headers=auth)
        assert r.json()["todo"]["kind"] is None  # dated again: no longer someday
        bad = await c.post(f"/api/v1/todos/{t.id}/reschedule", json={"when": "whenever"}, headers=auth)
        assert bad.status_code == 400
        assert (
            await c.post("/api/v1/todos/99/reschedule", json={"when": "tomorrow"}, headers=auth)
        ).status_code == 404


def test_tool_reschedule(store):
    t = store.add("Renew the passport", due="2020-01-01")
    assert update_todo(store, {"id": t.id, "reschedule": "someday"}) == "Updated #1."
    got = store.get(t.id)
    assert got and got.due is None and got.kind == "someday"
    assert update_todo(store, {"id": t.id, "reschedule": "2099-02-02"}) == "Updated #1."
    assert store.get(t.id).due == "2099-02-02"  # type: ignore[union-attr]
    assert update_todo(store, {"id": t.id, "reschedule": "gibberish"}).startswith("Error")


# --- B6 snooze / show_from / parse ------------------------------------------------------------------


def test_parse_when_and_quick():
    assert parse_when("next_week", NOW) == ("2026-12-21", None)
    assert parse_when("Someday", NOW) == (None, "someday")
    assert parse_when("tomorrow", NOW) == ("2026-12-17", None)
    assert parse_when("in 3 days", NOW) == ("2026-12-19", None)
    assert parse_when("in 2 weeks", NOW) == ("2026-12-30", None)
    assert parse_when("friday", NOW) == ("2026-12-18", None)
    with pytest.raises(ValueError):
        parse_when("soonish", NOW)
    p = parse_quick("call the bank next week !high", NOW)
    assert (p["text"], p["due"], p["priority"]) == ("call the bank", "2026-12-21", "high")
    p = parse_quick("learn the cello someday", NOW)
    assert p["text"] == "learn the cello" and p["due"] is None and p["kind"] == "someday"
    assert "kind" not in parse_quick("buy milk tomorrow", NOW)


def test_snoozed_hidden_from_default_lists(store):
    a = store.add("Visible one")
    b = store.add("Snoozed one", show_from="2999-01-01")
    c = store.add("Snooze over", show_from="2000-01-01")
    assert [t.id for t in store.list("open")] == [a.id, c.id]
    assert [t.id for t in store.list("open", include_hidden=True)] == [a.id, b.id, c.id]
    assert "Snoozed one" not in list_todos(store, {"status": "all"})
    assert update_todo(store, {"id": b.id, "show_from": "soonish"}).startswith("Error")
    update_todo(store, {"id": a.id, "show_from": "next week"})
    assert a.id not in [t.id for t in store.list("open")]
    update_todo(store, {"id": a.id, "show_from": ""})  # empty text is not a snooze change
    store.update(a.id, show_from=None)
    assert a.id in [t.id for t in store.list("open")]


async def test_api_snooze_patch_and_hidden_flag(parts, tmp_path):
    auth = parts[2]
    store = TodoStore(tmp_path / "state.db")
    t = store.add("Hide me")
    async with client(parts, todos=store) as c:
        r = await c.patch(f"/api/v1/todos/{t.id}", json={"show_from": "2999-05-05"}, headers=auth)
        assert r.json()["todo"]["show_from"] == "2999-05-05" and r.json()["items"] == []
        assert len((await c.get("/api/v1/todos?hidden=true", headers=auth)).json()["items"]) == 1
        r = await c.patch(f"/api/v1/todos/{t.id}", json={"show_from": None}, headers=auth)
        assert len(r.json()["items"]) == 1
        assert (
            await c.patch(f"/api/v1/todos/{t.id}", json={"show_from": "soon"}, headers=auth)
        ).status_code == 400


# --- B9 expiry / archive ----------------------------------------------------------------------------


def test_expire_stale_archives_never_deletes(store):
    done_old = store.add("Done long ago")
    store.update(done_old.id, status="done")
    _age(store, done_old.id, done_at=_ago(8))
    done_new = store.add("Done yesterday")
    store.update(done_new.id, status="done")
    trip = store.add("Pack the charger", due="2026-12-01", source="travel_auto")
    gift = store.add("Gift for a friend", source="birthday")
    _age(store, gift.id, created_at=_ago(31))
    fresh_auto = store.add("Pay the invoice", due="2026-12-20", source="mail_auto")
    mine = store.add("Old own item", due="2026-01-01", source="chat")
    counts = store.expire_stale(NOW)
    assert counts == {"done_archived": 1, "expired": 2}
    archived = {t.id for t in store.list("archived")}
    assert archived == {done_old.id, trip.id, gift.id}
    open_ids = {t.id for t in store.list("open")} | {t.id for t in store.list(inbox=True)}
    assert {fresh_auto.id, mine.id} <= open_ids and trip.id not in open_ids
    assert store.get(done_old.id) is not None  # still in the table
    assert store.expire_stale(NOW) == {"done_archived": 0, "expired": 0}  # idempotent
    store.update(trip.id, archived=False)
    assert trip.id in {t.id for t in store.list(inbox=True)}


def test_upkeep_feature_sweep(store):
    from personal_claude_assistant.todos.feature import TodosUpkeepFeature

    f = TodosUpkeepFeature()
    assert f.sweep() == {} and f.background() == []
    f.store = store
    t = store.add("Old", source="routine", due="2020-01-01")
    assert f.sweep()["expired"] == 1 and store.get(t.id).archived_at  # type: ignore[union-attr]
    assert len(f.background()) == 1


# --- B7 clean-up script -----------------------------------------------------------------------------


def _script():
    path = Path(__file__).resolve().parent.parent / "scripts" / "todos_cleanup.py"
    spec = importlib.util.spec_from_file_location("todos_cleanup", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _legacy_rows(path: Path) -> None:
    db = sqlite3.connect(path)
    db.execute(OLD_SCHEMA)
    old = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d")
    for text, due in [
        ("Idea: smart lamp", None),
        ("Design: new tile layout", None),
        ("Test step 2: check the tile", None),
        ("Check the SSL error #7", None),
        ("Send the letter to the agency", old),
        ("Call the plumber", None),
    ]:
        db.execute(
            "INSERT INTO todos (text, horizon, due, created_at) VALUES (?, 'short', ?, ?)",
            (text, due, _ago(3)),
        )
    db.commit()
    db.close()


def _rows(path: Path):
    db = sqlite3.connect(path)
    try:
        return db.execute(
            "SELECT id, text, status, kind, archived_at IS NOT NULL FROM todos ORDER BY id"
        ).fetchall()
    finally:
        db.close()


def test_list_output_marks_slipped(store):
    store.add("Ancient chore", due="2020-01-01")
    store.add("Ancient bill", due="2020-01-01", kind="bill")
    out = list_todos(store, {"status": "all"}).splitlines()
    assert [ln.endswith("[slipped]") for ln in out] == [True, False]


def test_cleanup_dry_run_changes_nothing(tmp_path, capsys):
    mod = _script()
    db = tmp_path / "state.db"
    _legacy_rows(db)
    TodoStore(db).close()  # migrate first so the before-snapshot has all columns
    before = _rows(db)
    assert mod.main(["--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "IDEA" in out and "dry run" in out and "3 to archive, 2 for you" in out
    assert _rows(db) == before
    report = json.loads((tmp_path / "state.db.todos-report.json").read_text())
    assert sorted(r["reason"] for r in report["needs_you"]) == ["ERR", "SLIP"]
    assert not list(tmp_path.glob("*.bak-*"))


def test_cleanup_apply_then_undo_restores_rows(tmp_path, capsys):
    mod = _script()
    db = tmp_path / "state.db"
    _legacy_rows(db)
    TodoStore(db).close()
    before = _rows(db)
    assert mod.main(["--db", str(db), "--apply"]) == 0
    capsys.readouterr()
    after = _rows(db)
    assert [r[3:] for r in after] == [("idea", 1), ("note", 1), ("test", 1), (None, 0), (None, 0), (None, 0)]
    assert len(after) == len(before)  # nothing deleted
    assert len(list(tmp_path.glob("state.db.bak-*"))) == 1
    log = next(tmp_path.glob("state.db.cleanup-*.json"))
    assert mod.main(["--db", str(db), "--undo", str(log)]) == 0
    assert _rows(db) == before


def test_cleanup_loose_rules_for_existing_rows():
    from datetime import datetime
    from types import SimpleNamespace

    mod = _script()
    now = datetime(2026, 12, 16, 12, 0)

    def cls(text, project=None):
        t = SimpleNamespace(text=text, project=project, due=None, status="open", done_at=None, kind=None)
        return mod.classify(t, now)[0]

    assert cls("Idea (gimmick): show the stars tonight") == "IDEA"
    assert cls("Ideen für die Gestaltung der Hauptseite") == "IDEA"
    assert cls("Idea: offline support") == "IDEA"
    assert cls("Test photo of letter") == "TEST" and cls("Test PDF intake") == "TEST"
    assert cls("Fix workout log: wrong unit", project="Jarvis") == "DEV"
    assert cls("Fix workout log: wrong unit", project="jarvis ") == "DEV"
    assert cls("Pay the phone bill") == "KEEP" and cls("Start reading the thesis") == "KEEP"
    assert cls("Ideal gift for Anna") == "KEEP"  # not an idea note
