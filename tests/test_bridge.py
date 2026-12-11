import asyncio
from contextlib import asynccontextmanager

from fakes import FakeAgent

from personal_claude_assistant.core.interfaces import IncomingMessage, OutgoingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.delegation.bridge import NO_ANSWER, ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec, Rule
from personal_claude_assistant.delegation.store import JobStore


class Chan:
    name = "fake"

    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list[str], object]] = []
        self.progress_calls: list[tuple] = []
        self.n = 0

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))
        self.n += 1
        return [f"m{self.n}"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield

    async def ask_buttons(self, chat_id, text, options, on_choice, timeout=600):
        self.buttons.append((chat_id, text, options, on_choice))

    async def progress(self, chat_id, job_id, agent, state, elapsed=0, done=False):
        self.progress_calls.append((chat_id, job_id, agent, state, done))

    def texts(self, chat_id):
        return [t for c, t in self.sent if c == chat_id]

    def id_of(self, fragment):
        return next(f"m{i + 1}" for i, (_, t) in enumerate(self.sent) if fragment in t)


def build(tmp_path, runner=None, **bridge_kw):
    ch = Chan()
    bridge = ChatBridge({"fake": ch}, **bridge_kw)
    bridge.lang = "en"
    folder = tmp_path / "p"
    folder.mkdir(exist_ok=True)
    reg = {"a": AgentSpec(name="a", path=folder, description="d")}

    async def default(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.1, summary="all done")

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner or default)
    bridge.manager = mgr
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


def msg(chat, text, reply=None):
    return IncomingMessage(channel="fake", chat_id=chat, user_id="u", text=text, reply_to_id=reply)


def make_router(bridge, agent=None):
    return Router(agent or FakeAgent(reply="hi"), {"fake": bridge.channels["fake"]}, {"fake": {"u"}}, bridge)


def out(res):
    return res["content"][0]["text"]


async def test_delegate_starts_without_confirmation(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path)
    fns = tool_fns(mgr, bridge, ch, reg)
    r = out(await fns["delegate"]({"agent": "a", "task": "do x"}))
    assert r.startswith("Started task") and not ch.buttons
    job = mgr.store.list()[0]
    pre = "A: "
    assert ch.progress_calls[0] == ("D1", job.id, "A", "Starting", False)  # an entry, not a message
    assert not any("started" in t or "▶" in t for t in ch.texts("D1"))
    await mgr.wait(job.id)
    assert f"{pre}all done" in ch.texts("D1")
    assert ch.progress_calls[-1] == ("D1", job.id, "A", "Done", True)
    assert "Unknown agent" in out(await fns["delegate"]({"agent": "zz", "task": "t"}))
    assert "done" in out(await fns["list_tasks"]({}))
    assert out(await fns["cancel_task"]({"id": "nope"})) == "No such active task."
    mgr.limits.daily_budget_usd = 0.05  # ledger has 0.1 from the run
    assert "budget" in out(await fns["delegate"]({"agent": "a", "task": "t"}))


async def test_reply_to_question_resolves(tmp_path):
    release = asyncio.Event()
    answers = []

    async def runner(job, spec, prompt, hooks):
        answers.append(await hooks.ask_user("which?"))
        release.set()
        return RunOutcome("s", 1, 0.0, summary="ok")

    ch, bridge, mgr, reg = build(tmp_path, runner)
    agent = FakeAgent(reply="hi")
    router = make_router(bridge, agent)
    await tool_fns(mgr, bridge, ch, reg)["delegate"]({"agent": "a", "task": "t"})
    await asyncio.sleep(0.05)
    assert "A asks\nwhich?" in ch.texts("D1")
    await router.handle(msg("D1", "no reply"))  # plain message goes to the master
    assert agent.texts == ["no reply"] and not release.is_set()
    await router.handle(msg("D1", "blue", reply=ch.id_of("which?")))
    await release.wait()
    assert answers == ["blue"] and agent.texts == ["no reply"]


async def test_ask_user_timeout(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, ask_timeout=0.05)
    job = mgr.store.create("a", "t", "fake", "D1")
    assert await bridge.ask_user(job, "q?") == NO_ANSWER


async def test_approval(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path, approval_timeout=0.05)
    job = mgr.store.create("a", "t", "fake", "D1")
    cases = (("Allow", "allow"), ("Allow for this task", "allow_rest"), ("Deny", "deny"))
    for label, expected in cases:
        ch.buttons.clear()
        task = asyncio.create_task(bridge.request_approval(job, "Bash", {"command": "x" * 500}))
        await asyncio.sleep(0.01)
        chat, text, opts, cb = ch.buttons[0]
        assert chat == "D1" and opts == ["Allow", "Allow for this task", "Deny"]
        assert text.startswith("A wants to run a command\nxxx") and "{" not in text and len(text) < 280
        await cb(label)
        assert await task == expected
    assert await bridge.request_approval(job, "Bash", {}) == "timeout"


async def test_reply_to_info_goes_to_manager(tmp_path):
    sent = []
    ch, bridge, mgr, reg = build(tmp_path)

    async def fake_send(job_id, text):
        sent.append((job_id, text))
        return "Sent."

    mgr.send = fake_send
    agent = FakeAgent(reply="hi")
    router = make_router(bridge, agent)
    await tool_fns(mgr, bridge, ch, reg)["delegate"]({"agent": "a", "task": "t"})
    job = mgr.store.list()[0]
    await mgr.wait(job.id)
    for fragment in ("all done",):
        await router.handle(msg("D1", "more please", reply=ch.id_of(fragment)))
    assert sent == [(job.id, "more please")] and agent.texts == []
    assert "A: Sent." in ch.texts("D1")
    await router.handle(msg("D1", "hello"))
    await router.handle(msg("D1", "hi", reply="unknown"))
    assert agent.texts == ["hello", "hi"]


async def test_on_finished_variants(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path)
    j = mgr.store.create("a", "t", "fake", "D1")
    await bridge.on_finished(mgr.store.update(j.id, status="failed", error="boom"))
    await bridge.on_finished(mgr.store.update(j.id, status="cancelled"))
    assert "A: failed: boom" in ch.texts("D1")
    assert "A: cancelled" in ch.texts("D1")
    err = "CLIJSONDecodeError: Failed to decode JSON: JSON message exceeded maximum buffer size of 1048576"
    await bridge.on_finished(mgr.store.update(j.id, status="failed", error=err + "\nTraceback ..."))
    last = ch.texts("D1")[-1]
    assert "failed: CLIJSONDecodeError" in last and "file too large to read at once" in last
    assert "Traceback" not in last


async def test_commands_and_no_bridge(tmp_path):
    ch, bridge, mgr, reg = build(tmp_path)
    mgr.registry["a"].rules = [Rule(tool="Read", action="allow", inside_folder=True)]
    router = make_router(bridge)
    await tool_fns(mgr, bridge, ch, reg)["delegate"]({"agent": "a", "task": "t"})
    job = mgr.store.list()[0]
    await mgr.wait(job.id)
    await router.handle(msg("D1", "/tasks"))
    assert job.id in ch.sent[-1][1]
    await router.handle(msg("D1", "/rules"))
    rules = ch.sent[-1][1]
    assert "Default: confirm" in rules and "allow Read (inside folder)" in rules and "Jarvis" in rules
    await router.handle(msg("D1", f"/cancel {job.id}"))
    assert ch.sent[-1][1] == "No such active task."

    agent = FakeAgent(reply="hi")
    plain = Router(agent, {"fake": ch}, {"fake": {"u"}})
    await plain.handle(msg("T1", "hello"))
    await plain.handle(msg("D1", "/tasks"))
    assert agent.texts == ["hello", "/tasks"]


async def test_bridge_restart_messages(tmp_path):
    ch, bridge, mgr, _ = build(tmp_path)

    async def send_actions(chat_id, text, labels, on_action, reply_to=None, **kw):
        ch.buttons.append((chat_id, text, labels, on_action))
        return await ch.send(OutgoingMessage(chat_id, text))

    ch.send_actions = send_actions
    job = mgr.store.create("a", "mail", "fake", "D1")
    mgr.store.update(job.id, status="interrupted", interrupted_from="waiting", sdk_session_id="s")
    lost = mgr.store.create("a", "other", "fake", "D1")
    mgr.store.update(lost.id, status="interrupted", interrupted_from="running", checkpoint="reading a.md")
    await mgr.resume_interrupted()
    await mgr.wait(job.id)
    texts = ch.texts("D1")
    assert "A: resumed after restart" in texts
    assert any("all done" in t for t in texts)
    # the running job (on_restart: ask) gets a Retry / Drop card
    chat, text, options, on_choice = next(b for b in ch.buttons if "restart" in b[1])
    assert "stopped by a restart" in text and "reading a.md" in text and options == ["Retry", "Drop"]
    await on_choice("Retry")
    await mgr.wait(lost.id)
    assert mgr.store.get(lost.id).status == "done"
    await on_choice("Drop")  # same group: the first click closed both
    assert mgr.store.get(lost.id).status == "done"


async def test_interrupted_card_buttons_survive_a_restart(tmp_path):
    from personal_claude_assistant.core import actions as acts

    acts.set_registry(acts.ActionRegistry(tmp_path / "actions.db"))
    try:
        ch, bridge, mgr, _ = build(tmp_path)
        job = mgr.store.create("a", "mail", "fake", "D1")
        mgr.store.update(job.id, status="interrupted", interrupted_from="running")
        await mgr.resume_interrupted()
        assert mgr.store.get(job.id).recovery == "interrupted"
        # a new process: fresh bridge + manager, the stored Drop button still works
        ch2, bridge2, mgr2, _ = build(tmp_path)
        assert await mgr2.resume_interrupted() == []  # no second card
        rows = acts.registry()._db.execute("SELECT id, kind FROM actions").fetchall()
        drop = next(i for i, k in rows if k == "delegation.interrupted_drop")
        assert await acts.registry().run(drop) == "ok"
        assert mgr2.store.get(job.id).status == "cancelled"
        assert any("Dropped" in t for t in ch2.texts("D1"))
        retry = next(i for i, k in rows if k == "delegation.interrupted_retry")
        assert await acts.registry().run(retry) == "used"
    finally:
        acts.set_registry(None)


async def test_stored_prompt_buttons_only_resolve_a_live_unanswered_prompt(tmp_path):
    """After a restart the stored button must not answer a prompt that is gone, answered or unknown."""
    from types import SimpleNamespace

    _, bridge, mgr, _ = build(tmp_path)
    got: list[str] = []

    async def resolve(label):
        got.append(label)

    pending = SimpleNamespace(resolve=resolve, answered=False, options=["Yes", "No"])
    live = {"j1": pending}
    mgr.live = SimpleNamespace(pending=lambda job: live.get(job))

    def payload(job="j1", label="Yes"):
        return {"job": job, "label": label}

    assert not bridge._answer_alive(payload("gone"))  # no live pending prompt (e.g. restarted)
    assert not bridge._answer_alive(payload(label="Maybe"))  # label is not an option
    await bridge._answer_stored(payload("gone"))
    await bridge._answer_stored(payload(label="Maybe"))
    assert got == []
    assert bridge._answer_alive(payload())
    await bridge._answer_stored(payload())
    assert got == ["Yes"]
    pending.answered = True  # already answered: the same button is dead now
    assert not bridge._answer_alive(payload())
    await bridge._answer_stored(payload())
    assert got == ["Yes"]
    bridge.manager = None
    assert not bridge._answer_alive(payload())
