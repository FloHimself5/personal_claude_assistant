import asyncio
from contextlib import asynccontextmanager

from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.delegation.bridge import NO_ANSWER, ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.tools.tasks import create_task_tools


class Chan:
    name = "fake"

    def __init__(self, threads=True):
        self.sent: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list[str], object]] = []
        self.threads = threads
        self.titles: list[str] = []

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))

    @asynccontextmanager
    async def typing(self, chat_id):
        yield

    async def create_thread(self, chat_id, title):
        self.titles.append(title)
        return "T1" if self.threads else chat_id

    async def ask_buttons(self, chat_id, text, options, on_choice, timeout=600):
        self.buttons.append((chat_id, text, options, on_choice))

    def texts(self, chat_id):
        return [t for c, t in self.sent if c == chat_id]


class Agent:
    def __init__(self):
        self.prompts = []

    async def run(self, key, prompt):
        self.prompts.append(prompt)
        return AgentReply("hi")

    def needs_daily_reset(self, key, now):
        return False


def build(tmp_path, runner=None, changes=True, threads=True, **bridge_kw):
    ch = Chan(threads)
    bridge = ChatBridge({"fake": ch}, **bridge_kw)
    folder = tmp_path / "p"
    folder.mkdir(exist_ok=True)
    reg = {"a": AgentSpec(name="a", path=folder, description="d", changes_things=changes)}

    async def default(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.1, summary="all done")

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner or default)
    bridge.manager = mgr
    server, names = create_task_tools(mgr, bridge, {"fake": ch}, reg, "fake", "D1")
    return ch, bridge, mgr, reg


def tool_fns(mgr, bridge, ch, reg):
    """Grab the raw tool handlers by calling create_task_tools with a capturing decorator."""
    import personal_claude_assistant.tools.tasks as t

    captured = {}
    orig = t.create_sdk_mcp_server
    t.create_sdk_mcp_server = lambda name, tools: captured.update({x.name: x.handler for x in tools}) or {}
    try:
        t.create_task_tools(mgr, bridge, {"fake": ch}, reg, "fake", "D1")
    finally:
        t.create_sdk_mcp_server = orig
    return captured


def msg(chat, text, dm=False):
    return IncomingMessage(channel="fake", chat_id=chat, user_id="u", text=text, is_dm=dm)


def make_router(bridge, agent=None):
    return Router(agent or Agent(), {"fake": bridge.channels["fake"]}, {"fake": {"u"}}, bridge)


def out(res):
    return res["content"][0]["text"]


async def test_delegate_confirm_start_and_cancel(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path)
    fns = tool_fns(mgr, bridge, ch, reg)
    assert "confirm" in out(await fns["delegate"]({"agent": "a", "task": "do x"}))
    chat, text, opts, cb = ch.buttons[0]
    assert chat == "D1" and opts == ["Start", "Cancel"] and "do x" in text
    await cb("Cancel")
    assert mgr.store.list() == []
    await cb("Start")
    job = mgr.store.list()[0]
    assert job.thread_chat_id == "T1"
    assert ch.titles == ["a: do x"]
    assert "Started." in ch.texts("T1")
    await mgr.wait(job.id)
    assert "all done" in ch.texts("T1")
    assert any("✅ Task" in t for t in ch.texts("D1"))


async def test_delegate_no_confirm_and_errors(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, changes=False)
    fns = tool_fns(mgr, bridge, ch, reg)
    r = out(await fns["delegate"]({"agent": "a", "task": "t"}))
    assert r.startswith("Started task") and not ch.buttons
    assert "Unknown agent" in out(await fns["delegate"]({"agent": "zz", "task": "t"}))
    await mgr.wait(mgr.store.list()[0].id)
    assert "done" in out(await fns["list_tasks"]({}))
    assert out(await fns["cancel_task"]({"id": "nope"})) == "No such active task."
    mgr.limits.daily_budget_usd = 0.05  # ledger has 0.1 from the run
    assert "budget" in out(await fns["delegate"]({"agent": "a", "task": "t"}))


async def test_ask_user_roundtrip_via_router(tmp_path):
    release = asyncio.Event()
    answers = []

    async def runner(job, spec, prompt, hooks):
        answers.append(await hooks.ask_user("which?"))
        release.set()
        return RunOutcome("s", 1, 0.0, summary="ok")

    ch, bridge, mgr, reg = build(tmp_path, runner, changes=False)
    agent = Agent()
    router = make_router(bridge, agent)
    fns = tool_fns(mgr, bridge, ch, reg)
    await fns["delegate"]({"agent": "a", "task": "t"})
    await asyncio.sleep(0.05)
    assert "❓ which?" in ch.texts("T1")
    await router.handle(msg("T1", "blue"))
    await release.wait()
    assert answers == ["blue"] and agent.prompts == []


async def test_ask_user_dm_prefix_and_timeout(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, threads=False, ask_timeout=0.05)
    job = mgr.store.create("a", "t", "fake", "D1", "D1")
    assert await bridge.ask_user(job, "q?") == NO_ANSWER
    assert f"❓ [{job.id}] q?" in ch.texts("D1")


async def test_approval(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, approval_timeout=0.05)
    job = mgr.store.create("a", "t", "fake", "D1", "T1")
    for label, expected in (("Allow", True), ("Deny", False)):
        ch.buttons.clear()
        task = asyncio.create_task(bridge.request_approval(job, "Bash", {"command": "x" * 500}))
        await asyncio.sleep(0.01)
        _, text, opts, cb = ch.buttons[0]
        assert opts == ["Allow", "Deny"] and text.startswith("Allow Bash?") and len(text) < 260
        await cb(label)
        assert await task is expected
    assert await bridge.request_approval(job, "Bash", {}) is False  # timeout


async def test_followup_in_thread_goes_to_manager(tmp_path):
    sent = []
    ch, bridge, mgr, reg = build(tmp_path, changes=False)

    async def fake_send(job_id, text):
        sent.append((job_id, text))
        return "Sent."

    mgr.send = fake_send
    agent = Agent()
    router = make_router(bridge, agent)
    await tool_fns(mgr, bridge, ch, reg)["delegate"]({"agent": "a", "task": "t"})
    job = mgr.store.list()[0]
    await mgr.wait(job.id)
    await router.handle(msg("T1", "more please"))
    assert sent == [(job.id, "more please")] and "Sent." in ch.texts("T1") and agent.prompts == []
    await router.handle(msg("D1", "hello"))
    assert agent.prompts == ["hello"]


async def test_on_finished_variants(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path)
    j = mgr.store.create("a", "t", "fake", "D1", "T1")
    bridge.register(j)
    await bridge.on_finished(mgr.store.update(j.id, status="failed", error="boom"))
    await bridge.on_finished(mgr.store.update(j.id, status="cancelled"))
    assert "Failed: boom" in ch.texts("T1") and "Cancelled." in ch.texts("T1")
    assert any("⚠️" in t and "boom" in t for t in ch.texts("D1"))
    assert any("⏹️" in t for t in ch.texts("D1"))


async def test_commands_and_no_bridge(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, changes=False)
    router = make_router(bridge)
    await tool_fns(mgr, bridge, ch, reg)["delegate"]({"agent": "a", "task": "t"})
    job = mgr.store.list()[0]
    await mgr.wait(job.id)
    await router.handle(msg("D1", "/tasks"))
    assert job.id in ch.sent[-1][1]
    await router.handle(msg("D1", f"/cancel {job.id}"))
    assert ch.sent[-1][1] == "No such active task."

    agent = Agent()
    plain = Router(agent, {"fake": ch}, {"fake": {"u"}})
    await plain.handle(msg("T1", "hello"))
    await plain.handle(msg("D1", "/tasks"))
    assert agent.prompts == ["hello", "/tasks"]
