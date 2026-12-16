"""Kiosk wake word: listener with a fake capture stream and fake model, config, event scoping, CLI.

No microphone, no model download, no network. Untested: real pw-record/parec, the real openWakeWord model."""

import asyncio
import logging

import pytest
from pydantic import ValidationError
from test_kiosk import clock, pair, parts  # noqa: F401  (fixtures)

from personal_claude_assistant.app_api import kiosk_cli
from personal_claude_assistant.app_api.api import event_stream
from personal_claude_assistant.app_api.devices import ROLE_KIOSK
from personal_claude_assistant.config import KioskConfig, Settings, WakeWordConfig
from personal_claude_assistant.core.kiosk import kiosk_chat_id
from personal_claude_assistant.kiosk import wake
from personal_claude_assistant.kiosk.feature import KioskWakeFeature
from personal_claude_assistant.kiosk.wake import FRAME_BYTES, WakeListener, unavailable_reason
from personal_claude_assistant.util.extras import MissingExtra

MARK = bytes([0x7B, 0x2D]) * 4  # recognisable "audio" bytes: must never show up in logs or files


class Stdout:
    def __init__(self, chunks, hang=False):
        self.chunks, self.hang = list(chunks), hang

    async def read(self, n):
        if self.chunks:
            return self.chunks.pop(0)
        if self.hang:
            await asyncio.Event().wait()
        return b""


class Proc:
    def __init__(self, chunks, hang=False):
        self.stdout = Stdout(chunks, hang)
        self.terminated = self.killed = False

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    async def wait(self):
        return 0


def frames(n):
    return [(MARK * (FRAME_BYTES // len(MARK)))[:FRAME_BYTES] for _ in range(n)]


class Harness:
    def __init__(self, scores, cfg=None, procs=None, clock_step=0.08, **kw):
        self.scores = list(scores)
        self.scored = 0
        self.t = 0.0
        self.step = clock_step
        self.events = []
        self.sleeps = []
        self.procs = procs or [Proc(frames(len(self.scores)))]
        self.spawned = []
        self.stop = asyncio.Event()
        self.cfg = cfg or WakeWordConfig(enabled=True)

        def clock_fn():
            return self.t

        def model_factory(_cfg):
            def score(frame):
                self.scored += 1
                self.t += self.step  # time passes with the audio
                return self.scores.pop(0) if self.scores else 0.0

            return score

        async def spawn(argv):
            self.spawned.append(argv)
            if not self.procs:
                self.stop.set()
                return Proc([])
            return self.procs.pop(0)

        async def sleep(stop, seconds):
            self.sleeps.append(seconds)
            if len(self.sleeps) >= kw.get("max_sleeps", 1):
                stop.set()

        self.listener = WakeListener(
            self.cfg,
            lambda score, at: self.events.append((score, at)),
            spawn=spawn,
            model_factory=model_factory,
            clock=clock_fn,
            sleep=sleep,
        )

    async def run(self):
        await asyncio.wait_for(self.listener.run(self.stop), 5)
        return self


async def test_fires_on_threshold_and_not_below():
    h = await Harness([0.1, 0.49, 0.5, 0.2, 0.9], WakeWordConfig(enabled=True, cooldown_seconds=0)).run()
    assert [round(s, 2) for s, _ in h.events] == [0.5, 0.9]
    assert h.events[0][1].endswith("+00:00")  # iso time, UTC
    quiet = await Harness([0.1, 0.4, 0.49]).run()
    assert quiet.events == []


async def test_min_consecutive_needs_a_run_of_frames():
    cfg = WakeWordConfig(enabled=True, min_consecutive=3, cooldown_seconds=0)
    h = await Harness([0.9, 0.9, 0.1, 0.9, 0.9, 0.9, 0.9], cfg).run()
    assert len(h.events) == 1  # 0.9 0.9 0.1 broke the run; the second run fires once at its third frame


async def test_cooldown_blocks_a_second_wake():
    cfg = WakeWordConfig(enabled=True, cooldown_seconds=8.0)
    # 0.08 s per frame: 20 frames = 1.6 s, inside the cooldown; then jump the clock
    h = Harness([0.9] * 20, cfg)
    await h.run()
    assert len(h.events) == 1
    h2 = Harness(
        [0.9] * 3, cfg, clock_step=5.0
    )  # 5 s per frame: frame 1 fires, 2 blocked (5 s), 3 fires (10 s)
    await h2.run()
    assert len(h2.events) == 2


async def test_odd_chunk_sizes_are_reassembled_into_exact_frames():
    data = b"".join(frames(4)) + b"\x01"  # 4 frames + one stray byte
    chunks = [
        data[:1],
        data[1:1000],
        data[1000 : 1000 + FRAME_BYTES * 2 + 3],
        data[1000 + FRAME_BYTES * 2 + 3 :],
    ]
    h = await Harness([0.0] * 4, procs=[Proc(chunks)]).run()
    assert h.scored == 4  # the stray byte never becomes a partial frame


async def test_eof_restarts_with_exponential_backoff_and_one_warning(caplog):
    caplog.set_level(logging.INFO)
    procs = [Proc([]) for _ in range(8)]
    h = await Harness([], procs=list(procs), max_sleeps=7).run()
    assert h.sleeps == [2, 4, 8, 16, 32, 60, 60]
    assert len(h.spawned) == 7
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
    assert all(p.terminated for p in procs[:7])


async def test_spawn_failure_warns_once_and_keeps_trying(caplog):
    h = Harness([], max_sleeps=3)

    async def boom(argv):
        raise FileNotFoundError("pw-record")

    h.listener._spawn = boom
    with caplog.at_level(logging.WARNING):
        await h.run()
    assert h.sleeps == [2, 4, 8]
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_cancel_terminates_the_capture_process():
    p = Proc([], hang=True)
    h = Harness([], procs=[p])
    task = asyncio.create_task(h.listener.run(h.stop))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert p.terminated


async def test_audio_never_reaches_logs_or_files(caplog, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    caplog.set_level(logging.DEBUG)
    h = await Harness([0.9, 0.9, 0.1], WakeWordConfig(enabled=True, cooldown_seconds=0)).run()
    assert h.events
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "detected (score 0.90)" in text
    assert "7b2d" not in text.lower() and repr(MARK) not in text and MARK.decode("latin1") not in text
    assert list(tmp_path.iterdir()) == []


async def test_model_download_on_first_start_then_listens():
    cfg = WakeWordConfig(enabled=True)
    state = {"have": False, "downloaded": []}

    def factory(_cfg):
        if not state["have"]:
            raise FileNotFoundError("model files missing")
        return lambda frame: 0.0

    def download(name):
        state["downloaded"].append(name)
        state["have"] = True

    stop = asyncio.Event()
    stop.set()
    lst = WakeListener(cfg, lambda *a: None, model_factory=factory, download=download)
    assert await lst._load() is not None
    assert state["downloaded"] == ["hey_jarvis"]


async def test_offline_download_failure_stays_off_with_one_warning(caplog):
    def factory(_cfg):
        raise FileNotFoundError("missing")

    def download(name):
        raise OSError("offline")

    spawned = []

    async def spawn(argv):
        spawned.append(argv)

    lst = WakeListener(
        WakeWordConfig(enabled=True), lambda *a: None, spawn=spawn, model_factory=factory, download=download
    )
    with caplog.at_level(logging.INFO):
        await asyncio.wait_for(lst.run(asyncio.Event()), 5)
    assert spawned == []
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_missing_extra_is_reported_with_the_hint(caplog):
    def factory(_cfg):
        raise MissingExtra("wake", "openwakeword")

    lst = WakeListener(WakeWordConfig(enabled=True), lambda *a: None, model_factory=factory)
    with caplog.at_level(logging.WARNING):
        await asyncio.wait_for(lst.run(asyncio.Event()), 5)
    assert "uv sync --extra wake" in caplog.text


async def test_argv_is_fixed_and_no_shell(monkeypatch):
    seen = {}

    async def fake_exec(*argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return Proc([])

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    cfg = WakeWordConfig(enabled=True)
    await wake._spawn(list(cfg.command))
    assert seen["argv"][:1] == ("pw-record",) and "16000" in seen["argv"] and "s16" in seen["argv"]
    assert "shell" not in seen["kw"] and seen["kw"]["stdin"] == asyncio.subprocess.DEVNULL


# ---- config and availability -------------------------------------------------------------------


def test_disabled_by_default():
    assert KioskConfig().wake_word.enabled is False
    assert Settings().kiosk.wake_word.enabled is False
    assert KioskWakeFeature().enabled(KioskConfig()) is False


def test_config_validation():
    assert WakeWordConfig(model="hey_jarvis").model == "hey_jarvis"
    assert WakeWordConfig(model="/models/custom.onnx").model == "/models/custom.onnx"
    for bad in ("", "a b", "/models/custom.bin", "x;rm"):
        with pytest.raises(ValidationError):
            WakeWordConfig(model=bad)
    for t in (0.0, 0.05, 1.0):
        with pytest.raises(ValidationError):
            WakeWordConfig(threshold=t)
    assert WakeWordConfig(threshold=0.1).threshold == 0.1 and WakeWordConfig(threshold=0.99)
    for cmd in ([], [""], ["pw-record", "  "]):
        with pytest.raises(ValidationError):
            WakeWordConfig(command=cmd)
    with pytest.raises(ValidationError):
        WakeWordConfig(min_consecutive=0)
    assert WakeWordConfig().command[0] == "pw-record"


def test_unavailable_reasons():
    cfg = WakeWordConfig(enabled=True)
    have = lambda _n: "/usr/bin/x"  # noqa: E731
    mod = lambda _n: True  # noqa: E731
    assert unavailable_reason(cfg, "linux", have, mod) is None
    assert "Linux" in unavailable_reason(cfg, "darwin", have, mod)
    assert "pw-record" in unavailable_reason(cfg, "linux", lambda _n: None, mod)
    assert "--extra wake" in unavailable_reason(cfg, "linux", have, lambda _n: False)
    custom = WakeWordConfig(enabled=True, model="/nonexistent/x.onnx")
    assert "does not exist" in unavailable_reason(custom, "linux", have, mod)


def test_feature_is_off_with_one_info_when_the_host_cannot(monkeypatch, caplog):
    import personal_claude_assistant.kiosk.feature as feat

    monkeypatch.setattr(feat, "unavailable_reason", lambda cfg: "the capture command 'x' is not installed")
    kiosk = KioskConfig(wake_word=WakeWordConfig(enabled=True))
    f = KioskWakeFeature()
    with caplog.at_level(logging.INFO):
        assert f.build(None, kiosk) is None  # nothing in ctx is touched before the check
    assert f.background() == []
    assert [r.levelno for r in caplog.records] == [logging.INFO]


def test_feature_builds_when_the_host_can(monkeypatch):
    import personal_claude_assistant.kiosk.feature as feat

    monkeypatch.setattr(feat, "unavailable_reason", lambda cfg: None)

    class Ctx:
        channels = {}

    f = KioskWakeFeature()
    assert f.build(Ctx(), KioskConfig(wake_word=WakeWordConfig(enabled=True))) is not None
    assert len(f.background()) == 1


# ---- the event reaches kiosk devices only --------------------------------------------------------


async def test_wake_event_reaches_kiosk_streams_and_not_the_owner(parts):  # noqa: F811
    ch, devices = parts
    _, _, kdev = pair(devices, "Deck", ROLE_KIOSK)
    _, _, kdev2 = pair(devices, "Hall", ROLE_KIOSK)
    kq = ch.subscribe(kiosk_chat_id(kdev.id))
    kq2 = ch.subscribe(kiosk_chat_id(kdev2.id))
    oq = ch.subscribe(ch.chat_id)
    f = KioskWakeFeature()
    f.channels = {"app": ch}
    f._emit(0.87, "2026-12-16T18:04:05+00:00")
    for q in (kq, kq2):
        e = q.get_nowait()
        assert e["type"] == "kiosk.wake" and e["data"] == {"score": 0.87, "at": "2026-12-16T18:04:05+00:00"}
        assert "id" not in e  # ephemeral, not replayed
    assert oq.empty()
    assert ch.broadcast_kiosk("kiosk.wake", {}) == 2


async def test_wake_event_over_the_kiosk_event_stream(parts):  # noqa: F811
    ch, devices = parts
    _, _, kdev = pair(devices, "Deck", ROLE_KIOSK)
    chat = kiosk_chat_id(kdev.id)

    async def disconnected():
        return False

    gen = event_stream(ch, 0, lambda e: e, disconnected, 0.05, chat)
    assert await anext(gen) == ": connected\n\n"
    ch.broadcast_kiosk("kiosk.wake", {"score": 0.9, "at": "t"})
    out = await asyncio.wait_for(anext(gen), 2)
    assert out.startswith("event: kiosk.wake\n") and '"score": 0.9' in out
    await gen.aclose()


# ---- CLI ------------------------------------------------------------------------------------------


def test_wake_setup_cli_with_a_fake_downloader():
    got, out = [], []
    code = kiosk_cli.wake_setup(WakeWordConfig(), download=got.append, print_=out.append)
    assert code == 0 and got == ["hey_jarvis"]
    assert "ready" in out[0] and "enabled: true" in out[-1]


def test_wake_setup_cli_failure_messages():
    out = []

    def offline(name):
        raise OSError("no network")

    assert kiosk_cli.wake_setup(WakeWordConfig(), download=offline, print_=out.append) == 1
    assert "Could not download" in out[0]

    def missing(name):
        raise MissingExtra("wake", "openwakeword")

    out.clear()
    assert kiosk_cli.wake_setup(WakeWordConfig(), download=missing, print_=out.append) == 1
    assert "uv sync --extra wake" in out[0]
    out.clear()
    assert kiosk_cli.wake_setup(WakeWordConfig(model="/m/x.onnx"), print_=out.append) == 0
    assert "nothing to download" in out[0]
