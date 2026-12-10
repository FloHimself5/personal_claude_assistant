"""Result attachments (REPORT file= items) and per-mode result action buttons."""

import os
from contextlib import asynccontextmanager

from personal_claude_assistant.core.interfaces import IncomingMessage, send_with_actions
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec, Attach
from personal_claude_assistant.delegation.report import parse_report
from personal_claude_assistant.delegation.results import REVISE_HINT, pick_files, report_fields
from personal_claude_assistant.delegation.store import JobStore

RESULT_ACTIONS = {
    "apply": [
        {"label": "Looks good"},
        {"label": "I sent it", "mode": "status", "goal": "Application in {folder} was sent ({headline})."},
        {"label": "Discard", "mode": "status", "goal": "Discard {folder}; keep files."},
        {"label": "Needs id", "goal": "Use {missing}."},
    ]
}


def report_text(files: list[str]) -> str:
    lines = "\n".join(f"- file={f}" for f in files)
    return (
        "Done.\n```\nREPORT\nstatus: ok\nheadline: Acme application ready\ncounts: found=2\nitems:\n"
        f"- folder=applications/acme | company=Acme | role=Dev\n{lines}\nneeds_user: -\nEND\n```"
    )


def touch(path, size=10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


# ---- path containment -------------------------------------------------------------


def test_pick_files_containment_and_limits(tmp_path):
    root = tmp_path / "agent"
    cv = touch(root / "out" / "cv.pdf")
    letter = touch(root / "out" / "letter.PDF")
    outside = touch(tmp_path / "secret.pdf")
    (root / "out" / "link.pdf").symlink_to(outside)
    touch(root / "notes.txt")
    touch(root / "big.pdf", 2 * 1024 * 1024)
    items = [
        {"file": str(cv)},
        {"file": "out/letter.PDF"},  # relative to the agent folder
        {"file": str(root / "out" / ".." / ".." / "secret.pdf")},
        {"file": str(root / "out" / "link.pdf")},
        {"file": str(root / "notes.txt")},
        {"file": str(root / "big.pdf")},
        {"file": str(root / "missing.pdf")},
        {"file": str(cv)},  # duplicate: once
        {"folder": "applications/x"},
    ]
    p = pick_files(items, root, Attach(max_mb=1))
    assert p.files == [cv.resolve(), letter.resolve()]
    reasons = " ".join(p.skipped)
    assert reasons.count("outside the agent folder") == 2
    assert "notes.txt (type not allowed)" in reasons and "big.pdf (larger than 1 MB)" in reasons
    assert "missing.pdf (not found)" in reasons


def test_pick_files_max_count_and_extensions(tmp_path):
    files = [touch(tmp_path / f"f{i}.md") for i in range(6)]
    p = pick_files([{"file": str(f)} for f in files], tmp_path, Attach(extensions=[".MD"]))
    assert len(p.files) == 4 and len(p.skipped) == 2 and "more than 4 files" in p.skipped[0]


async def test_send_with_actions_passes_files():
    class Chan:
        name = "c"

        def __init__(self):
            self.msgs, self.calls = [], []

        async def send(self, msg):
            self.msgs.append(msg)
            return ["1"]

        async def send_actions(self, chat_id, text, actions, on_action, reply_to=None, card=None, **kw):
            self.calls.append(kw)
            return ["2"]

    ch = Chan()
    await send_with_actions(ch, "C", "t", files=[os.devnull])
    assert ch.msgs[0].files == [os.devnull]

    async def cb():
        return None

    await send_with_actions(ch, "C", "t", {"A": cb}, files=[os.devnull])
    await send_with_actions(ch, "C", "t", {"A": cb})
    assert ch.calls == [{"files": [os.devnull]}, {}]


# ---- bridge -------------------------------------------------------------------------


class Chan:
    name = "fake"

    def __init__(self):
        self.sent: list[tuple[str, object, dict, list]] = []
        self.edits: list[tuple[str, object]] = []

    async def send(self, msg):
        self.sent.append((msg.text, msg.card, {}, list(msg.files)))
        return [f"m{len(self.sent)}"]

    async def send_actions(self, chat_id, text, actions, on_action, reply_to=None, card=None, files=None):
        self.sent.append((text, card, {a: on_action for a in actions}, list(files or [])))
        return [f"m{len(self.sent)}"]

    async def edit_card(self, chat_id, message_id, card):
        self.edits.append((message_id, card))
        return True

    @asynccontextmanager
    async def typing(self, chat_id):
        yield

    def result_cards(self):
        return [(i, s) for i, s in enumerate(self.sent) if s[1] and s[1].footer.endswith(" result")]


def build(tmp_path, summaries, result_actions=RESULT_ACTIONS):
    ch = Chan()
    bridge = ChatBridge({"fake": ch})
    folder = tmp_path / "jobs"
    folder.mkdir(exist_ok=True)
    card = AgentCard(attach={"extensions": ["pdf"], "max_mb": 1}, result_actions=result_actions)
    reg = {"jobs": AgentSpec(name="jobs", path=folder, models={"apply": "m1", "status": "m2"}, card=card)}
    tasks: list[tuple[str, str | None]] = []
    followups: list[str] = []

    async def runner(job, spec, prompt, hooks):
        tasks.append((prompt, job.mode))
        return RunOutcome("s", 1, 0.0, summary=summaries.pop(0) if summaries else "ok")

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    relays: list[str] = []

    async def relay(channel, chat, note, actions, card):
        relays.append(note)

    bridge.relay = relay
    return ch, bridge, mgr, tasks, relays, folder, followups


async def test_files_attached_and_result_buttons(tmp_path):
    cv = touch(tmp_path / "jobs" / "applications" / "acme" / "output" / "cv.pdf")
    outside = touch(tmp_path / "other.pdf")
    ch2, bridge, mgr, _, relays, _, _ = build(tmp_path, [report_text([str(cv), str(outside)])])
    job = await mgr.start("jobs", "apply", "fake", "C", mode="apply")
    await mgr.wait(job.id)
    ((idx, (text, card, acts, _)),) = ch2.result_cards()
    # "Needs id" is hidden: its goal needs {missing}
    assert [b.label for b in card.buttons] == ["Looks good", "I sent it", "Discard"]
    assert set(acts) == {"Looks good", "I sent it", "Discard"}
    assert REVISE_HINT in card.subtitle and "other.pdf (outside the agent folder)" in card.subtitle
    files_msgs = [s for s in ch2.sent if s[3]]
    assert len(files_msgs) == 1 and files_msgs[0][3] == [cv.resolve()]
    assert "1 attached file(s)" in relays[0] and "I sent it" in relays[0]
    # the result card and the files message route replies to the job
    assert mgr.store.job_for_message(f"m{idx + 1}") == (job.id, "result")


async def test_goal_action_starts_status_delegation(tmp_path):
    ch, bridge, mgr, tasks, _, _, _ = build(tmp_path, [report_text([]), "marked"])
    job = await mgr.start("jobs", "apply", "fake", "C", mode="apply")
    await mgr.wait(job.id)
    ((idx, (_, _, acts, _)),) = ch.result_cards()
    await acts["I sent it"]("I sent it")
    await acts["Discard"]("Discard")  # already decided
    new = [j for j in mgr.store.list() if j.id != job.id]
    assert len(new) == 1 and new[0].mode == "status"
    await mgr.wait(new[0].id)
    assert "Application in applications/acme was sent (Acme application ready)." in tasks[-1][0]
    mid, card = ch.edits[0]
    assert mid == f"m{idx + 1}" and card.buttons == [] and f"task {new[0].id} started" in card.subtitle


async def test_ack_action_only_marks_card(tmp_path):
    ch, bridge, mgr, _, _, _, _ = build(tmp_path, [report_text([])])
    job = await mgr.start("jobs", "apply", "fake", "C", mode="apply")
    await mgr.wait(job.id)
    ((_, (_, _, acts, _)),) = ch.result_cards()
    await acts["Looks good"]("Looks good")
    assert len(mgr.store.list()) == 1
    assert ch.edits[-1][1].buttons == [] and "✓ Looks good" in ch.edits[-1][1].subtitle


async def test_no_result_card_for_other_mode(tmp_path):
    ch, bridge, mgr, _, relays, _, _ = build(tmp_path, [report_text([])])
    job = await mgr.start("jobs", "search", "fake", "C")
    await mgr.wait(job.id)
    assert ch.result_cards() == [] and relays == []  # nothing to decide: a quiet line, no Jarvis turn
    (text, card, acts, _) = ch.sent[-1]
    assert card.kind == "quiet" and card.title == "💼 Acme application ready"
    assert list(acts) == [f"Details · {job.id}"]  # no dashboard link: the details button instead


async def test_reply_to_result_card_is_followup(tmp_path):
    ch, bridge, mgr, tasks, _, _, _ = build(tmp_path, [report_text([]), "revised"])
    job = await mgr.start("jobs", "apply", "fake", "C", mode="apply")
    await mgr.wait(job.id)
    ((idx, _),) = ch.result_cards()
    msg = IncomingMessage("fake", "C", "u", "shorter letter", reply_to_id=f"m{idx + 1}")
    assert await bridge.try_route(msg)
    await mgr.wait(job.id)
    assert "shorter letter" in tasks[-1][0]


def test_report_fields_templating():
    r = parse_report(report_text(["/x/a.pdf", "/x/b.pdf"]))
    f = report_fields(r)
    assert f["folder"] == "applications/acme" and f["file"] == "/x/a.pdf"
    assert f["headline"] == "Acme application ready"


# ---- Discord adapter ------------------------------------------------------------------


async def test_discord_uploads_files(tmp_path):
    from personal_claude_assistant.channels.discord_ch import DiscordChannel
    from personal_claude_assistant.config import DiscordConfig
    from personal_claude_assistant.core.interfaces import Card, OutgoingMessage

    class Sent:
        def __init__(self, n):
            self.id = n

    class FakeTarget:
        def __init__(self):
            self.calls = []

        async def send(self, content=None, **kw):
            self.calls.append((content, kw))
            return Sent(len(self.calls))

    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    target = FakeTarget()

    async def get_channel(chat_id):
        return target

    ch._get_channel = get_channel  # type: ignore[method-assign]
    pdf = touch(tmp_path / "cv.pdf")
    ids = await ch.send(OutgoingMessage("C", "here", files=[pdf]))
    assert ids == ["1"] and target.calls[0][0] == "here"
    assert [f.filename for f in target.calls[0][1]["files"]] == ["cv.pdf"]
    ids = await ch.send(OutgoingMessage("C", "t", card=Card(title="T"), files=[pdf]))
    assert len(ids) == 2 and "view" in target.calls[1][1] and "files" in target.calls[2][1]
