"""Releasing an app build to one instance (docs/instances.md): ``jarvis-instances app-release``, the admin
console's "Release" button and the admin chat command ``/app release <name>`` all call ``release_to``.

The build is copied into ``<instance folder>/data/app_release/`` (see ``app_api/release.py``); the instance
serves that copy until the next release, whatever gets built later."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ..app_api.release import release_build, release_dir
from ..app_api.update import ApkSource
from .home import instance_dir, jarvis_root
from .launchd import REPO
from .registry import load

log = logging.getLogger(__name__)

BUILD_APK = Path("android/app/build/outputs/apk/debug/app-debug.apk")


def data_dir(name: str, root: Path | None = None) -> Path:
    return instance_dir(name, root) / "data"


def build_apk(repo: Path | None = None) -> Path:
    return (repo or REPO) / BUILD_APK


def state(name: str, root: Path | None = None, repo: Path | None = None) -> dict[str, Any]:
    """``{offered, released_by, build}``: the version this instance's store offers and the newest build."""
    built = ApkSource(build_apk(repo)).info()
    offered, by = "", ""
    try:
        note = json.loads((release_dir(data_dir(name, root)) / "release.json").read_text("utf-8"))
        offered, by = str(note.get("version", "")), str(note.get("by", ""))
    except (OSError, ValueError):
        pass
    return {"offered": offered, "released_by": by, "build": built["version"] if built else ""}


def release_to(
    name: str,
    root: Path | None = None,
    actor: str = "cli",
    repo: Path | None = None,
    audit: bool = True,
) -> str:
    """Release the newest build to instance ``name``; returns a result line. LookupError for an unknown
    instance or a missing build. Audited as ``app.release`` unless the caller audits itself."""
    if name not in {i.name for i in load(root)}:
        raise LookupError(f"unknown instance {name!r}")
    try:
        note = release_build(build_apk(repo), release_dir(data_dir(name, root)), by=actor)
    except LookupError as e:
        _audit(audit, root, actor, name, f"failed: {e}", {})
        raise
    line = f"{name}: app {note['version']} released (served from its own copy)"
    _audit(audit, root, actor, name, line, {"version": note["version"], "versionCode": note["versionCode"]})
    return line


def _audit(on: bool, root: Path | None, actor: str, target: str, result: str, detail: dict[str, Any]) -> None:
    if not on:
        return
    try:
        from ..admin_console.audit import AuditLog

        log_ = AuditLog((root or jarvis_root()) / "shared" / "admin" / "audit.db")
        try:
            log_.record(actor, "app.release", target, detail=detail, result=result)
        finally:
            log_.close()
    except Exception:  # noqa: BLE001 - the audit must never break the release
        log.debug("app release audit failed", exc_info=True)
