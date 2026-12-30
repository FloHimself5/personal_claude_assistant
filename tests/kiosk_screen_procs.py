"""The two processes of tests/test_kiosk_screen.py (not a test module).

`server <port> <data dir> <n>`: the real app API and kiosk page on uvicorn; prints n kiosk pairing codes.
`agent <config dir> <audio file>`: the real screen agent; only the model is replaced (it "hears" the wake word
in a loud frame), the microphone is a small capture program that sends a loud frame when the audio file
appears, and the display command is a fake `gdbus` found through PATH."""

import asyncio
import json
import logging
import sys
from pathlib import Path

CAPTURE = """
import pathlib, sys, time
flag = pathlib.Path(sys.argv[1])
while True:
    loud = flag.exists()
    if loud:
        flag.unlink()
    sys.stdout.buffer.write((b"\\x7f" if loud else b"\\x00") * 2560)
    sys.stdout.buffer.flush()
    time.sleep(0.02)
"""


def server(port: int, data: Path, codes: int) -> None:
    import uvicorn
    from fastapi import FastAPI

    from personal_claude_assistant.app_api.api import app_api_router
    from personal_claude_assistant.app_api.devices import ROLE_KIOSK, DeviceStore
    from personal_claude_assistant.channels.app_ch import AppChannel
    from personal_claude_assistant.channels.app_log import AppLog
    from personal_claude_assistant.kiosk.display import KioskDisplay
    from personal_claude_assistant.kiosk.screens import ScreenHub
    from personal_claude_assistant.kiosk.web import kiosk_web_router

    channel = AppChannel(AppLog(data / "app.db", keep_events=20), "owner", session="shared:main")
    devices = DeviceStore(data / "app.db")
    app = FastAPI()
    app.include_router(kiosk_web_router())
    app.include_router(
        app_api_router(
            channel,
            devices,
            version="1",
            inbox=data / "inbox",
            ping_every=0.3,
            rate_per_minute=10_000,
            display=KioskDisplay(False),
            screens=ScreenHub(channel),
        )
    )
    print(json.dumps([devices.new_code("owner", role=ROLE_KIOSK)[0] for _ in range(codes)]), flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="error", timeout_graceful_shutdown=1)


def agent(folder: Path, audio: Path) -> None:
    import aiohttp

    from personal_claude_assistant.kiosk.display import KioskDisplay
    from personal_claude_assistant.kiosk.wake import WakeListener
    from personal_claude_assistant.kiosk_screen import link
    from personal_claude_assistant.kiosk_screen.agent import run
    from personal_claude_assistant.kiosk_screen.config import load

    link.STREAM = aiohttp.ClientTimeout(total=None, connect=2, sock_read=1.5)
    link.BACKOFF_MIN, link.BACKOFF_MAX = 0.1, 0.5
    logging.basicConfig(level=logging.DEBUG, stream=sys.stderr)
    cfg = load(folder)
    cfg.wake_word.command = [sys.executable, "-u", "-c", CAPTURE, str(audio)]
    cfg.wake_word.cooldown_seconds = 0

    def listener(cfg, emit):
        return WakeListener(
            cfg.wake_word, emit, model_factory=lambda _: lambda frame: 0.9 if frame[0] else 0.0
        )

    asyncio.run(run(cfg, folder, display=KioskDisplay(True, platform="linux"), listener=listener))


if __name__ == "__main__":
    if sys.argv[1] == "server":
        server(int(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]))
    else:
        agent(Path(sys.argv[2]), Path(sys.argv[3]))
