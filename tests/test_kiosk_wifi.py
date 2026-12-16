"""Kiosk guest Wi-Fi QR: config validation, payload escaping, SVG, route, masking.

Untested: a phone camera actually scanning the code."""

import logging
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from test_kiosk import clock, pair, parts  # noqa: F401  (fixtures)

from personal_claude_assistant.app_api.api import PREFIX, app_api_router
from personal_claude_assistant.app_api.devices import ROLE_KIOSK
from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.config import GuestWifiConfig, Settings
from personal_claude_assistant.diagnostics.bundle import mask_config
from personal_claude_assistant.kiosk.wifi import qr_svg, wifi_payload

PW = "correct-horse-battery"


def cfg(**kw):
    return GuestWifiConfig(**{"ssid": "GuestNet", "password": PW, **kw})


def test_payload_variants():
    assert wifi_payload(cfg()) == f"WIFI:T:WPA;S:GuestNet;P:{PW};;"
    assert wifi_payload(cfg(hidden=True)) == f"WIFI:T:WPA;S:GuestNet;P:{PW};H:true;;"
    assert wifi_payload(cfg(security="nopass", password="")) == "WIFI:T:nopass;S:GuestNet;;"
    assert wifi_payload(cfg(security="WEP", password="abcde")) == "WIFI:T:WEP;S:GuestNet;P:abcde;;"


def test_payload_escapes_special_characters():
    p = wifi_payload(cfg(ssid='A;B,C:D\\E"F', password='p;a,s:s\\w"ord'))
    assert p == 'WIFI:T:WPA;S:A\\;B\\,C\\:D\\\\E\\"F;P:p\\;a\\,s\\:s\\\\w\\"ord;;'
    assert wifi_payload(cfg(ssid="Gästenetz ☕", password="pässwörd-ß1")) == (
        "WIFI:T:WPA;S:Gästenetz ☕;P:pässwörd-ß1;;"
    )


def test_svg_is_well_formed_and_inert():
    svg = qr_svg(wifi_payload(cfg()))
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg") and root.get("viewBox") and root.get("shape-rendering") == "crispEdges"
    low = svg.lower().replace('xmlns="http://www.w3.org/2000/svg"', "")
    for bad in ("<script", "href", "style", "http", "onload", "url("):
        assert bad not in low
    assert 'fill="#ffffff"' in svg and 'fill="#000000"' in svg


@pytest.mark.parametrize(
    "kw",
    [
        {"ssid": ""},
        {"ssid": "x" * 33},
        {"password": "short"},
        {"password": "x" * 64},
        {"security": "nopass"},  # password given
        {"security": "WEP", "password": ""},
        {"security": "WPA3"},
    ],
)
def test_config_validation_errors(kw):
    with pytest.raises(ValidationError):
        cfg(**kw)


def test_config_defaults_and_example():
    assert Settings().kiosk.guest_wifi is None
    s = Settings.model_validate({"kiosk": {"guest_wifi": {"ssid": "GuestNet", "password": PW}}})
    assert s.kiosk.guest_wifi.security == "WPA" and s.kiosk.guest_wifi.hidden is False
    example = (Path(__file__).parent.parent / "config.example.yaml").read_text()
    assert "# guest_wifi:" in example


def test_password_is_masked_in_config_dumps():
    s = Settings.model_validate({"kiosk": {"guest_wifi": {"ssid": "GuestNet", "password": PW}}})
    masked = mask_config(s.model_dump(mode="json"))
    assert masked["kiosk"]["guest_wifi"]["password"] == "<set>"
    assert PW not in str(masked)


def client_for(ch, devices, clock, tmp_path, guest_wifi):  # noqa: F811
    app = FastAPI()
    app.include_router(
        app_api_router(
            ch, devices, version="1", clock=clock, wall=clock, inbox=tmp_path / "i", guest_wifi=guest_wifi
        )
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_route_on_allow_list():
    assert ("GET", "/kiosk/wifi") in KIOSK_ROUTES and ("POST", "/kiosk/wifi") not in KIOSK_ROUTES


async def test_route_404_when_off(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    async with client_for(ch, devices, clock, tmp_path, None) as c:
        assert (await c.get(f"{PREFIX}/kiosk/wifi", headers=auth)).status_code == 404


async def test_route_for_kiosk_and_owner(parts, clock, tmp_path, caplog):  # noqa: F811
    ch, devices = parts
    kiosk, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    owner, _, _ = pair(devices, "Phone")
    caplog.set_level(logging.DEBUG)
    async with client_for(ch, devices, clock, tmp_path, cfg(hidden=True)) as c:
        for auth in (kiosk, owner):
            r = await c.get(f"{PREFIX}/kiosk/wifi", headers=auth)
            assert r.status_code == 200
            assert r.headers["cache-control"] == "no-store"
            d = r.json()
            assert d["ssid"] == "GuestNet" and d["password"] == PW and d["hidden"] is True
            assert d["security"] == "WPA" and d["payload"] == wifi_payload(cfg(hidden=True))
            ET.fromstring(d["qr_svg"])
        assert (await c.get(f"{PREFIX}/kiosk/wifi")).status_code == 401
        assert (await c.get(f"{PREFIX}/inbox", headers=kiosk)).status_code == 403  # still denied
    assert PW not in caplog.text


# --- source: current (NetworkManager) ---------------------------------------------------------------

import sys  # noqa: E402

from personal_claude_assistant.kiosk import wifi as wifi_mod  # noqa: E402
from personal_claude_assistant.kiosk.wifi import WifiInfo, current_wifi  # noqa: E402

LIST = "Wired:u0:802-3-ethernet\nHome\\:Net:u1:802-11-wireless\nOther:u2:802-11-wireless\n"


def fake(list_out=LIST, detail="HomeNet\nwpa-psk\nno\n" + PW + "\n", code=0, calls=None):
    async def run(argv):
        if calls is not None:
            calls.append(argv)
        if "--active" in argv:
            return code, list_out
        return code, detail

    return run


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")


async def test_current_wpa_and_fixed_argv(linux):
    calls = []
    info = await current_wifi(fake(calls=calls))
    assert info == WifiInfo("HomeNet", PW, "WPA", False)
    assert calls[0] == ["nmcli", "-t", "-f", "NAME,UUID,TYPE", "connection", "show", "--active"]
    assert calls[1][:3] == ["nmcli", "-s", "-g"] and calls[1][-2:] == ["uuid", "u1"]  # first wireless entry
    assert wifi_payload(info) == f"WIFI:T:WPA;S:HomeNet;P:{PW};;"
    assert PW not in repr(info)


async def test_current_open_and_hidden(linux):
    assert await current_wifi(fake(detail="HomeNet\n\nno\n\n")) == WifiInfo("HomeNet", "", "nopass", False)
    assert await current_wifi(fake(detail=f"HomeNet\nsae\nyes\n{PW}\n")) == WifiInfo(
        "HomeNet", PW, "WPA", True
    )


async def test_escaped_colon_in_name(linux):
    assert wifi_mod._split_terse("Home\\:Net:u1:802-11-wireless") == ["Home:Net", "u1", "802-11-wireless"]
    assert wifi_mod._active_wifi_uuid(LIST) == "u1"


@pytest.mark.parametrize(
    "run",
    [
        fake(list_out="Wired:u0:802-3-ethernet\n"),
        fake(list_out=""),
        fake(detail="HomeNet\nwpa-psk\nno\n\n"),  # secured, password unreadable
        fake(detail=f"HomeNet\nnone\nno\n{PW}\n"),  # WEP
        fake(detail="\nwpa-psk\nno\nx\n"),
        fake(code=1),
    ],
)
async def test_current_unavailable(linux, run):
    assert await current_wifi(run) is None


async def test_current_timeout_and_oserror(linux):
    async def slow(argv):
        raise TimeoutError

    async def gone(argv):
        raise FileNotFoundError("nmcli")

    assert await current_wifi(slow) is None
    assert await current_wifi(gone) is None


async def test_current_no_nmcli_and_non_linux(monkeypatch, linux):
    monkeypatch.setattr(wifi_mod.shutil, "which", lambda name: None)
    assert await current_wifi() is None
    monkeypatch.setattr(sys, "platform", "darwin")
    assert await current_wifi(fake()) is None


async def test_current_never_logs_password(linux, caplog):
    caplog.set_level(logging.DEBUG)

    async def boom(argv):
        raise OSError("failed")

    await current_wifi(fake())
    await current_wifi(boom)
    assert PW not in caplog.text


def test_config_source_current_needs_no_credentials():
    c = GuestWifiConfig(source="current")
    assert c.ssid == "" and c.source == "current"
    with pytest.raises(ValidationError):
        GuestWifiConfig(source="config")
    assert (
        Settings.model_validate({"kiosk": {"guest_wifi": {"source": "current"}}}).kiosk.guest_wifi.source
        == "current"
    )


async def test_route_current_cache_and_404(parts, clock, tmp_path, caplog):  # noqa: F811
    ch, devices = parts
    auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    results = [WifiInfo("HomeNet", PW, "WPA"), None, WifiInfo("Other", "", "nopass")]
    calls = []

    async def reader():
        calls.append(1)
        return results[len(calls) - 1]

    app = FastAPI()
    app.include_router(
        app_api_router(
            ch,
            devices,
            version="1",
            clock=clock,
            wall=clock,
            inbox=tmp_path / "i",
            guest_wifi=GuestWifiConfig(source="current"),
            wifi_current=reader,
        )
    )
    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get(f"{PREFIX}/kiosk/wifi", headers=auth)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        d = r.json()
        assert (
            d["ssid"] == "HomeNet"
            and d["password"] == PW
            and d["payload"] == f"WIFI:T:WPA;S:HomeNet;P:{PW};;"
        )
        ET.fromstring(d["qr_svg"])
        clock.advance(19)
        assert (await c.get(f"{PREFIX}/kiosk/wifi", headers=auth)).json()["ssid"] == "HomeNet"
        assert len(calls) == 1  # cached
        clock.advance(2)
        assert (await c.get(f"{PREFIX}/kiosk/wifi", headers=auth)).status_code == 404  # expired: re-read
        assert len(calls) == 2
        clock.advance(21)
        assert (await c.get(f"{PREFIX}/kiosk/wifi", headers=auth)).json()["security"] == "nopass"
    assert PW not in caplog.text
