# ruff: noqa: E501
"""Bluetooth speakers for the morning playlist: wake/connect a speaker, play on the Mac's Spotify app, else phone.

Needs `blueutil` (brew) and optionally `switchaudio-osx`; the UE wake needs `bleak` (extra `speakers`).
Run `python -m personal_claude_assistant.spotify.speakers scan` to list paired devices for the config.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from ..config import SpeakerConfig, SpotifyConfig

if TYPE_CHECKING:
    from .service import SpotifyService

log = logging.getLogger(__name__)

# BEST EFFORT, reverse engineered: the UE app wakes a standby speaker by writing <host BT address bytes> + 0x01 to
# this vendor GATT characteristic. Sources: https://github.com/alessandroaime/homebridge-ueboom (payload format) and
# a bleak gist (https://gist.github.com/marcust/af93ff47899583f5a52f, tested on a MEGABOOM 3). Some firmware reports
# "requires authorization": the speaker must be paired/bonded with this Mac first.
UE_WAKE_CHAR = "c6d6dc0d-07f5-47ef-9b59-630622b01fd3"

Runner = Callable[[list[str]], Awaitable[tuple[int, str]]]
Waker = Callable[[str, bytes], Awaitable[None]]


async def run_cmd(argv: list[str]) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
    except FileNotFoundError:
        return 127, f"{argv[0]}: not found"
    out, _ = await proc.communicate()
    return proc.returncode or 0, out.decode(errors="replace").strip()


def parse_host_address(profiler_json: str) -> str | None:
    """The Mac's own Bluetooth address from `system_profiler SPBluetoothDataType -json`."""
    try:
        items = json.loads(profiler_json).get("SPBluetoothDataType") or []
    except (ValueError, AttributeError):
        return None
    for item in items:
        ctrl = item.get("controller_properties") or {}
        addr = ctrl.get("controller_address") or item.get("controller_address")
        if addr:
            return str(addr)
    return None


def wake_payload(host_address: str) -> bytes:
    raw = host_address.replace(":", "").replace("-", "")
    if len(raw) != 12:
        raise ValueError(f"not a Bluetooth address: {host_address!r}")
    return bytes.fromhex(raw) + b"\x01"


async def ble_write(address: str, payload: bytes) -> None:
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError as e:
        raise RuntimeError("UE wake needs bleak: uv sync --extra speakers") from e
    # CoreBluetooth hides MAC addresses: find the device by scanning for its advertised address/name first.
    dev = await BleakScanner.find_device_by_address(address, timeout=10.0)
    async with BleakClient(dev or address) as client:
        await client.write_gatt_char(UE_WAKE_CHAR, payload, response=True)


class SpeakerError(Exception):
    pass


class Speakers:
    def __init__(
        self,
        cfg: SpotifyConfig,
        run: Runner = run_cmd,
        waker: Waker = ble_write,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.cfg, self.run, self.waker, self.sleep, self.which = cfg, run, waker, sleep, which
        self.interval = 1.0
        self.boot_wait = 4.0  # a woken speaker needs a moment before it accepts a connection

    # -- Bluetooth steps -----------------------------------------------------------------------
    def _need(self, tool: str) -> None:
        if not self.which(tool):
            raise SpeakerError(f"{tool} is missing: brew install {tool}")

    async def host_address(self, sp: SpeakerConfig) -> str:
        if sp.host_address.casefold() != "auto":
            return sp.host_address
        rc, out = await self.run(["system_profiler", "SPBluetoothDataType", "-json"])
        addr = parse_host_address(out) if rc == 0 else None
        if not addr:
            raise SpeakerError("could not read this Mac's Bluetooth address (set host_address)")
        return addr

    async def is_connected(self, address: str) -> bool:
        rc, out = await self.run(["blueutil", "--is-connected", address])
        return rc == 0 and out.strip() == "1"

    async def prepare(self, sp: SpeakerConfig) -> None:
        """Wake (UE) and connect the speaker, make it the Mac's output. Raises SpeakerError."""
        self._need("blueutil")
        if await self.is_connected(sp.address):
            log.info("speaker %s: already connected", sp.name)
        else:
            if sp.kind == "ue_ble_wake":
                payload = wake_payload(await self.host_address(sp))
                log.info("speaker %s: BLE wake", sp.name)
                try:
                    await self.waker(sp.address, payload)
                except Exception as e:
                    log.warning(
                        "speaker %s: BLE wake failed: %s", sp.name, e
                    )  # may already be on: still connect
                await self.sleep(self.boot_wait)
            while True:  # the caller's timeout ends this
                log.info("speaker %s: connect", sp.name)
                rc, out = await self.run(["blueutil", "--connect", sp.address])
                if rc == 0 and await self.is_connected(sp.address):
                    break
                log.debug("speaker %s: not yet (%s)", sp.name, out)
                await self.sleep(self.interval)
        await self.route_audio(sp)

    async def route_audio(self, sp: SpeakerConfig) -> None:
        if self.which("SwitchAudioSource"):
            rc, out = await self.run(["SwitchAudioSource", "-s", sp.name, "-t", "output"])
            if rc != 0:
                log.warning("speaker %s: SwitchAudioSource failed: %s", sp.name, out)
            return
        rc, out = await self.run(["system_profiler", "SPAudioDataType"])
        if sp.name.casefold() not in out.casefold():
            log.warning("speaker %s is not listed as an audio device; install switchaudio-osx", sp.name)

    async def paired(self) -> list[tuple[str, str]]:
        self._need("blueutil")
        rc, out = await self.run(["blueutil", "--paired", "--format", "json"])
        if rc != 0:
            raise SpeakerError(f"blueutil failed: {out}")
        return [(d.get("name", "?"), d.get("address", "?")) for d in json.loads(out)]

    # -- Spotify steps -------------------------------------------------------------------------
    async def mac_device(self, svc: SpotifyService, timeout: float) -> dict:
        """The Mac's Spotify app as a Connect device; starts the app when it is not running."""
        waited, launched = 0.0, False
        while waited <= timeout:
            devs = await svc.client.devices()
            hit = next((d for d in devs if str(d.get("type", "")).casefold() == "computer"), None)
            if hit:
                return hit
            if not launched:
                await self.run(["open", "-a", "Spotify"])
                launched = True
            await self.sleep(self.interval)
            waited += self.interval
        raise SpeakerError("Spotify on the Mac did not show up")

    async def play_via(self, svc: SpotifyService, sp: SpeakerConfig, playlist: str, volume: int) -> None:
        await asyncio.wait_for(self.prepare(sp), self.cfg.speaker_timeout)
        dev = await self.mac_device(svc, self.cfg.speaker_timeout)
        uri, _, _ = await svc.resolve(playlist, "playlist")
        await svc.client.transfer(dev["id"], play=False)
        try:
            await svc.client.volume(volume, dev["id"])
        except Exception:  # fixed-volume outputs
            log.info("speaker %s: could not set Spotify volume", sp.name)
        await svc.client.play(dev["id"], context_uri=uri)

    def pick(self, name: str | None) -> list[SpeakerConfig]:
        if not name:
            return list(self.cfg.speakers)
        w = name.casefold()
        hit = [s for s in self.cfg.speakers if w in s.name.casefold()]
        if not hit:
            raise ValueError(
                f"No speaker named '{name}'. Known: " + ", ".join(s.name for s in self.cfg.speakers)
            )
        return hit

    async def play_morning(
        self,
        svc: SpotifyService,
        playlist: str,
        volume: int,
        name: str | None = None,
        phone_device: str | None = None,
    ) -> str:
        """Try the speakers in order (each within speaker_timeout), then the phone. One quiet line back."""
        for sp in self.pick(name) if self.cfg.mac_player else []:
            try:
                await asyncio.wait_for(self.play_via(svc, sp, playlist, volume), self.cfg.speaker_timeout * 2)
                return f"🎵 Morning playlist on {sp.name}"
            except (SpeakerError, TimeoutError, RuntimeError, ValueError) as e:
                log.warning("speaker %s: %s", sp.name, e or "timed out")
            except Exception:
                log.warning("speaker %s failed", sp.name, exc_info=True)
        if name or self.cfg.fallback != "phone":
            return f"Could not start the playlist on {name or 'any speaker'}."
        await svc.play(playlist, "playlist", phone_device or "phone")
        return "🎵 Morning playlist on your phone (speakers were off)"


async def _scan() -> int:
    try:
        rows = await Speakers(SpotifyConfig()).paired()
    except SpeakerError as e:
        print(e, file=sys.stderr)
        return 1
    for name, addr in rows:
        print(f"{name}\t{addr}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["scan"]:
        raise SystemExit(asyncio.run(_scan()))
    print("usage: python -m personal_claude_assistant.spotify.speakers scan", file=sys.stderr)
    raise SystemExit(2)
