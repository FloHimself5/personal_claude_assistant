"""Developer inbox: admin-only gating, JSONL store, lock/0600, masking, status, tools, API, dev script."""

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Request

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.core.interfaces import IncomingMessage, is_admin_only
from personal_claude_assistant.devbridge.commands import dev_command
from personal_claude_assistant.devbridge.feature import DevbridgeFeature
from personal_claude_assistant.devbridge.store import FILE_NAME, DevInbox, status_text
from personal_claude_assistant.devbridge.tools import create_devbridge_server
from personal_claude_assistant.util import filelock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "dev_inbox.py"
FAKE_TOKEN = "sk-ant-api03-" + "A1b2C3d4" * 4


def load_script():
    spec = importlib.util.spec_from_file_location("dev_inbox_script", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def msg(text="", channel="discord"):
    return IncomingMessage(channel=channel, chat_id="c", user_id="u", text=text)


def feature(tmp_path, role="admin"):
    feat = DevbridgeFeature()
    ctx = SimpleNamespace(
        settings=SimpleNamespace(
            agent=SimpleNamespace(workspace=tmp_path / "ws"), instance=SimpleNamespace(role=role)
        )
    )
    return feat, feat.build(ctx, None)


def test_user_instance_exposes_nothing(tmp_path):
    feat, built = feature(tmp_path, role="user")
    assert built is None
    assert feat.mcp_servers() == {} and feat.commands() == {}
    router = APIRouter(prefix="/api/v1")
    feat.api_routes(router, ApiDeps(auth=lambda: None))
    assert not router.routes
    assert not (tmp_path / "ws").exists()


def test_admin_instance_exposes_tools_commands_routes(tmp_path):
    feat, built = feature(tmp_path)
    assert built is not None
    assert "devbridge" in feat.mcp_servers()
    assert is_admin_only(feat.commands()["dev"])
    router = APIRouter(prefix="/api/v1")
    feat.api_routes(router, ApiDeps(auth=lambda: None))
    assert {r.path for r in router.routes} == {"/api/v1/dev/inbox"}


def test_write_read_permissions_and_masking(tmp_path):
    box = DevInbox.in_workspace(tmp_path / "ws")
    e = box.add("hint", f"my key is {FAKE_TOKEN} ok", "high")
    assert FAKE_TOKEN not in e["text"] and FAKE_TOKEN not in box.path.read_text()
    assert stat.S_IMODE(os.stat(box.path).st_mode) == 0o600
    assert box.path.name == FILE_NAME
    assert box.entries()[0]["status"] == "new" and e["priority"] == "high"
    assert len(box.add("task", "x" * 5000)["text"]) == 1500
    with pytest.raises(ValueError):
        box.add("bogus", "x")
    with pytest.raises(ValueError):
        box.add("hint", "   ")
    with pytest.raises(ValueError):
        box.add("hint", "x", "urgent")


def test_lock_is_taken_and_busy_times_out(tmp_path, monkeypatch):
    box = DevInbox.in_workspace(tmp_path)
    box.add("hint", "first")
    fd = os.open(box.path, os.O_RDWR)
    try:
        assert filelock.try_lock(fd)
        monkeypatch.setattr("personal_claude_assistant.devbridge.store.time.sleep", lambda s: None)
        ticks = iter(range(0, 1000, 2))
        monkeypatch.setattr("personal_claude_assistant.devbridge.store.time.monotonic", lambda: next(ticks))
        with pytest.raises(TimeoutError):
            box.add("hint", "blocked")
    finally:
        filelock.unlock(fd)
        os.close(fd)
    box.add("hint", "after")
    assert len(box.entries()) == 2


def test_status_transitions_append_only(tmp_path):
    box = DevInbox.in_workspace(tmp_path)
    e = box.add("task", "do it")
    box.set_status(e["id"], "seen")
    box.set_status(e["id"], "done", "shipped")
    assert len(box.path.read_text().splitlines()) == 3
    [only] = box.entries()
    assert only["status"] == "done" and only["answer"] == "shipped" and only["text"] == "do it"
    assert box.open_entries() == []
    with pytest.raises(ValueError):
        box.set_status(e["id"], "nope")
    with pytest.raises(KeyError):
        box.set_status("missing", "done")


async def test_commands_and_tools(tmp_path):
    box = DevInbox.in_workspace(tmp_path)
    cmd = dev_command(box, tmp_path)
    assert "Usage" in await cmd(msg(), "")
    await cmd(msg(), "the lamp card is slow")
    await cmd(msg(), "task add dark mode")
    kinds = [e["kind"] for e in box.entries()]
    assert kinds == ["hint", "task"]
    out = await cmd(msg(), "status")
    assert "Open dev inbox entries: 2" in out and "dark mode" in out
    server, names = create_devbridge_server(box, tmp_path)
    assert names == ["mcp__devbridge__dev_note", "mcp__devbridge__dev_status"]
    assert server["name"] == "devbridge"


def test_dev_status_truncates(tmp_path):
    box = DevInbox.in_workspace(tmp_path)
    for i in range(20):
        box.add("hint", f"note {i}")
    plans = tmp_path / "plans"
    plans.mkdir()
    (plans / "helpers.md").write_text("\n".join(f"line {i} " + "y" * 400 for i in range(100)))
    out = status_text(box, tmp_path)
    assert "Open dev inbox entries: 20 (latest 15 shown)" in out
    assert "note 19" in out and "note 0 " not in out
    assert "line 19" in out and "line 20" not in out
    assert max(len(ln) for ln in out.splitlines()) < 400
    assert "Helper board" not in status_text(box, tmp_path / "nowhere")


async def test_api_admin_only(tmp_path):
    feat, _ = feature(tmp_path)
    devices = DeviceStore(tmp_path / "d.db")
    code, _ = devices.new_code("u")
    token, _ = devices.redeem(code, "phone")

    async def auth(request: Request):
        dev = devices.authenticate(request.headers.get("Authorization", "")[7:])
        if dev is None:
            raise HTTPException(401)
        return dev

    router = APIRouter(prefix="/api/v1")
    feat.api_routes(router, ApiDeps(auth=auth))
    app = FastAPI()
    app.include_router(router)
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/dev/inbox")).status_code == 401
        r = await c.post("/api/v1/dev/inbox", json={"text": "from phone", "kind": "task"}, headers=h)
        assert r.status_code == 200 and r.json()["entry"]["by"] == "app"
        assert (await c.post("/api/v1/dev/inbox", json={"text": " "}, headers=h)).status_code == 400
        assert (
            await c.post("/api/v1/dev/inbox", json={"text": "x", "kind": "zzz"}, headers=h)
        ).status_code == 400
        got = (await c.get("/api/v1/dev/inbox?status=open", headers=h)).json()
        assert got["count"] == 1 and got["entries"][0]["text"] == "from phone"
    # a user instance has no routes at all
    ufeat, _ = feature(tmp_path / "u", role="user")
    urouter = APIRouter(prefix="/api/v1")
    ufeat.api_routes(urouter, ApiDeps(auth=auth))
    uapp = FastAPI()
    uapp.include_router(urouter)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=uapp), base_url="http://t") as c:
        assert (await c.get("/api/v1/dev/inbox", headers=h)).status_code == 404


def run_script(file, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(file), *args], capture_output=True, text=True, timeout=30
    )


def test_script_list_ack_status_add(tmp_path):
    f = tmp_path / "x" / "dev-inbox.jsonl"
    assert "Nothing there" in run_script(f, "list").stdout
    r = run_script(f, "add", "--kind", "question", "which", "port?")
    assert r.returncode == 0
    box = DevInbox(f)
    [e] = box.entries()
    assert e["by"] == "dev" and e["kind"] == "question" and e["text"] == "which port?"
    assert e["id"] in run_script(f, "list", "--new").stdout
    assert run_script(f, "ack", e["id"]).returncode == 0
    assert box.get(e["id"])["status"] == "seen"
    assert run_script(f, "list", "--new").stdout.strip() == "Nothing there."
    assert run_script(f, "status", e["id"], "done", "--answer", "port 1").returncode == 0
    assert box.get(e["id"])["answer"] == "port 1"
    assert "answer: port 1" in run_script(f, "show", e["id"]).stdout
    assert run_script(f, "show", "nope").returncode == 1
    assert run_script(f, "status", e["id"], "bogus").returncode != 0


def test_script_discovery(tmp_path, monkeypatch):
    mod = load_script()
    monkeypatch.setenv("JARVIS_DEV_INBOX", str(tmp_path / "env.jsonl"))
    assert mod.discover() == tmp_path / "env.jsonl"
    assert mod.discover(str(tmp_path / "f.jsonl")) == tmp_path / "f.jsonl"
    monkeypatch.delenv("JARVIS_DEV_INBOX")
    root = tmp_path / "root"
    root.mkdir()
    (root / "instances.yaml").write_text(
        "admin: boss\ninstances:\n  - {name: other, port: 8788}\n  - {name: boss, port: 8787}\n"
    )
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    assert mod.discover() == root / "instances" / "boss" / "workspace" / "dev-inbox.jsonl"


def test_watch_one_line_per_new_entry(tmp_path, capsys):
    mod = load_script()
    box = DevInbox(tmp_path / "w.jsonl")
    old = box.add("hint", "old one")
    started = []

    def fake_sleep(_):
        started.append(1)
        if len(started) == 1:
            box.add("task", "new\nline", "high")
            box.set_status(old["id"], "seen")  # a status change is not a new entry
        elif len(started) == 2:
            box.add("question", "another")

    import time as real_time

    orig = real_time.sleep
    real_time.sleep = fake_sleep
    try:
        mod.watch(box, interval=0, max_polls=4)
    finally:
        real_time.sleep = orig
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("[dev-inbox] ") and lines[0].endswith(" task high: new line")
    assert " question normal: another" in lines[1]
    assert "old one" not in "".join(lines)
