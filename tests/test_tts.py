"""Spoken replies: text cleanup, language pick, cache, voice-only gating, /speak toggle (synthesis mocked)."""

import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fakes import FakeAgent

from personal_claude_assistant.config import TtsConfig
from personal_claude_assistant.core.interfaces import Attachment, IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.media.processor import MediaProcessor
from personal_claude_assistant.tts import service as svc
from personal_claude_assistant.tts.feature import TtsFeature
from personal_claude_assistant.tts.service import TtsError, TtsService, voice_urls
from personal_claude_assistant.tts.text import clean_for_speech, pick_language

# --- text --------------------------------------------------------------------------------------


def test_cleanup_strips_markdown_links_urls_emoji_code():
    raw = (
        "## Plan 🎉\n- **Wichtig**: siehe [die Seite](https://x.test/a) und https://spam.test/b\n"
        "1. `foo` erledigt\n```py\nprint(1)\n```\n> Zitat"
    )
    out = clean_for_speech(raw)
    assert out == "Plan\nWichtig: siehe die Seite und\nfoo erledigt\nZitat"


def test_cleanup_reads_tables_row_by_row():
    out = clean_for_speech("| Tag | Zeit |\n|---|---|\n| Mo | 10:00 |")
    assert out == "Tag, Zeit\nMo, 10:00"


def test_cleanup_truncates_with_ellipsis():
    out = clean_for_speech("wort " * 100, max_chars=50)
    assert out.endswith("…") and len(out) <= 51 and "  " not in out


# --- language ----------------------------------------------------------------------------------


def test_language_pick():
    both = ["de", "en"]
    assert pick_language("Das ist nicht gut, aber ich habe es gesehen.", both) == "de"
    assert pick_language("The weather is fine and I will go out today.", both) == "en"
    assert pick_language("Grüße", both) == "de"
    assert pick_language("anything", ["en"]) == "en"
    assert pick_language("The cat is on the mat", ["de"]) == "de"
    assert pick_language("x", []) is None


def test_voice_urls_and_bad_name():
    onnx, conf = voice_urls("de_DE-thorsten-medium")
    assert onnx.endswith("/de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx")
    assert conf == onnx + ".json"
    with pytest.raises(TtsError):
        voice_urls("../evil")


def test_download_offline_gives_clear_error(tmp_path, monkeypatch):
    import httpx

    def boom(*a, **k):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "stream", boom)
    with pytest.raises(TtsError, match="download the voice"):
        svc.download_voice("en_GB-alan-medium", tmp_path)
    assert not list(tmp_path.glob("*.part"))


# --- service -----------------------------------------------------------------------------------


class FakeSynth:
    def __init__(self):
        self.calls = []

    def __call__(self, text, voice, speed):
        self.calls.append((text, voice, speed))
        return b"\x00\x00" * 100, 22050


def service(tmp_path, monkeypatch, **cfg):
    monkeypatch.setattr(svc.shutil, "which", lambda _: None)  # WAV, no ffmpeg
    synth = FakeSynth()
    return TtsService(TtsConfig(enabled=True, **cfg), tmp_path / "tts", synth), synth


async def test_speak_picks_voice_and_caches(tmp_path, monkeypatch):
    s, synth = service(tmp_path, monkeypatch, speed=1.2)
    a = await s.speak("Das ist nicht gut, aber ich habe es **gesehen**.")
    b = await s.speak("Das ist nicht gut, aber ich habe es **gesehen**.")
    assert a == b and a.is_file() and a.suffix == ".wav"
    assert synth.calls == [("Das ist nicht gut, aber ich habe es gesehen.", "de_DE-thorsten-medium", 1.2)]
    await s.speak("The weather is fine and I will go out today.")
    assert synth.calls[-1][1] == "en_GB-alan-medium"


async def test_nothing_to_say(tmp_path, monkeypatch):
    s, synth = service(tmp_path, monkeypatch)
    assert await s.speak("🎉 https://x.test") is None and not synth.calls


def test_cache_prune_and_modes(tmp_path, monkeypatch):
    root = tmp_path / "tts"
    (root / "cache").mkdir(parents=True)
    old = root / "cache" / "old.ogg"
    old.write_bytes(b"x")
    os.utime(old, (time.time() - 30 * 86400,) * 2)
    s = TtsService(TtsConfig(enabled=True), root, FakeSynth())
    assert not old.exists()
    assert s.mode("app:1") == "voice"
    s.set_mode("app:1", "on")
    assert TtsService(TtsConfig(enabled=True), root, FakeSynth()).mode("app:1") == "on"
    assert s.should_speak("app:1", False)
    s.set_mode("app:1", "voice")
    assert s.should_speak("app:1", True) and not s.should_speak("app:1", False)
    s.set_mode("app:1", "off")
    assert not s.should_speak("app:1", True)


# --- router gating -----------------------------------------------------------------------------


class AudioChannel:
    def __init__(self):
        self.sent, self.audio = [], []

    async def send(self, msg):
        self.sent.append(msg)
        return [f"m{len(self.sent)}"]

    async def attach_audio(self, chat_id, message_id, path: Path):
        self.audio.append((message_id, path))
        return True

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class Transcriber:
    async def transcribe(self, path):
        return "Wie wird das Wetter"


def rig(tmp_path, monkeypatch):
    s, synth = service(tmp_path, monkeypatch)
    ch = AudioChannel()
    media = MediaProcessor(tmp_path / "inbox", Transcriber(), 1)
    agent = FakeAgent()
    agent.reply = "Das ist nicht gut, aber ich habe es gesehen."
    router = Router(agent, {"fake": ch}, {"fake": {"1"}}, media=media)
    feat = TtsFeature()
    feat.svc, feat.channels = s, {"fake": ch}
    router.commands.update(feat.commands())
    router.incoming_hooks.extend(feat.incoming_hooks())
    router.reply_hooks.extend(feat.reply_hooks())
    router.drain_speech = feat.drain  # type: ignore[attr-defined]
    router.speaker = s  # type: ignore[attr-defined]
    return router, ch, synth


def text_msg(text):
    return IncomingMessage(channel="fake", chat_id="c", user_id="1", text=text, message_id="u1")


def voice_msg(tmp_path):
    f = tmp_path / "v.ogg"
    f.write_bytes(b"OggS")
    return IncomingMessage(
        channel="fake",
        chat_id="c",
        user_id="1",
        text="",
        message_id="u2",
        attachments=[Attachment("v.ogg", "", "audio/ogg", 4, path=str(f))],
    )


async def test_only_voice_messages_get_audio(tmp_path, monkeypatch):
    router, ch, synth = rig(tmp_path, monkeypatch)
    await router.handle(text_msg("hallo"))
    await router.drain_speech()
    assert ch.audio == []
    await router.handle(voice_msg(tmp_path))
    await router.drain_speech()
    ((mid, path),) = ch.audio
    assert mid == "m3" and path.is_file()  # m1 = transcript echo, m2 = text-turn reply, m3 = voice reply
    await router.handle(text_msg("und jetzt Text"))
    await router.drain_speech()
    assert len(ch.audio) == 1


async def test_speak_command_toggles_modes(tmp_path, monkeypatch):
    router, ch, synth = rig(tmp_path, monkeypatch)
    await router.handle(text_msg("/speak on"))
    assert "every reply" in ch.sent[-1].text
    await router.handle(text_msg("hallo"))
    await router.drain_speech()
    assert len(ch.audio) == 1
    await router.handle(text_msg("/speak off"))
    await router.handle(voice_msg(tmp_path))
    await router.drain_speech()
    assert len(ch.audio) == 1
    await router.handle(text_msg("/speak voice"))
    await router.handle(text_msg("/speak"))
    assert "voice" in ch.sent[-1].text


async def test_synthesis_failure_does_not_break_reply(tmp_path, monkeypatch):
    router, ch, synth = rig(tmp_path, monkeypatch)

    def boom(*a):
        raise TtsError("offline")

    router.speaker.synth = boom
    await router.handle(text_msg("/speak on"))
    await router.handle(text_msg("hallo"))
    await router.drain_speech()
    assert ch.audio == [] and ch.sent[-1].text.startswith("Das ist")
