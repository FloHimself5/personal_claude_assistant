"""Durable card actions (core/actions.py): stored buttons survive a restart, answer once, expire."""

from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest

from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.channels.discord_cards import build_view
from personal_claude_assistant.channels.discord_ch import DiscordChannel
from personal_claude_assistant.config import DiscordConfig
from personal_claude_assistant.core import actions as A
from personal_claude_assistant.core.interfaces import Card, CardButton, send_with_actions

USER = "u1"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def reg(tmp_path):
    clock = Clock()
    r = A.ActionRegistry(tmp_path / "actions.db", clock=clock)
    old = A._registry
    A.set_registry(r)
    yield r
    A.set_registry(old)


@pytest.fixture
def done():
    got: list[dict] = []

    async def save(p):
        got.append({"save": p})

    async def discard(p):
        got.append({"discard": p})

    A.register_action("test.save", save)
    A.register_action("test.discard", discard)
    return got


def restart(reg: A.ActionRegistry, tmp_path) -> A.ActionRegistry:
    """A new registry on the same file (what a server restart does)."""
    new = A.ActionRegistry(tmp_path / "actions.db", clock=reg.clock)
    A.set_registry(new)
    return new


async def test_action_survives_a_restart(reg, done, tmp_path):
    aid = reg.create("test.save", {"receipt": "r1"})
    new = restart(reg, tmp_path)
    assert new.state(aid) == "ok"
    assert await new.run(aid) == "ok"
    assert done == [{"save": {"receipt": "r1"}}]


async def test_used_once_with_its_group(reg, done):
    acts = A.durable_choices({"Save": ("test.save", {"r": 1}), "Discard": ("test.discard", {"r": 1})})
    await acts["Save"]()
    await acts["Save"]()
    await acts["Discard"]()
    assert done == [{"save": {"r": 1}}]
    assert reg.state(acts["Discard"].action_id) == "used"
    assert A.message_for("used") == "Already done."


async def test_expiry_and_unknown(reg, done):
    aid = reg.create("test.save", {}, ttl=60)
    reg.clock.t += 61
    assert reg.state(aid) == "expired" and await reg.run(aid) == "expired"
    assert reg.state("nope") == "unknown" and done == []
    assert "ask again" in A.message_for("expired")
    reg.clock.t += A.KEEP_AFTER + 10
    assert reg.prune() == 1 and reg.state(aid) == "unknown"


async def test_alive_false_means_expired_but_live_callback_still_runs(reg):
    ran: list[str] = []

    async def handler(p):
        ran.append("handler")

    async def live():
        ran.append("live")

    A.register_action("test.waiting", handler, alive=lambda p: False)
    a = A.durable("test.waiting", {})
    assert reg.state(a.action_id) == "expired"  # after a restart: nothing waits any more
    b = A.DurableAction(a.action_id, live)
    await b()  # in the same process the in-memory callback still works
    assert ran == ["live"]


# --- app channel ----------------------------------------------------------------------------------


async def test_app_button_resolves_after_restart(reg, done, tmp_path):
    ch = AppChannel(AppLog(tmp_path / "app.db"), USER)
    acts = A.durable_choices({"Save": ("test.save", {"r": "x"}), "Discard": ("test.discard", {"r": "x"})})
    card = Card(title="Receipt: Shop 1,00 EUR")
    (mid,) = await send_with_actions(ch, ch.chat_id, "Receipt", acts, card=card, once=True)
    restart(reg, tmp_path)
    ch2 = AppChannel(AppLog(tmp_path / "app.db"), USER)  # in-memory callbacks are gone
    assert ch2.actionable(mid)  # still listed in the inbox
    assert await ch2.click(USER, mid, "Save") == "ok"
    await ch2.drain()
    assert done == [{"save": {"r": "x"}}]
    assert await ch2.click(USER, mid, "Discard") == "used"
    assert not ch2.actionable(mid)


async def test_app_expired_durable_button(reg, done, tmp_path):
    ch = AppChannel(AppLog(tmp_path / "app.db"), USER)
    acts = {"Save": A.durable("test.save", {}, ttl=60)}
    (mid,) = await send_with_actions(ch, ch.chat_id, "Receipt", acts, card=Card(title="R"))
    reg.clock.t += 61
    ch2 = AppChannel(AppLog(tmp_path / "app.db"), USER)
    assert await ch2.click(USER, mid, "Save") == "expired" and done == []


async def test_app_live_click_marks_the_stored_action_used(reg, done, tmp_path):
    ch = AppChannel(AppLog(tmp_path / "app.db"), USER)
    acts = A.durable_choices({"Save": ("test.save", {}), "Discard": ("test.discard", {})})
    (mid,) = await send_with_actions(ch, ch.chat_id, "R", acts, card=Card(title="R"))
    assert await ch.click(USER, mid, "Save") == "ok"
    await ch.drain()
    assert done == [{"save": {}}]
    assert reg.state(acts["Discard"].action_id) == "used"


# --- discord ----------------------------------------------------------------------------------------


class FakeResponse:
    def __init__(self) -> None:
        self.deferred = False
        self.messages: list[tuple[str, bool]] = []

    async def defer(self, **kw):
        self.deferred = True

    async def send_message(self, text, ephemeral=False):
        self.messages.append((text, ephemeral))


def interaction(custom_id: str, user_id: int = 1):
    return SimpleNamespace(
        type=discord.InteractionType.component,
        data={"custom_id": custom_id},
        user=SimpleNamespace(id=user_id),
        response=FakeResponse(),
        followup=SimpleNamespace(send=None),
    )


def test_discord_durable_buttons_get_stable_custom_ids():
    card = Card(title="R", buttons=[CardButton("Save"), CardButton("Discard")])
    view = build_view(card, card.buttons, custom_ids={"Save": "jact:abc"})
    ids = [i.custom_id for i in view.walk_children() if isinstance(i, discord.ui.Button)]
    assert ids[0] == "jact:abc" and not ids[1].startswith("jact:")


async def test_discord_click_after_restart(reg, done, tmp_path):
    acts = A.durable_choices({"Save": ("test.save", {"r": 2}), "Discard": ("test.discard", {"r": 2})})
    restart(reg, tmp_path)
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    it = interaction(A.DURABLE_ID_PREFIX + acts["Save"].action_id)
    await ch.on_interaction(it)
    assert it.response.deferred and done == [{"save": {"r": 2}}]
    again = interaction(A.DURABLE_ID_PREFIX + acts["Discard"].action_id)
    await ch.on_interaction(again)
    assert again.response.messages == [("Already done.", True)] and len(done) == 1
    stranger = interaction(A.DURABLE_ID_PREFIX + acts["Save"].action_id, user_id=9)
    await ch.on_interaction(stranger)
    assert stranger.response.messages == [("Not for you.", True)]


async def test_discord_live_view_handles_its_own_clicks(reg, done):
    a = A.durable("test.save", {})
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    ch._live_ids.add(A.DURABLE_ID_PREFIX + a.action_id)
    it = interaction(A.DURABLE_ID_PREFIX + a.action_id)
    await ch.on_interaction(it)
    assert not it.response.deferred and done == []
