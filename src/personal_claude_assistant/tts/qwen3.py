"""Qwen3-TTS voice (mlx-audio, Apple Silicon): designed once from a text prompt, then cloned for every reply.

First use per (voice, language): the VoiceDesign model speaks `reference_texts[lang]` in the voice described
by `design_prompts[voice]`; the clip (WAV + its text) is stored under the reference dir. Every reply is then
spoken by the Base model cloning that clip, so the voice stays identical between calls. `/voice redesign`
deletes the clips and designs new ones.

The models run in a worker process by default (a crash or out-of-memory there leaves the assistant up);
they stay loaded while replies come in and are dropped after `idle_unload_min` minutes without use."""

from __future__ import annotations

import json
import logging
import select
import subprocess
import sys
import tempfile
import threading
import wave
from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from ..util.osinfo import is_apple_silicon
from .service import TtsError

if TYPE_CHECKING:
    from ..config import TtsQwen3Config

log = logging.getLogger(__name__)


def unavailable_reason(
    silicon: bool | None = None, has_module: Callable[[str], bool] | None = None
) -> str | None:
    """Why the Qwen3 voice can't run here, or None when it can."""
    if not (is_apple_silicon() if silicon is None else silicon):
        return "the Qwen3 voice needs a Mac with Apple Silicon"
    found = has_module("mlx_audio") if has_module else find_spec("mlx_audio") is not None
    if not found:
        return "mlx-audio is not installed (`uv sync --extra voice-mlx`)"
    return None


class Backend(Protocol):
    def run(self, op: str, **kw: Any) -> tuple[bytes, int]: ...
    def close(self) -> None: ...


class InProcessBackend:
    """Models in this process (no isolation; for debugging)."""

    def __init__(self) -> None:
        from .qwen3_runtime import Qwen3Runtime

        self.rt = Qwen3Runtime()

    def run(self, op: str, **kw: Any) -> tuple[bytes, int]:
        return getattr(self.rt, op)(**kw)

    def close(self) -> None:
        self.rt.unload()


class SubprocessBackend:
    """Models in a worker process (`qwen3_worker`), started on first use, ended by `close()`."""

    def __init__(self, log_file: Path, timeout_s: float = 300, cmd: list[str] | None = None) -> None:
        self.log_file = log_file
        self.timeout_s = timeout_s
        self.cmd = cmd or [sys.executable, "-m", "personal_claude_assistant.tts.qwen3_worker"]
        self.proc: subprocess.Popen[str] | None = None

    def _start(self) -> subprocess.Popen[str]:
        if self.proc is not None and self.proc.poll() is None:
            return self.proc
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        with self.log_file.open("w", encoding="utf-8") as err:
            self.proc = subprocess.Popen(
                self.cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=err,
                encoding="utf-8",  # JSON lines in both directions
                bufsize=1,
            )
        return self.proc

    def run(self, op: str, **kw: Any) -> tuple[bytes, int]:
        proc = self._start()
        assert proc.stdin is not None and proc.stdout is not None
        with tempfile.TemporaryDirectory(prefix="jarvis-tts-") as tmp:
            out = Path(tmp) / "out.pcm"
            try:
                proc.stdin.write(json.dumps({"op": op, "out": str(out), **kw}) + "\n")
                proc.stdin.flush()
            except OSError as e:
                self.close()
                raise TtsError(f"Qwen3 voice worker is gone ({e}).") from e
            ready, _, _ = select.select([proc.stdout], [], [], self.timeout_s)
            line = proc.stdout.readline() if ready else ""
            if not line:
                code = None
                if ready:  # end of output: the worker is exiting
                    try:
                        code = proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                self.close()
                why = f"exited with {code}" if code is not None else f"no answer in {self.timeout_s:.0f} s"
                raise TtsError(f"Qwen3 voice worker {why} (see {self.log_file.name}).")
            reply = json.loads(line)
            if not reply.get("ok"):
                raise TtsError(f"Qwen3 voice failed: {reply.get('error')}")
            return out.read_bytes(), int(reply["rate"])

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
        if proc.stdout:
            proc.stdout.close()


def write_wav(path: Path, pcm: bytes, rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    tmp.replace(path)


class Qwen3Synth:
    """Synthesizer for the Qwen3 voice. Voice names are `<voice>/<lang>` (see `voice_map`)."""

    def __init__(
        self,
        cfg: TtsQwen3Config,
        ref_dir: Path,
        backend: Backend | None = None,
        timer: Callable[[float, Callable[[], None]], Any] = threading.Timer,
    ) -> None:
        self.cfg = cfg
        self.ref_dir = ref_dir
        self.backend: Backend = backend or (
            SubprocessBackend(ref_dir / "worker.log", cfg.timeout_s) if cfg.subprocess else InProcessBackend()
        )
        self._timer_factory = timer
        self._timer: Any = None
        self._lock = threading.Lock()

    def voice_map(self) -> dict[str, str]:
        """Language -> engine voice name (`butler/de`)."""
        return {lang: f"{name}/{lang}" for lang, name in self.cfg.voices.items()}

    # ---- reference clips -------------------------------------------------------------------------

    def ref_paths(self, voice: str) -> tuple[Path, Path]:
        name, lang = voice.split("/", 1)
        return self.ref_dir / f"{name}.{lang}.wav", self.ref_dir / f"{name}.{lang}.txt"

    def tag(self, voice: str) -> str:
        """Changes when the reference clip is redesigned (part of the audio cache key)."""
        wav, _ = self.ref_paths(voice)
        try:
            return str(wav.stat().st_mtime_ns)
        except OSError:
            return "new"

    def _design(self, voice: str) -> tuple[Path, str]:
        name, lang = voice.split("/", 1)
        prompt = self.cfg.design_prompts.get(name)
        if not prompt:
            raise TtsError(f"No design prompt for the voice '{name}' (tts.qwen3.design_prompts).")
        text = self.cfg.reference_texts.get(lang) or self.cfg.reference_texts.get("en", "")
        if not text:
            raise TtsError(f"No reference text for '{lang}' (tts.qwen3.reference_texts).")
        log.info("tts: designing the %s voice for %s (once)", name, lang)
        pcm, rate = self.backend.run(
            "design", repo=self.cfg.design_model, text=text, lang=lang, instruct=prompt, seed=self.cfg.seed
        )
        wav, txt = self.ref_paths(voice)
        write_wav(wav, pcm, rate)
        txt.write_text(text, encoding="utf-8")
        return wav, text

    def reference(self, voice: str) -> tuple[Path, str]:
        """The stored reference clip and its text; designed now when missing."""
        wav, txt = self.ref_paths(voice)
        if wav.is_file() and txt.is_file():
            return wav, txt.read_text(encoding="utf-8")
        return self._design(voice)

    def redesign(self, name: str | None = None) -> list[str]:
        """Delete and design anew the reference clips (all voices, or one); returns the voices made."""
        with self._lock:
            try:
                made = []
                for voice in sorted(set(self.voice_map().values())):
                    if name and voice.split("/", 1)[0] != name:
                        continue
                    for p in self.ref_paths(voice):
                        p.unlink(missing_ok=True)
                    self._design(voice)
                    made.append(voice)
                return made
            finally:
                self._arm_idle()

    def status(self) -> dict[str, bool]:
        """Engine voice -> reference clip present."""
        return {v: self.ref_paths(v)[0].is_file() for v in sorted(set(self.voice_map().values()))}

    # ---- synthesis -------------------------------------------------------------------------------

    def __call__(self, text: str, voice: str, speed: float) -> tuple[bytes, int]:
        """Speed is applied by the encoder (the model has no tempo control)."""
        if "/" not in voice:
            raise TtsError(f"'{voice}' is not a Qwen3 voice (expected <voice>/<lang>).")
        with self._lock:
            try:
                wav, ref_text = self.reference(voice)
                lang = voice.split("/", 1)[1]
                return self.backend.run(
                    "clone", repo=self.cfg.model, text=text, lang=lang, ref_audio=str(wav), ref_text=ref_text
                )
            finally:
                self._arm_idle()

    def _arm_idle(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = self._timer_factory(self.cfg.idle_unload_min * 60, self.unload)
        if hasattr(self._timer, "daemon"):
            self._timer.daemon = True
        self._timer.start()

    def unload(self) -> None:
        """Free the models (ends the worker process)."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self.backend.close()
            log.info("tts: Qwen3 voice unloaded")
