"""Off-machine encrypted backup: fake `age` runner, tmp dirs, retention, verify, failure state."""

from __future__ import annotations

import io
import sqlite3
import subprocess
import tarfile
from datetime import date, datetime, timedelta
from pathlib import Path

from fakes import DtClock as Clock

from personal_claude_assistant.backup.offsite import SUFFIX, Offsite, expired
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.config import BackupConfig, KeychainItem, OffsiteConfig

AGE = b"age-encryption.org/v1\n"


class FakeRun:
    """Fake age (header + the bytes as they are) and fake remote command; records argv."""

    def __init__(self, remote: Path, fail_age: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.remote, self.fail_age = remote, fail_age

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        ok = subprocess.CompletedProcess(argv, 0, "", "")
        if argv[0] == "age":
            if self.fail_age:
                return subprocess.CompletedProcess(argv, 1, "", "boom")
            src, out = Path(argv[-1]), Path(argv[argv.index("-o") + 1])
            data = src.read_bytes()
            out.write_bytes(data.removeprefix(AGE) if "-d" in argv else AGE + data)
            return ok
        if argv[0] == "put":
            self.remote.mkdir(exist_ok=True)
            (self.remote / argv[2]).write_bytes(Path(argv[1]).read_bytes())
        elif argv[0] == "ls":
            return subprocess.CompletedProcess(argv, 0, "\n".join(p.name for p in self.remote.iterdir()), "")
        elif argv[0] == "get":
            Path(argv[2]).write_bytes((self.remote / argv[1]).read_bytes())
        elif argv[0] == "rm":
            (self.remote / argv[1]).unlink()
        return ok


def make_db(p: Path) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()


def setup(tmp_path: Path, **kw):
    data = tmp_path / "data"
    make_db(data / "state.db")
    disk = tmp_path / "disk"
    disk.mkdir()
    cfg = OffsiteConfig(recipient="age1fake", identity_file=str(tmp_path / "id"), disk_path=str(disk), **kw)
    (tmp_path / "id").write_text("AGE-SECRET-KEY-FAKE")
    run = FakeRun(tmp_path / "remote")
    clock = Clock(datetime(2026, 3, 10, 3, 0).astimezone())
    svc = BackupService(
        BackupConfig(),
        [("data", data)],
        tmp_path / "bk",
        data / "backup_state.json",
        data,
        clock=clock,
        offsite=Offsite(cfg, run),
    )
    return svc, clock, disk, run


def test_push_and_verify_disk(tmp_path):
    svc, _, disk, run = setup(tmp_path)
    msg = svc.run_sync()
    assert "external disk ok" in msg
    assert (disk / f"backup-2026-03-10{SUFFIX}").is_file()
    assert any(c[0] == "age" and "age1fake" in c for c in run.calls)
    assert svc.verify_offsite()["ok"]
    assert "Off-machine copy" in svc.status() and "restore test" in svc.status()


def test_disk_not_mounted_is_skipped_but_remote_used(tmp_path):
    svc, _, disk, run = setup(tmp_path, command=["put", "{file}", "{name}"])
    disk.rmdir()
    msg = svc.run_sync()
    assert "skipped" in msg and "remote ok" in msg and not svc.state["failing"]
    assert (tmp_path / "remote" / f"backup-2026-03-10{SUFFIX}").is_file()


def test_nothing_reachable_fails(tmp_path):
    svc, _, disk, _ = setup(tmp_path)
    disk.rmdir()
    assert "FAILED" in svc.run_sync()
    assert svc.state["failing"] and "off-machine" in svc.state["error"]
    assert svc.morning_info()


def test_age_missing_or_failing_is_a_notice_state(tmp_path):
    svc, _, _, run = setup(tmp_path)
    run.fail_age = True
    svc.run_sync()
    assert svc.state["offsite"]["ok"] is False and svc.state["failing"]


def test_verify_detects_tampering(tmp_path):
    svc, _, disk, _ = setup(tmp_path)
    svc.run_sync()
    enc = disk / f"backup-2026-03-10{SUFFIX}"
    enc.write_bytes(b"not a tar")
    res = svc.verify_offsite()
    assert not res["ok"] and svc.state["failing"]


def test_verify_without_copy(tmp_path):
    svc, _, _, _ = setup(tmp_path)
    assert not svc.verify_offsite()["ok"]


def test_retention_names():
    start = date(2026, 3, 1)
    names = [f"backup-{start + timedelta(days=i)}{SUFFIX}" for i in range(40)]
    gone = expired(names, 7, 4)
    assert names[-1] not in gone and names[0] in gone
    assert len(names) - len(gone) <= 7 + 4


def test_retention_prunes_remote_and_disk(tmp_path):
    svc, clock, disk, _ = setup(tmp_path, command=["put", "{file}", "{name}"])
    off = svc.offsite
    off.cfg.list_command = ["ls"]
    off.cfg.prune_command = ["rm", "{name}"]
    for i in range(45):
        clock.now = datetime(2026, 1, 1, 3, 0).astimezone() + timedelta(days=i)
        svc.run_sync()
    assert len(list(disk.glob("*" + SUFFIX))) <= 11
    assert len(list((tmp_path / "remote").iterdir())) <= 11


def test_keychain_recipient_not_in_config(tmp_path):
    cfg = OffsiteConfig(recipient_keychain=KeychainItem(service="s", account="a"), disk_path=str(tmp_path))
    seen = []
    off = Offsite(cfg, FakeRun(tmp_path), keychain=lambda s, a: seen.append((s, a)) or "age1kc")
    assert off.configured() and off._recipient() == "age1kc" and seen == [("s", "a")]


def test_keychain_get_uses_security_on_macos_and_keyring_elsewhere():
    import pytest

    from personal_claude_assistant.backup.offsite import OffsiteError, keychain_get

    calls: list[list[str]] = []

    def security(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "age1mac\n", "")

    assert keychain_get("s", "a", platform="darwin", run=security) == "age1mac"
    assert calls[0][:2] == ["security", "find-generic-password"]

    def missing(argv, **kw):
        raise FileNotFoundError(argv[0])

    with pytest.raises(OffsiteError, match="Keychain lookup failed"):
        keychain_get("s", "a", platform="darwin", run=missing)

    for platform in ("linux", "win32"):  # never starts the macOS tool there
        got = keychain_get("s", "a", platform=platform, run=missing, keyring=lambda s, a: f"age1-{s}-{a}")
        assert got == "age1-s-a"


def test_keyring_get_reports_missing_package_and_empty_item(monkeypatch):
    import sys
    import types

    import pytest

    from personal_claude_assistant.backup.offsite import OffsiteError, keyring_get

    monkeypatch.setitem(sys.modules, "keyring", None)  # import fails: package not installed
    with pytest.raises(OffsiteError, match="--extra secrets"):
        keyring_get("s", "a")
    store = {("s", "a"): " age1ring\n"}
    fake = types.SimpleNamespace(get_password=lambda s, a: store.get((s, a)))
    monkeypatch.setitem(sys.modules, "keyring", fake)
    assert keyring_get("s", "a") == "age1ring"
    with pytest.raises(OffsiteError, match="not readable"):
        keyring_get("s", "other")

    def locked(s, a):
        raise RuntimeError("store locked: details that must not leak")

    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(get_password=locked))
    with pytest.raises(OffsiteError, match=r"keyring lookup failed \(RuntimeError\)$"):
        keyring_get("s", "a")


def test_manifest_paths_use_forward_slashes(tmp_path):
    import json
    import tarfile

    from personal_claude_assistant.backup.offsite import MANIFEST, pack

    day = tmp_path / "2026-01-02"
    (day / "data" / "sub").mkdir(parents=True)
    (day / "data" / "sub" / "a.txt").write_text("x", encoding="utf-8")
    assert pack(day, tmp_path / "out.tar.gz") == 1
    with tarfile.open(tmp_path / "out.tar.gz") as tf:
        files = json.load(tf.extractfile(MANIFEST))["files"]
    assert list(files) == ["data/sub/a.txt"]


def test_offsite_copy_holds_the_workspace_and_verifies_with_a_foreign_db_file(tmp_path):
    svc = setup(tmp_path)[0]
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "MEMORY.md").write_text("m")
    (ws / "thumbs.db").write_bytes(b"not sqlite")
    svc.workspace = ws
    assert "backup ok" in svc.run_sync()
    data = next((tmp_path / "disk").glob("backup-*")).read_bytes().removeprefix(AGE)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        assert "backup/workspace/MEMORY.md" in tf.getnames()
    assert svc.verify_offsite()["ok"]
