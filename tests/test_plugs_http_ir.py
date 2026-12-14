"""IR/RF blaster plugs (provider http_ir) against a fake HTTP transport."""

import httpx
import pytest

from personal_claude_assistant.config import PlugsConfig
from personal_claude_assistant.plugs.service import PlugService
from personal_claude_assistant.plugs.shelly import PlugError


def _svc(commands, calls):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(f"{req.method} {req.url.path}?{req.url.query.decode()}")
        return httpx.Response(500 if "bad" in req.url.path else 200)

    cfg = PlugsConfig(
        enabled=True,
        devices=[{"name": "Fan", "host": "192.0.2.20", "provider": "http_ir", "commands": commands}],
    )
    return PlugService(cfg, httpx.MockTransport(handler))


async def test_optimistic_on_off_toggle():
    calls: list[str] = []
    svc = _svc({"on": "/send/on?x=1", "off": {"method": "POST", "path": "/send/off"}}, calls)
    assert (await svc.status("Fan"))["on"] is False
    assert (await svc.set("Fan", True))["on"] is True
    assert (await svc.set("Fan", None))["on"] is False  # toggle falls back to on/off
    assert calls == ["GET /send/on?x=1", "POST /send/off?"]
    await svc.aclose()


async def test_toggle_only_and_errors():
    calls: list[str] = []
    svc = _svc({"toggle": "/send/t"}, calls)
    await svc.set("Fan", False)  # already off: nothing sent
    await svc.set("Fan", True)
    await svc.set("Fan", True)
    assert calls == ["GET /send/t?"]
    await svc.aclose()
    bad = _svc({"on": "/bad"}, [])
    with pytest.raises(PlugError):
        await bad.set("Fan", True)
    with pytest.raises(PlugError):
        await bad.set("Fan", False)
    await bad.aclose()
