"""open_on_mac tool, shared containment resolver and "Open on Mac" / "Show in Finder" file buttons."""

from pathlib import Path

import pytest

from personal_claude_assistant.config import FilesConfig
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.reports import ReportSaver
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.library.store import LibraryError, LibraryStore
from personal_claude_assistant.tools import mac_open
from personal_claude_assistant.tools.files import TOOL_NAMES, SendRoots, file_tools
from personal_claude_assistant.tools.mac_open import OPEN_LABEL, REVEAL_LABEL, open_actions


class Chan:
    def __init__(self):
        self.sent: list[tuple[str, dict, list]] = []

    async def send(self, msg):
        self.sent.append((msg.text, {}, list(msg.files)))
        return [f"m{len(self.sent)}"]

    async def send_actions(self, chat_id, text, actions, on_action, reply_to=None, card=None, files=None):
        async def make(a):
            await on_action(a)

        self.sent.append((text, {a: (lambda a=a: make(a)) for a in actions}, list(files or [])))
        return [f"m{len(self.sent)}"]


@pytest.fixture
def calls(monkeypatch):
    """Fake `open`: records the argument lists; pretend to run on macOS."""
    out: list[list[str]] = []

    class Proc:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kw):
        out.append(list(args))
        return Proc()

    monkeypatch.setattr(mac_open.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(mac_open.sys, "platform", "darwin")
    return out


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    lib = LibraryStore(data / "state.db", data / "library")
    roots = SendRoots(data, lib, JobStore(data / "state.db"), {})
    (data / "reports").mkdir(parents=True)
    return data, roots


def text(res):
    return res["content"][0]["text"]


def handlers(roots, ch=None, open_buttons=True):
    return {t.name: t.handler for t in file_tools(roots, ch, "C", None, "", open_buttons)}


async def test_open_and_reveal_args(env, calls):
    data, roots = env
    pdf = data / "reports" / "a.pdf"
    pdf.write_bytes(b"%PDF")
    h = handlers(roots)
    assert "Opened a.pdf" in text(await h["open_on_mac"]({"ref": str(pdf)}))
    assert "Finder" in text(await h["open_on_mac"]({"ref": "a.pdf", "reveal": True}))
    assert calls == [["open", str(pdf.resolve())], ["open", "-R", str(pdf.resolve())]]
    assert "open_on_mac" in TOOL_NAMES


async def test_open_containment_and_denied(env, calls, tmp_path):
    data, roots = env
    h = handlers(roots)
    outside = tmp_path / "x.pdf"
    outside.write_bytes(b"%PDF")
    (data / "reports" / "link.pdf").symlink_to(outside)
    assert "not found" in text(await h["open_on_mac"]({"ref": str(outside)}))
    assert "not found" in text(await h["open_on_mac"]({"ref": str(data / "reports" / "link.pdf")}))
    for name in ("run.sh", "tool.py", "go.command"):
        (data / "reports" / name).write_text("echo")
        assert "not allowed" in text(await h["open_on_mac"]({"ref": name}))
    # even if an executable type were allowed for sending, it is never opened
    roots.extensions = {"sh", "html", "pdf"}
    assert "programs or scripts" in text(await h["open_on_mac"]({"ref": "run.sh"}))
    (data / "reports" / "page.html").write_text("<script></script>")
    assert "programs or scripts" in text(await h["open_on_mac"]({"ref": "page.html"}))
    inner = data / "reports" / "Evil.app" / "Contents" / "doc.pdf"
    inner.parent.mkdir(parents=True)
    inner.write_bytes(b"%PDF")
    with pytest.raises(LibraryError):
        roots.resolve_open(str(inner))
    assert calls == []


async def test_non_darwin_refuses(env, calls, monkeypatch):
    data, roots = env
    (data / "reports" / "a.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(mac_open.sys, "platform", "linux")
    assert "only works when I run on a Mac" in text(await handlers(roots)["open_on_mac"]({"ref": "a.pdf"}))
    assert calls == []


def test_open_buttons_default_follows_platform(monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    assert FilesConfig().open_buttons is True
    monkeypatch.setattr("sys.platform", "linux")
    assert FilesConfig().open_buttons is False


async def test_send_file_buttons_revalidated_on_click(env, calls):
    data, roots = env
    pdf = data / "reports" / "a.pdf"
    pdf.write_bytes(b"%PDF")
    ch = Chan()
    assert "Sent" in text(await handlers(roots, ch)["send_file"]({"ref": "a.pdf"}))
    msg, acts, files = ch.sent[0]
    assert msg == "📎 a.pdf" and files == [pdf.resolve()]
    assert set(acts) == {OPEN_LABEL, REVEAL_LABEL}
    await acts[REVEAL_LABEL]()
    assert calls == [["open", "-R", str(pdf.resolve())]]
    pdf.unlink()  # gone by click time: re-validation refuses and tells the chat
    await acts[OPEN_LABEL]()
    assert len(calls) == 1 and "not found" in ch.sent[-1][0]


async def test_send_file_without_buttons(env, calls):
    data, roots = env
    (data / "reports" / "a.pdf").write_bytes(b"%PDF")
    ch = Chan()
    await handlers(roots, ch, open_buttons=False)["send_file"]({"ref": "a.pdf"})
    assert ch.sent[0][1] == {}


async def test_buttons_bound_to_resolved_path(tmp_path, calls):
    a, b = tmp_path / "a.pdf", tmp_path / "b.pdf"
    seen: list[str] = []

    def resolve(ref: str) -> Path:
        seen.append(ref)
        return Path(ref)

    acts = open_actions(resolve, [a, b, a])
    assert set(acts) == {f"{lbl}: {p.name}" for lbl in (OPEN_LABEL, REVEAL_LABEL) for p in (a, b)}
    await acts[f"{OPEN_LABEL}: b.pdf"]()
    assert seen == [str(b)] and calls == [["open", str(b)]]


async def test_bridge_attached_report_gets_buttons(tmp_path, calls):
    ch = Chan()
    bridge = ChatBridge({"fake": ch})
    data = tmp_path / "data"
    lib = LibraryStore(data / "s.db", data / "library")
    saver = ReportSaver(lib, data / "reports")
    store = JobStore(data / "s.db")
    roots = SendRoots(data, lib, store, {})
    bridge.report_file = lambda job: lib.abspath(saver.save(job)[0])
    bridge.file_actions = lambda paths, notify: open_actions(roots.resolve_open, paths, notify)

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary="## R\n" + "x" * 5000)

    reg = {"examiner": AgentSpec(name="examiner", path=tmp_path)}
    mgr = JobManager(reg, store, DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    job = await mgr.start("examiner", "examine", "fake", "C")
    await mgr.wait(job.id)
    (post,) = [s for s in ch.sent if s[2]]
    assert set(post[1]) == {OPEN_LABEL, REVEAL_LABEL}
    await post[1][OPEN_LABEL]()
    assert calls == [["open", str(post[2][0])]]
