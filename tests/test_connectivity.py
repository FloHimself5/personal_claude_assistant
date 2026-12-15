"""Connectivity watchdog: Tailscale check/repair, transition notes, location freshness, doctor, /phone."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from personal_claude_assistant.config import ConnectivityConfig, Settings
from personal_claude_assistant.connectivity.checks import check_location_fresh, check_tailscale
from personal_claude_assistant.connectivity.phone import phone_command, setup_text
from personal_claude_assistant.connectivity.service import ConnectivityService
from personal_claude_assistant.connectivity.tailscale import (
    Tailscale,
    backend_state,
    serves_port,
)
from personal_claude_assistant.doctor import build_checks

CLI = Path("/fake/Tailscale")
SERVE_OK = json.dumps(
    {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {"host.example.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8787"}}}},
    }
)
TZ = ZoneInfo("UTC")


class FakeRunner:
    """Simulates the Tailscale CLI; records every call (argument lists)."""

    def __init__(self, state: str = "Running", serving: bool = True, starts: bool = True) -> None:
        self.state, self.serving, self.starts = state, serving, starts
        self.calls: list[list[str]] = []
        self.serve_fixes = True
        self.tailnet = "tail-test.ts.net"
        self.serve_out = ""
        self.serve_hangs = False

    async def __call__(self, args: list[str], timeout: float) -> tuple[int, str]:
        assert isinstance(args, list) and timeout > 0
        self.calls.append(args)
        if args[0] == "/usr/bin/open":
            if self.starts:
                self.state = "Running"
            return 0, ""
        if args[1:] == ["status", "--json"]:
            if self.state == "NoApp":
                raise OSError("no daemon")
            tailnet = {"MagicDNSSuffix": self.tailnet}
            return 0, json.dumps({"BackendState": self.state, "CurrentTailnet": tailnet})
        if args[1:] == ["serve", "status", "--json"]:
            return 0, SERVE_OK if self.serving else "{}"
        if args[1:3] == ["serve", "--bg"]:
            assert timeout <= 10
            if self.serve_hangs:
                raise TimeoutError
            if self.serve_out:
                return 1, self.serve_out
            self.serving = self.serve_fixes
            return 0, ""
        raise AssertionError(args)


async def _nosleep(_s: float) -> None:
    return None


def ts(runner: FakeRunner, **kw) -> Tailscale:
    return Tailscale(CLI, 8787, runner=runner, platform="darwin", exists=lambda p: True, sleep=_nosleep, **kw)


class Kv(dict):
    def set(self, k: str, v: str) -> None:
        self[k] = v


@dataclass
class P:
    ts: float


class FakeLocation:
    def __init__(self, ts: float | None, paused: bool = False) -> None:
        self.ts, self.paused = ts, paused

    def current(self):
        return None if self.ts is None else P(self.ts)

    def is_paused(self) -> bool:
        return self.paused


def svc(runner=None, location=None, cfg=None, sent=None, **ts_kw):
    async def send(text: str) -> None:
        sent.append(text)

    return ConnectivityService(
        cfg or ConnectivityConfig(),
        ts(runner, **ts_kw) if runner is not None else None,
        Kv(),
        send if sent is not None else None,
        location,
        TZ,
    )


def at(h: int, day: int = 10) -> float:
    return datetime(2026, 12, day, h, 0, tzinfo=TZ).timestamp()


# --- parsing ------------------------------------------------------------------------------------


def test_parse_status_and_serve():
    assert backend_state('{"BackendState": "Running"}') == "Running"
    assert backend_state("garbage") == ""
    assert serves_port(SERVE_OK, 8787)
    assert not serves_port(SERVE_OK, 9999)
    assert not serves_port("{}", 8787)
    assert serves_port("https://x.ts.net (tailnet only)\n|-- / proxy http://127.0.0.1:8787", 8787)


# --- Tailscale ensure ---------------------------------------------------------------------------


async def test_running_and_serving_no_repair():
    r = FakeRunner()
    st = await ts(r).ensure()
    assert st.ok and not st.repaired
    assert not any(c[0] == "/usr/bin/open" for c in r.calls)


async def test_starts_app_when_down():
    r = FakeRunner(state="NoApp")
    st = await ts(r).ensure()
    assert ["/usr/bin/open", "-a", "Tailscale"] in r.calls
    assert st.ok and "started app" in st.repaired


async def test_app_start_fails_after_wait():
    r = FakeRunner(state="Stopped", starts=False)
    st = await ts(r, start_wait_seconds=9).ensure()
    assert not st.ok and "Stopped" in st.detail
    assert sum(c[1:] == ["status", "--json"] for c in r.calls if len(c) > 1) == 4  # 1 + 3 polls


async def test_serve_repaired_only_when_managed():
    r = FakeRunner(serving=False)
    st = await ts(r).ensure()
    assert st.ok and [str(CLI), "serve", "--bg", "8787"] in r.calls
    r2 = FakeRunner(serving=False)
    st2 = await ts(r2, manage_serve=False).ensure()
    assert not st2.ok and not any("--bg" in c for c in r2.calls)


async def test_skipped_off_macos():
    r = FakeRunner()
    t = Tailscale(CLI, 8787, runner=r, platform="win32", exists=lambda p: True)
    st = await t.ensure()
    assert not st.supported and st.ok and r.calls == []


async def test_linux_checks_but_never_opens_an_app():
    r = FakeRunner(state="Stopped")
    t = Tailscale(CLI, 8787, runner=r, platform="linux", exists=lambda p: True, sleep=_nosleep)
    st = await t.ensure()
    assert st.supported and not st.ok and "tailscaled" in st.detail
    assert not any("open" in str(c[0]) for c in r.calls)
    ok = await Tailscale(CLI, 8787, runner=FakeRunner(), platform="linux", exists=lambda p: True).ensure()
    assert ok.supported and ok.ok


# --- transition notes ---------------------------------------------------------------------------


async def test_transition_notes_only():
    r, sent = FakeRunner(), []
    s = svc(r, sent=sent)
    await s.check_tailscale()  # unknown -> up: silent
    await s.check_tailscale()
    assert sent == []
    r.state, r.starts = "Stopped", False
    await s.check_tailscale()
    await s.check_tailscale()  # still down: no repeat
    assert len(sent) == 1 and "down" in sent[0]
    r.starts = True
    await s.check_tailscale()
    assert len(sent) == 2 and "Tailscale back" in sent[1]


async def test_serve_repair_is_silent():
    r, sent = FakeRunner(serving=False), []
    s = svc(r, sent=sent)
    st = await s.check_tailscale()
    assert st and st.ok and sent == []


# --- location watchdog --------------------------------------------------------------------------


async def test_stale_reminder_waking_hours_and_rate_limit():
    sent: list[str] = []
    loc = FakeLocation(at(1))  # last point 01:00
    s = svc(location=loc, sent=sent)
    assert not await s.check_location(at(5))  # 4 h: fresh enough
    assert not await s.check_location(at(7))  # 6 h stale but before waking hours
    assert await s.check_location(at(8))  # 7 h, waking
    assert "OwnTracks" in sent[0] and "Unrestricted" in sent[0] and "Always-on" in sent[0]
    assert not await s.check_location(at(19))  # < 12 h since reminder
    assert not await s.check_location(at(23))  # outside waking (end exclusive)
    assert await s.check_location(at(8, 11))  # next day, 24 h later
    assert len(sent) == 2


async def test_stale_skipped_when_paused_or_disabled():
    sent: list[str] = []
    assert not await svc(location=FakeLocation(0, paused=True), sent=sent).check_location(at(12))
    assert not await svc(location=None, sent=sent).check_location(at(12))
    assert await svc(location=FakeLocation(None), sent=sent).check_location(at(12))  # never a point
    assert len(sent) == 1 and "no point stored" in sent[0]


# --- doctor -------------------------------------------------------------------------------------


async def test_doctor_checks():
    s = svc(FakeRunner(), location=FakeLocation(at(11)), sent=[])
    s.clock = lambda: at(12)
    c = await check_tailscale(s)
    assert c.ok and "8787" in c.detail
    assert (await check_location_fresh(s)).ok
    s.clock = lambda: at(20)
    stale = await check_location_fresh(s)
    assert not stale.ok and stale.detail.startswith("stale") and stale.fix_hint
    assert (await check_location_fresh(svc(location=None))).ok
    down = svc(FakeRunner(state="Stopped"))
    c2 = await check_tailscale(down)
    assert not c2.ok and c2.fix_hint
    # doctor check is read-only: no repair attempts
    assert not any(c[0] == "/usr/bin/open" for c in down.tailscale.run.calls)


def test_build_checks_includes_connectivity():
    s = svc(FakeRunner(), location=None)
    checks = build_checks(Settings(), {}, connectivity=s)
    assert "Tailscale" in checks and "Location fresh" in checks
    assert "Tailscale" not in build_checks(Settings(), {})


# --- /phone setup -------------------------------------------------------------------------------


async def test_phone_setup_text():
    text = setup_text("https://host.example.ts.net")
    for part in (
        "Always-on VPN",
        "Network & internet → VPN",
        "Block connections without VPN",
        "Unrestricted",
        "Allow all the time",
        "Significant",
        "Move",
        "https://host.example.ts.net/owntracks",
    ):
        assert part in text
    handler = phone_command("https://host.example.ts.net/")
    assert "host.example.ts.net/owntracks" in await handler(None, "setup")
    assert (await handler(None, "nope")).startswith("Usage")
    assert "<dashboard.public_url>/owntracks" in setup_text("")


async def test_probe_reachable_skips_cli():
    from pathlib import Path

    from personal_claude_assistant.connectivity.tailscale import Tailscale

    calls = []

    async def runner(args, timeout):
        calls.append(args)
        return 1, "error"

    async def probe():
        return True

    ts = Tailscale(Path("/x"), 8787, runner=runner, platform="darwin", exists=lambda p: True, probe=probe)
    st = await ts.ensure()
    assert st.ok and "reachable" in st.detail and calls == []


async def test_probe_down_falls_back_to_cli():
    from pathlib import Path

    from personal_claude_assistant.connectivity.tailscale import Tailscale

    async def runner(args, timeout):
        if args[1] == "status":
            return 0, '{"BackendState": "Running"}'
        return 0, '{"Web": {"h:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8787"}}}}}'

    async def probe():
        raise OSError("no route")

    ts = Tailscale(Path("/x"), 8787, runner=runner, platform="darwin", exists=lambda p: True, probe=probe)
    assert (await ts.status()).ok


# --- wrong tailnet / serve not enabled ----------------------------------------------------------

URL = "https://mac.tail-test.ts.net"


def test_tailnet_parsing():
    from personal_claude_assistant.connectivity.tailscale import expected_suffix, tailnet_suffix

    assert expected_suffix("https://mac.tail-test.ts.net/") == "tail-test.ts.net"
    assert expected_suffix("http://100.64.0.1:8787") == ""
    assert expected_suffix("https://example.org") == ""
    assert tailnet_suffix('{"CurrentTailnet": {"MagicDNSSuffix": "a.ts.net"}}') == "a.ts.net"
    assert tailnet_suffix('{"Self": {"DNSName": "mac.b.ts.net."}}') == "b.ts.net"
    assert tailnet_suffix("garbage") == ""


async def test_wrong_tailnet_no_serve_and_one_alert():
    r, sent = FakeRunner(serving=False), []
    r.tailnet = "other.ts.net"
    s = svc(r, sent=sent, public_url=URL)
    st = await s.check_tailscale()
    assert st and not st.ok and st.wrong_tailnet
    assert "another tailnet (other.ts.net), expected tail-test.ts.net" in st.detail
    await s.check_tailscale()
    assert not any("--bg" in c for c in r.calls)
    assert len(sent) == 1 and "account" in sent[0]
    c = await check_tailscale(s)
    assert not c.ok and "account" in c.fix_hint
    r.tailnet = "tail-test.ts.net"  # switched back: serve repaired, "back" note
    st = await s.check_tailscale()
    assert st and st.ok and len(sent) == 2 and "back" in sent[1]


async def test_ip_public_url_skips_tailnet_check():
    r = FakeRunner()
    r.tailnet = "other.ts.net"
    st = await ts(r, public_url="http://100.64.0.1:8787").ensure()
    assert st.ok


async def test_serve_not_enabled_backs_off():
    now = [1000.0]
    r, kv = FakeRunner(serving=False), Kv()
    r.serve_out = "Serve is not enabled on your tailnet.\nTo enable, visit:\n  https://login.example/x"
    t = ts(r, public_url=URL, kv=kv, clock=lambda: now[0])
    st = await t.ensure()
    assert not st.ok and "not enabled" in st.detail and kv
    n_serve = lambda: sum("--bg" in c for c in r.calls)  # noqa: E731
    assert n_serve() == 1
    now[0] += 3600
    st = await t.ensure()
    assert not st.ok and "paused" in st.detail and n_serve() == 1
    now[0] += 6 * 3600
    r.serve_out = ""
    assert (await t.ensure()).ok and n_serve() == 2


async def test_serve_timeout_backs_off_in_memory():
    r = FakeRunner(serving=False)
    r.serve_hangs = True
    t = ts(r, clock=lambda: 5000.0)
    st = await t.ensure()
    assert not st.ok and "timed out" in st.detail
    await t.ensure()
    assert sum("--bg" in c for c in r.calls) == 1


def test_find_cli_prefers_configured_then_path_then_local_bin(tmp_path):
    from pathlib import Path

    from personal_claude_assistant.connectivity.tailscale import find_cli

    conf = Path("/Applications/none/Tailscale")
    local = tmp_path / ".local" / "bin" / "tailscale"
    assert find_cli(conf, which=lambda n: None, exists=lambda p: p == conf, home=tmp_path) == conf
    assert find_cli(conf, which=lambda n: "/usr/bin/tailscale", exists=lambda p: False) == Path(
        "/usr/bin/tailscale"
    )
    assert find_cli(conf, which=lambda n: None, exists=lambda p: p == local, home=tmp_path) == local
    assert find_cli(conf, which=lambda n: None, exists=lambda p: False, home=tmp_path) == conf


async def test_userspace_networking_running_is_not_down():
    # userspace-networking: no tun device, but BackendState is still Running and serve works
    r = FakeRunner()
    t = Tailscale(CLI, 8787, runner=r, platform="linux", exists=lambda p: True)
    st = await t.status()
    assert st.running and st.ok
