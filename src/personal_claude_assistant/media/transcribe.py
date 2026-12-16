"""Local speech-to-text, in a worker thread: mlx-whisper on Apple Silicon, faster-whisper elsewhere
(``media.stt_backend``; see ``make_transcriber``)."""

from __future__ import annotations

import asyncio
import inspect
import shutil
from pathlib import Path
from typing import Protocol

from .stt_text import SttTuning, apply_corrections, clean_lang

SAMPLE_RATE = 16000


class TranscriptionError(Exception):
    """User-facing reason why a voice memo could not be transcribed."""


FFMPEG_HINT = (
    "I can't transcribe voice memos: ffmpeg is not installed on the host. Install it (`brew install ffmpeg`) "
    "and try again."
)
FASTER_WHISPER_HINT = (
    "Voice transcription isn't available on this machine: install the faster-whisper backend "
    "(`uv sync --extra voice`)."
)


class Transcriber(Protocol):
    async def transcribe(self, path: Path, language: str | None = None) -> str: ...


class WhisperTranscriber:
    """mlx-whisper with a size/duration cap; one transcription at a time."""

    def __init__(self, model: str, max_audio_min: float, tuning: SttTuning | None = None) -> None:
        self.model = model
        self.max_seconds = max_audio_min * 60
        self.tuning = tuning or SttTuning()
        self._lock = asyncio.Lock()

    async def transcribe(self, path: Path, language: str | None = None) -> str:
        if shutil.which("ffmpeg") is None:
            raise TranscriptionError(FFMPEG_HINT)
        async with self._lock:
            return await asyncio.to_thread(self._transcribe_sync, path, clean_lang(language))

    def _transcribe_sync(self, path: Path, language: str | None = None) -> str:
        try:
            import mlx_whisper
            from mlx_whisper.audio import load_audio
        except ImportError as e:  # not Apple Silicon / not installed
            raise TranscriptionError("Voice transcription isn't available on this machine.") from e
        try:
            audio = load_audio(str(path))
        except Exception as e:
            raise TranscriptionError("I couldn't decode that audio file.") from e
        if len(audio) / SAMPLE_RATE > self.max_seconds:
            raise TranscriptionError(
                f"That voice memo is longer than {self.max_seconds / 60:g} minutes; "
                "please send a shorter one."
            )
        kwargs: dict = {"path_or_hf_repo": self.model, "verbose": None, "condition_on_previous_text": False}
        if language:
            kwargs["language"] = language
        if prompt := self.tuning.prompt_text():
            kwargs["initial_prompt"] = prompt  # mlx has no hotwords: the prompt biases the vocabulary
        result = mlx_whisper.transcribe(audio, **kwargs)
        return apply_corrections(str(result.get("text") or "").strip(), self.tuning.corrections)


class FasterWhisperTranscriber:
    """faster-whisper (CTranslate2; Linux, Windows, Intel Macs, Docker). Decodes audio with its bundled
    PyAV, so it needs no ffmpeg binary. The model is loaded on first use and kept."""

    def __init__(
        self, model: str, max_audio_min: float, compute_type: str = "int8", tuning: SttTuning | None = None
    ) -> None:
        self.model = model
        self.tuning = tuning or SttTuning()
        self.compute_type = compute_type
        self.max_seconds = max_audio_min * 60
        self._lock = asyncio.Lock()
        self._loaded: object | None = None
        self._accepted: set[str] | None = None

    async def transcribe(self, path: Path, language: str | None = None) -> str:
        async with self._lock:
            return await asyncio.to_thread(self._transcribe_sync, path, clean_lang(language))

    def _kwargs(self, model: object, language: str | None) -> dict:
        """Tuning kwargs, limited to what the installed faster-whisper's ``transcribe`` accepts."""
        if self._accepted is None:
            try:
                self._accepted = set(inspect.signature(model.transcribe).parameters)  # type: ignore[attr-defined]
            except (TypeError, ValueError):
                self._accepted = set()
        t = self.tuning
        wanted = {
            "language": language,
            "hotwords": " ".join(t.hotwords) or None,
            "initial_prompt": t.prompt or None,
            "vad_filter": t.vad,
            "beam_size": t.beam_size,
            "condition_on_previous_text": False,
        }
        return {k: v for k, v in wanted.items() if k in self._accepted and v is not None}

    def _load(self) -> object:
        if self._loaded is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:
                raise TranscriptionError(FASTER_WHISPER_HINT) from e
            self._loaded = WhisperModel(self.model, device="auto", compute_type=self.compute_type)
        return self._loaded

    def _transcribe_sync(self, path: Path, language: str | None = None) -> str:
        model = self._load()
        try:
            segments, info = model.transcribe(str(path), **self._kwargs(model, language))  # type: ignore[attr-defined]
        except Exception as e:
            raise TranscriptionError("I couldn't decode that audio file.") from e
        if float(getattr(info, "duration", 0) or 0) > self.max_seconds:
            raise TranscriptionError(
                f"That voice memo is longer than {self.max_seconds / 60:g} minutes; "
                "please send a shorter one."
            )
        text = "".join(seg.text for seg in segments).strip()  # lazy generator: decoding happens here
        return apply_corrections(text, self.tuning.corrections)


def pick_backend(configured: str, apple_silicon: bool | None = None) -> str:
    """``mlx`` or ``faster-whisper`` for ``media.stt_backend`` (``auto``: mlx only on Apple Silicon)."""
    if configured != "auto":
        return configured
    if apple_silicon is None:
        from ..util.osinfo import is_apple_silicon

        apple_silicon = is_apple_silicon()
    return "mlx" if apple_silicon else "faster-whisper"


def make_transcriber(cfg, apple_silicon: bool | None = None) -> Transcriber:
    """The transcriber for a ``MediaConfig``."""
    if pick_backend(cfg.stt_backend, apple_silicon) == "mlx":
        return WhisperTranscriber(cfg.whisper_model, cfg.max_audio_min, SttTuning.from_config(cfg))
    return FasterWhisperTranscriber(
        cfg.faster_whisper_model,
        cfg.max_audio_min,
        cfg.faster_whisper_compute,
        SttTuning.from_config(cfg),
    )
