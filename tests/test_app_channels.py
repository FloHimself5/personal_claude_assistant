"""Per-instance app update channels: every / major / manual, the release store, CLI, console, chat command."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from personal_claude_assistant.admin_console.audit import AuditLog
from personal_claude_assistant.admin_console.control import Controller
from personal_claude_assistant.admin_console.service import ConsoleService
from personal_claude_assistant.app_api.pairing import app_command
from personal_claude_assistant.app_api.release import (
    UpdateOffer,
    effective_channel,
    is_bigger,
    release_build,
)
from personal_claude_assistant.app_api.update import ApkSource, ApkWatcher
from personal_claude_assistant.config import AdminConsoleConfig
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import admin_arg_only
from personal_claude_assistant.instances import appupdate, cli, registry
from personal_claude_assistant.instances.registry import Instance


def build(repo: Path, name: str, code: int, payload: bytes = b"") -> Path:
    d = repo / "android/app/build/outputs/apk/debug"
    d.mkdir(parents=True, exist_ok=True)
    (d / "app-debug.apk").write_bytes(payload or f"apk-{name}".encode())
    meta = {"elements": [{"versionCode": code, "versionName": name, "outputFile": "app-debug.apk"}]}
    (d / "output-metadata.json").write_text(json.dumps(meta))
    return d / "app-debug.apk"


class Chan:
    def __init__(self):
        self.sent = []

    def broadcast(self, t, d):
        self.sent.append((t, d))


def test_channel_defaults_and_version_rule():
    assert effective_channel(None) == "every" and effective_channel("bogus") == "every"
    assert effective_channel("manual") == "manual"
    assert is_bigger("0.6.0", "0.5.9") and is_bigger("1.0.0", "0.9.9")
    assert not is_bigger("0.5.4", "0.5.3") and not is_bigger("0.5.3", "0.6.0") and not is_bigger("x", "0.5.0")


def test_every_serves_the_build_output(tmp_path):
    apk = build(tmp_path, "0.5.1", 10)
    offer = UpdateOffer(ApkSource(apk), tmp_path / "data", "every")
    assert offer.info()["version"] == "0.5.1"
    build(tmp_path, "0.5.2", 11)
    assert offer.info()["version"] == "0.5.2"


def test_manual_offers_only_released_and_release_is_isolated(tmp_path):
    apk = build(tmp_path, "0.5.1", 10, b"first")
    offer = UpdateOffer(ApkSource(apk), tmp_path / "data", "manual")
    assert offer.info() is None  # nothing released yet
    release_build(apk, offer.dir)
    build(tmp_path, "0.6.0", 20, b"second")  # a later build does not change what is offered
    assert offer.info()["version"] == "0.5.1" and offer.released.path.read_bytes() == b"first"
    release_build(apk.parent / "app-debug.apk", offer.dir)
    assert offer.info()["version"] == "0.6.0"


def test_major_auto_releases_minor_bump_only(tmp_path):
    apk = build(tmp_path, "0.5.1", 10)
    offer = UpdateOffer(ApkSource(apk), tmp_path / "data", "major")
    assert offer.info() is None  # no release yet: the admin releases the first one
    release_build(apk, offer.dir)
    build(tmp_path, "0.5.7", 17)
    assert offer.info()["version"] == "0.5.1"  # patch bump: not offered
    build(tmp_path, "0.6.0", 20)
    assert offer.info()["version"] == "0.6.0" and offer.refresh() is False  # released itself, once
    assert json.loads((offer.dir / "release.json").read_text())["by"] == "auto"


def test_watcher_pings_only_per_channel(tmp_path):
    apk = build(tmp_path, "0.5.1", 10)
    ch = Chan()
    offer = UpdateOffer(ApkSource(apk), tmp_path / "data", "major")
    release_build(apk, offer.dir)
    w = ApkWatcher(offer, ch)
    assert w.check() is False  # baseline
    build(tmp_path, "0.5.2", 11)
    assert w.check() is False and ch.sent == []  # patch build: silent
    os.utime(offer.released.path, (1, 1))  # (mtime resolution) make the release visibly new
    w.check()
    ch.sent.clear()
    build(tmp_path, "0.6.0", 20)
    assert w.check() is True and ch.sent == [("app_update", {"versionCode": 20})]


# --- CLI, console, chat command ---------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    repo, root = tmp_path / "repo", tmp_path / "root"
    registry.save(
        [Instance("alex", 8787, role="admin"), Instance("sam", 8788, role="user")], root, admin="alex"
    )
    (root / "instances" / "sam" / "data").mkdir(parents=True)
    (root / "instances" / "sam" / "config.yaml").write_text("app: {app_update: {channel: manual}}")
    build(repo, "0.5.1", 10, b"one")
    monkeypatch.setattr(appupdate, "REPO", repo)
    return repo, root


def audit_rows(root: Path):
    log = AuditLog(root / "shared" / "admin" / "audit.db")
    try:
        return [(e.actor, e.action, e.target) for e in log.recent()]
    finally:
        log.close()


def test_cli_app_release_copies_and_audits(world, capsys):
    repo, root = world
    assert cli.main(["--root", str(root), "app-release", "sam", "--latest"]) == 0
    assert "sam: app 0.5.1 released" in capsys.readouterr().out
    store = root / "instances" / "sam" / "data" / "app_release"
    assert (store / "app-release.apk").read_bytes() == b"one"
    build(repo, "0.6.0", 20, b"two")
    assert (store / "app-release.apk").read_bytes() == b"one"  # isolated from the later build
    assert (
        appupdate.state("sam", root)["offered"] == "0.5.1"
        and appupdate.state("sam", root)["build"] == "0.6.0"
    )
    assert audit_rows(root) == [("cli", "app.release", "sam")]
    assert cli.main(["--root", str(root), "app-release", "nobody"]) == 1


def test_release_takes_the_published_app_and_says_when_it_has_no_effect(world):
    repo, root = world
    app = root / "shared" / "app"
    app.mkdir(parents=True)
    (app / "jarvis-30.apk").write_bytes(b"published")
    el = {"versionCode": 30, "versionName": "0.7.0", "outputFile": "jarvis-30.apk"}
    sha = hashlib.sha256(b"published").hexdigest()
    pub = {"sha256": sha, "min_server": "0.6.0", "notes": {"en": "New."}}
    (app / "output-metadata.json").write_text(json.dumps({"elements": [el], "published": pub}))
    assert "0.7.0" in appupdate.release_to("sam", root) and appupdate.state("sam", root)["build"] == "0.7.0"
    store = root / "instances" / "sam" / "data" / "app_release"
    info = ApkSource(store / "app-release.apk").info()
    assert info["notes"] == {"en": "New."} and info["min_server"] == "0.6.0"
    (root / "instances" / "sam" / "config.yaml").write_text("app: {enabled: true}")
    assert "anyway" in appupdate.release_to("sam", root)
    assert appupdate.state("sam", root)["offered"] == ""  # not the old copy: its phone gets every release


def test_chat_command_is_admin_only_and_audited(world):
    repo, root = world
    assert admin_arg_only("app", "release sam") and not admin_arg_only("app", "devices")
    handle = app_command(
        None, "u", "", {}, root / "tmp",
        update_label=lambda: "updates: major only (released by admin)",
        release=lambda n: appupdate.release_to(n, root, actor="chat"),
    )  # fmt: skip
    import asyncio

    msg = IncomingMessage("discord", "c", "u", "/app release sam")
    assert "released" in asyncio.run(handle(msg, "release sam"))
    assert "unknown instance" in asyncio.run(handle(msg, "release nobody"))
    assert "major only" in asyncio.run(handle(msg, "updates"))
    assert audit_rows(root)[-1] == ("chat", "app.release", "sam")


async def test_console_release_needs_typed_confirmation_and_audits(world, tmp_path):
    repo, root = world
    svc = ConsoleService(AdminConsoleConfig(), tmp_path, AuditLog(tmp_path / "audit.db"))
    told = []
    svc.notify_user = lambda n, t: told.append((n, t))

    async def rows():
        return [{"name": "sam", "role": "user", "up": True, "enabled": True, "summary": {}}]

    ctl = Controller(svc, rows, root, release=lambda n, r, actor, audit=True: appupdate.release_to(
        n, r, actor=actor, audit=audit))  # fmt: skip
    first = await ctl.run("console:Mac", "apprelease", "sam")
    assert not first.ok and first.confirm["phrase"] == "sam"
    assert not (root / "instances" / "sam" / "data" / "app_release").exists()
    out = await ctl.run("console:Mac", "apprelease", "sam", {}, first.confirm["nonce"], "sam")
    assert out.ok and (root / "instances" / "sam" / "data" / "app_release" / "app-release.apk").exists()
    assert [(e.actor, e.action, e.target) for e in svc.audit.recent()][0] == (
        "console:Mac", "console.apprelease", "sam")  # fmt: skip
    assert told and not (await ctl.run("console:Mac", "apprelease", "nobody")).ok
