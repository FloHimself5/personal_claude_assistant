import os

import pytest

from personal_claude_assistant.delegation.dynamic import (
    AgentSetupError,
    DynamicAgents,
    Limits,
    check_files,
)
from personal_claude_assistant.library.store import DAY, LibraryError, LibraryStore, looks_secret
from personal_claude_assistant.media.inbox import purge_inbox
from personal_claude_assistant.tools.agents import create_agent_tools
from personal_claude_assistant.tools.library import create_library_server, inbox_file, library_tools


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    inbox = data / "inbox"
    inbox.mkdir(parents=True)
    clock = Clock()
    store = LibraryStore(data / "state.db", data / "library", clock=clock)
    return data, inbox, store, clock


def put(inbox, name, body=b"%PDF-1.4 hello"):
    p = inbox / f"20261210-120000_abc123_{name}"
    p.write_bytes(body)
    return p


def text(res):
    return res["content"][0]["text"]


def test_save_layout_and_dedupe(env):
    data, inbox, store, _ = env
    src = put(inbox, "Thesis_final.pdf")
    e, created = store.save(src, "Master thesis (final)", "Thesis", ["uni", "Uni", "ml"], "x" * 500, "m1")
    assert created and e.category == "thesis" and e.tags == ["uni", "ml"] and len(e.summary) == 300
    assert e.path.startswith("thesis/") and e.path.endswith("_master-thesis-final.pdf")
    assert e.filename == "Thesis_final.pdf" and e.mime == "application/pdf" and e.source == "m1"
    assert store.abspath(e).read_bytes() == src.read_bytes() and src.exists()  # a copy; inbox untouched
    again, created = store.save(put(inbox, "copy.pdf"), "Other title", "documents")
    assert not created and again.id == e.id


def test_inbox_purge_keeps_library_copy(env):
    _, inbox, store, _ = env
    src = put(inbox, "letter.pdf")
    e, _ = store.save(src, "Letter", "letters")
    old = 1_000_000_000
    os.utime(src, (old, old))
    assert purge_inbox(inbox, 7) == 1 and not src.exists()
    assert store.abspath(e).is_file()


def test_category_change_moves_file(env):
    _, inbox, store, _ = env
    e, _ = store.save(put(inbox, "a.pdf"), "Rent contract", "documents")
    old = store.abspath(e)
    u = store.update(e.id, category="Contracts", tags="home, rent", summary="Flat rental")
    assert u.category == "contracts" and u.path.startswith("contracts/") and u.tags == ["home", "rent"]
    assert not old.exists() and store.abspath(u).is_file()
    with pytest.raises(LibraryError):
        store.update(999, title="x")


def test_find_ranking_and_filters(env):
    _, inbox, store, clock = env
    a, _ = store.save(put(inbox, "a.pdf", b"1"), "Invoice dentist", "receipts", ["health"], "thesis mention")
    clock.t += DAY
    b, _ = store.save(put(inbox, "b.pdf", b"2"), "Master thesis", "thesis", ["uni"])
    clock.t += DAY
    c, _ = store.save(put(inbox, "c.pdf", b"3"), "Thesis notes", "thesis", ["thesis"])
    assert [e.id for e in store.find("thesis")] == [c.id, b.id, a.id]  # title+tag > title > summary
    assert [e.id for e in store.find("thesis", "receipts")] == [a.id]
    assert [e.id for e in store.find("master uni")] == [b.id]  # all words must match
    assert store.find("nothing-like-this") == []
    assert [e.id for e in store.find("a.pdf")] == [a.id]  # original filename
    assert [e.id for e in store.list(limit=2)] == [c.id, b.id]
    assert store.categories() == {"thesis": 2, "receipts": 1}


def test_delete_to_trash_and_purge(env):
    _, inbox, store, clock = env
    e, _ = store.save(put(inbox, "a.pdf"), "Old receipt", "receipts")
    store.delete(e.id)
    gone = store.get(e.id, include_deleted=True)
    assert gone and gone.path.startswith(".trash/") and store.abspath(gone).is_file()
    assert store.get(e.id) is None and store.find("receipt") == [] and store.resolve(str(e.id)) is None
    assert store.resolve(str(store.abspath(gone))) is None  # trash is not a library path
    # same content may be saved again while the old copy sits in the trash
    again, created = store.save(put(inbox, "b.pdf"), "Receipt", "receipts")
    assert created and again.id != e.id
    assert store.purge_trash(30) == 0
    clock.t += 31 * DAY
    assert store.purge_trash(30) == 1
    assert store.get(e.id, include_deleted=True) is None and not store.abspath(gone).exists()


def test_secret_refusal(env, tmp_path):
    _, inbox, store, _ = env
    for name, body in (
        ("env", b"A=1"),
        ("prod.env", b"A=1"),
        ("id_ed25519", b"x"),
        ("cert.pem", b"x"),
        ("notes.txt", b"-----BEGIN OPENSSH PRIVATE KEY-----\nabc"),
        ("config.txt", b"DISCORD_TOKEN=abc123\n"),
    ):
        p = put(inbox, name, body)
        assert looks_secret(p), name
        with pytest.raises(LibraryError):
            store.save(p, "x", "other")
    assert not looks_secret(put(inbox, "environment-report.pdf", b"%PDF tokens and passwords"))


def test_inbox_only_source(env, tmp_path):
    data, inbox, store, _ = env
    put(inbox, "ok.pdf")
    (tmp_path / "outside.pdf").write_bytes(b"x")
    os.symlink(tmp_path / "outside.pdf", inbox / "sneaky.pdf")
    assert inbox_file(inbox, "data/inbox/20261210-120000_abc123_ok.pdf").name.endswith("ok.pdf")
    for bad in (str(tmp_path / "outside.pdf"), "sneaky.pdf", "../outside.pdf", "missing.pdf"):
        with pytest.raises(LibraryError):
            inbox_file(inbox, bad)


def test_resolve_ids_and_paths(env, tmp_path):
    data, inbox, store, _ = env
    e, _ = store.save(put(inbox, "a.pdf"), "Thesis", "thesis")
    f = store.abspath(e).resolve()
    assert store.resolve(str(e.id)) == f and store.resolve(f"#{e.id}") == f
    assert store.resolve(f"library/{e.path}") == f and store.resolve(f"data/library/{e.path}") == f
    assert store.resolve(str(f)) == f
    (tmp_path / "x.pdf").write_bytes(b"x")
    os.symlink(tmp_path / "x.pdf", store.root / "thesis" / "link.pdf")
    for bad in ("999", str(tmp_path / "x.pdf"), "thesis/link.pdf", "../inbox/a.pdf", "thesis"):
        assert store.resolve(bad) is None, bad


# --- MCP tools ------------------------------------------------------------------------------------


def handlers(store, inbox, choose=None):
    server, names = create_library_server(store, inbox, choose)
    assert names[0] == "mcp__library__file_save" and len(names) == 6
    return {t.name: t.handler for t in library_tools(store, inbox, choose)}


async def test_tools_save_find_update(env):
    _, inbox, store, _ = env
    src = put(inbox, "thesis.pdf")
    h = handlers(store, inbox)
    out = text(
        await h["file_save"](
            {
                "inbox_path": f"data/inbox/{src.name}",
                "title": "My thesis",
                "category": "thesis",
                "tags": ["uni"],
                "summary": "Final",
            }
        )
    )
    assert out.startswith("Saved #1 at library/thesis/")
    assert "Already in the library: #1" in text(
        await h["file_save"]({"inbox_path": src.name, "title": "dup", "category": "x"})
    )
    assert "only files from the inbox" in text(
        await h["file_save"]({"inbox_path": "/etc/hosts", "title": "t", "category": "x"})
    )
    assert "#1 My thesis (thesis" in text(await h["file_find"]({"query": "thesis"}))
    assert "Categories: thesis 1" in text(await h["file_list"]({}))
    assert "summary: Final" in text(await h["file_info"]({"id": 1}))
    assert "library/letters/" in text(await h["file_update"]({"id": 1, "category": "letters"}))
    secret = put(inbox, "env", b"X=1")
    assert "secret" in text(await h["file_save"]({"inbox_path": secret.name, "title": "t", "category": "x"}))


async def test_delete_requires_confirm(env):
    _, inbox, store, _ = env
    store.save(put(inbox, "a.pdf"), "Receipt", "receipts")
    assert "Can't ask" in text(await handlers(store, inbox)["file_delete"]({"id": 1}))
    asked = []

    async def cancel(t, options):
        asked.append((t, options))
        return "Cancel"

    assert text(await handlers(store, inbox, cancel)["file_delete"]({"id": 1})) == "Not deleted."
    assert asked[0][1] == ["Delete", "Cancel"] and store.get(1) is not None

    async def accept(t, options):
        return "Delete"

    assert "trash" in text(await handlers(store, inbox, accept)["file_delete"]({"id": 1}))
    assert store.get(1) is None


# --- create_agent with library files ---------------------------------------------------------------


def limits(data, store, tmp_path):
    root = tmp_path / "docs"
    root.mkdir(exist_ok=True)
    return Limits(
        models={"haiku": "claude-haiku-5-5"},
        roots=[root],
        repo_dir=tmp_path / "repo",
        data_dir=data,
        library=store.resolve,
    )


def test_check_files_accepts_library(env, tmp_path):
    data, inbox, store, _ = env
    e, _ = store.save(put(inbox, "a.pdf"), "Thesis", "thesis")
    lim = limits(data, store, tmp_path)
    got = check_files([str(e.id), f"library/{e.path}", put(inbox, "b.pdf", b"b").name], lim)
    assert [p.name for p in got] == [store.abspath(e).name, "20261210-120000_abc123_b.pdf"]
    (tmp_path / "secret.txt").write_text("s")
    for bad in (["999"], [str(tmp_path / "secret.txt")], [str(data / "state.db")]):
        with pytest.raises(AgentSetupError):
            check_files(bad, lim)
    lim.library = None
    with pytest.raises(AgentSetupError):
        check_files([str(e.id)], lim)


async def test_create_agent_copies_library_file(env, tmp_path):
    data, inbox, store, _ = env
    e, _ = store.save(put(inbox, "a.pdf", b"thesis body"), "Thesis", "thesis")
    dyn = DynamicAgents(data / "agents_dynamic.yaml", {}, limits(data, store, tmp_path))

    async def accept(t, options):
        assert store.abspath(e).name in t
        return "Create"

    create = create_agent_tools(dyn, accept)[0]
    args = {"name": "proof", "purpose": "proofread", "model": "haiku", "files": [f"#{e.id}"]}
    res = await create.handler(args)
    assert "Created agent 'proof'" in text(res)
    copied = data / "agents" / "proof" / store.abspath(e).name
    assert copied.read_bytes() == b"thesis body" and store.abspath(e).is_file()
