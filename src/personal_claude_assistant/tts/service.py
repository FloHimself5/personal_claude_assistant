"""Spoken replies: an engine chain (Qwen3 voice -> Piper; when both fail no audio is attached and the phone
reads the text itself), Piper voice download on first use, synthesis in a worker thread, text
normalisation, hash-keyed audio cache, per-chat speak mode (voice | on | off)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import subprocess
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from .normalize import normalize
from .text import clean_for_speech, pick_language

if TYPE_CHECKING:
    from ..config import TtsConfig

log = logging.getLogger(__name__)

VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
_VOICE_NAME = re.compile(r"^([a-z]{2,3})_([A-Z]{2,3})-([A-Za-z0-9_]+)-([a-z_]+)$")
CACHE_DAYS = 14
MODES = ("voice", "on", "off")
ENGINE_RETRY_S = 600
"""After a failure an engine is skipped this long (the next one in the chain speaks meanwhile)."""

Synthesizer = Callable[[str, str, float], tuple[bytes, int]]
"""(text, voice name, speed) -> (16-bit mono PCM, sample rate)"""


class TtsError(Exception):
    """User-facing reason why speech is unavailable."""


def voice_urls(voice: str) -> list[str]:
    """Model and config URLs of an official Piper voice (`de_DE-thorsten-high`)."""
    m = _VOICE_NAME.match(voice)
    if not m:
        raise TtsError(f"'{voice}' is not a Piper voice name (expected e.g. de_DE-thorsten-high).")
    lang, region, name, quality = m.groups()
    base = f"{VOICE_BASE}/{lang}/{lang}_{region}/{name}/{quality}/{voice}"
    return [f"{base}.onnx", f"{base}.onnx.json"]


def download_voice(voice: str, dest: Path) -> Path:
    """Fetch the voice into `dest` unless present; returns the .onnx path. Blocking."""
    onnx = dest / f"{voice}.onnx"
    if onnx.is_file() and (dest / f"{voice}.onnx.json").is_file():
        return onnx
    import httpx

    dest.mkdir(parents=True, exist_ok=True)
    for url in voice_urls(voice):
        target = dest / url.rsplit("/", 1)[1]
        if target.is_file():
            continue
        part = target.with_name(target.name + ".part")
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
                r.raise_for_status()
                with part.open("wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        f.write(chunk)
        except httpx.HTTPError as e:
            part.unlink(missing_ok=True)
            raise TtsError(
                f"Couldn't download the voice '{voice}' ({e.__class__.__name__}); check the internet "
                f"connection or the voice name, or place the .onnx and .onnx.json files in {dest}."
            ) from e
        part.replace(target)
    return onnx


class PiperSynth:
    """Piper voices loaded lazily and kept in memory."""

    def __init__(self, voices_dir: Path) -> None:
        self.dir = voices_dir
        self._loaded: dict[str, object] = {}

    def __call__(self, text: str, voice: str, speed: float) -> tuple[bytes, int]:
        try:
            from piper_tts import PiperVoice, SynthesisConfig
        except ImportError as e:
            raise TtsError("Spoken replies need the piper-tts package (uv sync).") from e
        v = self._loaded.get(voice)
        if v is None:
            v = self._loaded[voice] = PiperVoice.load(download_voice(voice, self.dir))
        chunks = list(v.synthesize(text, SynthesisConfig(length_scale=1.0 / speed)))  # type: ignore[attr-defined]
        if not chunks:
            raise TtsError("Nothing to speak.")
        return b"".join(c.audio_int16_bytes for c in chunks), int(chunks[0].sample_rate)


@dataclass
class Engine:
    """One link of the chain: a synthesizer plus its voice per language."""

    name: str
    synth: Synthesizer
    voices: dict[str, str]
    native_speed: bool = True
    """False: the synthesizer ignores `speed`; the encoder changes the tempo instead (needs ffmpeg)."""
    tag: Callable[[str], str] = field(default=lambda voice: "")
    """Extra cache-key part per voice (changes when a designed voice is redesigned)."""


def encode(pcm: bytes, rate: int, out: Path, tempo: float = 1.0) -> Path:
    """Opus in Ogg via ffmpeg when available (small, plays on Android), else WAV. Returns the file written.
    `tempo` != 1 speeds the audio up or down without changing the pitch (ffmpeg only)."""
    if shutil.which("ffmpeg"):
        tmp = out.with_suffix(".tmp.ogg")
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-"]
        if abs(tempo - 1.0) > 0.01:
            cmd += ["-filter:a", f"atempo={max(0.5, min(tempo, 2.0)):.3f}"]
        r = subprocess.run([*cmd, "-c:a", "libopus", "-b:a", "32k", str(tmp)], input=pcm, capture_output=True)
        if r.returncode == 0 and tmp.is_file():
            tmp.replace(out.with_suffix(".ogg"))
            return out.with_suffix(".ogg")
        tmp.unlink(missing_ok=True)
        log.warning("tts: ffmpeg encode failed, falling back to WAV")
    wav = out.with_suffix(".wav")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return wav


def build_engines(
    cfg: TtsConfig, root: Path, qwen3_reason: Callable[[], str | None] | None = None
) -> list[Engine]:
    """The configured chain: the Qwen3 voice (when chosen and possible here) before Piper."""
    engines: list[Engine] = []
    if cfg.engine == "qwen3":
        from .qwen3 import Qwen3Synth, unavailable_reason

        why = (qwen3_reason or unavailable_reason)()
        if why:
            log.info("tts: %s; speaking with Piper", why)
        else:
            q = cfg.qwen3
            ref_dir = Path(q.reference_dir).expanduser() if q.reference_dir else root / "qwen3"
            synth = Qwen3Synth(q, ref_dir)
            engines.append(Engine("qwen3", synth, synth.voice_map(), native_speed=False, tag=synth.tag))
    engines.append(Engine("piper", PiperSynth(root / "voices"), dict(cfg.voices)))
    return engines


class TtsService:
    def __init__(
        self,
        cfg: TtsConfig,
        root: Path,
        synthesizer: Synthesizer | None = None,
        clock=time.time,
        engines: list[Engine] | None = None,
    ) -> None:
        self.cfg = cfg
        self.root = root
        self.cache_dir = root / "cache"
        if engines is None:
            engines = (
                [Engine("custom", synthesizer, dict(cfg.voices))] if synthesizer else build_engines(cfg, root)
            )
        self.engines = engines
        self._down: dict[str, float] = {}
        """Engine name -> time until which it is skipped after a failure."""
        self._lock = asyncio.Lock()
        self._modes_file = root / "modes.json"
        self._clock = clock
        self._prune()

    # ---- per-chat mode -----------------------------------------------------------------------

    def _modes(self) -> dict[str, str]:
        try:
            data = json.loads(self._modes_file.read_text(encoding="utf-8"))
            return {k: v for k, v in data.items() if v in MODES}
        except (OSError, ValueError, AttributeError):
            return {}

    def mode(self, chat: str) -> str:
        return self._modes().get(chat, "voice")

    def set_mode(self, chat: str, mode: str) -> None:
        modes = self._modes()
        modes[chat] = mode
        self.root.mkdir(parents=True, exist_ok=True)
        self._modes_file.write_text(json.dumps(modes), encoding="utf-8")

    def should_speak(self, chat: str, voice_message: bool) -> bool:
        m = self.mode(chat)
        return m == "on" or (m == "voice" and voice_message)

    # ---- engines -----------------------------------------------------------------------------

    @property
    def synth(self) -> Synthesizer:
        """The first engine's synthesizer (callers and tests may swap it)."""
        return self.engines[0].synth

    @synth.setter
    def synth(self, fn: Synthesizer) -> None:
        self.engines[0].synth = fn

    def engine(self, name: str) -> Engine | None:
        return next((e for e in self.engines if e.name == name), None)

    def languages(self) -> list[str]:
        langs: list[str] = []
        for e in self.engines:
            langs += [lang for lang in e.voices if lang not in langs]
        return langs

    # ---- synthesis ---------------------------------------------------------------------------

    def plan(self, text: str) -> tuple[str, str] | None:
        """(spoken text, language) for a reply, or None when there is nothing to say."""
        clean = clean_for_speech(text, self.cfg.max_chars)
        if not any(ch.isalnum() for ch in clean):
            return None
        lang = pick_language(clean, self.languages())
        return (normalize(clean, lang), lang) if lang else None

    def _cache_path(self, engine: Engine, voice: str, spoken: str) -> Path:
        key = f"{engine.name}|{voice}|{engine.tag(voice)}|{self.cfg.speed}|{spoken}"
        return self.cache_dir / hashlib.sha256(key.encode()).hexdigest()[:24]

    @staticmethod
    def _cached(base: Path) -> Path | None:
        for ext in (".ogg", ".wav"):
            if base.with_suffix(ext).is_file():
                return base.with_suffix(ext)
        return None

    async def speak(self, text: str) -> Path | None:
        """Audio file for the reply (cached), or None when there is nothing to say. Tries the engines in
        order; raises TtsError when none could speak (the phone then reads the text itself)."""
        planned = self.plan(text)
        if planned is None:
            return None
        spoken, lang = planned
        errors: list[str] = []
        for engine in self.engines:
            voice = engine.voices.get(lang)
            if not voice or self._down.get(engine.name, 0) > self._clock():
                continue
            hit = self._cached(self._cache_path(engine, voice, spoken))
            if hit is not None:
                return hit
            async with self._lock:
                try:
                    pcm, rate = await asyncio.to_thread(engine.synth, spoken, voice, self.cfg.speed)
                except Exception as e:  # noqa: BLE001 - fall through to the next engine
                    if engine is not self.engines[-1]:
                        self._down[engine.name] = self._clock() + ENGINE_RETRY_S
                    errors.append(f"{engine.name}: {e}")
                    log.warning("tts: %s failed (%s); trying the next voice", engine.name, e)
                    continue
                self._down.pop(engine.name, None)
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                base = self._cache_path(engine, voice, spoken)  # the tag may change on first design
                tempo = 1.0 if engine.native_speed else self.cfg.speed
                return await asyncio.to_thread(encode, pcm, rate, base, tempo)
        raise TtsError("; ".join(errors) or f"No voice for '{lang}'.")

    async def redesign(self) -> list[str]:
        """Design the Qwen3 voice anew (`/voice redesign`). Raises TtsError when that engine isn't active."""
        engine = self.engine("qwen3")
        if engine is None:
            raise TtsError("The Qwen3 voice isn't active here (needs tts.engine: qwen3 on Apple Silicon).")
        async with self._lock:
            made = await asyncio.to_thread(engine.synth.redesign)  # type: ignore[attr-defined]
        self._down.pop("qwen3", None)
        return made

    def describe(self) -> str:
        """The engine chain, one line per engine (for `/voice`)."""
        lines = []
        for e in self.engines:
            voices = ", ".join(f"{lang} {v.split('/')[0]}" for lang, v in e.voices.items())
            down = " (resting after an error)" if self._down.get(e.name, 0) > self._clock() else ""
            lines.append(f"{e.name}{down}: {voices}")
            status = getattr(e.synth, "status", None)
            if callable(status):
                missing = [v for v, ok in status().items() if not ok]
                if missing:
                    lines.append(f"  not designed yet: {', '.join(missing)} (happens on first use)")
        return "\n".join(lines)

    async def close(self) -> None:
        """Free loaded models (ends the Qwen3 worker)."""
        for e in self.engines:
            unload = getattr(e.synth, "unload", None)
            if callable(unload):
                await asyncio.to_thread(unload)

    def _prune(self) -> None:
        if not self.cache_dir.is_dir():
            return
        cutoff = self._clock() - CACHE_DAYS * 86400
        for f in self.cache_dir.iterdir():
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
