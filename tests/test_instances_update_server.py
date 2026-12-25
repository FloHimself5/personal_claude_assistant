"""`jarvis-instances update` as on a real server: a dry run that changes no file, a full disk, git or the
power cut off halfway, two at once, and the real uv."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from test_instances_update import (  # noqa: F401 - `world` is a fixture
    EXTRAS,
    PACKAGES,
    SCRIPT,
    SRC,
    PowerCut,
    _script,
    git,
    pyproject,
    world,
)

from personal_claude_assistant.instances.update import cli, dbs, logs, machine, worker
from personal_claude_assistant.instances.update import plan as planning
from personal_claude_assistant.instances.update.worker import Updater, read_state, records, write_state

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the updater needs systemd or launchd")
UV = shutil.which("uv")


# --- the script -------------------------------------------------------------------------------------


def _snapshot(*folders: Path) -> dict[str, tuple]:
    out = {}
    for top in folders:
        for p in [top, *top.rglob("*")]:
            st = p.lstat()
            out[str(p)] = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_mode)
    return out


def _with_updater(world, *, in_checkout: bool) -> None:  # noqa: F811
    """The origin gets this package; the checkout has it too, or stays older than the updater."""
    shutil.copytree(
        SRC / "personal_claude_assistant",
        world.origin / "src/personal_claude_assistant",
        ignore=shutil.ignore_patterns("__pycache__", "web", "static"),
    )
    world.release("1.1.0")
    if in_checkout:
        git(world.repo, "pull", "-q", "--tags")
        world.release("1.2.0", httpx="1.2")


@pytest.mark.parametrize("in_checkout", [True, False])
def test_remote_dry_run_changes_no_file_at_all(world, in_checkout):  # noqa: F811
    """The whole way from the script with the real probe process: no refs, index, lock or cache files."""
    _with_updater(world, in_checkout=in_checkout)
    (world.repo / "VERSION").touch()  # `git status` would like to refresh its index now
    for tool, text in (
        ("systemctl", "echo LoadState=loaded; echo ActiveState=active; echo NRestarts=0"),
        ("launchctl", "exit 1"),
    ):
        fake = world.tmp / "bin" / tool
        fake.write_text(f"#!/bin/sh\n{text}\n")
        fake.chmod(0o755)
    home, tmp = world.tmp / "home", world.tmp / "tmp"
    home.mkdir()
    tmp.mkdir()
    watched = (world.repo, world.root, world.tmp / "logs", home, tmp)
    before = _snapshot(*watched)
    r = _script(world, "--host", "s", "--dir", str(world.repo), "--dry-run", HOME=str(home), TMPDIR=str(tmp))
    after = _snapshot(*watched)
    assert "dry run: nothing was changed" in r.stdout, r.stdout + r.stderr
    assert ("next  1.2.0" if in_checkout else "next  1.1.0") in r.stdout and "alice" in r.stdout
    for snap in (before, after):  # work folders come and go in the temporary folder
        snap.pop(str(tmp))
    assert after == before


def test_script_without_internet_uses_the_last_updaters_copy(world):  # noqa: F811
    _with_updater(world, in_checkout=False)
    git(world.repo, "remote", "set-url", "origin", str(world.tmp / "gone"))
    r = _script(world, "--host", "s", "--dir", str(world.repo), "--status")
    assert r.returncode == 1 and "git fetch failed" in r.stderr
    saved = world.root / "updates/20260101-000000/code"
    shutil.copytree(world.origin / "src", saved)
    write_state(saved.parent, {"kind": "update", "began": "2026-01-01", "result": "ok", "verdict": ["OK: x"]})
    r = _script(world, "--host", "s", "--dir", str(world.repo), "--status")
    assert r.returncode == 0 and "OK: x" in r.stdout and "last update's copy" in r.stderr


def test_script_says_when_the_updater_is_not_pushed_yet(world):  # noqa: F811
    package = world.origin / "src/personal_claude_assistant"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    world.release("1.1.0")
    r = _script(world, "--host", "s", "--dir", str(world.repo), "--dry-run")
    assert r.returncode == 1 and "has no updater yet" in r.stderr


def test_script_cut_off_while_it_is_sent_runs_nothing(world):  # noqa: F811
    python = world.repo / ".venv/bin/python"
    python.write_text(f"#!/bin/sh\ntouch {world.tmp}/ran\n")
    body = SCRIPT.read_text().split("<<'REMOTE'\n")[1].split("\nREMOTE\n")[0]
    args = ["bash", "-s", "--", str(world.repo)]
    for cut in range(0, body.rindex('main "$@"'), 97):
        subprocess.run(args, input=body[:cut], capture_output=True, text=True)
        assert not (world.tmp / "ran").exists(), cut


# --- instances --------------------------------------------------------------------------------------


def test_second_instance_fails_and_both_go_back(world):  # noqa: F811
    world.release("1.1.0")
    world.on_start["1.1.0"] = lambda n: (
        n == "bob" and world.log(n, "start check failed: agent: not built", level="WARNING")
    )
    result, text = world.run()
    assert result == "rolled_back" and "bob: start check failed" in text
    assert world.started == ["alice 1.1.0", "bob 1.1.0", "alice 1.0.0", "bob 1.0.0"]
    assert world.running == {"alice", "bob"} and world.version() == "1.0.0"


def test_first_instance_that_dies_later_is_noticed(world):  # noqa: F811
    world.release("1.1.0")
    world.on_start["1.1.0"] = lambda n: n == "bob" and world.running.discard("alice")
    result, text = world.run()
    assert result == "rolled_back" and "alice crashed after its start check" in text
    assert world.running == {"alice", "bob"}


def test_unreachable_tailscale_is_no_reason_to_go_back():
    line = "2026-01-01 00:00:00,1 WARNING assistant: start check failed: "
    seen = logs.parse(line + "tailscale: ConnectError")
    assert seen.check_ok and not seen.check_failed
    seen = logs.parse(line + "tailscale: HTTP 502; agent: x")
    assert not seen.check_ok and "agent" in seen.check_failed


def test_instance_that_was_not_well_before_stops_the_update(world):  # noqa: F811
    world.release("1.1.0")
    world.broken.add("1.0.0")
    world.app_starts("alice")
    assert any("alice: its last start has no 'start check ok'" in x for x in world.plan().problems)
    assert world.plan(force=True).problems == []


def test_battery_and_linger(world, tmp_path):  # noqa: F811
    power = tmp_path / "power"

    def supply(name: str, **values: str) -> None:
        (power / name).mkdir(parents=True, exist_ok=True)
        for k, v in values.items():
            (power / name / k).write_text(v + "\n")

    assert machine.on_battery(power) is None
    supply("pad", type="Battery", scope="Device", status="Discharging", capacity="3")
    supply("BAT1", type="Battery", status="Charging", capacity="12")
    assert machine.on_battery(power) is None
    supply("BAT1", status="Discharging")
    assert machine.on_battery(power) == 12

    world.release("1.1.0")
    host = world.host()
    host.battery, host.linger = lambda: 12, lambda: False
    p = planning.build(host)
    assert any("12 % left" in x for x in p.problems) and any("linger is off" in x for x in p.notes)
    host.battery = lambda: 80
    assert planning.build(host).problems == []


# --- disk full, cut off, two at once ------------------------------------------------------------------


def test_backup_is_complete_before_the_code_changes(world, monkeypatch):  # noqa: F811
    world.release("1.1.0")
    real, seen = Updater._checkout, []

    def checkout(self, p):
        copies = dbs.databases(self.folder / "backup")
        seen.append((world.version(), len(copies), (self.folder / "venv/bin/python").is_file()))
        real(self, p)

    monkeypatch.setattr(Updater, "_checkout", checkout)
    assert world.run()[0] == "ok"
    assert seen == [("1.0.0", 2, True)]
    assert not (records(world.root)[0][0] / worker.RESERVE).exists()


def test_full_disk_at_the_backup_gives_the_space_back(world, monkeypatch):  # noqa: F811
    world.release("1.1.0")
    monkeypatch.setattr(worker.os, "urandom", lambda _n: (_ for _ in ()).throw(OSError(28, "No space left")))
    result, text = world.run()
    assert result == "refused" and "No space left" in text and world.version() == "1.0.0"
    assert [p.name for p in records(world.root)[0][0].iterdir()] == ["state.json"]


def test_git_that_stops_halfway_is_cleaned_up(world, monkeypatch):  # noqa: F811
    """A full disk in the middle of the merge: some files are new, the index is locked, HEAD is old."""
    world.release("1.1.0", files={"added.txt": "new"})
    real = planning.g.git

    def half(repo, *args, **kw):
        if args[0] == "merge":
            (repo / "VERSION").write_text("1.1.0\n")
            (repo / "added.txt").write_text("new")
            (repo / ".git/index.lock").touch()
            raise planning.GitError("unable to write file")
        return real(repo, *args, **kw)

    with monkeypatch.context() as m:
        m.setattr(planning.g, "git", half)
        result, text = world.run()
    assert result == "refused" and "unable to write file" in text
    assert git(world.repo, "status", "--porcelain") == "" and world.version() == "1.0.0"
    assert world.run()[0] == "ok"  # nothing is in the way of the next try


@pytest.mark.parametrize("head_moved", [False, True])
def test_power_cut_in_the_middle_of_the_checkout(world, monkeypatch, head_moved):  # noqa: F811
    new = world.release("1.1.0", files={"added.txt": "new"})
    real = planning.g.git

    def cut(repo, *args, **kw):
        if args[0] == "merge":
            if head_moved:
                git(repo, "update-ref", "HEAD", new)
            (repo / "VERSION").write_text("1.")
            (repo / "added.txt").write_text("n")
            (repo / ".git/index.lock").touch()
            raise PowerCut
        return real(repo, *args, **kw)

    with monkeypatch.context() as m:
        m.setattr(planning.g, "git", cut)
        with pytest.raises(PowerCut):
            world.run()
    assert world.run()[0] == "refused"
    result, text = world.run("rollback")
    assert result == "ok", text
    assert git(world.repo, "status", "--porcelain", "--untracked-files=no") == ""
    assert world.version() == "1.0.0"
    assert (records(world.root)[0][0] / "interrupted/changes.patch").is_file()
    assert world.run()[0] == "ok"


def test_an_untracked_file_in_the_way_is_not_touched(world):  # noqa: F811
    world.release("1.1.0", files={"added.txt": "new"})
    (world.repo / "added.txt").write_text("mine")
    assert world.run()[0] == "refused"
    assert (world.repo / "added.txt").read_text() == "mine"
    assert world.version() == "1.0.0" and world.started == []


def test_state_that_cannot_be_written_does_not_stop_the_way_back(world, monkeypatch):  # noqa: F811
    world.release("1.1.0")
    world.broken.add("1.1.0")
    real = worker.write_state

    def full(folder, data):
        if data.get("phase") == "rollback":
            raise OSError(28, "No space left")
        real(folder, data)

    monkeypatch.setattr(worker, "write_state", full)
    assert world.run()[0] == "rolled_back" and world.version() == "1.0.0"
    assert world.running == {"alice", "bob"}


def test_a_second_worker_just_started_keeps_its_folder(world):  # noqa: F811
    world.release("1.1.0")
    other = cli.new_folder(world.root)
    write_state(other, {"kind": "update", "phase": "starting"})
    assert world.run()[0] == "ok"
    assert read_state(other)["phase"] == "starting"
    os.utime(other, (1, 1))
    world.run()
    assert not other.exists()


def test_undo_command_fits_a_version_from_before_the_updater(world):  # noqa: F811
    world.release("1.1.0")
    _, text = world.run()
    assert "undo: cd " in text and "/code .venv/bin/python -m" in text


# --- the real uv --------------------------------------------------------------------------------------


def _wheel(folder: Path, name: str, version: str) -> None:
    folder.mkdir(exist_ok=True)
    info = f"{name}-{version}.dist-info"
    tags = "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as z:
        z.writestr(f"{name}.py", f"version = {version!r}\n")
        z.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        z.writestr(f"{info}/WHEEL", tags)
        z.writestr(f"{info}/RECORD", "")


@pytest.fixture
def real_uv(world, monkeypatch):  # noqa: F811
    """The same world with the real uv and a real environment, offline; the packages are local wheels."""
    if not UV:
        pytest.skip("uv is not installed")
    fake = world.tmp / "bin/uv"
    fake.unlink()
    fake.symlink_to(UV)
    monkeypatch.setenv("UV_CACHE_DIR", str(world.tmp / "uv-cache"))
    monkeypatch.setenv("UV_OFFLINE", "1")
    wheels = world.tmp / "wheels"
    for name, version in PACKAGES.items():
        _wheel(wheels, name, version)
    _wheel(wheels, "httpx", "1.2")

    def release(version: str, httpx: str, **files: str) -> None:
        text = pyproject(version, EXTRAS).replace("httpx>=0.1", f"httpx=={httpx}")
        text = text.replace('version = "', 'requires-python = ">=3.12"\nversion = "', 1)
        text += f'[tool.uv]\nno-index = true\nfind-links = ["{wheels}"]\n'
        lock = world.tmp / f"lock-{version}"
        lock.mkdir()
        (lock / "pyproject.toml").write_text(text)
        subprocess.run([UV, "lock", "-q", "-p", sys.executable], cwd=lock, check=True)
        made = {"pyproject.toml": text, "uv.lock": (lock / "uv.lock").read_text()}
        world.release(version, files={**made, **files})

    def httpx() -> str:
        code = "import httpx, openwakeword, av; print(httpx.version)"
        python = world.repo / ".venv/bin/python"
        # -B: both versions have the same size and may be installed within one second, so a cached .pyc of the
        # old one would still look valid
        return subprocess.run([python, "-B", "-c", code], capture_output=True, text=True).stdout.strip()

    world.real_release, world.httpx = release, httpx
    release("1.0.1", "1.0")
    git(world.repo, "pull", "-q", "--tags")
    shutil.rmtree(world.repo / ".venv")
    subprocess.run([UV, "venv", "-q", "-p", sys.executable, ".venv"], cwd=world.repo, check=True)
    world.sync("voice", "wake")
    assert httpx() == "1.0"
    release("1.1.0", "1.2")
    return world


def test_real_uv_update_and_rollback_keep_every_extra(real_uv):
    p = real_uv.plan(dry=True)
    assert p.problems == [] and p.extras == ["voice", "wake"]
    assert p.diff.changed == ["httpx 1.0 -> 1.2"] and not p.diff.removed and real_uv.httpx() == "1.0"
    result, text = real_uv.run()
    assert result == "ok" and real_uv.httpx() == "1.2", text
    result, text = real_uv.run("rollback")
    assert result == "ok" and real_uv.httpx() == "1.0", text


def test_real_uv_that_cannot_go_back_gets_the_saved_packages(real_uv):
    """Neither internet nor cache any more: the environment from before the update is put back."""
    real_uv.broken.add("1.1.0")

    def gone(_name: str) -> None:
        shutil.rmtree(real_uv.tmp / "uv-cache", ignore_errors=True)
        shutil.rmtree(real_uv.tmp / "wheels", ignore_errors=True)

    real_uv.on_start["1.1.0"] = gone
    result, text = real_uv.run()
    assert result == "rolled_back" and "packages: put back from the copy" in text, text
    assert real_uv.httpx() == "1.0" and real_uv.version() == "1.0.1"


def test_real_uv_that_would_need_another_python_is_refused(real_uv):
    real_uv.real_release("1.2.0", "1.2", **{".python-version": "3.99\n"})
    assert real_uv.plan("v1.2.0").problems and real_uv.httpx() == "1.0"
