"""Library and receipt files in the backup: byte for byte, stored once, never unencrypted off the machine."""

from __future__ import annotations

import errno
import json
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import DtClock as Clock
from test_backup_offsite import AGE, FakeRun, make_db

from personal_claude_assistant.backup import documents as D
from personal_claude_assistant.backup.offsite import SUFFIX, Offsite
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.backup.tidy import _size
from personal_claude_assistant.config import BackupConfig, OffsiteConfig

GB = 1024**3
PDF = b"%PDF-1.7\n\x00\xff binary \r\n" * 500
JPG = b"\xff\xd8\xff\xe0 picture" * 700
RECEIPT = b"\x89PNG\r\n receipt" * 300
FILES = {
    "data/library/documents/2026-01-02_letter.pdf": PDF,
    "data/library/photos/2026-01-03_garden.jpg": JPG,
    "data/receipts/e0/own.png": RECEIPT + b"own",
    "shared/expenses/receipts/e1/shop.png": RECEIPT,
    "shared/expenses/receipts/e1/receipt-2026-01-02.json": b'{"v":  1}\r\n',
}


class Env:
    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "live"
        self.free = 100 * GB
        for rel, data in FILES.items():
            self.write(rel, data)
        for db in ("data/state.db", "data/expenses.db", "shared/expenses/expenses.db"):
            make_db(self.root / db)
        self.data, self.lib = self.root / "data", self.root / "data" / "library"
        self.clock = Clock(datetime(2026, 3, 10, 3, 0).astimezone())
        self.svc = BackupService(
            BackupConfig(),
            [("data", self.data), ("shared", self.root / "shared")],
            tmp / "bk",
            self.data / "backup_state.json",
            self.data,
            clock=self.clock,
            library=self.lib,
            usage=lambda _p: SimpleNamespace(free=self.free),
        )

    def write(self, rel: str, data: bytes) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def next_day(self) -> Path:
        self.clock.now += timedelta(days=1)
        assert "backup ok" in self.svc.run_sync()
        return Path(self.svc.state["folder"])


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_a_restore_brings_every_document_back_byte_for_byte(env, tmp_path):
    env.next_day()
    day = env.next_day()  # a day of links restores like any other
    back = tmp_path / "restored"
    for part in ("data", "shared"):
        shutil.copytree(day / part, back / part)
    shutil.rmtree(env.root)
    for rel, data in FILES.items():
        assert (back / rel).read_bytes() == data
        assert (day / rel).stat().st_mode & 0o777 == 0o600
    assert env.svc.report.skipped == [] and not env.svc.state["failing"]
    assert "5 document(s)" in env.svc.restore_test(day)["detail"]
    assert "Documents: 5 file(s)" in env.svc.status()


def test_unchanged_and_renamed_files_are_stored_once_and_survive_the_rotation(env):
    first = env.next_day()
    assert env.svc.report.documents["new_bytes"] == sum(map(len, FILES.values()))
    (env.lib / "letters").mkdir()
    (env.lib / "photos/2026-01-03_garden.jpg").rename(env.lib / "letters/moved.jpg")
    env.write("data/library/documents/2026-01-02_letter.pdf", b"X" + PDF[1:])  # same size
    second = env.next_day()
    assert env.svc.report.documents["new_bytes"] == len(PDF)
    kept = "shared/expenses/receipts/e1/shop.png"
    assert (first / kept).stat().st_ino == (second / kept).stat().st_ino
    assert (second / "data/library/letters/moved.jpg").read_bytes() == JPG
    letter = "data/library/documents/2026-01-02_letter.pdf"
    assert (first / letter).read_bytes() == PDF and (second / letter).read_bytes()[:1] == b"X"
    assert _size(first) < sum(p.stat().st_size for p in first.rglob("*") if p.is_file()) - len(JPG)
    env.svc.cfg.keep_daily, env.svc.cfg.keep_weekly = 1, 0
    third = env.next_day()
    assert not first.exists() and not second.exists()
    assert (third / kept).read_bytes() == RECEIPT and env.svc.restore_test(third)["ok"]


def test_a_second_run_on_the_same_day_stores_nothing_twice(env):
    env.next_day()
    env.svc.backup()
    assert env.svc.report.documents["new_bytes"] == 0 and env.svc.restore_test()["ok"]


def test_without_hard_links_every_day_has_real_copies(env, monkeypatch):
    def no_links(*_a):
        raise OSError(errno.EPERM, "not supported")

    monkeypatch.setattr(D.os, "link", no_links)
    env.next_day()
    day = env.next_day()
    assert env.svc.report.documents["new_bytes"] == sum(map(len, FILES.values()))
    assert (day / "data/library/photos/2026-01-03_garden.jpg").read_bytes() == JPG


def test_what_does_not_fit_is_left_out_and_named_and_the_rest_is_saved(env):
    env.next_day()
    env.write("data/library/documents/big.pdf", b"b" * 50_000)
    env.write("data/library/documents/small.txt", b"small")
    env.free = D.RESERVE + 1000
    day = env.next_day()
    assert (day / "data/library/documents/small.txt").read_bytes() == b"small"
    assert (day / "data/state.db").is_file() and (day / "data/library/photos/2026-01-03_garden.jpg").is_file()
    assert not (day / "data/library/documents/big.pdf").exists()
    skipped = json.loads((day / "BACKUP.json").read_text())["skipped"]
    assert skipped == [{"path": "data/library/documents/big.pdf", "why": D.NO_SPACE, "bytes": 50_000}]
    assert env.svc.problem() and "1 document(s)" in env.svc.problem()["error"]
    assert "Missing: 1 document(s)" in env.svc.status() and env.svc.last_success() is not None
    env.free = 100 * GB
    assert (env.next_day() / "data/library/documents/big.pdf").is_file()
    assert env.svc.problem() is None


def test_a_disk_that_fills_up_while_copying_does_not_stop_the_backup(env, monkeypatch):
    def full(*_a):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(D, "_copy", full)
    day = env.next_day()
    assert (day / "data/state.db").is_file() and "5 document(s)" in env.svc.state["error"]
    assert env.svc.restore_test(day)["ok"]


def test_the_monthly_restore_test_finds_a_damaged_document_and_the_next_night_heals_it(env):
    rel = "data/library/photos/2026-01-03_garden.jpg"
    day = env.next_day()
    (day / rel).write_bytes(b"?" + JPG[1:])
    env.clock.now = env.clock.now.replace(month=4)
    env.next_day()
    assert env.svc.state["failing"] and "1 document(s) damaged" in env.svc.state["error"]
    assert "garden" not in env.svc.state["error"]
    healed = env.next_day()
    assert (healed / rel).read_bytes() == JPG and not env.svc.state["failing"]
    (healed / "shared/expenses/receipts/e1/shop.png").unlink()
    assert "1 document(s) missing" in env.svc.restore_test(healed)["detail"]


def test_secrets_trash_and_vault_plaintext_stay_out_and_ciphertext_is_as_before(env, tmp_path):
    env.write("data/library/.trash/7_passport.pdf", b"readable original")
    env.write("data/library/.trash/8_note.json", b'{"a": 1}')
    env.write("data/library/other/id.key", b"k")
    env.write("data/library/other/notes.md", b"-----BEGIN " + b"PRIVATE KEY-----")
    env.write("data/vault/blobs/ab.vblob", b"\x01cipher")
    env.write("data/vault/open.pdf", b"readable")
    (env.lib / "other/link.pdf").symlink_to(tmp_path / "elsewhere.pdf")
    day = env.next_day()
    got = {p.relative_to(day).as_posix() for p in day.rglob("*") if p.is_file()}
    assert "data/vault/blobs/ab.vblob" in got
    assert not any(".trash" in g or "/other/" in g or "open.pdf" in g for g in got)
    assert {s["why"] for s in env.svc.report.skipped} == {"holds a secret"}
    assert "data/library/other/link.pdf" in env.svc.report.links


def test_databases_among_the_documents(env):
    make_db(env.lib / "other" / "real.db")
    env.write("data/library/other/foreign.db", b"not sqlite")
    day = env.next_day()
    assert not env.svc.state["failing"]
    assert (day / "data/library/other/foreign.db").read_bytes() == b"not sqlite"
    assert (day / "data/library/other/real.db").is_file()


def test_a_library_elsewhere_gets_its_own_folder_and_is_not_copied_with_the_workspace(env, tmp_path):
    ws = tmp_path / "workspace"
    shutil.move(env.lib, ws / "Library")
    env.svc.workspace, env.svc.library = ws, ws / "Library"
    day = env.next_day()
    assert (day / "library/photos/2026-01-03_garden.jpg").read_bytes() == JPG
    assert not (day / "workspace").exists()


def test_no_library_means_no_documents(env):
    env.svc.library = None
    day = env.next_day()
    assert not (day / "data/library").exists() and not (day / "DOCUMENTS.json").exists()


# ---- off the machine ----


def offsite(env: Env, tmp_path: Path, run=None, **kw) -> tuple[FakeRun, Path]:
    disk = tmp_path / "disk"
    disk.mkdir()
    (tmp_path / "id").write_text("key")
    run = run or FakeRun(tmp_path / "remote")
    cfg = OffsiteConfig(
        recipient="age1fake",
        identity_file=str(tmp_path / "id"),
        disk_path=str(disk),
        command=["put", "{file}", "{name}"],
        **kw,
    )
    env.svc.offsite = Offsite(cfg, run, usage=env.svc.usage)
    env.svc.offsite.work_dir = env.svc.dest
    return run, disk


def restored(copy: Path, out: Path) -> Path:
    plain = out.with_suffix(".tar.gz")
    plain.write_bytes(copy.read_bytes().removeprefix(AGE))
    shutil.unpack_archive(plain, out, filter="data")
    return out / "backup"


def test_the_encrypted_copy_brings_documents_back(env, tmp_path):
    env.write("data/library/other/twin.pdf", PDF)  # a hard link inside the archive too
    _run, disk = offsite(env, tmp_path)
    env.next_day()
    day = env.next_day()
    copy = disk / f"backup-{day.name}{SUFFIX}"
    back = restored(copy, tmp_path / "x")
    for rel, data in {**FILES, "data/library/other/twin.pdf": PDF}.items():
        assert (back / rel).read_bytes() == data
    assert env.svc.verify_offsite()["ok"], env.svc.state
    assert not list(env.svc.dest.glob("*.partial"))  # no readable archive stays behind


def test_nothing_is_sent_unless_it_is_encrypted(env, tmp_path):
    class PlainAge(FakeRun):
        """An `age` that says ok but writes the archive as it is."""

        def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
            if argv[0] == "age":
                self.calls.append(argv)
                shutil.copyfile(argv[-1], argv[argv.index("-o") + 1])
                return subprocess.CompletedProcess(argv, 0, "", "")
            return super().__call__(argv)

    run, disk = offsite(env, tmp_path, PlainAge(tmp_path / "remote"))
    env.next_day()
    assert "not encrypted, nothing was sent" in env.svc.state["error"]
    assert [c[0] for c in run.calls] == ["age"] and not list(disk.iterdir())
    run2 = env.svc.offsite.run = FakeRun(tmp_path / "remote", fail_age=True)
    env.next_day()
    assert env.svc.state["failing"] and [c[0] for c in run2.calls] == ["age"] and not list(disk.iterdir())
    env.svc.offsite.cfg.recipient = None  # no key: off
    env.next_day()
    assert not list(disk.iterdir()) and not (tmp_path / "remote").exists()


def test_every_file_that_leaves_is_the_encrypted_one(env, tmp_path):
    run, disk = offsite(env, tmp_path)
    env.next_day()
    sent = [*disk.iterdir(), *(tmp_path / "remote").iterdir()]
    assert len(sent) == 2 and all(p.read_bytes().startswith(AGE) for p in sent)
    assert [c[1].endswith(SUFFIX) for c in run.calls if c[0] == "put"] == [True]


def test_no_room_to_pack_sends_the_rest_and_says_so(env, tmp_path):
    _run, disk = offsite(env, tmp_path)
    env.next_day()
    env.free = GB + 1000  # the documents are linked already, but their archive does not fit
    day = env.next_day()
    back = restored(disk / f"backup-{day.name}{SUFFIX}", tmp_path / "x")
    assert (back / "data/state.db").is_file() and not (
        back / "data/library/photos/2026-01-03_garden.jpg"
    ).exists()
    assert "off-machine copy: 5 document(s) left out" in env.svc.state["error"]


def test_documents_can_stay_off_the_remote_copy(env, tmp_path):
    _run, disk = offsite(env, tmp_path, documents=False)
    day = env.next_day()
    back = restored(disk / f"backup-{day.name}{SUFFIX}", tmp_path / "x")
    assert not (back / "data/receipts/e0/own.png").exists() and not env.svc.state["failing"]
    assert env.svc.verify_offsite()["ok"]


@pytest.mark.skipif(not (shutil.which("age") and shutil.which("age-keygen")), reason="needs age")
def test_round_trip_with_the_real_age(env, tmp_path):
    _run, disk = offsite(env, tmp_path)
    key = tmp_path / "real-key"
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    public = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True, text=True).stdout
    cfg = OffsiteConfig(recipient=public.strip(), identity_file=str(key), disk_path=str(disk))
    env.svc.offsite = Offsite(cfg, usage=env.svc.usage)
    env.next_day()
    assert not env.svc.state["failing"] and env.svc.verify_offsite()["ok"]


@pytest.mark.parametrize("on", [True, False])
def test_the_feature_hands_over_the_configured_library(tmp_path, monkeypatch, on):
    from personal_claude_assistant.backup.feature import BackupFeature

    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path / "root"))
    settings = SimpleNamespace(
        agent=SimpleNamespace(workspace=tmp_path / "ws"),
        base_dir=tmp_path,
        delegation=SimpleNamespace(registry=tmp_path / "agents.yaml"),
        library=SimpleNamespace(dir=tmp_path / "lib"),
    )
    ctx = SimpleNamespace(settings=settings, data_dir=tmp_path / "data")
    svc = BackupFeature().build(ctx, BackupConfig(dir=tmp_path / "bk", documents=on))
    assert svc.library == (tmp_path / "lib" if on else None)
