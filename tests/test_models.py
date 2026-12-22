"""Model names: aliases resolve to full IDs on every path that starts a model run."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
from fakes import FakeSDKClient

import personal_claude_assistant.core.agent as agent_mod
import personal_claude_assistant.delegation.manager as manager_mod
from personal_claude_assistant.config import AgentConfig, DelegationConfig, NightShiftConfig, Settings
from personal_claude_assistant.core.agent import MasterAgent
from personal_claude_assistant.core.models import (
    Answered,
    newer_default,
    outdated_models,
    parse_model,
    resolve_model,
)
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunHooks
from personal_claude_assistant.delegation.registry import AgentSpec, model_for
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.doctor import build_checks
from personal_claude_assistant.doctor.service import is_system_check
from personal_claude_assistant.usage.events import UsageStore

TABLE = {"sonnet": "claude-sonnet-9-1"}


def result(**kw):
    base = dict(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="sid",
        total_cost_usd=0.01,
        usage={"input_tokens": 1, "output_tokens": 1},
        result="ok",
    )
    return ResultMessage(**{**base, **kw})


def fake_client(answered: str | None = None):
    """A client class that records its options and answers as `answered`."""

    class Client(FakeSDKClient):
        seen: list = []

        def __init__(self, options=None):
            super().__init__(options)
            type(self).seen.append(options)

        async def receive_response(self):
            if answered:
                yield AssistantMessage(content=[TextBlock("ok")], model=answered)
            yield result()

    return Client


def test_resolve_model():
    assert resolve_model("sonnet") == "claude-sonnet-5-6" and resolve_model("opus") == "claude-opus-5-6"
    assert resolve_model(" Sonnet ", TABLE) == "claude-sonnet-9-1"  # the config's table wins
    assert resolve_model("opus", TABLE) == "claude-opus-5-6"  # not in the table: the default, not the CLI's
    assert resolve_model("sonnet[1m]") == "claude-sonnet-5-6[1m]"
    assert resolve_model("claude-sonnet-5-5", TABLE) == "claude-sonnet-5-5"  # a pinned ID stays
    assert resolve_model(None) is None and resolve_model("") is None


def test_generations():
    assert parse_model("claude-haiku-5-5-20260901") == ("haiku", (5, 5))
    assert parse_model("claude-opus-5-20260901") == ("opus", (5, 0))
    assert parse_model("sonnet") is None
    assert newer_default("claude-sonnet-5-5") == "claude-sonnet-5-6"
    assert newer_default("claude-opus-5-5[1m]") == "claude-opus-5-6"
    assert newer_default("claude-sonnet-5-6") is None and newer_default("claude-sonnet-9-0") is None
    assert newer_default("other") is None and newer_default(None) is None


@pytest.mark.parametrize("name", ["sonnet", "opus", "haiku"])
def test_delegated_agents_get_full_ids(tmp_path, name):
    spec = AgentSpec(name="a", path=tmp_path, model=name, models={"deep": "opus"})
    mgr = JobManager(
        {"a": spec}, JobStore(tmp_path / "s.db"), DelegationLimits(models=DelegationConfig().models), None
    )
    for mode, want in ((None, resolve_model(name)), ("deep", "claude-opus-5-6")):
        opts = mgr._build_options(
            SimpleNamespace(id="1", mode=mode, sdk_session_id=None), spec, RunHooks(None, None)
        )
        assert opts.model == want and opts.model.startswith("claude-")
    assert model_for(spec, "deep", {"opus": "claude-opus-9-1"}) == "claude-opus-9-1"


async def test_chat_oneshot_and_summary_get_full_ids(tmp_path, monkeypatch):
    client = fake_client()
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", client)
    cfg = AgentConfig(workspace=tmp_path / "ws", model="sonnet", models=TABLE)
    agent = MasterAgent(cfg, SessionStore(tmp_path / "s.db"))
    await agent.run("k", "hi")
    await agent.oneshot("x", source="s", ref="r", model="opus", minimal=True)
    await agent.oneshot("x", source="s", ref="r", minimal=True)
    assert [o.model for o in client.seen] == ["claude-sonnet-9-1", "claude-opus-5-6", "claude-sonnet-9-1"]
    assert agent._summary_model("k") == "claude-haiku-5-5"


def test_a_chat_choice_follows_the_config(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    old = MasterAgent(AgentConfig(workspace=tmp_path, models={"sonnet": "claude-sonnet-5-5"}), store)
    assert old.set_model("k", "Sonnet") == "claude-sonnet-5-5"
    assert MasterAgent(AgentConfig(workspace=tmp_path), store).current_model("k") == "claude-sonnet-5-6"


async def test_memo_passes_a_full_id_on(tmp_path):
    from personal_claude_assistant.memo.feature import MemoFeature

    seen = []

    async def oneshot(prompt, **kw):
        seen.append(kw["model"])

    feat = MemoFeature()
    feat.ctx = SimpleNamespace(agent=SimpleNamespace(oneshot=oneshot))
    for name in ("claude-opus-5-6", "sonnet", ""):
        feat.cfg = SimpleNamespace(model=name)
        await feat._ask("x")
    assert seen == ["claude-opus-5-6", "sonnet", None]  # the agent resolves the alias


def test_night_shift_model(tmp_path):
    from personal_claude_assistant.nightshift.feature import NightShiftFeature

    async def send(*a, **k): ...

    settings = SimpleNamespace(
        delegation=DelegationConfig(),
        base_dir=tmp_path,
        data_dir=tmp_path,
        logging=SimpleNamespace(dir=tmp_path),
        dashboard=SimpleNamespace(public_url=""),
    )
    cfg = NightShiftConfig(model="opus")
    svc = NightShiftFeature().build(
        SimpleNamespace(settings=settings, notify=SimpleNamespace(send=send)), cfg
    )
    assert svc.cfg.model == "claude-opus-5-6"


# --- which model really answered ----------------------------------------------------------------


def test_answered_ignores_helper_calls():
    a = Answered()
    a.see(AssistantMessage(content=[], model="claude-haiku-5-5", parent_tool_use_id="t1"))  # a sub-agent
    a.see(AssistantMessage(content=[], model="<synthetic>"))
    assert a.model is None
    usage = {"claude-haiku-5-5": {"outputTokens": 9}, "claude-opus-5-6": {"outputTokens": 90}}
    a.see(result(model_usage=usage))
    assert a.model == "claude-opus-5-6"  # only the result: the model that wrote the most
    a.see(AssistantMessage(content=[], model="claude-sonnet-5-6"))
    assert a.model == "claude-sonnet-5-6"


async def test_usage_and_status_show_the_answering_model(tmp_path, monkeypatch):
    db = tmp_path / "s.db"
    usage = UsageStore(db)
    cfg = AgentConfig(workspace=tmp_path / "ws", model="sonnet")
    agent = MasterAgent(cfg, SessionStore(db), usage_store=usage)
    assert agent.status("k").splitlines()[0] == "model: claude-sonnet-5-6"  # nothing ran yet

    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", fake_client("claude-sonnet-5-6"))
    await agent.run("k", "hi")
    assert agent.status("k").splitlines()[0] == "model: claude-sonnet-5-6 · last answer: claude-sonnet-5-6"

    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", fake_client("claude-sonnet-5-5"))
    await agent.run("k", "hi")
    row = usage.last_run("jarvis", "k")
    assert (row["model"], row["configured_model"]) == ("claude-sonnet-5-5", "claude-sonnet-5-6")
    line = agent.status("k").splitlines()[0]
    assert "last answer: claude-sonnet-5-5 ⚠️ configured was claude-sonnet-5-6" in line

    cfg.model = None
    await agent.oneshot("x", source="mail", ref="1", minimal=True)
    assert usage.last_run("mail", "1")["configured_model"] == ""


async def test_delegated_run_records_the_answering_model(tmp_path, monkeypatch):
    monkeypatch.setattr(manager_mod, "ClaudeSDKClient", fake_client("claude-opus-5-5"))
    spec = AgentSpec(name="a", path=tmp_path, model="opus")
    usage = UsageStore(tmp_path / "s.db")

    class Events:
        async def on_finished(self, job): ...

    store = JobStore(tmp_path / "s.db")
    mgr = JobManager({"a": spec}, store, DelegationLimits(), Events(), usage_store=usage)
    job = await mgr.start("a", "x", "fake", "1")
    await mgr.wait(job.id)
    row = usage.last_run("agent", job.id)
    assert (row["model"], row["configured_model"]) == ("claude-opus-5-5", "claude-opus-5-6")


def test_old_usage_database_is_migrated(tmp_path):
    db = tmp_path / "s.db"
    usage = UsageStore(db)
    usage._db.execute("ALTER TABLE usage_events DROP COLUMN configured_model")
    usage._db.commit()
    usage.close()
    usage = UsageStore(db)
    usage.record("jarvis", "k", "sonnet", {}, 0.1)
    assert usage.last_run("jarvis", "k")["configured_model"] is None
    assert usage.last_per_job(datetime.now(UTC) - timedelta(days=1)) == []  # unknown: never compared


async def test_doctor_models_check(tmp_path):
    settings = Settings(data_dir=tmp_path)
    usage, chats = UsageStore(tmp_path / "s.db"), SessionStore(tmp_path / "s.db")
    reg = {"mail": AgentSpec(name="mail", path=tmp_path, model="sonnet", models={"deep": "claude-opus-5-5"})}

    async def check(registry=None):
        kw = {"registry": registry, "usage_store": usage, "session_store": chats}
        return await build_checks(settings, {}, **kw)["Models"]()

    assert (await check()).ok and is_system_check("Models")
    usage.record("jarvis", "k", "claude-sonnet-5-6", {}, 0.1, answered="claude-sonnet-5-5")
    usage.record(
        "agent", "j", "claude-haiku-5-5", {}, 0.1, agent="mail", answered="claude-haiku-5-5-20260901"
    )
    c = await check()
    assert not c.ok and c.detail == "jarvis: configured claude-sonnet-5-6, answered by claude-sonnet-5-5"
    usage.record("jarvis", "k", None, {}, 0.1, answered="claude-opus-5-5")
    assert "no model set, Claude Code picked claude-opus-5-5" in (await check()).detail
    usage.record("jarvis", "k", "claude-sonnet-5-6", {}, 0.1, answered="claude-sonnet-5-6")
    assert (await check()).ok  # the newest run counts

    settings.agent.model = settings.delegation.models["sonnet"] = "claude-sonnet-5-5"
    chats.set_model("k", "claude-sonnet-5-5")
    detail = (await check(reg)).detail
    for part in ("agent.model: ", "delegation.models.sonnet: ", "agents.mail.models.deep: ", "/model choice"):
        assert part in detail
    assert outdated_models(Settings(data_dir=tmp_path)) == []  # the defaults are never outdated
