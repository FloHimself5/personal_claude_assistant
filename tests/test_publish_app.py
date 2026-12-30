"""scripts/publish_app.py against a fake ssh (runs the remote shell script here) and fake Android tools, and
the server side of the published app: one folder per machine, server gate, notes, the watcher."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from personal_claude_assistant.app_api.release import UpdateOffer, release_build
from personal_claude_assistant.app_api.update import (
    DEFAULT_APK,
    META,
    ApkSource,
    ApkWatcher,
    PublishedApk,
    published_dir,
    server_can_serve,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "publish_app.py"
posix = pytest.mark.skipif(sys.platform == "win32", reason="runs sh")


def tool(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """The script with a fake repo, SDK and ssh; the "server" is ``tmp_path/server``."""
    spec = importlib.util.spec_from_file_location("publish_app", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    repo, sdk, server = tmp_path / "repo", tmp_path / "sdk", tmp_path / "server"
    (repo / DEFAULT_APK).parent.mkdir(parents=True)
    (server / "Jarvis").mkdir(parents=True)
    monkeypatch.setattr(mod, "REPO", repo)
    monkeypatch.setattr(mod, "APK", repo / DEFAULT_APK)
    monkeypatch.setenv("ANDROID_HOME", str(sdk))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("JARVIS_UPDATE_HOST", raising=False)
    ssh = 'for last; do :; done\nHOME="$FAKE_HOME" JARVIS_ROOT= exec sh -c "$last"\n'
    tool(tmp_path / "bin/ssh", ssh)
    monkeypatch.setenv("FAKE_HOME", str(server))

    def build(version: str, code: int, cert: str = "a" * 64, data: bytes = b"") -> bytes:
        data = data or f"apk {version}".encode()
        (repo / DEFAULT_APK).write_bytes(data)
        (repo / "VERSION").write_text(version + "\n")
        (repo / "CHANGELOG.md").write_text(
            f"# Changelog\n\n## {version} (2026-01-02) — Better lists\n- **Faster lists (app)**: x\n"
            "- **It's calm**: y\n\n## 0.0.1 (2026-01-01) — Old\n- **Nope**: z\n"
        )
        tools = sdk / "build-tools/36.0.0"
        pkg = f"package: name='io.github.jarvis.companion' versionCode='{code}' versionName='{version}' x='1'"
        tool(tools / "aapt2", f'echo "{pkg}"\n')
        tool(tools / "apksigner", f'echo "Signer #1 certificate SHA-256 digest: {cert}"\n')
        return data

    mod.build, mod.ssh_file, mod.ssh_body = build, tmp_path / "bin/ssh", ssh
    mod.folder = server / "Jarvis/shared/app"
    return mod


def offer(rig, server: str = "9.0.0", channel: str = "every") -> UpdateOffer:
    return UpdateOffer(PublishedApk(rig.folder), rig.folder / "unused", channel, server)


@posix
def test_publish_then_every_instance_offers_it(rig, capsys):
    data = rig.build("0.9.0", 90)
    assert rig.main(["box", "--dry-run"]) == 0
    assert not rig.folder.exists() and "nothing changed" in capsys.readouterr().out
    assert rig.main(["box", "--notes-de", "Schnellere Listen."]) == 0
    out = capsys.readouterr().out
    assert len(out.splitlines()) == 3 and "nothing -> 0.9.0 (90)" in out
    info = offer(rig).info()
    assert (info["version"], info["versionCode"], info["min_server"]) == ("0.9.0", 90, "0.9.0")
    assert info["sha256"] == hashlib.sha256(data).hexdigest()
    assert info["notes"] == {"en": "Better lists. Faster lists, It's calm.", "de": "Schnellere Listen."}
    assert sorted(p.name for p in rig.folder.iterdir()) == [f"jarvis-90-{info['sha256'][:12]}.apk", META]


@posix
def test_the_same_app_again_is_nothing_to_do_and_one_old_file_stays(rig, capsys):
    rig.build("0.9.0", 90)
    assert rig.main(["box"]) == 0
    before = (rig.folder / META).read_text()
    assert rig.main(["box"]) == 0 and "nothing to do" in capsys.readouterr().out
    assert (rig.folder / META).read_text() == before
    for n in (1, 2):
        rig.build(f"0.9.{n}", 90 + n)
        assert rig.main(["box"]) == 0
    assert [p.name.split("-")[1] for p in sorted(rig.folder.glob("*.apk"))] == ["91", "92"]


@posix
def test_refuses_lower_code_other_certificate_and_a_stale_build(rig, capsys):
    rig.build("0.9.1", 91)
    assert rig.main(["box"]) == 0
    before = (rig.folder / META).read_text()
    rig.build("0.9.0", 90)
    assert rig.main(["box"]) == 1
    rig.build("0.9.2", 92, cert="b" * 64)
    assert rig.main(["box"]) == 1 and "certificate" in capsys.readouterr().err
    rig.build("0.9.2", 92)
    (rig.REPO / "VERSION").write_text("0.9.3\n")
    assert rig.main(["box"]) == 1 and "build it first" in capsys.readouterr().err
    assert (rig.folder / META).read_text() == before and len(list(rig.folder.glob("*.apk"))) == 1


@posix
def test_a_damaged_transfer_changes_nothing(rig, capsys):
    rig.build("0.9.0", 90)
    assert rig.main(["box"]) == 0
    before = sorted(p.name for p in rig.folder.iterdir())
    rig.build("0.9.1", 91)
    tool(rig.ssh_file, "head -c 3 | (\n" + rig.ssh_body + ")\n")  # the connection breaks after 3 bytes
    assert rig.main(["box"]) == 4 and "damaged" in capsys.readouterr().err
    assert sorted(p.name for p in rig.folder.iterdir()) == before and offer(rig).info()["version"] == "0.9.0"


@posix
def test_no_host_no_connection_no_folder(rig, capsys):
    rig.build("0.9.0", 90)
    assert rig.main([]) == 2 and rig.main(["box", "--min-server", "new"]) == 2
    assert rig.main(["box", "--root", "~/Elsewhere"]) == 1 and "--root" in capsys.readouterr().err
    tool(rig.ssh_file, "echo 'no route' >&2; exit 255\n")
    assert rig.main(["box"]) == 4 and "no route" in capsys.readouterr().err


# ---- the server side ---------------------------------------------------------------------------


def put(folder: Path, version: str, code: int, data: bytes = b"apk", **pub) -> None:
    pub = {"sha256": hashlib.sha256(data).hexdigest(), **pub}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"jarvis-{code}.apk").write_bytes(data)
    el = {"versionCode": code, "versionName": version, "outputFile": f"jarvis-{code}.apk"}
    (folder / META).write_text(json.dumps({"elements": [el], "published": pub}))


def test_an_app_newer_than_the_server_waits_for_the_server(tmp_path):
    put(tmp_path, "0.9.1", 91)
    src = PublishedApk(tmp_path)
    assert UpdateOffer(src, tmp_path / "d", "every", "0.9.0").info() is None
    assert UpdateOffer(src, tmp_path / "d", "every", "0.9.1").info()["version"] == "0.9.1"
    put(tmp_path, "0.9.1", 91, min_server="0.8.15")
    assert UpdateOffer(src, tmp_path / "d", "every", "0.9.0").info()["min_server"] == "0.8.15"
    assert server_can_serve("0.10.0", "0.9.9") and not server_can_serve("0.8.15", "0.9")
    # major: a too new app is not released into the store either, and the released one stays
    put(tmp_path / "old", "0.8.0", 80)
    release_build(PublishedApk(tmp_path / "old").path, tmp_path / "d" / "app_release")
    put(tmp_path, "0.9.1", 91)
    assert UpdateOffer(src, tmp_path / "d", "major", "0.9.0").info()["version"] == "0.8.0"
    assert UpdateOffer(src, tmp_path / "d", "major", "0.9.1").info()["version"] == "0.9.1"


def test_published_wins_over_the_build_and_bad_metadata_offers_nothing(tmp_path):
    build = tmp_path / "build" / "app-debug.apk"
    put(tmp_path / "build", "0.8.0", 80)
    (tmp_path / "build" / "jarvis-80.apk").rename(build)
    meta = json.loads((build.parent / META).read_text())
    meta["elements"][0]["outputFile"] = build.name
    (build.parent / META).write_text(json.dumps(meta))
    src = PublishedApk(tmp_path / "app", build)
    assert src.info()["version"] == "0.8.0"
    put(tmp_path / "app", "0.9.0", 90)
    assert src.info()["version"] == "0.9.0"
    put(tmp_path / "app", "0.9.0", 90, sha256="0" * 64)  # not the file that was published
    assert src.info() is None
    for bad in ("../secret.apk", "/etc/hosts", "x.txt", ".apk"):
        el = {"versionCode": 1, "versionName": "1.0.0", "outputFile": bad}
        (tmp_path / "app" / META).write_text(json.dumps({"elements": [el]}))
        assert src.info() is None and src.path.parent == tmp_path / "app"
    for broken in ("{", "[]", '{"elements": []}', '{"elements": [{}], "published": 3}'):
        (tmp_path / "app" / META).write_text(broken)
        assert src.info() is None


def test_published_folder_takes_no_links_and_needs_the_hash(tmp_path):
    app, src = tmp_path / "app", PublishedApk(tmp_path / "app")
    put(app, "0.9.0", 90)
    assert src.info()["version"] == "0.9.0"
    outside = tmp_path / "outside.apk"
    (app / "jarvis-90.apk").rename(outside)
    (app / "jarvis-90.apk").symlink_to(outside)  # right name, right hash, but a link
    assert src.info() is None and src.resolve() is None
    (app / "jarvis-90.apk").unlink()
    outside.rename(app / "jarvis-90.apk")
    assert src.info() is not None
    (app / META).rename(tmp_path / META)
    (app / META).symlink_to(tmp_path / META)
    assert src.info() is None
    (app / META).unlink()
    (app / META).symlink_to(tmp_path / "gone.json")  # a dangling link is no "nothing published" either
    put(tmp_path / "build", "0.8.0", 80)
    assert PublishedApk(app, tmp_path / "build" / "jarvis-80.apk").info() is None
    (app / META).unlink()
    el = {"versionCode": 90, "versionName": "0.9.0", "outputFile": "jarvis-90.apk"}
    for pub in ({}, {"sha256": ""}, {"sha256": None}):
        (app / META).write_text(json.dumps({"elements": [el], "published": pub}))
        assert src.info() is None, pub


def test_a_swapped_file_with_the_old_time_is_hashed_again(tmp_path):
    put(tmp_path, "0.9.0", 90, data=b"good")
    src, apk = PublishedApk(tmp_path), tmp_path / "jarvis-90.apk"
    assert src.info() is not None
    st = apk.stat()
    apk.write_bytes(b"evil")
    os.utime(apk, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert src.info() is None


@pytest.mark.parametrize("bad", ["", "new", "0.9.x", "9", None, 0])
def test_an_unreadable_version_blocks_the_offer(tmp_path, bad):
    src = PublishedApk(tmp_path)
    put(tmp_path, "0.9.0", 90, min_server=bad)
    assert UpdateOffer(src, tmp_path / "d", "every", "9.0.0").info() is None
    put(tmp_path, str(bad), 90, min_server="0.1.0")
    assert UpdateOffer(src, tmp_path / "d", "every", "9.0.0").info() is None
    put(tmp_path, "0.9.0", 90)
    assert UpdateOffer(src, tmp_path / "d", "every", str(bad)).info() is None


async def test_a_publish_in_between_never_serves_an_app_that_is_too_new(tmp_path):
    """The file served is the one that was checked, also when a newer app lands right after the check."""
    from personal_claude_assistant.app_api.download import apk_response

    put(tmp_path, "0.9.0", 90, data=b"old")
    src = PublishedApk(tmp_path)
    real = ApkSource.info

    def info_then_publish(self):
        got = real(self)
        put(tmp_path, "0.9.9", 99, data=b"too new")
        return got

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ApkSource, "info", info_then_publish)
        r = await apk_response(UpdateOffer(src, tmp_path / "d", "every", "0.9.0"))
    assert Path(r.path).read_bytes() == b"old"


def test_the_watcher_announces_the_first_app_and_waits_for_the_server(tmp_path):
    class Chan:
        def __init__(self):
            self.sent = []

        def broadcast(self, t, d):
            self.sent.append((t, d))

    ch = Chan()
    w = ApkWatcher(UpdateOffer(PublishedApk(tmp_path), tmp_path / "d", "every", "0.9.0"), ch)
    assert not w.check()  # nothing published when the server started
    put(tmp_path, "0.9.1", 91)
    assert not w.check()  # too new for this server
    put(tmp_path, "0.9.0", 90)
    assert w.check() and ch.sent == [("app_update", {"versionCode": 90})]
    assert not w.check()


def test_which_app_a_config_offers(tmp_path, monkeypatch):
    from personal_claude_assistant.config import AppUpdateConfig
    from personal_claude_assistant.wiring.web import _apk_source

    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path))
    put(tmp_path / "shared/app", "0.9.0", 90)
    assert published_dir() == (tmp_path / "shared/app").resolve()
    for unset in (AppUpdateConfig().apk_path, DEFAULT_APK):  # also the old default, written out
        assert _apk_source(tmp_path / "home", unset).info()["version"] == "0.9.0"
    own = _apk_source(tmp_path / "home", Path("/abs/own.apk"))
    assert isinstance(own, ApkSource) and own.path == Path("/abs/own.apk")
