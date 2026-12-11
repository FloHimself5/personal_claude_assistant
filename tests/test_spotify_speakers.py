# ruff: noqa: E501
"""Speakers for the morning playlist: ordering/fallback, timeouts, host address, blueutil commands (fakes only)."""

import asyncio
import json

import pytest

from personal_claude_assistant.config import SpeakerConfig, SpotifyAfterBriefing, SpotifyConfig
from personal_claude_assistant.spotify.speakers import (
    UE_WAKE_CHAR,
    SpeakerError,
    Speakers,
    parse_host_address,
    wake_payload,
)

MEGA = SpeakerConfig(
    name="Megaboom", kind="ue_ble_wake", address="AA:BB:CC:DD:EE:01", host_address="11:22:33:44:55:66"
)
CHARGE = SpeakerConfig(name="Charge", kind="bt_connect", address="AA:BB:CC:DD:EE:02")
PROFILER = json.dumps(
    {"SPBluetoothDataType": [{"controller_properties": {"controller_address": "11:22:33:44:55:66"}}]}
)
PAYLOAD = bytes.fromhex("112233445566") + b"\x01"


class FakeClient:
    def __init__(self, devices):
        self.devices_list, self.calls = devices, []

    async def devices(self):
        return self.devices_list

    async def transfer(self, did, play=True):
        self.calls.append(("transfer", did))

    async def volume(self, v, did=None):
        self.calls.append(("volume", v))

    async def play(self, did=None, context_uri=None, uris=None):
        self.calls.append(("play", did, context_uri))


class FakeSvc:
    def __init__(self, devices):
        self.client, self.phone = FakeClient(devices), []

    async def resolve(self, q, kind):
        return "spotify:playlist:p1", q, False

    async def play(self, q, kind, device):
        self.phone.append(device)


def make(connected, speakers, mac=True, fallback="phone", devices=None):
    """connected: set of addresses that accept --connect."""
    cmds, wakes, live = [], [], set()

    async def run(argv):
        cmds.append(argv)
        if argv[1:2] == ["--is-connected"]:
            return 0, "1" if argv[2] in live else "0"
        if argv[1:2] == ["--connect"]:
            if argv[2] in connected:
                live.add(argv[2])
            return 0, ""
        if argv[0] == "system_profiler":
            return 0, PROFILER
        return 0, ""

    async def waker(addr, payload):
        wakes.append((addr, payload))

    async def sleep(_):
        await asyncio.sleep(0.001)

    cfg = SpotifyConfig(
        speakers=speakers,
        mac_player=mac,
        fallback=fallback,
        speaker_timeout=0.05,
        after_briefing=SpotifyAfterBriefing(playlist="Morning"),
    )
    sp = Speakers(cfg, run=run, waker=waker, sleep=sleep, which=lambda t: f"/bin/{t}", platform="darwin")
    svc = FakeSvc(devices if devices is not None else [{"id": "mac", "type": "Computer", "name": "Mac"}])
    return sp, svc, cmds, wakes


BT_SHOW = "Controller 11:22:33:44:55:66 box [default]\n\tName: box\n\tPowered: yes\n"
BT_DEVICES = "Device AA:BB:CC:DD:EE:01 Megaboom\nDevice AA:BB:CC:DD:EE:02 Charge 5\n"
SINKS = (
    "52\talsa_output.pci-0000_00_1f.3.analog-stereo\tPipeWire\ts32le 2ch 48000Hz\tSUSPENDED\n"
    "81\tbluez_output.AA_BB_CC_DD_EE_02.1\tPipeWire\ts16le 2ch 48000Hz\tSUSPENDED\n"
)


def make_linux(connected, speakers, tools=("bluetoothctl", "pactl"), old_bluez=False, devices=None):
    """Linux chain with fake `bluetoothctl`/`pactl`. connected: addresses that accept `connect`."""
    cmds, wakes, live = [], [], set()

    async def run(argv):
        cmds.append(argv)
        match argv:
            case ["bluetoothctl", "info", addr]:
                return 0, f"Device {addr}\n\tPaired: yes\n\tConnected: {'yes' if addr in live else 'no'}\n"
            case ["bluetoothctl", "connect", addr]:
                if addr in connected:
                    live.add(addr)
                    return 0, "Connection successful"
                return 1, "Failed to connect: org.bluez.Error.Failed"
            case ["bluetoothctl", "show"]:
                return 0, BT_SHOW
            case ["bluetoothctl", "devices", "Paired"]:
                return (1, "Too many arguments") if old_bluez else (0, BT_DEVICES)
            case ["bluetoothctl", "paired-devices"]:
                return 0, BT_DEVICES
            case ["pactl", "list", "short", "sinks"]:
                return 0, SINKS
        return 0, ""

    async def waker(addr, payload):
        wakes.append((addr, payload))

    async def sleep(_):
        await asyncio.sleep(0.001)

    cfg = SpotifyConfig(
        speakers=speakers,
        mac_player=True,
        speaker_timeout=0.05,
        after_briefing=SpotifyAfterBriefing(playlist="Morning"),
    )
    sp = Speakers(
        cfg,
        run=run,
        waker=waker,
        sleep=sleep,
        which=lambda t: f"/usr/bin/{t}" if t in tools else None,
        platform="linux",
    )
    svc = FakeSvc(devices if devices is not None else [{"id": "pc", "type": "Computer", "name": "box"}])
    return sp, svc, cmds, wakes


def test_linux_parsers():
    from personal_claude_assistant.spotify.speakers import find_sink, parse_bt_devices, parse_controller

    assert (
        parse_controller(BT_SHOW) == "11:22:33:44:55:66" and parse_controller("No default controller") is None
    )
    assert parse_bt_devices(BT_DEVICES) == [("Megaboom", MEGA.address), ("Charge 5", CHARGE.address)]
    assert parse_bt_devices("nothing here") == []
    assert find_sink(SINKS, CHARGE.address) == "bluez_output.AA_BB_CC_DD_EE_02.1"
    assert find_sink("7\tbluez_sink.aa_bb_cc_dd_ee_02.a2dp_sink\tmodule-bluez5", CHARGE.address)  # PulseAudio
    assert find_sink(SINKS, MEGA.address) is None


async def test_linux_connects_routes_audio_and_plays():
    sp, svc, cmds, wakes = make_linux({CHARGE.address}, [CHARGE])
    assert await sp.play_morning(svc, "Morning", 30) == "🎵 Morning playlist on Charge"
    assert ["bluetoothctl", "connect", CHARGE.address] in cmds
    assert ["pactl", "set-default-sink", "bluez_output.AA_BB_CC_DD_EE_02.1"] in cmds
    assert ("play", "pc", "spotify:playlist:p1") in svc.client.calls
    assert not any(c[0] in ("blueutil", "SwitchAudioSource", "system_profiler", "open") for c in cmds)


async def test_linux_wake_reads_controller_address_and_survives_missing_pactl():
    auto = MEGA.model_copy(update={"host_address": "auto"})
    sp, svc, cmds, wakes = make_linux({auto.address}, [auto], tools=("bluetoothctl",))
    assert (await sp.play_morning(svc, "Morning", 30)).endswith("on Megaboom")
    assert wakes == [(auto.address, PAYLOAD)] and ["bluetoothctl", "show"] in cmds
    assert not any(c[0] == "pactl" for c in cmds)


async def test_linux_speaker_off_or_no_player_falls_back_to_phone():
    sp, svc, *_ = make_linux(set(), [CHARGE])
    assert "phone" in await sp.play_morning(svc, "Morning", 30)
    sp, svc, cmds, _ = make_linux({CHARGE.address}, [CHARGE], devices=[])  # no Spotify player running
    assert "phone" in await sp.play_morning(svc, "Morning", 30)
    assert ["open", "-a", "Spotify"] not in cmds


async def test_linux_paired_listing_and_missing_bluetoothctl():
    sp, *_ = make_linux(set(), [])
    assert await sp.paired() == [("Megaboom", MEGA.address), ("Charge 5", CHARGE.address)]
    sp, _, cmds, _ = make_linux(set(), [], old_bluez=True)
    assert len(await sp.paired()) == 2 and ["bluetoothctl", "paired-devices"] in cmds
    sp, *_ = make_linux(set(), [], tools=())
    with pytest.raises(SpeakerError, match="bluetoothctl is missing"):
        await sp.prepare(CHARGE)


def test_host_address_and_payload():
    assert parse_host_address(PROFILER) == "11:22:33:44:55:66"
    assert parse_host_address("nope") is None
    assert wake_payload("11:22:33:44:55:66") == PAYLOAD
    with pytest.raises(ValueError):
        wake_payload("1234")
    assert UE_WAKE_CHAR.startswith("c6d6dc0d")


async def test_first_speaker_wakes_and_plays():
    sp, svc, cmds, wakes = make({MEGA.address}, [MEGA, CHARGE])
    out = await sp.play_morning(svc, "Morning", 30)
    assert out == "🎵 Morning playlist on Megaboom"
    assert wakes == [(MEGA.address, PAYLOAD)]
    assert ["blueutil", "--connect", MEGA.address] in cmds
    assert ("play", "mac", "spotify:playlist:p1") in svc.client.calls and ("volume", 30) in svc.client.calls
    assert svc.phone == []


async def test_falls_through_to_second_then_phone():
    sp, svc, cmds, wakes = make({CHARGE.address}, [MEGA, CHARGE])
    assert (await sp.play_morning(svc, "Morning", 30)).endswith("on Charge")
    assert wakes  # megaboom was tried first
    sp, svc, *_ = make(set(), [MEGA, CHARGE])
    out = await sp.play_morning(svc, "Morning", 30)
    assert out == "🎵 Morning playlist on your phone (speakers were off)" and svc.phone == ["phone"]


async def test_no_fallback_and_named_speaker():
    sp, svc, *_ = make(set(), [CHARGE], fallback="none")
    assert "Could not" in await sp.play_morning(svc, "Morning", 30)
    assert svc.phone == []
    sp, svc, *_ = make({CHARGE.address}, [MEGA, CHARGE])
    assert (await sp.play_morning(svc, "Morning", 30, "charge")).endswith("on Charge")
    with pytest.raises(ValueError):
        sp.pick("nope")


async def test_spotify_never_shows_up_goes_to_phone():
    sp, svc, *_ = make({CHARGE.address}, [CHARGE], devices=[{"id": "x", "type": "Speaker", "name": "S"}])
    assert "phone" in await sp.play_morning(svc, "Morning", 30)


async def test_launches_spotify_app_and_missing_blueutil():
    sp, svc, cmds, _ = make({CHARGE.address}, [CHARGE], devices=[])
    await sp.play_morning(svc, "Morning", 30)
    assert ["open", "-a", "Spotify"] in cmds
    sp.which = lambda t: None
    with pytest.raises(SpeakerError, match="brew install blueutil"):
        await sp.prepare(CHARGE)


async def test_auto_host_address_and_mac_player_off():
    auto = MEGA.model_copy(update={"host_address": "auto"})
    sp, svc, cmds, wakes = make({auto.address}, [auto])
    await sp.play_morning(svc, "Morning", 30)
    assert wakes[0][1] == PAYLOAD
    sp, svc, *_ = make({auto.address}, [auto], mac=False)
    assert "phone" in await sp.play_morning(svc, "Morning", 30)
