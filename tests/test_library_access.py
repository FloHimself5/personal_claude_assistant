"""Easy library access: Finder symlink, dashboard Files page, /files command (fakes only)."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personal_claude_assistant.channels.discord_commands import build_commands
from personal_claude_assistant.config import Settings
from personal_claude_assistant.core.interfaces import IncomingMessage, OutgoingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.library.commands import file_line, files_command, parse_args
from personal_claude_assistant.library.finder import ensure_finder_link
from personal_claude_assistant.library.store import LibraryError, LibraryStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore

TOKEN = "tok-files"
HX = {"HX-Request": "true"}


class Clock:
    t = 1_765_000_000.0

    def __call__(self) -> float:
        Clock.t += 60
        return Clock.t


def add(store: LibraryStore, src_dir: Path, name: str, body: bytes, title: str, cat: str, tags=None):
    p = src_dir / name
    p.write_bytes(body)
    return store.save(p, title, cat, tags)[0]


@pytest.fixture
def lib(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    store = LibraryStore(tmp_path / "state.db", tmp_path / "library", clock=Clock())
    add(store, src, "a.pdf", b"%PDF-1.4 tax", "Tax return 2025", "receipts", ["tax"])
    add(store, src, "b.md", b"# Notes\n\n<script>alert(1)</script> **bold**", "Thesis notes", "thesis")
    add(store, src, "c.png", b"\x89PNG\r\n\x1a\nxx", "Photo <b>x</b>", "photos")
    add(store, src, "d.docx", b"PK docx", "Rental contract", "contracts", ["flat"])
    return store


# ---- Finder link ------------------------------------------------------------------------------


def test_finder_link_rules(tmp_path, caplog):
    root = tmp_path / "library"
    link = tmp_path / "home" / "Jarvis Library"
    assert ensure_finder_link(link, root) and link.is_symlink() and link.resolve() == root.resolve()
    assert ensure_finder_link(link, root)  # already right: kept
    link.unlink()
    os.symlink(tmp_path / "gone", link)  # dangling: replaced
    assert ensure_finder_link(link, root) and link.resolve() == root.resolve()
    other = tmp_path / "other"
    other.mkdir()
    link.unlink()
    os.symlink(other, link)  # points elsewhere: left alone
    with caplog.at_level(logging.WARNING):
        assert not ensure_finder_link(link, root)
    assert link.resolve() == other.resolve() and "somewhere else" in caplog.text
    real = tmp_path / "real"
    real.mkdir()
    (real / "keep.txt").write_text("x")
    assert not ensure_finder_link(real, root)
    assert real.is_dir() and not real.is_symlink() and (real / "keep.txt").exists()


# ---- dashboard --------------------------------------------------------------------------------


@pytest.fixture
def dash(tmp_path, lib):
    db = tmp_path / "dash.db"
    opened: list[tuple[str, bool]] = []

    async def open_file(ref: str, reveal: bool) -> str:
        opened.append((ref, reveal))
        return "Opened <x>.pdf on the Mac."

    ctx = DashboardContext(
        settings=Settings(data_dir=tmp_path),
        usage_store=UsageStore(db),
        job_store=JobStore(db),
        registry={},
        todo_store=TodoStore(db),
        session_store=SessionStore(db),
        health=LogBuffer(),
        token=TOKEN,
        started_at=datetime.now().astimezone(),
        library=lib,
        open_file=open_file,
    )
    with TestClient(create_app(ctx)) as c:
        yield c, ctx, opened


def login(c):
    c.get("/login", params={"token": TOKEN}, follow_redirects=False)


def test_files_need_auth(dash):
    c, _, opened = dash
    for url in ("/files", "/files/list", "/files/1/download", "/files/1/view"):
        assert c.get(url).status_code == 401
    assert c.post("/files/1/open", headers=HX).status_code == 401
    login(c)
    assert c.post("/files/1/open").status_code == 403  # no HX-Request header: not a dashboard action
    assert c.get("/files/1/open", headers=HX).status_code == 405
    assert opened == []


def test_files_list_search_filter_escaping(dash):
    c, _, _ = dash
    login(c)
    page = c.get("/files").text
    assert 'href="/files"' in c.get("/").text  # nav link
    assert page.index("Rental contract") < page.index("Tax return 2025")  # newest first
    assert "Photo &lt;b&gt;x&lt;/b&gt;" in page and "<b>x</b>" not in page
    assert 'hx-get="/files/list"' in page and "Open on Mac" in page
    assert "/files/4/download" in page and "/files/4/view" not in page  # docx: download only
    frag = c.get("/files/list", params={"q": "tax"}).text
    assert "Tax return 2025" in frag and "Thesis" not in frag
    frag = c.get("/files/list", params={"category": "thesis"}).text
    assert "Thesis notes" in frag and "Tax return" not in frag
    assert "No matching files." in c.get("/files/list", params={"q": "nothing-here"}).text
    assert "Tax return" in c.get("/files/list", params={"category": "../../etc"}).text  # unknown: ignored


def test_download_and_containment(dash, lib, tmp_path):
    c, _, _ = dash
    login(c)
    r = c.get("/files/1/download")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 tax"
    assert (
        r.headers["content-disposition"].startswith("attachment")
        and "a.pdf" in r.headers["content-disposition"]
    )
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/files/99/download").status_code == 404
    outside = tmp_path / "secret.txt"
    outside.write_text("nope")
    lib._db.execute("UPDATE library SET path = ? WHERE id = 4", ("../secret.txt",))
    lib._db.commit()
    assert c.get("/files/4/download").status_code == 404
    os.symlink(outside, lib.root / "contracts" / "link.txt")  # symlink escaping the root
    lib._db.execute("UPDATE library SET path = ? WHERE id = 4", ("contracts/link.txt",))
    lib._db.commit()
    assert c.get("/files/4/download").status_code == 404
    lib.delete(1)
    assert c.get("/files/1/download").status_code == 404  # trashed


def test_inline_views(dash):
    c, _, _ = dash
    login(c)
    r = c.get("/files/2/view")  # markdown: rendered, escaped, no scripts allowed
    assert r.status_code == 200 and "<strong>bold</strong>" in r.text
    assert "<script>alert" not in r.text and "&lt;script&gt;" in r.text
    assert "script-src 'none'" in r.headers["content-security-policy"]
    r = c.get("/files/3/view")
    assert r.headers["content-type"] == "image/png" and r.headers["content-disposition"].startswith("inline")
    assert r.headers["content-security-policy"].startswith("sandbox")
    assert r.headers["x-content-type-options"] == "nosniff"
    r = c.get("/files/1/view")
    assert r.headers["content-type"] == "application/pdf"
    assert "script-src 'none'" in r.headers["content-security-policy"]
    assert c.get("/files/4/view").status_code == 415


def test_open_on_mac_action(dash):
    c, ctx, opened = dash
    login(c)
    r = c.post("/files/2/open", headers=HX)
    assert r.status_code == 200 and opened == [("#2", False)] and "&lt;x&gt;" in r.text
    assert c.post("/files/99/open", headers=HX).status_code == 404
    ctx.open_file = None
    assert c.post("/files/2/open", headers=HX).status_code == 503
    assert "Open on Mac" not in c.get("/files").text


# ---- /files command ---------------------------------------------------------------------------


class FakeChannel:
    name = "discord"

    def __init__(self) -> None:
        self.sent: list[OutgoingMessage] = []
        self.actions: list[tuple[str, list[str], object, str | None]] = []
        self.on_action = None

    async def send(self, msg: OutgoingMessage) -> list[str]:
        self.sent.append(msg)
        return ["1"]

    async def send_actions(
        self, chat_id, text, actions, on_action, timeout=86400, once=False, reply_to=None, card=None
    ):
        self.actions.append((text, actions, card, reply_to))
        self.on_action = on_action
        return ["2"]


def msg(text: str) -> IncomingMessage:
    return IncomingMessage(channel="discord", chat_id="c1", user_id="u", text=text, message_id="m1")


def test_parse_args_and_line(lib):
    assert parse_args("tax 2025 category:receipts") == ("tax 2025", "receipts")
    assert parse_args("") == ("", None)
    e = lib.get(1)
    assert file_line(e) == f"#1 Tax return 2025 · receipts · {e.created_at[:10]}"


async def test_files_command_buttons(lib):
    ch = FakeChannel()
    sent: list[str] = []
    opened: list[str] = []

    async def send(channel, chat_id, ref):
        if ref == "#3":
            raise LibraryError("too big")
        sent.append(ref)

    async def open_file(ref, reveal):
        opened.append(ref)
        return "Opened it." if ref == "#1" else "Sorry, only on a Mac."

    handle = files_command(lib, {"discord": ch}, send, open_file, "https://dash.example")
    assert await handle(msg("/files"), "") == ""
    text, actions, card, reply_to = ch.actions[-1]
    assert reply_to == "m1" and text.splitlines()[0].startswith("#4 Rental contract")
    assert actions == [f"{v} #{i}" for i in (4, 3, 2, 1) for v in ("Send", "Open")]
    assert card.buttons[-1].url == "https://dash.example/files"
    labels = [b.label for b in card.buttons if not b.url]
    assert -(-len(labels) // 5) <= 5  # fits Discord's 5 button rows
    await ch.on_action("Send #2")
    await ch.on_action("Open #1")
    assert sent == ["#2"] and opened == ["#1"] and ch.sent == []
    await ch.on_action("Send #3")
    await ch.on_action("Open #2")
    assert [m.text for m in ch.sent] == ["too big", "Sorry, only on a Mac."]

    await handle(msg("/files tax"), "tax category:receipts")
    assert ch.actions[-1][0].splitlines() == [file_line(lib.get(1))]
    assert "receipts" in ch.actions[-1][2].title
    assert await handle(msg("/files"), "zzz") == "No matching files."


async def test_files_command_caps_and_no_open(lib, tmp_path):
    src = tmp_path / "more"
    src.mkdir()
    for i in range(12):
        add(lib, src, f"f{i}.txt", f"body {i}".encode(), f"File {i}", "other")
    ch = FakeChannel()

    async def send(channel, chat_id, ref):
        pass

    await files_command(lib, {"discord": ch}, send)(msg("/files"), "")
    text, actions, card, _ = ch.actions[-1]
    assert len(text.splitlines()) == 10 and len(actions) == 10 and all(a.startswith("Send") for a in actions)


async def test_router_skips_empty_reply(lib):
    class Agent:
        pass

    ch = FakeChannel()
    router = Router(Agent(), {"discord": ch}, {"discord": {"u"}})  # type: ignore[arg-type]

    async def send(channel, chat_id, ref):
        pass

    router.commands["files"] = files_command(lib, {"discord": ch}, send)
    await router.handle(msg("/files"))
    assert len(ch.actions) == 1 and ch.sent == []


def test_slash_files_text():
    calls: list[tuple[str, bool]] = []

    async def run(interaction, text, eph):
        calls.append((text, eph))

    cmds = {
        c.name: c for c in build_commands(["files"], run, {"files": lambda: [("receipts", "receipts (1)")]})
    }
    import asyncio

    asyncio.run(cmds["files"].callback(None, "tax 2025", "receipts"))
    asyncio.run(cmds["files"].callback(None, None, None))
    assert calls == [("/files tax 2025 category:receipts", False), ("/files", False)]
