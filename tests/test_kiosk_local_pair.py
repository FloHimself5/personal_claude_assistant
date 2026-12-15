"""kiosk.auto_pair_local: loopback-only self-pairing (docs/kiosk.md "Self-healing pairing")."""

import logging

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI
from test_app_api import USER

from personal_claude_assistant.app_api.api import PREFIX, app_api_router
from personal_claude_assistant.app_api.devices import ROLE_KIOSK, DeviceStore
from personal_claude_assistant.app_api.kiosk_local import PROXY_HEADERS, LocalKioskPairing
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog

PORT = 8787
URL = f"{PREFIX}/kiosk/pair/local"
GOOD = {"host": f"localhost:{PORT}"}


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, USER, session="shared:main", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


def client(parts, tmp_path, *, on=True, peer="127.0.0.1", audit=None):
    ch, devices, clock = parts
    app = FastAPI()
    pairing = LocalKioskPairing(PORT, audit) if on else None
    app.include_router(
        app_api_router(ch, devices, clock=clock, wall=clock, inbox=tmp_path / "inbox", local_pairing=pairing)
    )
    transport = httpx.ASGITransport(app=app, client=(peer, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://t")


async def test_accepted_from_loopback_and_token_is_kiosk_scoped(parts, tmp_path):
    audit: list[str] = []
    async with client(parts, tmp_path, audit=audit.append) as c:
        r = await c.post(URL, headers=GOOD, json={"name": "Wall"})
        assert r.status_code == 200
        body = r.json()
        assert body["device"] == {"name": "Wall", "role": "kiosk"} and body["token"]
        auth = {"Authorization": f"Bearer {body['token']}"}
        assert (await c.get(f"{PREFIX}/status", headers=auth)).status_code == 200
        assert (await c.post(f"{PREFIX}/location", headers=auth, json={})).status_code == 403
        assert (await c.get(f"{PREFIX}/health/summary", headers=auth)).status_code == 403
        # no body at all: default name; IPv6 loopback and the other Host spellings work
        for peer, host in (("::1", f"[::1]:{PORT}"), ("127.0.0.1", f"127.0.0.1:{PORT}")):
            async with client(parts, tmp_path, peer=peer) as c2:
                assert (await c2.post(URL, headers={"host": host})).json()["device"]["name"] == "kiosk"
    assert audit == ["Wall"]


@pytest.mark.parametrize("header", PROXY_HEADERS)
async def test_refused_with_any_proxy_header(parts, tmp_path, header):
    async with client(parts, tmp_path) as c:
        r = await c.post(URL, headers={**GOOD, header: "x"}, json={})
    assert r.status_code == 404
    assert parts[1].list() == []


@pytest.mark.parametrize(
    "host", ["kiosk.example.test", f"localhost:{PORT + 1}", "localhost", f"evil.test:{PORT}", ""]
)
async def test_refused_with_a_wrong_host(parts, tmp_path, host):
    async with client(parts, tmp_path) as c:
        assert (await c.post(URL, headers={"host": host}, json={})).status_code == 404
    assert parts[1].list() == []


async def test_refused_from_a_non_loopback_peer_or_with_config_off(parts, tmp_path):
    async with client(parts, tmp_path, peer="192.0.2.7") as c:
        assert (await c.post(URL, headers=GOOD, json={})).status_code == 404
    async with client(parts, tmp_path, on=False) as c:
        assert (await c.post(URL, headers=GOOD, json={})).status_code == 404
    assert parts[1].list() == []


async def test_bad_body_is_a_400_and_names_are_sanitised(parts, tmp_path):
    async with client(parts, tmp_path) as c:
        for bad in ("[1]", '{"name": 5}', "not json"):
            r = await c.post(URL, headers=GOOD, content=bad)
            assert r.status_code == 400
        r = await c.post(URL, headers=GOOD, json={"name": "a\nb" + "x" * 60})
        assert r.status_code == 200
        assert "\n" not in r.json()["device"]["name"] and len(r.json()["device"]["name"]) <= 40


async def test_repair_replaces_the_old_token_without_growing_the_table(parts, tmp_path):
    async with client(parts, tmp_path) as c:
        first = (await c.post(URL, headers=GOOD, json={"name": "Wall"})).json()["token"]
        second = (await c.post(URL, headers=GOOD, json={"name": "Wall"})).json()["token"]
        assert first != second
        old = await c.get(f"{PREFIX}/status", headers={"Authorization": f"Bearer {first}"})
        new = await c.get(f"{PREFIX}/status", headers={"Authorization": f"Bearer {second}"})
        assert old.status_code == 401 and new.status_code == 200
        await c.post(URL, headers=GOOD, json={"name": "Other"})
    devices = parts[1].list(include_revoked=True)
    assert sorted(d.name for d in devices) == ["Other", "Wall"]
    assert all(d.role == ROLE_KIOSK for d in devices)


async def test_a_revoked_kiosk_can_heal_and_an_owner_phone_is_untouched(parts, tmp_path):
    ch, devices, _ = parts
    code, _exp = devices.new_code(USER)
    _, phone = devices.redeem(code, "Wall")  # an owner device with the same name
    async with client(parts, tmp_path) as c:
        await c.post(URL, headers=GOOD, json={"name": "Wall"})
        devices.revoke("Wall")
        r = await c.post(URL, headers=GOOD, json={"name": "Wall"})
        assert r.status_code == 200
    assert phone.role == "owner" and sum(1 for d in devices.list(include_revoked=True) if d.is_kiosk) == 1


async def test_rate_limited_and_no_token_in_logs(parts, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    async with client(parts, tmp_path) as c:
        codes = []
        for _ in range(8):
            r = await c.post(URL, headers=GOOD, json={})
            codes.append(r.status_code)
            if r.status_code == 200:
                seen.append(r.json()["token"])
        assert codes[:6] == [200] * 6 and codes[6:] == [429, 429]
    assert seen and all(t not in caplog.text for t in seen)
