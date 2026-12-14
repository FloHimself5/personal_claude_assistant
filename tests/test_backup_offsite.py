"""Off-machine encrypted backup: fake `age` runner, tmp dirs, retention, verify, failure state."""

from __future__ import annotations

import sqlite3
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

from fakes import DtClock as Clock

from personal_claude_assistant.backup.offsite import SUFFIX, Offsite, expired
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.config import BackupConfig, KeychainItem, OffsiteConfig


class FakeRun:
    """Fake age (copy + XOR-free marker) and fake remote command; records argv."""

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
            out.write_bytes(src.read_bytes())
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
