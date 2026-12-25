"""task_status / task_retry / task_repost_prompt tools, the pending-prompt record and the job watchdog."""

import asyncio
from contextlib import asynccontextmanager

from fakes import Clock

from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentSpec
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.delegation.watchdog import Watchdog, WatchdogConfig
from personal_claude_assistant.tools.tasks import TASKS_HINT, agents_prompt


class Chan:
    """Fake channel with one-shot buttons that return ids, close_actions and edit."""

    def __init__(self, name):
        self.name = name
        self.sent: list[tuple[str, str]] = []
        self.buttons: dict[str, object] = {}
        self.closed: list[str] = []
        self.edits: list[tuple[str, str]] = []

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))
        return [f"{self.name}{len(self.sent)}"]

    async def send_actions(self, chat_id, text, actions, on_action, timeout=86400, once=False, **kw):
        ids = await self.send(type("M", (), {"chat_id": chat_id, "text": text})())
        self.buttons[ids[-1]] = on_action
        return ids

    async def ask_buttons(self, chat_id, text, options, on_choice, timeout=600):
        raise AssertionError("send_actions expected")

    async def close_actions(self, chat_id, message_id):
        self.closed.append(message_id)

    async def edit(self, chat_id, message_id, text):
        self.edits.append((message_id, text))
        return True

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


def build(tmp_path, runner):
    origin, app = Chan("d"), Chan("a")
    bridge = ChatBridge({"disc": origin, "app": app})
    bridge.notify_route = lambda: ("app", "A1")
    folder = tmp_path / "p"
    folder.mkdir(exist_ok=True)
    spec = AgentSpec(name="jobhunt", path=folder, description="d", models={"scan": "m", "apply": "m"})
    reg = {"jobhunt": spec}
    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    clock = Clock(1000.0)
    mgr.live.clock = clock
    return origin, app, bridge, mgr, reg, clock


def tool_fns(mgr, bridge, reg):
    import personal_claude_assistant.tools.tasks as t

    captured = {}
    orig = t.create_sdk_mcp_server
    t.create_sdk_mcp_server = lambda name, tools: captured.update({x.name: x.handler for x in tools}) or {}
    try:
        t.create_task_tools(mgr, bridge, bridge.channels, reg, "disc", "D1")
    finally:
        t.create_sdk_mcp_server = orig
    return captured


def text(res):
    return res["content"][0]["text"]


def approval_runner(answers):
    async def runner(job, spec, prompt, hooks):
        await hooks.on_tool("Read", {"file_path": "/x/search.md"})
        call = {"command": "rm -rf build", "description": "clean"}
        answers.append(await hooks.request_approval("Bash", call))
        return RunOutcome("s", 1, 0.01, summary="ok")

    return runner


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_status_shows_what_and_where_a_job_waits(tmp_path):
    answers = []
    origin, app, bridge, mgr, reg, clock = build(tmp_path, approval_runner(answers))
    fns = tool_fns(mgr, bridge, reg)
    job = await mgr.start("jobhunt", "scan new postings", "disc", "D1", mode="scan")
    await settle()
    clock.mins(2)
    out = text(await fns["task_status"]({}))
    assert f"{job.id} jobhunt [scan] waiting" in out
    assert "reading search.md" in out
    assert "approval of Bash (command=rm -rf build; description=clean)" in out
    assert "waiting 2m00s" in out and "posted in disc message d1 (buttons open" in out
    p = mgr.live.get(job.id)["pending"]
    assert p["channel"] == "disc" and p["message_id"] == "d1" and p["buttons_open"]
    assert text(await fns["task_status"]({"id": "nope"})) == "Unknown task."
    await origin.buttons["d1"]("Allow")
    await mgr.wait(job.id)
    assert answers == ["allow"] and mgr.live.get(job.id)["pending"] is None
    assert text(await fns["task_status"]({})) == "No active tasks."


async def test_repost_moves_the_card_to_the_notify_target(tmp_path):
    answers = []
    origin, app, bridge, mgr, reg, clock = build(tmp_path, approval_runner(answers))
    fns = tool_fns(mgr, bridge, reg)
    job = await mgr.start("jobhunt", "scan", "disc", "D1")
    await settle()
    out = text(await fns["task_repost_prompt"]({"id": job.id}))
    assert "to app" in out
    assert app.sent[-1][0] == "A1" and "Jobhunt möchte einen Befehl ausführen" in app.sent[-1][1]
    assert origin.closed == ["d1"] and "re-posted" in origin.edits[-1][1]
    p = mgr.live.get(job.id)["pending"]
    assert (p["channel"], p["message_id"], p["reposts"]) == ("app", "a1", 1)
    await app.buttons["a1"]("Deny")
    await mgr.wait(job.id)
    assert answers == ["deny"]
    assert "not waiting" in text(await fns["task_repost_prompt"]({"id": job.id}))


async def test_repost_question_and_reply_to_new_card(tmp_path):
    answers = []

    async def runner(job, spec, prompt, hooks):
        answers.append(await hooks.ask_user("Which city?"))
        return RunOutcome("s", 1, 0.01, summary="ok")

    origin, app, bridge, mgr, reg, clock = build(tmp_path, runner)
    fns = tool_fns(mgr, bridge, reg)
    job = await mgr.start("jobhunt", "scan", "disc", "D1")
    await settle()
    assert "answer: Which city?" in text(await fns["task_status"]({"id": job.id}))
    await fns["task_repost_prompt"]({"id": job.id})
    assert "Which city?" in app.sent[-1][1]
    msg = IncomingMessage("app", "A1", "u", "Berlin", reply_to_id="a1")
    assert await bridge.try_route(msg)
    await mgr.wait(job.id)
    assert answers == ["Berlin"]


async def test_retry_restarts_same_agent_with_corrections(tmp_path):
    gate = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        await gate.wait()
        return RunOutcome("s", 1, 0.01, summary="ok")

    origin, app, bridge, mgr, reg, clock = build(tmp_path, runner)
    fns = tool_fns(mgr, bridge, reg)
    job = await mgr.start("jobhunt", "scan postings\nScope: berlin", "disc", "D1", mode="scan")
    await settle()
    out = text(await fns["task_retry"]({"id": job.id, "mode": "apply", "goal": "apply to the top 3"}))
    assert out.startswith("Restarted as task") and "mode apply" in out
    assert mgr.store.get(job.id).status == "cancelled"
    new = mgr.store.list(active_only=True)[0]
    assert new.agent == "jobhunt" and new.mode == "apply" and new.task == "apply to the top 3\nScope: berlin"
    assert (new.origin_channel, new.origin_chat_id) == ("disc", "D1")
    assert "has no mode" in text(await fns["task_retry"]({"id": new.id, "mode": "zzz"}))
    assert mgr.store.get(new.id).status in ("queued", "running")  # bad mode: not cancelled
    gate.set()
    await mgr.wait(new.id)
    same = text(await fns["task_retry"]({"id": new.id}))
    again = mgr.store.list(active_only=True)[0]
    assert again.id in same and again.mode == "apply" and again.task == new.task
    await mgr.wait(again.id)
    assert text(await fns["task_retry"]({"id": "nope"})) == "Unknown task."


async def test_watchdog_reminds_once_then_cancels_waiting(tmp_path):
    origin, app, bridge, mgr, reg, clock = build(tmp_path, approval_runner([]))
    notes = []

    async def note(t):
        notes.append(t)

    dog = Watchdog(mgr, WatchdogConfig(), note, bridge.repost)
    job = await mgr.start("jobhunt", "scan", "disc", "D1")
    await settle()
    clock.mins(2)
    assert await dog.tick() == []
    clock.mins(2)
    assert await dog.tick() == [f"remind {job.id}"]
    assert notes == [f"jobhunt ({job.id}) is waiting for your approval: Bash"]
    assert "Jobhunt möchte einen Befehl ausführen" in app.sent[-1][1] and origin.closed == ["d1"]
    clock.mins(5)
    assert await dog.tick() == [] and len(notes) == 1
    clock.mins(22)  # 31 min waiting
    assert await dog.tick() == [f"cancel-waiting {job.id}"]
    assert mgr.store.get(job.id).status == "cancelled"
    assert "cancelled" in notes[-1] and "retry" in notes[-1]


async def test_watchdog_cancels_stalled_running_job(tmp_path):
    stuck = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        await hooks.on_tool("WebFetch", {"url": "https://example.com/x"})
        await stuck.wait()
        return RunOutcome("s", 1, 0.01, summary="ok")

    origin, app, bridge, mgr, reg, clock = build(tmp_path, runner)
    notes = []

    async def note(t):
        notes.append(t)

    dog = Watchdog(mgr, WatchdogConfig(stalled_min=10), note)
    job = await mgr.start("jobhunt", "scan", "disc", "D1")
    await settle()
    clock.mins(9)
    assert await dog.tick() == []
    mgr.live.message(job.id, "still working")  # SDK activity resets the stall timer
    clock.mins(9)
    assert await dog.tick() == []
    clock.mins(2)
    assert await dog.tick() == [f"cancel-stalled {job.id}"]
    assert mgr.store.get(job.id).status == "cancelled"
    assert notes == [f"jobhunt ({job.id}) stalled (no activity for 11 min), cancelled; say 'retry' to rerun."]


async def test_watchdog_does_not_count_the_time_the_machine_slept(tmp_path):
    """The lid was closed for 8 hours: the wall clock jumps, the job could not work meanwhile."""
    stuck = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        await hooks.on_tool("WebFetch", {"url": "https://example.com/x"})
        await stuck.wait()
        return RunOutcome("s", 1, 0.01, summary="ok")

    origin, app, bridge, mgr, reg, clock = build(tmp_path, runner)
    dog = Watchdog(mgr, WatchdogConfig(stalled_min=10, interval_s=0.01))
    done, stop = [], asyncio.Event()
    tick = dog.tick

    async def spy():
        done.append(await tick())
        return done[-1]

    dog.tick = spy

    async def ticks(n):
        goal = len(done) + n
        while len(done) < goal:
            await asyncio.sleep(0.005)

    job = await mgr.start("jobhunt", "scan", "disc", "D1")
    await settle()
    loop = asyncio.create_task(dog.run(stop))
    await ticks(2)
    clock.mins(8 * 60)
    await ticks(3)
    assert not any(done) and mgr.store.get(job.id).status == "running"
    stop.set()
    await loop
    clock.mins(9)  # awake again: ten idle minutes still count
    assert await tick() == []
    clock.mins(2)
    assert await tick() == [f"cancel-stalled {job.id}"]


def test_prompt_tells_jarvis_to_act_on_stuck_tasks():
    text = agents_prompt({})
    assert TASKS_HINT in text and "task_status" in text and "typical" in text


async def test_fanout_close_actions_closes_every_copy():
    from personal_claude_assistant.core.notify import FanoutChannel, Target

    a, b = Chan("a"), Chan("b")
    fan = FanoutChannel({"app": a, "web": b}, lambda: [Target("app", "A1"), Target("web", "W1")])

    async def choice(label):
        pass

    ids = await fan.send_actions("main", "Allow?", ["Allow"], choice, once=True)
    await fan.close_actions("main", ids[0])
    assert a.closed == ["a1"] and b.closed == ["b1"]
