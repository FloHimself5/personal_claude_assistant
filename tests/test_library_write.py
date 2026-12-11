import pytest

from personal_claude_assistant.library.store import CATEGORIES, DAY, LibraryStore
from personal_claude_assistant.tools.library import TOOL_NAMES, library_tools


@pytest.fixture
def env(tmp_path):
    t = [1_800_000_000.0]
    store = LibraryStore(tmp_path / "state.db", tmp_path / "library", clock=lambda: t[0])
    tools = {x.name: x.handler for x in library_tools(store, tmp_path / "inbox")}
    return store, tools, t


def text(res):
    return res["content"][0]["text"]


def w(tools, name, content, **kw):
    return tools["file_write"]({"category": "learning", "name": name, "content": content, **kw})


async def test_create_append_overwrite_backup(env):
    store, tools, t = env
    assert "learning" in CATEGORIES and {"file_write", "file_read"} <= set(TOOL_NAMES)
    r = await w(tools, "Vocab Food", "pain\n", tags=["fr"])
    assert text(r).startswith("Created #1")
    e = store.get(1)
    assert e.path == "learning/vocab-food.md" and e.size == 5 and e.tags == ["fr"]
    assert "already exists" in text(await w(tools, "vocab-food", "x"))
    r = await w(tools, "vocab-food.md", "lait", mode="append")
    assert text(r).startswith("Appended")
    assert store.abspath(e).read_text() == "pain\nlait"
    e2 = store.get(1)
    assert e2.size == 9 and e2.sha256 != e.sha256
    await w(tools, "vocab-food", "neu", mode="overwrite")
    assert store.abspath(e).read_text() == "neu" and store.get(1).size == 3
    backups = list((store.root / ".trash").iterdir())
    assert len(backups) == 1 and backups[0].read_text() == "pain\nlait"
    t[0] += 31 * DAY
    assert store.purge_trash() == 1 and not list((store.root / ".trash").iterdir())
    assert store.get(1) is not None


@pytest.mark.parametrize("name", ["../x.md", "a/b.md", "a\\b.md", "..", "x.exe", "x.pdf", "", ".md.sh"])
async def test_refuses_bad_names(env, name):
    store, tools, _ = env
    res = text(await tools["file_write"]({"category": "learning", "name": name, "content": "x"}))
    assert not res.startswith("Created")
    assert not (store.root.parent / "x.md").exists()


async def test_category_cannot_escape(env):
    store, tools, _ = env
    await tools["file_write"]({"category": "../..", "name": "a.md", "content": "x"})
    assert not (store.root.parent / "a.md").exists()
    assert store.get(1).path.count("/") == 1


async def test_size_limit(env):
    _, tools, _ = env
    assert "Too large" in text(await w(tools, "big", "x" * 210_000))
    ok = await w(tools, "ok", "x" * 150_000)
    assert text(ok).startswith("Created")
    r = await w(tools, "ok", "x" * 60_000, mode="append")
    assert "Too large" in text(r)


async def test_read_and_binary_refused(env):
    store, tools, _ = env
    await w(tools, "n.csv", "a,b\n1,2\n")
    assert text(await tools["file_read"]({"id": 1})) == "a,b\n1,2\n"
    assert text(
        await tools["file_read"]({"category": "learning", "name": "n.csv", "max_chars": 3})
    ).startswith("a,b\n[")
    pdf = store.root / "documents" / "x.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4\x00\xff")
    e, _ = store.save_path(pdf, "A pdf", "documents")
    assert "not a text file" in text(await tools["file_read"]({"id": e.id}))
    assert text(await tools["file_read"]({"id": 99})) == "No such file."


async def test_listed_and_found(env):
    store, tools, _ = env
    await w(tools, "story-log", "x", title="Story log")
    assert "Story log" in text(await tools["file_list"]({"category": "learning"}))
    assert "Story log" in text(await tools["file_find"]({"query": "story"}))
    assert store.resolve("1") == (store.root / "learning" / "story-log.md").resolve()
