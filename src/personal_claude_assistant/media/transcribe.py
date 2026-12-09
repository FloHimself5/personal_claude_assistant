"""Local speech-to-text with mlx-whisper (Apple Silicon). Runs in a worker thread."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Protocol

SAMPLE_RATE = 16000


class TranscriptionError(Exception):
    """User-facing reason why a voice memo could not be transcribed."""


FFMPEG_HINT = (
    "I can't transcribe voice memos: ffmpeg is not installed on the host. Install it (`brew install ffmpeg`) "
    "and try again."
)


class Transcriber(Protocol):
    async def transcribe(self, path: Path) -> str: ...


class WhisperTranscriber:
    """mlx-whisper with a size/duration cap; one transcription at a time."""

    def __init__(self, model: str, max_audio_min: float) -> None:
        self.model = model
        self.max_seconds = max_audio_min * 60
        self._lock = asyncio.Lock()

    async def transcribe(self, path: Path) -> str:
        if shutil.which("ffmpeg") is None:
            raise TranscriptionError(FFMPEG_HINT)
        async with self._lock:
            return await asyncio.to_thread(self._transcribe_sync, path)

    def _transcribe_sync(self, path: Path) -> str:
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
        result = mlx_whisper.transcribe(audio, path_or_hf_repo=self.model, verbose=None)
        return str(result.get("text") or "").strip()
