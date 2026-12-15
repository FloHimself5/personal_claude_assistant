"""The tts feature: spoken replies (Qwen3 voice or Piper, locally). `/speak on|off|voice`,
`/voice [redesign]`; the reply to a voice message is synthesized in the background and attached
to the posted message (channels with `attach_audio`, the app)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..config import TtsConfig
from ..core.feature import Feature, FeatureContext, IncomingHook, ReplyHook
from ..core.interfaces import CommandHandler, IncomingMessage

log = logging.getLogger("assistant")


class TtsFeature(Feature):
    name = "tts"
    config_model = TtsConfig
    config_section = "tts"
    app_capability = "tts"

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}
        self._voiced: set[str] = set()
        """Conversations (`channel:chat`) with a voice message waiting for its reply."""
        self._speech: set[asyncio.Task] = set()

    def build(self, ctx: FeatureContext, cfg: TtsConfig) -> Any:
        from .service import TtsService

        self.channels = ctx.channels
        self.svc = TtsService(cfg, ctx.data_dir / "tts")
        return self.svc

    # -- contributions ---------------------------------------------------------------------------
    def commands(self) -> dict[str, CommandHandler]:
        return {"speak": self._cmd_speak, "voice": self._cmd_voice}

    def incoming_hooks(self) -> list[IncomingHook]:
        return [self._on_incoming]

    def reply_hooks(self) -> list[ReplyHook]:
        return [self._on_reply]

    async def close(self) -> None:
        await self.drain()
        if self.svc is not None:
            await self.svc.close()

    async def drain(self) -> None:
        """Wait for pending spoken replies (tests, shutdown)."""
        if self._speech:
            await asyncio.gather(*list(self._speech), return_exceptions=True)

    # -- behavior --------------------------------------------------------------------------------
    async def _on_incoming(self, msg: IncomingMessage) -> None:
        if msg.voice:
            self._voiced.add(f"{msg.channel}:{msg.chat_id}")

    async def _on_reply(self, channel: str, chat_id: str, text: str, ids: list[str], user_turn: bool) -> None:
        chat = f"{channel}:{chat_id}"
        voiced = chat in self._voiced
        self._voiced.discard(chat)
        ch = self.channels.get(channel)
        attach = getattr(ch, "attach_audio", None)
        if not user_turn or attach is None or not ids or not text.strip():
            return
        if not self.svc.should_speak(chat, voiced):
            return

        async def run() -> None:
            try:
                path = await self.svc.speak(text)
                if path is not None:
                    await attach(chat_id, ids[0], path)
            except Exception as e:
                log.warning("spoken reply failed: %s", e)

        task = asyncio.create_task(run())
        self._speech.add(task)
        task.add_done_callback(self._speech.discard)

    async def _cmd_speak(self, msg: IncomingMessage, arg: str) -> str:
        chat = f"{msg.channel}:{msg.chat_id}"
        mode = arg.strip().lower()
        if mode in ("on", "off", "voice"):
            self.svc.set_mode(chat, mode)
            return {
                "on": "I'll read every reply aloud (in the app).",
                "off": "Spoken replies are off.",
                "voice": "I'll speak my reply when you talk to me by voice.",
            }[mode]
        if mode in ("", "status"):
            return f"Spoken replies: {self.svc.mode(chat)}. Usage: /speak on|off|voice"
        return "Usage: /speak on|off|voice"

    async def _cmd_voice(self, msg: IncomingMessage, arg: str) -> str:
        from .service import TtsError

        sub = arg.strip().lower()
        if sub in ("", "status"):
            return (
                "Voices (the first that works speaks; otherwise the phone reads aloud):\n"
                + self.svc.describe()
            )
        if sub == "redesign":
            try:
                made = await self.svc.redesign()
            except TtsError as e:
                return str(e)
            except Exception as e:  # noqa: BLE001 - model errors come back as text
                log.warning("voice redesign failed: %s", e)
                return f"Couldn't design the voice: {e}"
            return (
                f"New voice designed ({', '.join(made) or 'nothing to do'}); the next spoken reply uses it."
            )
        return "Usage: /voice [status|redesign]"


TtsFeature._on_incoming.kiosk_safe = True  # type: ignore[attr-defined]  # also runs for a kiosk voice message


TtsFeature._on_incoming.kiosk_safe = True  # type: ignore[attr-defined]  # also runs for a kiosk voice message
