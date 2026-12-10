"""Piper text-to-speech: voice download on first use, synthesis in a worker thread, hash-keyed audio cache,
per-chat speak mode (voice | on | off)."""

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
from pathlib import Path
from typing import TYPE_CHECKING

from .text import clean_for_speech, pick_language

if TYPE_CHECKING:
    from ..config import TtsConfig

log = logging.getLogger(__name__)

VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
_VOICE_NAME = re.compile(r"^([a-z]{2,3})_([A-Z]{2,3})-([A-Za-z0-9_]+)-([a-z_]+)$")
CACHE_DAYS = 14
MODES = ("voice", "on", "off")

Synthesizer = Callable[[str, str, float], tuple[bytes, int]]
"""(text, voice name, speed) -> (16-bit mono PCM, sample rate)"""


class TtsError(Exception):
    """User-facing reason why speech is unavailable."""


def voice_urls(voice: str) -> list[str]:
    """Model and config URLs of an official Piper voice (`de_DE-thorsten-medium`)."""
    m = _VOICE_NAME.match(voice)
    if not m:
        raise TtsError(f"'{voice}' is not a Piper voice name (expected e.g. de_DE-thorsten-medium).")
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


def encode(pcm: bytes, rate: int, out: Path) -> Path:
    """Opus in Ogg via ffmpeg when available (small, plays on Android), else WAV. Returns the file written."""
    if shutil.which("ffmpeg"):
        tmp = out.with_suffix(".tmp.ogg")
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-"]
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


class TtsService:
    def __init__(
        self, cfg: TtsConfig, root: Path, synthesizer: Synthesizer | None = None, clock=time.time
    ) -> None:
        self.cfg = cfg
        self.root = root
        self.cache_dir = root / "cache"
        self.synth = synthesizer or PiperSynth(root / "voices")
        self._lock = asyncio.Lock()
        self._modes_file = root / "modes.json"
        self._clock = clock
        self._prune()

    # ---- per-chat mode -----------------------------------------------------------------------

    def _modes(self) -> dict[str, str]:
        try:
            data = json.loads(self._modes_file.read_text())
            return {k: v for k, v in data.items() if v in MODES}
        except (OSError, ValueError, AttributeError):
            return {}

    def mode(self, chat: str) -> str:
        return self._modes().get(chat, "voice")

    def set_mode(self, chat: str, mode: str) -> None:
        modes = self._modes()
        modes[chat] = mode
        self.root.mkdir(parents=True, exist_ok=True)
        self._modes_file.write_text(json.dumps(modes))

    def should_speak(self, chat: str, voice_message: bool) -> bool:
        m = self.mode(chat)
        return m == "on" or (m == "voice" and voice_message)

    # ---- synthesis ---------------------------------------------------------------------------

    def plan(self, text: str) -> tuple[str, str] | None:
        """(clean text, voice name) for a reply, or None when there is nothing to say."""
        clean = clean_for_speech(text, self.cfg.max_chars)
        if not any(ch.isalnum() for ch in clean):
            return None
        lang = pick_language(clean, list(self.cfg.voices))
        return (clean, self.cfg.voices[lang]) if lang else None

    def _cache_path(self, clean: str, voice: str) -> Path:
        key = hashlib.sha256(f"{voice}|{self.cfg.speed}|{clean}".encode()).hexdigest()[:24]
        return self.cache_dir / key

    async def speak(self, text: str) -> Path | None:
        """Audio file for the reply (cached), or None when there is nothing to say. Raises TtsError."""
        planned = self.plan(text)
        if planned is None:
            return None
        clean, voice = planned
        base = self._cache_path(clean, voice)
        for ext in (".ogg", ".wav"):
            if base.with_suffix(ext).is_file():
                return base.with_suffix(ext)
        async with self._lock:
            pcm, rate = await asyncio.to_thread(self.synth, clean, voice, self.cfg.speed)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            return await asyncio.to_thread(encode, pcm, rate, base)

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
