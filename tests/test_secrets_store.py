"""Portable secrets backend (util/secrets.py): file backend, fake `security`, masking, migration."""

from __future__ import annotations

import stat
import subprocess
from types import SimpleNamespace

import pytest

from personal_claude_assistant.doctor.platform import platform_report
from personal_claude_assistant.util import secrets


def _val() -> str:
    return "pw-" + "x".join(["ab", "cd", "ef"])  # built at runtime, not a real secret


def test_resolve_backend_by_platform():
    assert secrets.resolve_backend("auto", "darwin") == "keychain"
    assert secrets.resolve_backend("auto", "linux") == "file"
    assert secrets.resolve_backend("file", "darwin") == "file"
    assert secrets.resolve_backend("keychain", "linux") == "keychain"


def test_file_roundtrip_delete_and_permissions(tmp_path):
    p = tmp_path / "conf" / "secrets.json"
    v = _val()
    secrets.set("svc", "acc", v, backend="file", path=p)
    assert secrets.get("svc", "acc", backend="file", path=p) == v
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert not list(p.parent.glob(".secrets-*"))  # atomic write leaves no temp file
    assert secrets.delete("svc", "acc", backend="file", path=p) is True
    assert secrets.delete("svc", "acc", backend="file", path=p) is False
    with pytest.raises(secrets.SecretError):
        secrets.get("svc", "acc", backend="file", path=p)


def test_file_problem_warns_on_loose_mode(tmp_path):
    p = tmp_path / "secrets.json"
    assert secrets.file_problem(p) is None
    secrets.set("s", "a", _val(), backend="file", path=p)
    assert secrets.file_problem(p) is None
    p.chmod(0o644)
    assert "chmod 600" in secrets.file_problem(p)


def test_errors_never_contain_values(tmp_path):
    v = _val()
    assert v not in secrets.mask(f"failed with {v}", v)

    def boom(argv, **kw):
        raise OSError(f"cannot run {argv}")

    with pytest.raises(secrets.SecretError) as e:
        secrets.set("s", "a", v, backend="keychain", run=boom)
    assert v not in str(e.value)
    bad = tmp_path / "secrets.json"
    bad.write_text("{not json " + v)
    with pytest.raises(secrets.SecretError) as e2:
        secrets.get("s", "a", backend="file", path=bad)
    assert v not in str(e2.value)


def test_keychain_backend_uses_security_runner():
    calls = []
    v = _val()

    def security(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, v + "\n", "")

    assert secrets.get("s", "a", platform="darwin", run=security) == v
    assert calls[0][:2] == ["security", "find-generic-password"]
    secrets.set("s", "a", v, platform="darwin", run=security)
    assert calls[1][:2] == ["security", "add-generic-password"]
    secrets.delete("s", "a", platform="darwin", run=security)
    assert calls[2][:2] == ["security", "delete-generic-password"]


def test_migrate_from_keychain_copies_without_printing(tmp_path):
    v = _val()

    def security(argv, **kw):
        ok = argv[argv.index("-s") + 1] == "have"
        return subprocess.CompletedProcess(argv, 0 if ok else 44, v + "\n" if ok else "", "")

    p = tmp_path / "secrets.json"
    copied, failed = secrets.migrate_from_keychain([("have", "a"), ("gone", "a")], run=security, path=p)
    assert copied == 1 and len(failed) == 1 and v not in failed[0]
    assert secrets.get("have", "a", backend="file", path=p) == v


def test_doctor_reports_loose_file_on_linux(tmp_path):
    p = tmp_path / secrets.FILE_NAME
    secrets.set("s", "a", _val(), backend="file", path=p)
    p.chmod(0o666)
    st = SimpleNamespace(data_dir=tmp_path, secrets=SimpleNamespace(backend="auto"))
    _, _, problems = platform_report(st, platform="linux", container=False, which=lambda n: "/x")
    assert any("chmod 600" in x for x in problems)
    _, _, problems = platform_report(st, platform="darwin", container=False, which=lambda n: "/x")
    assert not any("chmod 600" in x for x in problems)
