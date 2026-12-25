"""DiscordChannel.start(): survives discord.py's reconnect crash when the gateway never opened."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord
import pytest

from personal_claude_assistant.channels import discord_ch
from personal_claude_assistant.channels.discord_ch import DiscordChannel
from personal_claude_assistant.config import DiscordConfig
from personal_claude_assistant.core.interfaces import ChannelRefused


class FakeClient:
    def __init__(self, connect_errors: list[BaseException], ws: object = None) -> None:
        self.connect_errors = connect_errors
        self.ws = ws
        self.closed = False
        self.logins = 0
        self.connects = 0

    async def __aenter__(self) -> FakeClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closed = True

    def is_closed(self) -> bool:
        return self.closed

    async def login(self, token: str) -> None:
        self.logins += 1

    async def connect(self, reconnect: bool = True) -> None:
        self.connects += 1
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        self.closed = True  # a clean return from connect() means the client was closed


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        calls.append(delay)

    monkeypatch.setattr(discord_ch.asyncio, "sleep", fake_sleep)
    return calls


async def _noop(msg: object) -> None:
    return None


async def test_start_retries_when_gateway_never_opened(sleeps: list[float]) -> None:
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    err = AttributeError("'NoneType' object has no attribute 'sequence'")
    ch.client = FakeClient([err, OSError("No route to host"), err])  # type: ignore[assignment]
    await ch.start(_noop)
    assert ch.client.connects == 4
    assert ch.client.logins == 1
    assert sleeps == [5.0, 10.0, 20.0]


async def test_start_reraises_attribute_error_with_live_ws(sleeps: list[float]) -> None:
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    ch.client = FakeClient([AttributeError("real bug")], ws=object())  # type: ignore[assignment]
    with pytest.raises(AttributeError, match="real bug"):
        await ch.start(_noop)
    assert sleeps == []


# --- refused token ------------------------------------------------------------------------------


class RefusingClient(FakeClient):
    """Discord answers the login with 401; the ready event never comes."""

    async def login(self, token: str) -> None:
        raise discord.LoginFailure("Improper token has been passed.")

    async def wait_until_ready(self) -> None:
        await asyncio.Event().wait()


def closed(code: int) -> discord.ConnectionClosed:
    return discord.ConnectionClosed(SimpleNamespace(close_code=code), shard_id=None, code=code)


async def test_refused_token_ends_the_waiting(sleeps: list[float]) -> None:
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    ch.client = RefusingClient([])  # type: ignore[assignment]
    waiting = [asyncio.create_task(ch.wait_ready()), asyncio.create_task(ch.find_text_channel("1", "x"))]
    await asyncio.wait(waiting, timeout=0.01)
    with pytest.raises(ChannelRefused, match="DISCORD_TOKEN"):
        await ch.start(_noop)
    assert sleeps == []
    await asyncio.wait_for(waiting[0], 1)  # nothing to wait for any more
    with pytest.raises(ChannelRefused):
        await asyncio.wait_for(waiting[1], 1)


@pytest.mark.parametrize(
    ("error", "says"),
    [(closed(4004), "DISCORD_TOKEN"), (discord.PrivilegedIntentsRequired(None), "Message Content")],
)
async def test_refused_by_the_gateway(sleeps: list[float], error: Exception, says: str) -> None:
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    ch.client = FakeClient([error])  # type: ignore[assignment]
    with pytest.raises(ChannelRefused, match=says):
        await ch.start(_noop)


async def test_other_gateway_errors_still_end_the_channel(sleeps: list[float]) -> None:
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    ch.client = FakeClient([closed(4000)])  # type: ignore[assignment]
    with pytest.raises(discord.ConnectionClosed):
        await ch.start(_noop)
