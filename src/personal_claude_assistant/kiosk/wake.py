"""Local "Hey Jarvis" wake word for the kiosk (openWakeWord, pretrained `hey_jarvis`, onnx).

A background task reads the microphone through a fixed-argv capture process (no shell; PipeWire `pw-record`
by default, raw 16 kHz mono s16le on stdout), cuts it into 80 ms frames and scores each frame with the
model in a worker thread. A score at or above the threshold (for `min_consecutive` frames, and outside the
cooldown) emits one `kiosk.wake` event to the kiosk devices. Audio stays in memory frame by frame: it is
never written to disk, never logged and never leaves the machine; only the score is logged.

Capture failure or EOF restarts the process with exponential backoff (2 s doubling to 60 s), one WARNING
per failure kind. A missing model (offline) leaves the listener off until the next restart."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from ..config import WakeWordConfig
from ..util.extras import MissingExtra, has_module, require

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80 ms, what openWakeWord expects
FRAME_BYTES = FRAME_SAMPLES * 2
BACKOFF_START = 2.0
BACKOFF_MAX = 60.0
HEALTHY_SECONDS = 30.0  # a capture that ran this long resets the backoff
DOWNLOAD_TIMEOUT = 180.0
EVENT = "kiosk.wake"

ScoreFn = Callable[[bytes], float]
ModelFactory = Callable[[WakeWordConfig], ScoreFn]
Downloader = Callable[[str], None]
Emit = Callable[[float, str], None]


class Capture(Protocol):
    stdout: Any

    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    async def wait(self) -> int: ...


Spawn = Callable[[list[str]], Awaitable[Capture]]


async def _spawn(argv: list[str]) -> Capture:
    return await asyncio.create_subprocess_exec(  # type: ignore[return-value]
        *argv,  # fixed argv, no shell; stderr is not kept
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )


def is_path(model: str) -> bool:
    return model.endswith(".onnx") or "/" in model or "\\" in model


def unavailable_reason(
    cfg: WakeWordConfig,
    platform: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    module_present: Callable[[str], bool] = has_module,
) -> str | None:
    """Why the listener cannot run here (None = it can)."""
    if not (platform or sys.platform).startswith("linux"):
        return "it needs Linux (PipeWire/PulseAudio capture on the kiosk machine)"
    if which(cfg.command[0]) is None:
        return f"the capture command {cfg.command[0]!r} is not installed"
    if not module_present("openwakeword"):
        return "openwakeword is not installed (enable with: uv sync --extra wake)"
    if is_path(cfg.model) and not Path(cfg.model).expanduser().is_file():
        return f"the custom model file {cfg.model!r} does not exist"
    return None


def default_download(model: str) -> None:
    """Fetch the small pretrained models (a few MB) into openWakeWord's resource folder."""
    utils = require("openwakeword.utils", "wake")
    utils.download_models([model])


def default_model_factory(cfg: WakeWordConfig) -> ScoreFn:
    """openWakeWord on onnxruntime; the score function takes one 1280-sample s16le frame."""
    oww = require("openwakeword", "wake")
    np = require("numpy", "wake")
    path = str(Path(cfg.model).expanduser()) if is_path(cfg.model) else cfg.model
    model = oww.Model(wakeword_models=[path], inference_framework="onnx")

    def score(frame: bytes) -> float:
        out = model.predict(np.frombuffer(frame, dtype=np.int16))
        return float(max(out.values(), default=0.0))

    return score


async def ensure_model(cfg: WakeWordConfig, download: Downloader = default_download) -> str:
    """Download the pretrained model when needed (in a thread, with a timeout). Returns a one-line result;
    raises on failure. A custom .onnx path needs no download."""
    if is_path(cfg.model):
        return f"custom model {cfg.model}: nothing to download"
    await asyncio.wait_for(asyncio.to_thread(download, cfg.model), DOWNLOAD_TIMEOUT)
    return f"model {cfg.model} is ready"


class WakeListener:
    def __init__(
        self,
        cfg: WakeWordConfig,
        emit: Emit,
        *,
        spawn: Spawn = _spawn,
        model_factory: ModelFactory = default_model_factory,
        download: Downloader = default_download,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[asyncio.Event, float], Awaitable[None]] | None = None,
    ):
        self.cfg = cfg
        self._emit = emit
        self._spawn = spawn
        self._factory = model_factory
        self._download = download
        self._clock = clock
        self._now = now
        self._sleep = sleep or self._wait_stop
        self._warned: set[str] = set()
        self._consecutive = 0
        self._last_fire: float | None = None
        self.fired = 0

    @staticmethod
    async def _wait_stop(stop: asyncio.Event, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), seconds)

    def _warn_once(self, kind: str, msg: str, *args: object) -> None:
        if kind not in self._warned:
            self._warned.add(kind)
            log.warning(msg, *args)

    async def _load(self) -> ScoreFn | None:
        """Build the model (downloading the pretrained files on first use); None = stay off until restart."""
        try:
            try:
                return await asyncio.to_thread(self._factory, self.cfg)
            except MissingExtra:
                raise
            except Exception:  # noqa: BLE001 - usually "model files not there yet"
                if is_path(self.cfg.model):
                    raise
            await ensure_model(self.cfg, self._download)
            return await asyncio.to_thread(self._factory, self.cfg)
        except MissingExtra as e:
            log.warning("wake word: %s", e)
        except TimeoutError:
            log.warning("wake word: model download timed out; wake word stays off until restart")
        except Exception as e:  # noqa: BLE001 - offline, disk, bad model: never crash the server
            log.warning(
                "wake word: model %r unavailable (%s); stays off until restart "
                "(try `uv run assistant kiosk wake-setup`)",
                self.cfg.model,
                type(e).__name__,
            )
        return None

    async def run(self, stop: asyncio.Event) -> None:
        score = await self._load()
        if score is None:
            return
        log.info("wake word: listening for %r (threshold %.2f)", self.cfg.model, self.cfg.threshold)
        backoff = BACKOFF_START
        while not stop.is_set():
            started = self._clock()
            try:
                proc = await self._spawn(list(self.cfg.command))
            except OSError as e:
                self._warn_once("spawn", "wake word: cannot start the capture command (%s)", type(e).__name__)
            else:
                try:
                    await self._pump(proc, score, stop)
                finally:
                    await self._terminate(proc)
                self._warn_once("eof", "wake word: the capture stream ended; restarting with backoff")
            if self._clock() - started >= HEALTHY_SECONDS:
                backoff = BACKOFF_START
            await self._sleep(stop, backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

    async def _pump(self, proc: Capture, score: ScoreFn, stop: asyncio.Event) -> None:
        buf = bytearray()
        while not stop.is_set():
            try:
                chunk = await proc.stdout.read(FRAME_BYTES * 4)
            except OSError:
                self._warn_once("read", "wake word: reading the capture stream failed")
                return
            if not chunk:
                return
            buf += chunk
            while len(buf) >= FRAME_BYTES:
                frame = bytes(buf[:FRAME_BYTES])
                del buf[:FRAME_BYTES]
                try:
                    value = await asyncio.to_thread(score, frame)
                except Exception as e:  # noqa: BLE001 - one bad frame must not stop listening
                    self._warn_once("score", "wake word: scoring failed (%s)", type(e).__name__)
                    continue
                self._observe(value)

    def _observe(self, value: float) -> None:
        self._consecutive = self._consecutive + 1 if value >= self.cfg.threshold else 0
        if self._consecutive < self.cfg.min_consecutive:
            return
        now = self._clock()
        if self._last_fire is not None and now - self._last_fire < self.cfg.cooldown_seconds:
            return
        self._last_fire = now
        self._consecutive = 0
        self.fired += 1
        log.info("wake word: detected (score %.2f)", value)
        try:
            self._emit(round(value, 3), self._now().isoformat())
        except Exception:  # noqa: BLE001
            log.exception("wake word: emitting the event failed")

    @staticmethod
    async def _terminate(proc: Capture) -> None:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 3.0)
        except (TimeoutError, asyncio.CancelledError):
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 2.0)
