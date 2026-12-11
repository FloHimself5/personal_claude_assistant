"""Per-instance app update channels: which APK build an instance offers its phone (docs/app-api.md).

``every`` serves the moving build output; ``major`` and ``manual`` serve a copy the admin released (or a
minor bump released automatically) into ``<instance data>/app_release/``, so a later build does not change
what that phone is offered. The copy sits next to a one-element ``output-metadata.json``, which keeps
``ApkSource`` usable unchanged."""

from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .update import ApkSource

log = logging.getLogger("assistant")

CHANNELS = ("every", "major", "manual")
RELEASE_DIR = "app_release"
APK_NAME = "app-release.apk"
LABELS = {
    "every": "updates: every build",
    "major": "updates: major only (released by admin)",
    "manual": "updates: only builds released by admin",
}


def effective_channel(configured: str | None, role: str) -> str:
    """The configured channel, else ``every`` for the admin and ``major`` for a user instance."""
    if configured in CHANNELS:
        return configured
    return "major" if role == "user" else "every"


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return (int(m[1]), int(m[2]), int(m[3] or 0)) if m else None


def is_bigger(build: str, released: str) -> bool:
    """True when ``build`` has a higher major or minor part than ``released`` (0.5.x -> 0.6.0)."""
    b, r = parse_version(build), parse_version(released)
    return b is not None and r is not None and b[:2] > r[:2]


def release_dir(data_dir: Path) -> Path:
    return data_dir / RELEASE_DIR


def release_build(apk: Path, dest: Path, by: str = "admin") -> dict[str, Any]:
    """Copy ``apk`` (a Gradle output with ``output-metadata.json`` beside it) into ``dest``. Raises
    LookupError when there is no readable build."""
    info = ApkSource(apk).info()
    if info is None:
        raise LookupError("no app build found (run ./gradlew :app:assembleDebug in android/)")
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / (APK_NAME + ".tmp")
    shutil.copyfile(apk, tmp)
    tmp.replace(dest / APK_NAME)
    meta = {
        "elements": [
            {"versionCode": info["versionCode"], "versionName": info["version"], "outputFile": APK_NAME}
        ]
    }
    (dest / "output-metadata.json").write_text(json.dumps(meta), "utf-8")
    note = {
        "version": info["version"],
        "versionCode": info["versionCode"],
        "by": by,
        "released_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (dest / "release.json").write_text(json.dumps(note), "utf-8")
    return note


class UpdateOffer:
    """What ``/app/update``, ``/app/apk`` and the ping offer; quacks like ``ApkSource`` (path, info)."""

    def __init__(self, build: ApkSource, data_dir: Path, channel: str) -> None:
        self.build, self.channel = build, channel
        self.dir = release_dir(data_dir)
        self.released = ApkSource(self.dir / APK_NAME)

    @property
    def path(self) -> Path:
        return self.build.path if self.channel == "every" else self.released.path

    @property
    def label(self) -> str:
        return LABELS[self.channel]

    def refresh(self) -> bool:
        """``major``: release the newest build into the store when its minor/major part is higher than
        the released one. Returns True when it did. Never raises."""
        if self.channel != "major":
            return False
        try:
            built, current = self.build.info(), self.released.info()
            if built and current and is_bigger(built["version"], current["version"]):
                release_build(self.build.path, self.dir, by="auto")
                log.info("app update %s released automatically (major channel)", built["version"])
                return True
        except OSError:
            log.exception("automatic app release failed")
        return False

    def info(self) -> dict[str, Any] | None:
        self.refresh()
        return (self.build if self.channel == "every" else self.released).info()
