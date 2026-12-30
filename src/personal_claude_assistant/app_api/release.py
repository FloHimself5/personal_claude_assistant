"""Per-instance app update channels: which APK build an instance offers its phone (docs/app-api.md).

``every`` (the default for everyone) serves the newest published app; ``major`` and ``manual`` serve a copy
the admin released (or a minor bump released automatically) into ``<instance data>/app_release/``, so a later
app does not change what that phone is offered. The copy sits next to its own ``output-metadata.json``, which
keeps ``ApkSource`` usable unchanged."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import __version__
from .update import META, ApkSource, PublishedApk, parse_version, server_can_serve

log = logging.getLogger("assistant")

CHANNELS = ("every", "major", "manual")
RELEASE_DIR = "app_release"
APK_NAME = "app-release.apk"
LABELS = {
    "every": "updates: every release",
    "major": "updates: major only (released by admin)",
    "manual": "updates: only builds released by admin",
}


def effective_channel(configured: str | None) -> str:
    """The configured channel, else ``every``, whatever the instance's role."""
    return configured if configured in CHANNELS else "every"


def is_bigger(build: str, released: str) -> bool:
    """True when ``build`` has a higher major or minor part than ``released`` (0.5.x -> 0.6.0)."""
    b, r = parse_version(build), parse_version(released)
    return b is not None and r is not None and b[:2] > r[:2]


def release_dir(data_dir: Path) -> Path:
    return data_dir / RELEASE_DIR


def release_build(apk: Path | ApkSource | PublishedApk, dest: Path, by: str = "admin") -> dict[str, Any]:
    """Copy ``apk`` (a source, or a Gradle output with ``output-metadata.json`` beside it) into ``dest``.
    Raises LookupError when there is no readable build or it changed meanwhile."""
    found = (ApkSource(apk) if isinstance(apk, Path) else apk).resolve()
    if found is None:
        raise LookupError("no app found (publish one with scripts/publish_app.py)")
    path, info = found
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / (APK_NAME + ".tmp")
    shutil.copyfile(path, tmp)
    with tmp.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != info["sha256"]:
            raise LookupError("the app changed while it was copied; try again")
    tmp.replace(dest / APK_NAME)
    meta = {
        "elements": [
            {"versionCode": info["versionCode"], "versionName": info["version"], "outputFile": APK_NAME}
        ],
        "published": {k: info[k] for k in ("sha256", "min_server", "notes") if k in info},
    }
    (dest / META).write_text(json.dumps(meta), "utf-8")
    note = {
        "version": info["version"],
        "versionCode": info["versionCode"],
        "by": by,
        "released_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (dest / "release.json").write_text(json.dumps(note), "utf-8")
    return note


class UpdateOffer:
    """What ``/app/update``, ``/app/apk`` and the ping offer; quacks like ``ApkSource`` (info, resolve)."""

    def __init__(
        self, build: ApkSource | PublishedApk, data_dir: Path, channel: str, server: str = __version__
    ) -> None:
        self.build, self.channel, self.server = build, channel, server
        self.dir = release_dir(data_dir)
        self.released = ApkSource(self.dir / APK_NAME)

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
            if not built or not server_can_serve(self.server, built["min_server"]):
                return False  # keep offering the released one
            if current and is_bigger(built["version"], current["version"]):
                release_build(self.build, self.dir, by="auto")
                log.info("app update %s released automatically (major channel)", built["version"])
                return True
        except (OSError, LookupError):
            log.exception("automatic app release failed")
        return False

    def info(self) -> dict[str, Any] | None:
        """None as well while the app needs a newer server than this one (update the server first)."""
        found = self.resolve()
        return found[1] if found else None

    def resolve(self) -> tuple[Path, dict[str, Any]] | None:
        """The file to serve and its ``info``, from one look: a publish in between cannot swap the file."""
        self.refresh()
        found = (self.build if self.channel == "every" else self.released).resolve()
        return found if found and server_can_serve(self.server, found[1]["min_server"]) else None
