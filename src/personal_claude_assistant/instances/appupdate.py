"""Releasing an app build to one instance (docs/instances.md): ``jarvis-instances app-release``, the admin
console's "Release" button and the admin chat command ``/app release <name>`` all call ``release_to``.

The build is copied into ``<instance folder>/data/app_release/`` (see ``app_api/release.py``); the instance
serves that copy until the next release, whatever gets built later."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import yaml

from ..app_api.release import effective_channel, release_build, release_dir
from ..app_api.update import DEFAULT_APK, PublishedApk, published_dir
from .home import instance_dir, jarvis_root
from .launchd import REPO
from .registry import load, load_people

log = logging.getLogger(__name__)


def data_dir(name: str, root: Path | None = None) -> Path:
    return instance_dir(name, root) / "data"


def newest(repo: Path | None = None, root: Path | None = None) -> PublishedApk:
    """The app published on this machine, else the newest Gradle build of the checkout."""
    return PublishedApk(published_dir(root), (repo or REPO) / DEFAULT_APK)


def channel(name: str, root: Path | None = None) -> str:
    """The update channel in the instance's config.yaml (``every`` when unset or unreadable)."""
    try:
        cfg = yaml.safe_load((instance_dir(name, root) / "config.yaml").read_text("utf-8"))
        return effective_channel(cfg["app"]["app_update"]["channel"])
    except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError):
        return "every"


def state(name: str, root: Path | None = None, repo: Path | None = None) -> dict[str, Any]:
    """``{offered, released_by, build}``: the released copy this instance's phone is offered ("" on the
    channel ``every``, which offers the newest app) and the newest app on this machine."""
    built = newest(repo, root).info()
    offered, by = "", ""
    if channel(name, root) != "every":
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
    if name not in {i.name for i in load_people(root)}:
        raise LookupError(f"{name} is the household's instance: it has no phone to offer an app to")
    try:
        note = release_build(newest(repo, root), release_dir(data_dir(name, root)), by=actor)
    except LookupError as e:
        _audit(audit, root, actor, name, f"failed: {e}", {})
        raise
    line = f"{name}: app {note['version']} released (served from its own copy)"
    if channel(name, root) == "every":
        line += "; its channel is every, so its phone is offered each published app anyway"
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
