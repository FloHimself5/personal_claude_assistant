"""Local config and token of the screen agent, in `~/.config/jarvis-kiosk-screen/` (never in the repo)."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import WakeWordConfig
from ..util import atomic

LOOPBACK = ("127.0.0.1", "localhost", "::1")
BROWSER = [
    "flatpak",
    "run",
    "org.chromium.Chromium",
    "--app={url}",
    "--start-fullscreen",
    "--autoplay-policy=no-user-gesture-required",
]


class ScreenConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server: str
    """Address of the Jarvis server, e.g. `https://jarvis.example.net`; no path."""
    allow_http: bool = False
    """Plain http to another machine sends the token and what is spoken unencrypted: only over a VPN."""
    port: int = Field(default=8787, ge=1024, le=65535)
    """Loopback port the browser opens. The same as before the move keeps the page's pairing and settings."""
    display_control: bool = True
    wifi_qr: bool = False
    """Show the Wi-Fi *this* machine is on as the guest QR (the password never goes to the server)."""
    wake_word: WakeWordConfig = Field(default_factory=lambda: WakeWordConfig(enabled=True))
    browser: list[str] = Field(default_factory=lambda: list(BROWSER), min_length=1)
    """Command that opens the page (no shell); `{url}` becomes the local address."""

    @model_validator(mode="after")
    def _server(self) -> ScreenConfig:
        u = urlsplit(self.server.strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("server must look like https://jarvis.example.net")
        if u.path not in ("", "/") or u.query or u.fragment or u.username or u.password:
            raise ValueError("server: only scheme, host and port")
        if u.scheme == "http" and u.hostname not in LOOPBACK and not self.allow_http:
            raise ValueError("server uses plain http; use https, or set allow_http: true inside a VPN")
        if u.hostname in LOOPBACK and u.port == self.port:
            raise ValueError("server and port are the same address: server must be the other machine")
        self.server = f"{u.scheme}://{u.netloc}"
        return self

    @property
    def page(self) -> str:
        return f"http://localhost:{self.port}/kiosk"


def default_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "jarvis-kiosk-screen"


def load(folder: Path) -> ScreenConfig:
    data = yaml.safe_load((folder / "config.yaml").read_text(encoding="utf-8"))
    return ScreenConfig.model_validate(data if isinstance(data, dict) else {})


def read_token(folder: Path) -> str | None:
    try:
        return (folder / "token").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def save_token(folder: Path, token: str) -> None:
    """Owner-only (0600) from the first byte, also when an old file had a wider mode."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "token"
    path.unlink(missing_ok=True)  # `atomic` creates a new file owner-only but keeps an old one's mode
    atomic.write_text(path, token + "\n")
