"""send_file / task_save tools, report files in the library, dashboard report page, report link buttons."""

from datetime import datetime

import pytest
from fakes import CardChannel
from fastapi.testclient import TestClient

from personal_claude_assistant.channels.discord_cards import build_view, card_buttons, disable_buttons
from personal_claude_assistant.config import DashboardConfig, Settings
from personal_claude_assistant.core.interfaces import Card, CardButton
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer
from personal_claude_assistant.dashboard.markdown import render
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.report import OPEN_REPORT, parse_report, result_card
from personal_claude_assistant.delegation.reports import ATTACH_CHARS, ReportSaver
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.library.store import LibraryError, LibraryStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.tools.files import SendRoots, file_tools
from personal_claude_assistant.usage.events import UsageStore

TOKEN = "tok-report-1"
LONG = "## Findings\n" + "\n".join(f"- point {i}: " + "x" * 40 for i in range(60))


def text(res):
    return res["content"][0]["text"]


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    lib = LibraryStore(data / "state.db", data / "library")
    jobs = JobStore(data / "state.db")
    agent_dir = tmp_path / "agent"
    agent_dir.mkdir()
    registry = {"examiner": AgentSpec(name="examiner", path=agent_dir)}
    return data, lib, jobs, registry, agent_dir


def finished(jobs, report, agent="examiner", task="Examine the thesis"):
    j = jobs.create(agent, task, "fake", "C")
    jobs.update(j.id, status="done", report=report, summary=report[:100])
    return jobs.get(j.id)


def tools(env, channel=None, public_url=""):
    data, lib, jobs, registry, _ = env
    roots = SendRoots(data, lib, jobs, registry)
    saver = ReportSaver(lib, data / "reports")
    return {t.name: t.handler for t in file_tools(roots, channel, "C", saver, public_url)}, roots


# ---- task_save -----------------------------------------------------------------------


async def test_task_save_writes_markdown_and_dedupes(env):
    data, lib, jobs, _, _ = env
    job = finished(jobs, "The thesis is solid.\nGrade: 1.3")
    h, _ = tools(env, public_url="https://box.example.ts.net")
    out = text(await h["task_save"]({"id": job.id, "title": "Examiner report"}))
    assert "Saved as library #1" in out and f"https://box.example.ts.net/tasks/{job.id}" in out
    assert "token" not in out
    (md,) = (data / "reports").glob("*.md")
    assert md.name.endswith("_examiner-report.md")
    body = md.read_text()
    assert body.startswith("# Examiner report\n")
    assert "- Agent: examiner" in body and "- Task: Examine the thesis" in body and "Grade: 1.3" in body
    e = lib.get(1)
    assert e is not None and e.category == "reports" and lib.abspath(e).read_text() == body
    again = text(await h["task_save"]({"id": job.id, "title": "Examiner report"}))
    assert "Already saved as library #1" in again and len(list((data / "reports").glob("*.md"))) == 1
    assert text(await h["task_save"]({"id": "nope"})) == "Unknown task."


async def test_task_save_without_report(env):
    _, _, jobs, _, _ = env
    j = jobs.create("examiner", "x", "fake", "C")
    h, _ = tools(env)
    assert "no report" in text(await h["task_save"]({"id": j.id}))


def test_save_path_in_place_and_secret(env):
    data, lib, _, _, _ = env
    inside = data / "library" / "reports" / "r.md"
    inside.parent.mkdir(parents=True)
    inside.write_text("hello")
    e, created = lib.save_path(inside, "R")
    assert created and e.path == "reports/r.md" and e.category == "reports"
    assert lib.save_path(inside, "R again")[0].id == e.id
    secret = data / "reports" / "s.md"
    secret.parent.mkdir(parents=True)
    secret.write_text("API_TOKEN=abc123\n")
    with pytest.raises(LibraryError):
        lib.save_path(secret, "S")


# ---- send_file ---------------------------------------------------------------------------


async def test_send_file_library_id_and_report_dir(env):
    data, lib, jobs, _, _ = env
    ch = CardChannel()
    h, _ = tools(env, ch)
    job = finished(jobs, "Report body")
    await h["task_save"]({"id": job.id})
    assert "Sent" in text(await h["send_file"]({"ref": "#1"}))
    (md,) = (data / "reports").glob("*.md")
    assert "Sent" in text(await h["send_file"]({"ref": str(md)}))
    assert [s[3][0].suffix for s in ch.sent] == [".md", ".md"]
    assert ch.sent[0][0].startswith("📎 ")


async def test_send_file_containment_caps_and_secrets(env, tmp_path):
    data, lib, jobs, _, agent_dir = env
    ch = CardChannel()
    h, roots = tools(env, ch)
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"%PDF")
    assert "not found" in text(await h["send_file"]({"ref": str(outside)}))
    # a symlink in data/reports pointing outside is resolved and refused
    (data / "reports").mkdir(parents=True)
    (data / "reports" / "link.pdf").symlink_to(outside)
    assert "not found" in text(await h["send_file"]({"ref": str(data / "reports" / "link.pdf")}))
    exe = data / "reports" / "tool.sh"
    exe.write_text("echo")
    assert "type not allowed" in text(await h["send_file"]({"ref": str(exe)}))
    big = data / "reports" / "big.pdf"
    big.write_bytes(b"0" * (int(roots.max_mb * 1024 * 1024) + 1))
    assert "larger than" in text(await h["send_file"]({"ref": str(big)}))
    key = data / "agents" / "helper" / "keys.txt"
    key.parent.mkdir(parents=True)
    key.write_text("-----BEGIN RSA PRIVATE KEY-----\nabc\n")
    assert "secret" in text(await h["send_file"]({"ref": str(key)}))
    # agent folder: only files a finished job reported
    cv = agent_dir / "out" / "cv.pdf"
    cv.parent.mkdir()
    cv.write_bytes(b"%PDF")
    other = agent_dir / "notes.txt"
    other.write_text("private")
    assert "not found" in text(await h["send_file"]({"ref": str(cv)}))
    finished(jobs, "Done.\n```\nREPORT\nstatus: ok\nheadline: CV\nitems:\n- file=out/cv.pdf\nEND\n```")
    assert "Sent cv.pdf" in text(await h["send_file"]({"ref": str(cv)}))
    assert "not found" in text(await h["send_file"]({"ref": str(other)}))
    assert "No library file" in text(await h["send_file"]({"ref": "#99"}))
    assert len(ch.sent) == 1


async def test_send_file_without_channel(env):
    data, _, _, _, _ = env
    (data / "reports").mkdir(parents=True)
    (data / "reports" / "a.txt").write_text("hi")
    h, _ = tools(env, None)
    assert "Can't send" in text(await h["send_file"]({"ref": str(data / "reports" / "a.txt")}))


# ---- result cards: link button and auto attach ---------------------------------------------


def test_result_card_link_only_with_url():
    r = parse_report("Headline\nbody")
    assert result_card("t1", "a", r).buttons == []
    card = result_card("t1", "a", r, url="https://box.example.ts.net/tasks/t1")
    (b,) = card.buttons
    assert b.label == OPEN_REPORT and b.url.endswith("/tasks/t1") and "token" not in b.url


def test_discord_renders_link_button():
    card = Card("T", buttons=[CardButton(OPEN_REPORT, url="https://x.example/tasks/1")])
    buttons = card_buttons(card)
    assert [b.url for b in buttons] == ["https://x.example/tasks/1"]
    view = build_view(card, buttons)
    assert view is not None
    disable_buttons(view)
    (btn,) = [i for i in view.walk_children() if getattr(i, "url", None)]
    assert btn.url == "https://x.example/tasks/1" and not btn.disabled


def test_public_url_validation():
    assert DashboardConfig(public_url="https://x.example/").public_url == "https://x.example"
    assert DashboardConfig().public_url == ""
    with pytest.raises(ValueError):
        DashboardConfig(public_url="x.example")
    with pytest.raises(ValueError):
        DashboardConfig(public_url="https://x.example/login?token=abc")


def bridge_env(tmp_path, summary, base_url=""):
    ch = CardChannel()
    bridge = ChatBridge({"fake": ch})
    lib = LibraryStore(tmp_path / "s.db", tmp_path / "library")
    saver = ReportSaver(lib, tmp_path / "reports")
    bridge.report_file = lambda job: lib.abspath(saver.save(job)[0])
    bridge.report_base_url = base_url
    reg = {"examiner": AgentSpec(name="examiner", path=tmp_path)}

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary=summary)

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    relays: list[tuple[str, Card | None]] = []

    async def relay(channel, chat, note, actions, card):
        relays.append((note, card))

    bridge.relay = relay
    return ch, mgr, relays, lib


async def test_long_report_attached_with_link(tmp_path):
    assert len(LONG) > ATTACH_CHARS
    ch, mgr, relays, lib = bridge_env(tmp_path, LONG, "https://box.example.ts.net")
    job = await mgr.start("examiner", "examine", "fake", "C")
    await mgr.wait(job.id)
    note, card = relays[0]
    assert "full report is attached" in note
    assert card is not None and card.buttons[0].url == f"https://box.example.ts.net/tasks/{job.id}"
    files = [s[3] for s in ch.sent if s[3]]
    assert len(files) == 1 and files[0][0].suffix == ".md" and "point 59" in files[0][0].read_text()
    assert lib.list("reports")


async def test_short_report_not_attached_no_link(tmp_path):
    ch, mgr, relays, lib = bridge_env(tmp_path, "Short result.")
    job = await mgr.start("examiner", "examine", "fake", "C")
    await mgr.wait(job.id)
    note, card = relays[0]
    assert "attached" not in note and card is not None and card.buttons == []
    assert not [s for s in ch.sent if s[3]] and not lib.list()


# ---- dashboard -----------------------------------------------------------------------------


def test_markdown_render_escapes():
    out = render("# T <script>alert(1)</script>\n- **bold** <img src=x onerror=y>\n```\n<b>x</b>\n```")
    assert "<script>" not in out and "<img" not in out and "<b>x</b>" not in out
    assert "&lt;script&gt;" in out and "<strong>bold</strong>" in out and "<ul>" in out
    assert "<pre><code>&lt;b&gt;x&lt;/b&gt;</code></pre>" in out


@pytest.fixture
def dash(tmp_path):
    db = tmp_path / "state.db"
    jobs = JobStore(db)
    j = jobs.create("examiner", "Examine <thesis>", "discord", "1")
    jobs.update(j.id, status="done", report="# Verdict\nGood <script>alert(1)</script>\n- **pass**")
    ctx = DashboardContext(
        settings=Settings(data_dir=tmp_path),
        usage_store=UsageStore(db),
        job_store=jobs,
        registry={},
        todo_store=TodoStore(db),
        session_store=SessionStore(db),
        health=LogBuffer(),
        token=TOKEN,
        started_at=datetime.now().astimezone(),
    )
    with TestClient(create_app(ctx)) as c:
        yield c, j.id


def test_report_page_auth_escaping_download(dash):
    client, jid = dash
    assert client.get(f"/tasks/{jid}").status_code == 401
    assert client.get(f"/tasks/{jid}/report.md").status_code == 401
    client.get("/login", params={"token": TOKEN})
    page = client.get(f"/tasks/{jid}")
    assert page.status_code == 200
    assert "<script>alert" not in page.text and "&lt;script&gt;" in page.text
    assert "<strong>pass</strong>" in page.text and f'href="/tasks/{jid}/report.md"' in page.text
    assert "Examine &lt;thesis&gt;" in page.text and TOKEN not in page.text
    md = client.get(f"/tasks/{jid}/report.md")
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert "attachment" in md.headers["content-disposition"]
    assert md.text.startswith("# Verdict") and "- Agent: examiner" in md.text
    assert client.get("/tasks/nope").status_code == 404
    assert f'href="/tasks/{jid}"' in client.get("/panel/tasks").text


def test_agent_output_folder_is_sendable_but_the_rest_of_the_agent_folder_is_not(env):
    data, lib, jobs, registry, agent_dir = env
    out = agent_dir / "applications" / "2026-01-01_Acme" / "output"
    out.mkdir(parents=True)
    cv = out / "CV_Acme.pdf"
    cv.write_bytes(b"%PDF-1.4 cv")
    notes = agent_dir / "master" / "profile.pdf"
    notes.parent.mkdir()
    notes.write_bytes(b"%PDF-1.4 private")
    roots = SendRoots(data, lib, jobs, registry)
    assert roots.resolve(str(cv)) == cv.resolve()
    with pytest.raises(LibraryError):
        roots.resolve(str(notes))


def test_agent_reports_folder_is_sendable(env):
    data, lib, jobs, registry, agent_dir = env
    rep = agent_dir / "data" / "reports"
    rep.mkdir(parents=True)
    f = rep / "CV_Acme.pdf"
    f.write_bytes(b"%PDF-1.4 cv")
    assert SendRoots(data, lib, jobs, registry).resolve(str(f)) == f.resolve()
