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
    assert synth.calls == [("Das ist nicht gut, aber ich habe es gesehen.", "de_DE-thorsten-high", 1.2)]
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


# --- normalisation -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "lang", "want"),
    [
        ("Deine Bahn fährt um 8:12 Uhr.", "de", "Deine Bahn fährt um acht Uhr zwölf."),
        ("Treffen 9:00–10:30 Uhr", "de", "Treffen neun Uhr bis zehn Uhr dreißig"),
        ("Um 14 Uhr und um 1 Uhr", "de", "Um vierzehn Uhr und um ein Uhr"),
        ("Heute 14 °C, nachts -3 °C, morgen 1 °C", "de",
         "Heute vierzehn Grad, nachts minus drei Grad, morgen ein Grad"),
        ("Es sind 12,5 °C", "de", "Es sind zwölf Komma fünf Grad"),
        ("am 24.12.2026 und der 3. Oktober", "de",
         "am vierundzwanzigsten Dezember zweitausendsechsundzwanzig und der dritte Oktober"),
        ("Termin 2026-12-11", "de", "Termin elfte Dezember zweitausendsechsundzwanzig"),
        ("z. B. Milch, d.h. bzw. usw.", "de", "zum Beispiel Milch, das heißt beziehungsweise und so weiter"),
        ("2,5 km, 1 kg, 10 min, 120 km/h", "de",
         "zwei Komma fünf Kilometer, ein Kilo, zehn Minuten, einhundertzwanzig Kilometer pro Stunde"),
        ("kostet 12,50 € oder 3 %", "de", "kostet zwölf Euro fünfzig oder drei Prozent"),
        ("Version 0.6.10 bleibt", "de", "Version 0.6.10 bleibt"),
        ("Your train leaves at 8:12.", "en", "Your train leaves at eight twelve."),
        ("at 8:05 or 9:00", "en", "at eight oh five or nine o'clock"),
        ("at 3:30 pm", "en", "at three thirty p m"),
        ("It is 14 °C, 1 °C, -2 °C", "en", "It is fourteen degrees, one degree, minus two degrees"),
        ("on 2026-12-11", "en", "on December eleventh, twenty twenty-six"),
        ("e.g. eggs etc.", "en", "for example eggs et cetera"),
        ("€12.50, 5 km, 21 kWh", "en", "twelve euros fifty, five kilometres, twenty-one kilowatt hours"),
        ("Il est 8:12", "fr", "Il est 8:12"),
    ],
)  # fmt: skip
def test_normalize(text, lang, want):
    from personal_claude_assistant.tts.normalize import normalize

    assert normalize(text, lang) == want


def test_number_words():
    from personal_claude_assistant.tts.normalize import de_number, de_year, en_number, en_ordinal, en_year

    assert de_number(21) == "einundzwanzig" and de_number(101) == "einhunderteins"
    assert (
        de_number(1999) == "eintausendneunhundertneunundneunzig"
        and de_year(1999) == "neunzehnhundertneunundneunzig"
    )
    assert de_number(2_000_000) == "zwei Millionen"
    assert en_number(342) == "three hundred forty-two" and en_ordinal(21) == "twenty-first"
    assert en_ordinal(12) == "twelfth" and en_ordinal(30) == "thirtieth"
    assert en_year(2005) == "two thousand five" and en_year(1905) == "nineteen oh five"


async def test_spoken_text_is_normalised_before_synthesis(tmp_path, monkeypatch):
    s, synth = service(tmp_path, monkeypatch)
    await s.speak("Deine Bahn fährt um **8:12 Uhr**, es sind 14 °C.")
    assert synth.calls[-1][0] == "Deine Bahn fährt um acht Uhr zwölf, es sind vierzehn Grad."


# --- engine chain ------------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def chain(tmp_path, monkeypatch, first, second, clock=None):
    monkeypatch.setattr(svc.shutil, "which", lambda _: None)
    engines = [
        svc.Engine("qwen3", first, {"de": "butler/de", "en": "butler/en"}, native_speed=False),
        svc.Engine("piper", second, {"de": "de_DE-thorsten-high", "en": "en_GB-alan-medium"}),
    ]
    return TtsService(TtsConfig(enabled=True), tmp_path / "tts", clock=clock or Clock(), engines=engines)


def test_build_engines_picks_chain(tmp_path):
    from personal_claude_assistant.tts.service import build_engines

    names = lambda cfg, why: [e.name for e in build_engines(cfg, tmp_path, lambda: why)]  # noqa: E731
    assert names(TtsConfig(), None) == ["qwen3", "piper"]
    assert names(TtsConfig(), "needs Apple Silicon") == ["piper"]
    assert names(TtsConfig(engine="piper"), None) == ["piper"]
    engines = build_engines(TtsConfig(), tmp_path, lambda: None)
    assert engines[0].voices == {"de": "butler/de", "en": "butler/en"} and not engines[0].native_speed
    assert engines[1].voices["de"] == "de_DE-thorsten-high"
    assert TtsConfig().qwen3.design_prompts["butler"].startswith("A calm, warm, older male")


async def test_fallback_to_piper_and_retry_later(tmp_path, monkeypatch):
    qwen, piper = FakeSynth(), FakeSynth()
    fails = {"n": 0}

    def broken(text, voice, speed):
        fails["n"] += 1
        raise TtsError("worker crashed")

    clock = Clock()
    s = chain(tmp_path, monkeypatch, broken, piper, clock)
    a = await s.speak("Das ist nicht gut, aber ich habe es gesehen.")
    assert a.is_file() and piper.calls[-1][1] == "de_DE-thorsten-high" and fails["n"] == 1
    await s.speak("Und jetzt noch etwas anderes, bitte.")
    assert fails["n"] == 1  # resting: Piper speaks without trying Qwen3 again
    assert "resting" in s.describe()
    clock.t += svc.ENGINE_RETRY_S + 1
    s.engines[0].synth = qwen
    await s.speak("Und jetzt noch etwas anderes, bitte.")
    assert qwen.calls[-1][1] == "butler/de"


async def test_all_engines_fail_raises_for_phone_fallback(tmp_path, monkeypatch):
    def boom(*a):
        raise TtsError("nope")

    s = chain(tmp_path, monkeypatch, boom, boom)
    with pytest.raises(TtsError, match="qwen3: nope; piper: nope"):
        await s.speak("Das ist nicht gut.")


async def test_engine_without_speed_gets_tempo_from_encoder(tmp_path, monkeypatch):
    seen = []
    real = svc.encode

    def spy(pcm, rate, out, tempo=1.0):
        seen.append(tempo)
        return real(pcm, rate, out, tempo)

    monkeypatch.setattr(svc, "encode", spy)
    s = chain(tmp_path, monkeypatch, FakeSynth(), FakeSynth())
    s.cfg = TtsConfig(enabled=True, speed=1.2)
    await s.speak("Das ist nicht gut.")
    s.engines.reverse()
    await s.speak("Das ist gar nicht gut.")
    assert seen == [1.2, 1.0]


# --- Qwen3 voice (fake backend) ----------------------------------------------------------------


class FakeBackend:
    def __init__(self):
        self.calls, self.closed = [], 0

    def run(self, op, **kw):
        self.calls.append((op, kw))
        return b"\x01\x00" * 2400, 24000

    def close(self):
        self.closed += 1


class FakeTimer:
    made: list = []

    def __init__(self, seconds, fn):
        self.seconds, self.fn, self.cancelled = seconds, fn, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


def qwen(tmp_path):
    from personal_claude_assistant.config import TtsQwen3Config
    from personal_claude_assistant.tts.qwen3 import Qwen3Synth

    FakeTimer.made = []
    backend = FakeBackend()
    return Qwen3Synth(TtsQwen3Config(), tmp_path / "ref", backend, timer=FakeTimer), backend


def test_qwen3_designs_once_then_clones(tmp_path):
    q, backend = qwen(tmp_path)
    assert q.voice_map() == {"de": "butler/de", "en": "butler/en"}
    assert q.tag("butler/de") == "new" and q.status() == {"butler/de": False, "butler/en": False}
    pcm, rate = q("acht Uhr zwölf", "butler/de", 1.0)
    assert rate == 24000 and [c[0] for c in backend.calls] == ["design", "clone"]
    design, clone = backend.calls[0][1], backend.calls[1][1]
    assert design["instruct"].startswith("A calm, warm") and design["lang"] == "de" and design["seed"] == 7
    assert "VoiceDesign" in design["repo"] and "Base" in clone["repo"]
    assert clone["ref_text"] == design["text"] and clone["ref_audio"].endswith("butler.de.wav")
    assert (tmp_path / "ref" / "butler.de.wav").is_file()
    q("noch einmal", "butler/de", 1.0)
    assert [c[0] for c in backend.calls] == ["design", "clone", "clone"]  # the clip is reused
    q("hello", "butler/en", 1.0)
    assert [c[0] for c in backend.calls][-2:] == ["design", "clone"]  # own clip per language


def test_qwen3_redesign_changes_tag_and_idle_unload(tmp_path):
    q, backend = qwen(tmp_path)
    q("acht Uhr", "butler/de", 1.0)
    before = q.tag("butler/de")
    os.utime(tmp_path / "ref" / "butler.de.wav", ns=(1, 1))
    assert q.redesign() == ["butler/de", "butler/en"]
    assert q.tag("butler/de") != before and all(q.status().values())
    assert sum(c[0] == "design" for c in backend.calls) == 3
    timer = FakeTimer.made[-1]
    assert timer.seconds == 15 * 60 and all(t.cancelled for t in FakeTimer.made[:-1])
    timer.fn()  # idle: models freed
    assert backend.closed == 1


def test_qwen3_bad_voice_and_missing_prompt(tmp_path):
    from personal_claude_assistant.config import TtsQwen3Config
    from personal_claude_assistant.tts.qwen3 import Qwen3Synth

    q, _ = qwen(tmp_path)
    with pytest.raises(TtsError):
        q("x", "de_DE-thorsten-high", 1.0)
    odd = Qwen3Synth(TtsQwen3Config(voices={"de": "pirate"}), tmp_path / "r2", FakeBackend(), timer=FakeTimer)
    with pytest.raises(TtsError, match="design prompt"):
        odd("x", "pirate/de", 1.0)


def test_qwen3_unavailable_reason():
    from personal_claude_assistant.tts.qwen3 import unavailable_reason

    assert "Apple Silicon" in unavailable_reason(silicon=False, has_module=lambda m: True)
    assert "voice-mlx" in unavailable_reason(silicon=True, has_module=lambda m: False)
    assert unavailable_reason(silicon=True, has_module=lambda m: True) is None


WORKER = """
import json, sys
from pathlib import Path
for line in sys.stdin:
    req = json.loads(line)
    if req["text"] == "crash":
        sys.exit(3)
    if req["text"] == "fail":
        print(json.dumps({"ok": False, "error": "RuntimeError: bad"}), flush=True)
        continue
    Path(req["out"]).write_bytes(b"\\x00\\x00" * 10)
    print(json.dumps({"ok": True, "rate": 24000}), flush=True)
"""


def test_subprocess_backend_round_trip_and_crash(tmp_path):
    import sys

    from personal_claude_assistant.tts.qwen3 import SubprocessBackend

    b = SubprocessBackend(tmp_path / "worker.log", timeout_s=20, cmd=[sys.executable, "-c", WORKER])
    assert b.run("clone", text="hallo") == (b"\x00\x00" * 10, 24000)
    with pytest.raises(TtsError, match="bad"):
        b.run("clone", text="fail")
    with pytest.raises(TtsError, match="exited with 3"):
        b.run("clone", text="crash")
    assert b.proc is None
    assert b.run("clone", text="again")[1] == 24000  # restarted on demand
    b.close()
    assert b.proc is None


# --- /voice ------------------------------------------------------------------------------------


async def test_voice_command_status_and_redesign(tmp_path, monkeypatch):
    q, backend = qwen(tmp_path)
    s = chain(tmp_path, monkeypatch, q, FakeSynth())
    s.engines[0].tag = q.tag
    feat = TtsFeature()
    feat.svc = s
    msg = text_msg("/voice")
    out = await feat._cmd_voice(msg, "")
    assert "qwen3: de butler, en butler" in out and "not designed yet" in out and "piper:" in out
    out = await feat._cmd_voice(msg, "redesign")
    assert "New voice designed (butler/de, butler/en)" in out
    assert "not designed yet" not in await feat._cmd_voice(msg, "status")
    s.engines.pop(0)
    assert "isn't active" in await feat._cmd_voice(msg, "redesign")
    assert "Usage" in await feat._cmd_voice(msg, "bogus")
