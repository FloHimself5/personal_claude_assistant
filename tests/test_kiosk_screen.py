"""Screen agent (`kiosk_screen/`, `kiosk/screens.py`): server and agent as two processes, no files shared.

Untested: a real microphone, model, PowerDevil, systemd or Flatpak browser. The browser test needs Playwright
(`uv run --with playwright pytest -q tests/test_kiosk_screen.py`) and is skipped without it."""

import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from personal_claude_assistant.kiosk_screen import __main__ as cli
from personal_claude_assistant.kiosk_screen.config import ScreenConfig, load, save_token
from personal_claude_assistant.kiosk_screen.link import parse_block

PROCS = Path(__file__).with_name("kiosk_screen_procs.py")
GDBUS = """#!/bin/sh
for a in "$@"; do last=$a; done
case "$*" in
  *brightnessMax*) echo "(10000,)" ;;
  *setBrightness*) echo "$last" >> "{log}"; echo "()" ;;
  *brightness*) echo "(5000,)" ;;
esac
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def until(check, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


class Network:
    """A TCP relay between agent and server that can be cut (refused) or frozen (silent, no reset)."""

    def __init__(self, target: int):
        self.target, self.port = target, free_port()
        self.mode = "up"
        self._socks: list[socket.socket] = []
        self._listen = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self._accept, daemon=True).start()

    def set(self, mode: str) -> None:
        self.mode = mode
        if mode != "frozen":
            for s in self._socks:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            self._socks.clear()

    def _accept(self) -> None:
        while True:
            try:
                a, _ = self._listen.accept()
            except OSError:
                return
            if self.mode == "cut":
                a.close()
                continue
            self._socks.append(a)
            try:
                b = socket.create_connection(("127.0.0.1", self.target), 2)
            except OSError:
                a.close()
                continue
            b.settimeout(None)
            self._socks.append(b)
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._pump, args=(x, y), daemon=True).start()

    def _pump(self, src: socket.socket, dst: socket.socket) -> None:
        try:
            while data := src.recv(65536):
                if self.mode == "frozen":
                    continue
                dst.sendall(data)
        except OSError:
            pass
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self._listen.close()
        self.set("cut")


class Rig:
    """Server, network and agent; the "wall screen" sees only its own folder and the network."""

    def __init__(self, tmp: Path):
        self.server_dir, self.screen = tmp / "server", tmp / "screen"
        bin_dir = self.screen / "bin"
        self.server_dir.mkdir()
        bin_dir.mkdir(parents=True)
        self.set_levels, self.audio = self.screen / "levels", self.screen / "audio"
        gdbus = bin_dir / "gdbus"
        gdbus.write_text(GDBUS.format(log=self.set_levels))
        gdbus.chmod(0o755)
        self.port = free_port()
        self.net = Network(self.port)
        self.codes = self.start_server()
        self.cfg_dir = self.screen / "config"
        self.cfg_dir.mkdir()
        local = free_port()
        (self.cfg_dir / "config.yaml").write_text(
            f"server: http://127.0.0.1:{self.net.port}\nport: {local}\n"
        )
        self.url = f"http://localhost:{local}"
        self.pair_agent(self.codes.pop())
        self.log = (self.screen / "log").open("w+")
        self.agent = subprocess.Popen(
            [sys.executable, str(PROCS), "agent", str(self.cfg_dir), str(self.audio)],
            cwd=self.screen,
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
            stderr=self.log,
        )

    def start_server(self) -> list[str]:
        self.server = subprocess.Popen(
            [sys.executable, str(PROCS), "server", str(self.port), str(self.server_dir), "3"],
            stdout=subprocess.PIPE,
            text=True,
        )
        codes = json.loads(self.server.stdout.readline())
        until(lambda: self.reachable(self.port))
        return codes

    @staticmethod
    def reachable(port: int) -> bool:
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            return True
        except OSError:
            return False

    def stop_server(self) -> None:
        self.server.send_signal(signal.SIGKILL)
        self.server.wait(10)
        self.server.stdout.close()

    def pair_agent(self, code: str) -> None:
        r = subprocess.run(
            [sys.executable, "-m", cli.MODULE, "--dir", str(self.cfg_dir), "pair"],
            input=code + "\n",
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        self.token = (self.cfg_dir / "token").read_text().strip()
        assert self.token not in r.stdout + r.stderr

    def text(self) -> str:
        return (self.screen / "log").read_text()

    def say_wake_word(self) -> None:
        self.audio.touch()

    def close(self) -> None:
        self.agent.terminate()
        try:
            self.agent.wait(10)
        finally:
            self.agent.kill()
            self.stop_server()
            self.net.close()
            self.log.close()


class Page:
    """What app.js does: pairs, keeps an event stream open (reconnecting) and collects the wake events."""

    def __init__(self, url: str, code: str):
        self.url, self.wakes, self.streams = url + "/api/v1", [], 0
        r = httpx.post(self.url + "/pair", json={"code": code, "device_name": "kiosk"})
        self.head = {"Authorization": f"Bearer {r.json()['token']}"}
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()
        until(lambda: self.streams)

    def _run(self) -> None:
        while not self._stop:
            try:
                with httpx.stream("GET", self.url + "/events", headers=self.head, timeout=2) as r:
                    kind = ""
                    for line in r.iter_lines():
                        if line.startswith(": connected"):
                            self.streams += 1
                        elif line.startswith("event:"):
                            kind = line[6:].strip()
                        elif line.startswith("data:") and kind == "kiosk.wake":
                            self.wakes.append(json.loads(line[5:]))
                        if self._stop:
                            return
            except httpx.HTTPError:
                time.sleep(0.1)

    def display(self, percent: int | None = None) -> httpx.Response:
        url = self.url + "/kiosk/display"
        if percent is None:
            return httpx.get(url, headers=self.head, timeout=20)
        return httpx.post(url, headers=self.head, json={"percent": percent}, timeout=20)

    def close(self) -> None:
        self._stop = True


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    try:
        until(lambda: "connected to the server" in r.text(), 30)
        yield r
    finally:
        r.close()


def wake_again(rig: Rig, page: Page) -> None:
    n = len(page.wakes)

    def heard():
        rig.say_wake_word()  # said while everything is still reconnecting: ignored, so say it again
        time.sleep(0.2)
        return len(page.wakes) > n

    until(heard)


def test_wake_word_and_display_across_two_processes_with_restart_and_network_loss(rig):
    page = Page(rig.url, rig.codes.pop())
    other = Page(f"http://127.0.0.1:{rig.port}", rig.codes.pop())  # another kiosk, not on this screen
    try:
        rig.say_wake_word()
        until(lambda: page.wakes)
        assert page.wakes == [{"score": 0.9, "at": page.wakes[0]["at"]}]  # the event of the one-machine setup

        assert page.display().json()["percent"] == 50
        assert page.display(25).json() == {"available": True, "percent": 25}
        assert rig.set_levels.read_text().split() == ["2500"]
        assert other.display().json()["available"] is False and other.display(10).status_code == 404

        rig.stop_server()
        waiting = httpx.get(rig.url + "/kiosk", headers={"Accept-Language": "de"})
        assert waiting.status_code == 503 and "nicht erreichbar" in waiting.text
        rig.say_wake_word()
        until(lambda: "ignored" in rig.text())
        rig.start_server()
        wake_again(rig, page)
        assert page.display(75).json()["percent"] == 75

        rig.net.set("cut")
        time.sleep(0.5)
        rig.net.set("up")
        wake_again(rig, page)

        rig.net.set("frozen")  # Wi-Fi gone without a goodbye: only the missing pings tell
        until(lambda: rig.text().count("server unreachable") >= 3)
        rig.net.set("up")
        wake_again(rig, page)
        assert page.display(100).json()["percent"] == 100
        assert rig.set_levels.read_text().split() == ["2500", "7500", "10000"]
        assert other.wakes == []

        assert rig.agent.poll() is None
        log = rig.text()
        assert rig.token not in log and page.head["Authorization"].split()[1] not in log
    finally:
        page.close()
        other.close()


def test_proxy_only_serves_the_kiosk_page_of_this_machine(rig):
    api = rig.url + "/api/v1"
    assert httpx.get(rig.url + "/kiosk").text.lstrip().lower().startswith("<!doctype html>")
    assert "javascript" in httpx.get(rig.url + "/kiosk/app.js").headers["content-type"]
    assert "microphone=(self)" in httpx.get(rig.url + "/kiosk").headers["permissions-policy"]
    assert httpx.get(rig.url + "/kiosk", headers={"Host": "evil.example"}).status_code == 403
    r = httpx.post(api + "/pair", headers={"Origin": "http://evil.example"}, json={})
    assert r.status_code == 403
    for path in ("/admin", "/kiosk%2f..%2fadmin", "/api/v2/x"):
        assert httpx.get(rig.url + path).status_code == 404, path
    assert httpx.post(api + "/kiosk/pair/local", json={}).status_code == 404
    assert httpx.get(api + "/status").status_code == 401  # the agent's own token is never lent out
    assert httpx.get(api + "/kiosk/wifi").status_code == 401


def test_page_in_a_real_browser_starts_listening(rig):
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        flags = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
        try:
            browser = p.chromium.launch(args=flags, executable_path=os.environ.get("KIOSK_TEST_CHROMIUM"))
        except sync_api.Error as e:
            pytest.skip(f"no Chromium for Playwright: {str(e).splitlines()[0]}")
        page = browser.new_page(viewport={"width": 1280, "height": 800})

        def listening() -> bool:
            return re.search(r"RECORDING \d:\d\d", page.inner_text("#home"), re.IGNORECASE) is not None

        rig.stop_server()
        page.goto(rig.url + "/kiosk")  # the browser is up before the server
        assert "Jarvis cannot be reached" in page.inner_text("body")
        code = rig.start_server().pop()
        page.wait_for_selector("#pair-code", timeout=20000)
        page.fill("#pair-code", code)
        page.press("#pair-code", "Enter")
        page.wait_for_selector("#home:not([hidden])")
        page.wait_for_selector("#sun:not([hidden])")  # brightness is offered through the agent
        assert not listening()
        rig.say_wake_word()
        until(listening)
        browser.close()


# ---- config, token, install ------------------------------------------------------------------------


def test_config_refuses_unsafe_or_wrong_addresses():
    assert ScreenConfig(server="https://jarvis.example.net/").server == "https://jarvis.example.net"
    assert ScreenConfig(server="http://jarvis.example.net:8787", allow_http=True).allow_http
    for bad in (
        "http://jarvis.example.net:8787",  # token and voice in the clear
        "jarvis.example.net",
        "https://user:pw@jarvis.example.net",
        "https://jarvis.example.net/kiosk",
        "http://localhost:8787",  # itself
    ):
        with pytest.raises(ValueError):
            ScreenConfig(server=bad)


def test_token_file_is_owner_only_also_over_an_open_one(tmp_path):
    (tmp_path / "token").write_text("old")
    (tmp_path / "token").chmod(0o644)
    save_token(tmp_path, "new")
    assert stat.S_IMODE((tmp_path / "token").stat().st_mode) == 0o600
    assert (tmp_path / "token").read_text() == "new\n"


async def test_pairing_refuses_a_token_with_more_than_kiosk_rights(tmp_path, monkeypatch):
    from aiohttp import web

    from personal_claude_assistant.kiosk_screen.link import NotPaired

    async def pair(_):
        return web.json_response({"token": "owner-token", "device": {"name": "agent"}, "user": "u"})

    async def status(_):
        return web.json_response({"ok": True, "version": "1", "role": "admin"})  # an owner device's answer

    app = web.Application()
    app.add_routes([web.post("/api/v1/pair", pair), web.get("/api/v1/status", status)])
    runner = web.AppRunner(app)
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    try:
        with pytest.raises(NotPaired, match="revoke the device 'agent'") as e:
            await cli.pair(ScreenConfig(server=f"http://127.0.0.1:{port}"), tmp_path, "CODE", "agent")
        assert "owner-token" not in str(e.value) and not (tmp_path / "token").exists()
    finally:
        await runner.cleanup()


def test_install_writes_service_autostart_and_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    folder = tmp_path / "jarvis-kiosk-screen"
    assert cli.main(["--dir", str(folder), "install", "--server", "http://jarvis.example.net"]) == 1
    assert not folder.exists()  # refused before anything was written
    assert cli.main(["--dir", str(folder), "install", "--server", "https://jarvis.example.net"]) == 0
    unit = (tmp_path / "systemd/user" / cli.UNIT).read_text()
    assert f'ExecStart="{sys.executable}" -m {cli.MODULE} run' in unit and "Restart=always" in unit
    assert f"-m {cli.MODULE} browser" in (tmp_path / "autostart" / cli.AUTOSTART).read_text()
    config = folder / "config.yaml"
    config.write_text(config.read_text() + "port: 9000\n")
    assert cli.main(["--dir", str(folder), "install", "--server", "https://new.example.net"]) == 0
    assert (load(folder).server, load(folder).port) == ("https://new.example.net", 9000)  # own settings stay
    assert "systemctl --user" in capsys.readouterr().out


def test_browser_command_gets_the_local_address(monkeypatch):
    seen = []
    monkeypatch.setattr(cli.urllib.request, "urlopen", lambda *a, **k: open(os.devnull))
    monkeypatch.setattr(cli.os, "execvp", lambda f, argv: seen.append(argv))
    cli.browser(ScreenConfig(server="https://jarvis.example.net"))
    assert "--app=http://localhost:8787/kiosk" in seen[0]


def test_event_parsing_survives_broken_frames():
    assert parse_block('id: 3\nevent: a\ndata: {"x": 1}') == ("a", {"x": 1})
    assert parse_block(": ping") == ("", {})
    assert parse_block("event: a\ndata: {broken") == ("", {})
    assert parse_block("event: a\ndata: [1]") == ("", {})


# ---- the server side alone ---------------------------------------------------------------------------


def test_images_on_other_pages_cannot_use_up_the_servers_token_limit(rig):
    for site in ("cross-site", "same-site"):
        r = httpx.get(rig.url + "/api/v1/status", headers={"Sec-Fetch-Site": site})
        assert r.status_code == 403, site  # answered here: a 401 would come from the server and count there
    r = httpx.get(rig.url + "/api/v1/status", headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 401


async def test_showing_the_wifi_code_keeps_the_page_linked_to_its_screen():
    """The status check behind the Wi-Fi code must name the screen, or the server unlinks the page."""
    from aiohttp import ClientSession, web
    from aiohttp.test_utils import TestServer, make_mocked_request

    from personal_claude_assistant.kiosk.screens import HEADER
    from personal_claude_assistant.kiosk_screen.proxy import Proxy

    seen = []

    async def status(req):
        seen.append((req.headers.get(HEADER), req.headers.get("Authorization")))
        return web.json_response({})

    async def no_wifi():
        return None

    app = web.Application()
    app.router.add_get("/api/v1/status", status)
    async with TestServer(app) as server, ClientSession() as http:
        cfg = ScreenConfig(server=str(server.make_url("")).rstrip("/"), wifi_qr=True)
        req = make_mocked_request("GET", "/api/v1/kiosk/wifi", headers={"Authorization": "Bearer page"})
        with pytest.raises(web.HTTPNotFound):  # accepted by the server; this machine has no Wi-Fi to show
            await Proxy(cfg, http, "s" * 32, no_wifi)._local_wifi(req)
    assert seen == [("s" * 32, "Bearer page")]


async def test_hub_links_pages_by_screen_and_leaves_the_rest_alone():
    from types import SimpleNamespace

    from personal_claude_assistant.kiosk.screens import DISPLAY_EVENT, HEADER, ScreenHub, _Agent

    sent = []

    class Channel:
        def send_kiosk(self, chat, kind, data):
            sent.append((chat, kind, data))
            return 1

    hub = ScreenHub(Channel(), answer_timeout=0.05, wait=0)
    here, there = "a" * 32, "b" * 32
    agent, page, far, local = (SimpleNamespace(id=i) for i in (1, 2, 3, 4))
    hub._agents[agent.id] = _Agent(here, display=True)
    hub.note(page, {HEADER: here})
    hub.note(far, {HEADER: there})
    hub.note(local, {})
    assert hub.wake(agent, 0.8, "t") == 1 and [c for c, *_ in sent] == ["kiosk:2"]
    assert hub.display_for(local) is None  # the one-machine setup keeps its own display
    assert await hub.display_for(page).set_percent(0) is None  # nobody answers: unavailable, not an error
    assert sent[-1][:2] == ("kiosk:1", DISPLAY_EVENT) and sent[-1][2]["percent"] == 1  # never 0
    assert await hub.display_for(far).get_percent() is None and hub._asked == {}
    hub.note(page, {})  # opened without the agent again
    assert hub.display_for(page) is None and hub.wake(agent, 0.8, "t") == 0
    with pytest.raises(LookupError):
        hub.wake(page, 0.8, "t")
