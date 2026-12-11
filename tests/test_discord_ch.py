"""DiscordChannel.start(): survives discord.py's reconnect crash when the gateway never opened."""

from __future__ import annotations

import pytest

from personal_claude_assistant.channels import discord_ch
from personal_claude_assistant.channels.discord_ch import DiscordChannel
from personal_claude_assistant.config import DiscordConfig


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
