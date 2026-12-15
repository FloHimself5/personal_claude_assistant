"""Shelly plugs against a fake HTTP transport (no device)."""

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.config import PlugsConfig
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.plugs.feature import PlugsFeature
from personal_claude_assistant.plugs.service import PlugService
from personal_claude_assistant.plugs.shelly import PlugError, ShellyClient


class FakeShelly:
    """Gen3 RPC (or Gen1 when gen1=True) in memory; records requested paths."""

    def __init__(self, gen1: bool = False, down: bool = False) -> None:
        self.on, self.gen1, self.down, self.calls = False, gen1, down, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectTimeout("t")
        p, q = req.url.path, dict(req.url.params)
        self.calls.append(f"{p}?{req.url.query.decode()}")
        if self.gen1:
            if p == "/status":
                return httpx.Response(
                    200, json={"relays": [{"ison": self.on}], "meters": [{"power": 5, "total": 600}]}
                )
            if p == "/relay/0":
                self.on = q["turn"] == "on" if q["turn"] != "toggle" else not self.on
                return httpx.Response(200, json={"ison": self.on})
            return httpx.Response(404)
        if p == "/rpc/Shelly.GetDeviceInfo":
            return httpx.Response(200, json={"gen": 3, "model": "x"})
        if p == "/rpc/Switch.GetStatus":
            return httpx.Response(
                200,
                json={
                    "output": self.on,
                    "apower": 42.5,
                    "voltage": 230.1,
                    "current": 0.2,
                    "aenergy": {"total": 1500.0},
                },
            )
        if p == "/rpc/Switch.Set":
            self.on = q["on"] == "true"
        elif p == "/rpc/Switch.Toggle":
            self.on = not self.on
        else:
            return httpx.Response(404)
        return httpx.Response(200, json={"was_on": True})


def svc_for(fake, **dev):
    cfg = PlugsConfig(
        enabled=True,
        devices=[
            {"name": "Desk", "host": "plug.invalid", "aliases": ["lamp"], **dev},
            {"name": "Fridge", "host": "plug2.invalid", "critical": True},
        ],
    )
    return PlugService(cfg, httpx.MockTransport(fake))


async def test_client_status_set_toggle():
    fake = FakeShelly()
    c = ShellyClient("plug.invalid", transport=httpx.MockTransport(fake))
    await c.set(True)
    s = await c.status()
    assert (s.on, s.power_w, s.voltage_v, s.current_a, s.energy_wh) == (True, 42.5, 230.1, 0.2, 1500.0)
    await c.toggle()
    assert (await c.status()).on is False
    assert any("Switch.Set" in x and "on=true" in x for x in fake.calls)
    assert c.gen == 3


async def test_gen1_fallback():
    c = ShellyClient("plug.invalid", transport=httpx.MockTransport(FakeShelly(gen1=True)))
    await c.set(True)
    s = await c.status()
    assert c.gen == 1 and s.on and s.power_w == 5 and s.energy_wh == 10


async def test_unreachable_and_auth_errors():
    c = ShellyClient("plug.invalid", transport=httpx.MockTransport(FakeShelly(down=True)))
    with pytest.raises(PlugError, match="unreachable"):
        await c.status()
    c2 = ShellyClient("plug.invalid", gen=2, transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(PlugError, match="authentication"):
        await c2.status()


async def test_password_from_env_never_in_error(monkeypatch):
    monkeypatch.setenv("PLUG_PW", "s3cret")
    svc = svc_for(FakeShelly(down=True), password_env="PLUG_PW")
    r = await svc.status("desk")
    assert r["reachable"] is False and "unreachable" in r["error"] and "s3cret" not in str(r)


async def test_service_aliases_and_list():
    svc = svc_for(FakeShelly())
    assert svc.resolve("LAMP").name == "Desk"
    assert svc.resolve("fri").name == "Fridge"
    with pytest.raises(LookupError):
        svc.resolve("oven")
    rows = await svc.list()
    assert [r["name"] for r in rows] == ["Desk", "Fridge"]
    assert "42.5 W" in svc.line(rows[0]) and "1.50 kWh" in svc.line(rows[0])


async def test_critical_needs_confirm():
    fake = FakeShelly()
    fake.on = True
    svc = svc_for(fake)
    await svc.set("fridge", True)  # on is fine
    with pytest.raises(PermissionError):
        await svc.set("fridge", False)
    with pytest.raises(PermissionError):
        await svc.set("fridge", None)  # toggle while on = off
    assert fake.on is True
    r = await svc.set("fridge", False, confirm=True)
    assert r["on"] is False


async def test_tools_and_command():
    from personal_claude_assistant.plugs.tools import plug_tools

    svc = svc_for(FakeShelly())
    status, set_ = plug_tools(svc)
    out = await set_.handler({"name": "desk", "on": True})
    assert "Desk: on" in out["content"][0]["text"]
    out = await set_.handler({"name": "fridge", "on": False})
    assert "critical" in out["content"][0]["text"]
    out = await status.handler({})
    assert "Fridge" in out["content"][0]["text"]

    f = PlugsFeature()
    f.svc = svc
    cmd = f.commands()["plug"]
    msg = IncomingMessage(channel="t", chat_id="1", user_id="u", text="")
    assert "Desk: off" in await cmd(msg, "off desk")
    assert "confirm" in await cmd(msg, "off fridge")
    assert "unknown plug" in await cmd(msg, "on oven")
    assert "/plug" in await cmd(msg, "bogus")


def test_api_routes():
    fake = FakeShelly()
    f = PlugsFeature()
    f.svc = svc_for(fake)
    router = APIRouter()
    f.api_routes(router, ApiDeps(auth=lambda: object()))
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert [p["name"] for p in c.get("/plugs").json()["plugs"]] == ["Desk", "Fridge"]
    assert [p["light"] for p in c.get("/plugs").json()["plugs"]] == [False, False]
    assert c.post("/plugs/desk", json={"on": True}).json()["on"] is True
    assert c.post("/plugs/fridge", json={"on": False}).status_code == 409
    assert c.post("/plugs/oven", json={"on": True}).status_code == 404
    assert c.post("/plugs/desk", json={"on": "x"}).status_code == 400
    fake.down = True
    assert c.get("/plugs").json()["plugs"][0]["reachable"] is False
    assert c.post("/plugs/desk", json={"on": True}).status_code == 502


async def test_set_all_skips_critical_off_and_reports_down():
    fake = FakeShelly()
    svc = svc_for(fake)
    rows = await svc.set_all(True)
    assert [r["reachable"] for r in rows] == [True, True]
    rows = await svc.set_all(False)
    assert rows[0]["on"] is False and rows[1].get("skipped") is True
    down = svc_for(FakeShelly(down=True))
    assert all(not r["reachable"] for r in await down.set_all(True))
