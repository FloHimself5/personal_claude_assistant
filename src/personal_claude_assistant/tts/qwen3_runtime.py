"""The mlx-audio side of the Qwen3 voice (Apple Silicon only, optional extra `voice-mlx`). Imported only in
the worker process (or lazily in-process), never at startup. Two operations, both returning 16-bit mono
PCM: `design` (VoiceDesign model, voice from a text prompt; used once to make the reference clip) and
`clone` (Base model, speaks any text in the voice of a reference clip; used for every reply)."""

from __future__ import annotations

import gc
from typing import Any

LANGS = {
    "de": "german",
    "en": "english",
    "fr": "french",
    "it": "italian",
    "es": "spanish",
    "pt": "portuguese",
}


class Qwen3Runtime:
    def __init__(self) -> None:
        self._models: dict[str, Any] = {}

    def _model(self, repo: str) -> Any:
        m = self._models.get(repo)
        if m is None:
            from mlx_audio.tts.utils import load_model

            m = self._models[repo] = load_model(repo)
        return m

    @staticmethod
    def _pcm(results: list[Any]) -> tuple[bytes, int]:
        import numpy as np

        if not results:
            raise RuntimeError("the model produced no audio")
        audio = np.concatenate([np.asarray(r.audio, dtype=np.float32).reshape(-1) for r in results])
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return pcm, int(results[0].sample_rate)

    def design(
        self, repo: str, text: str, lang: str, instruct: str, seed: int | None = None
    ) -> tuple[bytes, int]:
        import mlx.core as mx

        if seed is not None:
            mx.random.seed(seed)
        model = self._model(repo)
        language = LANGS.get(lang, "auto")
        return self._pcm(list(model.generate_voice_design(text=text, instruct=instruct, language=language)))

    def clone(self, repo: str, text: str, lang: str, ref_audio: str, ref_text: str) -> tuple[bytes, int]:
        model = self._model(repo)
        if getattr(model.config, "tts_model_type", "base") != "base":
            raise RuntimeError(f"{repo} can't clone a voice (needs a Qwen3-TTS *Base* model)")
        res = model.generate(
            text=text, lang_code=LANGS.get(lang, "auto"), ref_audio=ref_audio, ref_text=ref_text
        )
        return self._pcm(list(res))

    def unload(self) -> None:
        self._models.clear()
        gc.collect()
        try:
            import mlx.core as mx

            mx.clear_cache()
        except Exception:  # noqa: BLE001 - best effort
            pass
