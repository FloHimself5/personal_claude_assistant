"""`jarvis-instances update` against temporary git repositories, a fake uv, a fake systemctl and fake logs."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from personal_claude_assistant.config import Settings
from personal_claude_assistant.instances import cli as top
from personal_claude_assistant.instances.systemd import SystemdService
from personal_claude_assistant.instances.update import cli, dbs, deps, logs, probe
from personal_claude_assistant.instances.update import plan as planning
from personal_claude_assistant.instances.update.worker import (
    Updater,
    lock_of,
    read_state,
    records,
    write_state,
)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the updater needs systemd or launchd")
SRC = Path(__file__).resolve().parents[1] / "src"
SCRIPT = SRC.parent / "scripts/update_server.sh"

FAKE_UV = r'''#!{python}
"""uv sync as the updater uses it: installs exactly the default packages plus the named extras."""
import os, pathlib, re, shutil, sys, tomllib
args = sys.argv[1:]
assert args[0] == "sync" and "--frozen" in args, args
with open(os.environ["FAKE_UV_LOG"], "a") as f:
    f.write(" ".join(args) + "\n")
project = tomllib.loads(pathlib.Path("pyproject.toml").read_text())["project"]
lock = tomllib.loads(pathlib.Path("uv.lock").read_text())
versions = {{p["name"]: p["version"] for p in lock["package"]}}
table = project["optional-dependencies"]
reqs = list(project["dependencies"])
for flag, extra in zip(args, args[1:]):
    if flag == "--extra":
        if extra not in table:
            sys.exit(f"error: Extra `{{extra}}` is not defined")
        reqs += table[extra]
names = [re.match(r"[\w.-]+", r).group(0) for r in reqs if ";" not in r]
want = {{n: versions[n] for n in names}}
site = pathlib.Path(os.environ.get("UV_PROJECT_ENVIRONMENT", ".venv")) / "lib/python3.12/site-packages"
have = {{}}
for d in site.glob("*.dist-info"):
    n, v = d.name.removesuffix(".dist-info").rsplit("-", 1)
    have[n.replace("_", "-")] = v
if "--dry-run" in args:
    for n in sorted(have.keys() | want.keys()):
        if have.get(n) != want.get(n):
            if n in have:
                print(f" - {{n}}=={{have[n]}}", file=sys.stderr)
            if n in want:
                print(f" + {{n}}=={{want[n]}}", file=sys.stderr)
    sys.exit(0)
if pathlib.Path("UV_FAILS").exists():
    shutil.rmtree(next(site.glob("*.dist-info")))  # half done
    sys.exit("error: failed to download a wheel")
for d in site.glob("*.dist-info"):
    shutil.rmtree(d)
for n, v in want.items():
    d = site / f"{{n.replace('-', '_')}}-{{v}}.dist-info"
    d.mkdir(parents=True)
    (d / "METADATA").write_text(f"Name: {{n}}\n")
'''


def git(repo: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    r = subprocess.run(["git", "-C", str(repo), *who, *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def pyproject(version: str, extras: dict[str, list[str]]) -> str:
    lines = [f'[project]\nname = "x"\nversion = "{version}"\ndependencies = ["httpx>=0.1"]']
    lines.append("[project.optional-dependencies]")
    lines += [f"{e} = {reqs!r}" for e, reqs in extras.items()]
    return "\n".join(lines) + "\n"


def lockfile(**versions: str) -> str:
    return "\n".join(
        f'[[package]]\nname = "{n.replace("_", "-")}"\nversion = "{v}"' for n, v in versions.items()
    )


EXTRAS = {"voice": ["faster-whisper>=1", "av<19"], "wake": ["openwakeword>=0.6"], "desktop": ["pywebview>=6"]}
PACKAGES = {"httpx": "1.0", "faster_whisper": "1.1", "av": "15.0", "openwakeword": "0.6", "pywebview": "6.0"}


class World:
    """An origin, a checkout with a fake .venv, two instances, and the app as systemd would run it."""

    def __init__(self, tmp: Path, monkeypatch) -> None:
        self.tmp, self.root, self.repo, self.origin = tmp, tmp / "root", tmp / "checkout", tmp / "origin"
        self.now = 0.0
        self.running = {"alice", "bob"}
        self.started: list[str] = []
        self.broken: set[str] = set()
        """Versions that do not come up."""
        self.on_start: dict[str, object] = {}
        """version -> called with the instance name when that version starts."""
        self.jobs = 0
        self.wake = self.start_check = True

        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        uv = bin_dir / "uv"
        uv.write_text(FAKE_UV.format(python=sys.executable))
        uv.chmod(0o755)
        self.uv_log = tmp / "uv.log"
        self.uv_log.touch()
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_UV_LOG", str(self.uv_log))
        monkeypatch.setenv("JARVIS_ROOT", str(self.root))
        monkeypatch.delenv("JARVIS_HOME", raising=False)

        self.origin.mkdir()
        git(self.origin, "init", "-q", "-b", "main")
        (self.origin / ".gitignore").write_text(".venv/\n")
        self.release("1.0.0")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True)
        self.sync("voice", "wake")
        python = self.repo / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)

        self.root.mkdir()
        (self.root / "instances.yaml").write_text(
            "instances:\n- {name: alice, port: 18787}\n- {name: bob, port: 18788}\n"
        )
        for name in ("alice", "bob"):
            home = self.home(name)
            (home / "data").mkdir(parents=True)
            (home / "config.yaml").write_text(
                "agent: {workspace: workspace}\nmedia: {enabled: true, stt_backend: faster-whisper}\n"
                f"logging: {{dir: {self.log_dir(name)}}}\n"
            )
            (home / "agents.yaml").write_text("agents: {}\n")
            with sqlite3.connect(self.db(name)) as con:
                con.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT)")
                con.execute("INSERT INTO notes (text) VALUES ('kept')")
            con.close()
            old = time.time() - 9000
            os.utime(home / "config.yaml", (old, old))
            self.app_starts(name)
        self.started.clear()

    # ---- the repository ----
    def release(
        self, version: str, *, extras=EXTRAS, files: dict[str, str] | None = None, **pkgs: str
    ) -> str:
        (self.origin / "VERSION").write_text(version + "\n")
        (self.origin / "pyproject.toml").write_text(pyproject(version, extras))
        (self.origin / "uv.lock").write_text(lockfile(**{**PACKAGES, **pkgs}))
        for name, text in (files or {}).items():
            (self.origin / name).write_text(text)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", f"Release {version}")
        git(self.origin, "tag", f"v{version}")
        return git(self.origin, "rev-parse", "HEAD")

    def sync(self, *extras: str) -> None:
        subprocess.run(
            ["uv", "sync", "--frozen", *(a for e in extras for a in ("--extra", e))],
            cwd=self.repo,
            check=True,
        )

    def version(self) -> str:
        return (self.repo / "VERSION").read_text().strip()

    def packages(self) -> set[str]:
        return deps.installed(self.repo / ".venv")

    # ---- the instances ----
    def home(self, name: str) -> Path:
        return self.root / "instances" / name

    def db(self, name: str) -> Path:
        return self.home(name) / "data/state.db"

    def log_dir(self, name: str) -> Path:
        return self.tmp / "logs" / name

    def log(self, name: str, *lines: str, level: str = "INFO") -> None:
        folder = self.log_dir(name)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"assistant-{datetime.now():%Y-%m-%d}.log").open("a") as f:
            for line in lines:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S},000 {level:<7} assistant: {line}\n")

    def app_starts(self, name: str) -> None:
        """What the app logs at a start, from the code and packages that are there."""
        version = self.version()
        self.started.append(f"{name} {version}")
        self.log(name, "feature todos on")
        if self.wake:
            if "openwakeword" in self.packages():
                self.log(
                    name, "feature kiosk_wake on", "wake word: listening for 'hey_jarvis' (threshold 0.50)"
                )
            else:
                self.log(name, "feature kiosk_wake unavailable: skipped")
        if (extra := self.on_start.get(version)) is not None:
            extra(name)
        if version in self.broken:
            self.log(name, "start check failed: agent: agent not built", level="WARNING")
        else:
            self.log(name, "start check ok (db, healthz, agent)")

    def systemctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        unit = next((a for a in args if a.startswith("personal-claude-assistant-")), "")
        name, out = unit.removeprefix("personal-claude-assistant-").removesuffix(".service"), ""
        if args[0] == "stop":
            self.running.discard(name)
        elif args[0] == "start":
            self.running.add(name)
            self.app_starts(name)
        elif args[0] == "show":
            state = "active" if name in self.running else "inactive"
            out = f"LoadState=loaded\nActiveState={state}\nMainPID=1\nNRestarts=0\n"
        return subprocess.CompletedProcess(args, 0, out, "")

    # ---- the updater ----
    def host(self) -> planning.Host:
        units = self.tmp / "units"
        units.mkdir(exist_ok=True)

        def service(inst):
            svc = SystemdService(
                name=inst.name,
                home=self.home(inst.name),
                repo=self.repo,
                systemctl=self.systemctl,
                unit_dir=units,
            )
            svc.unit_path.touch()
            return svc

        def sleep(seconds: float) -> None:
            self.now += seconds

        return planning.Host(
            root=self.root,
            repo=self.repo,
            code=SRC,
            service=service,
            jobs=lambda _home: self.jobs,
            healthy=lambda _port: True,
            sleep=sleep,
            clock=lambda: self.now,
            free=lambda _p: 100 * planning.GB,
        )

    def run(self, kind: str = "update", host: planning.Host | None = None, **options) -> tuple[str, str]:
        folder = cli.new_folder(self.root)
        write_state(folder, {"id": folder.name, "kind": kind, "phase": "starting", "options": options})
        result = Updater(host or self.host(), folder).run()
        return result, "\n".join(read_state(folder)["verdict"])

    def fast_probe(self, name: str, code: Path | None = None) -> tuple[dict, str]:
        """What the probe process answers for these configs (the real one: `real_probe`)."""
        home = self.home(name)
        return {
            "needs": {"voice": "voice messages (media)"},
            "data_dir": str(home / "data"),
            "registry": str(home / "agents.yaml"),
            "log_dir": str(self.log_dir(name)),
            "port": 18787,
            "start_check": self.start_check,
            "start_check_delay": 20.0,
        }, ""

    def plan(self, to: str = "", **kw) -> planning.Plan:
        return planning.build(self.host(), to, **kw)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.real_probe = planning.Host.probe
    monkeypatch.setattr(planning.Host, "probe", lambda _host, name, code=None: w.fast_probe(name, code))
    return w


# --- plan / dry run ---------------------------------------------------------------------------------


def test_dry_run_shows_versions_commits_packages_and_restarts(world):
    world.release("1.10.0", httpx="1.2")
    p = world.plan()
    text = "\n".join(p.lines())
    assert p.problems == [] and not p.nothing
    assert "now   1.0.0" in text and "next  1.10.0" in text and "Release 1.10.0" in text
    assert "~ httpx 1.0 -> 1.2" in text
    assert "extras kept: voice, wake" in text and "restart, one after the other: alice, bob" in text
    assert world.version() == "1.0.0" and world.started == []  # nothing was changed


def test_newest_tag_is_by_number_and_a_target_can_be_chosen(world):
    world.release("1.9.0")
    world.release("1.10.0")
    world.release("1.10.1-rc")
    assert world.plan().target == "v1.10.0"
    assert world.plan("v1.9.0").new_version == "1.9.0"
    assert world.plan("main").new_version == "1.10.1-rc"
    assert "does not exist" in world.plan("v7.0.0").problems[0]
    assert "takes a version tag" in world.plan("--upload-pack=x").problems[0]


def test_local_commits_stop_the_update(world):
    world.release("1.1.0")
    (world.repo / "own.txt").write_text("x")
    git(world.repo, "add", "own.txt")
    git(world.repo, "commit", "-q", "-m", "own")
    assert "fast-forward is not possible" in world.plan().problems[0]


def test_low_disk_space_is_a_problem(world):
    world.release("1.1.0")
    host = world.host()
    host.free = lambda _p: planning.GB
    assert any("GB free" in x for x in planning.build(host).problems)


def test_cli_dry_run(world, monkeypatch, capsys):
    world.release("1.1.0")
    monkeypatch.setattr(cli, "make_host", lambda *_a: world.host())
    monkeypatch.setattr("personal_claude_assistant.instances.service.sys.platform", "linux")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1")
    argv = ["--root", str(world.root), "update", "--dry-run", "--repo", str(world.repo)]
    assert top.main(argv) == 0
    assert "dry run: nothing was changed" in capsys.readouterr().out
    assert world.version() == "1.0.0" and not (world.root / "updates").exists()


# --- the update -------------------------------------------------------------------------------------


def test_probe_process_answers_and_explains_a_bad_config(world):
    info, err = world.real_probe(world.host(), "alice")
    assert err == "" and set(info) == set(world.fast_probe("alice")[0])
    assert info["needs"] == {"voice": "voice messages (media)"} and info["start_check"] is True
    assert info["data_dir"] == str((world.home("alice") / "data").resolve())
    (world.home("alice") / "config.yaml").write_text("backup: {time: 'my secret'}\n")
    info, err = world.real_probe(world.host(), "alice")
    assert info == {} and "backup.time" in err and "my secret" not in err


def test_normal_update(world):
    new = world.release("1.1.0", httpx="1.2")
    result, text = world.run()
    assert result == "ok", text
    assert "OK: 1.0.0 -> 1.1.0" in text and "alice: start check ok, 3 features on, no new warnings" in text
    assert world.started == ["alice 1.1.0", "bob 1.1.0"] and world.running == {"alice", "bob"}
    assert git(world.repo, "rev-parse", "HEAD") == new and git(world.repo, "status", "--porcelain") == ""
    assert git(world.repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert {"faster-whisper", "openwakeword"} <= world.packages()
    copies = dbs.databases(records(world.root)[0][0] / "backup")
    assert len(copies) == 2 and all(p.stat().st_mode & 0o077 == 0 for p in copies)


def test_nothing_to_do(world):
    result, text = world.run()
    assert result == "nothing" and "already on 1.0.0" in text and world.started == []


def test_new_warnings_are_reported_old_ones_are_not(world):
    world.log("alice", "calendar: 3 events skipped", level="WARNING")
    world.on_start["1.1.0"] = lambda n: (
        world.log(n, "calendar: 7 events skipped", level="WARNING"),
        n == "alice" and world.log(n, "mail: something new", level="ERROR"),
    )
    world.release("1.1.0")
    result, text = world.run()
    assert result == "ok" and "error: mail: something new" in text
    assert text.count("events skipped") == 1  # new for bob, known for alice


def test_a_stopped_instance_stays_stopped(world):
    world.running.discard("bob")
    world.release("1.1.0")
    result, text = world.run()
    assert result == "ok" and world.started == ["alice 1.1.0"] and "bob is not running" in text


def test_dirty_tree_is_refused(world):
    world.release("1.1.0")
    (world.repo / "VERSION").write_text("mine\n")
    result, text = world.run()
    assert result == "refused" and "uncommitted changes: VERSION" in text
    assert (world.repo / "VERSION").read_text() == "mine\n" and world.started == []


def test_running_job_stops_the_update_unless_forced(world):
    world.release("1.1.0")
    world.jobs = 1
    result, text = world.run()
    assert result == "refused" and "agent job" in text and world.version() == "1.0.0"
    assert world.run(force=True)[0] == "ok"


def test_failed_backup_changes_nothing(world, monkeypatch):
    world.release("1.1.0")
    monkeypatch.setattr(Updater, "_backup_one", lambda *_a: (_ for _ in ()).throw(OSError("disk full")))
    result, text = world.run()
    assert result == "refused" and "backup failed" in text and world.version() == "1.0.0"


def test_new_version_that_rejects_the_config_never_gets_started(world, monkeypatch):
    probe_file = "src/personal_claude_assistant/instances/update/probe.py"
    (world.origin / probe_file).parent.mkdir(parents=True)
    world.release("1.1.0", files={probe_file: ""})
    monkeypatch.setattr(
        planning.Host, "probe", lambda _h, n, code=None: ({}, "bad") if code else world.fast_probe(n)
    )
    result, text = world.run()
    assert result == "rolled_back" and "cannot read the settings of alice" in text and world.started == []


def test_pending_debugger_fix_stops_the_update(world):
    world.release("1.1.0")
    (world.home("bob") / "data/debugger-applied.json").write_text('{"state": "pending"}')
    assert any("fix from the debugger" in x for x in world.plan().problems)


def test_without_a_start_check_the_port_and_the_service_decide(world):
    world.start_check = False
    world.release("1.1.0")
    result, text = world.run()
    assert result == "ok" and "alice: up, 3 features on" in text and world.now >= 60


# --- extras -----------------------------------------------------------------------------------------


def test_extra_that_is_missing_but_enabled_is_added(world):
    world.sync("wake")  # faster-whisper is gone, media still wants it
    world.release("1.1.0")
    p = world.plan()
    assert p.extras == ["voice", "wake"] and list(p.extras_added) == ["voice"]
    result, text = world.run()
    assert result == "ok" and "extra 'voice' added" in text and "faster-whisper" in world.packages()


def test_missing_extra_is_repaired_without_a_new_version(world):
    world.sync("wake")
    result, text = world.run()
    assert result == "ok" and "1.0.0 repaired" in text and "faster-whisper" in world.packages()


def test_extra_that_the_new_version_dropped_stops_the_update(world):
    world.release("1.1.0", extras={"voice": EXTRAS["voice"]})
    result, text = world.run()
    assert result == "refused" and "leave out openwakeword" in text and "openwakeword" in world.packages()
    assert world.plan(allow_removals=True).problems == []  # wake is installed, no config asks for it here
    world.release("1.2.0", extras={"wake": EXTRAS["wake"]})
    p = world.plan(allow_removals=True)
    assert any("needed for voice messages" in x for x in p.problems)  # never for an enabled feature


def test_package_installed_by_hand_is_not_removed_silently(world):
    d = world.repo / ".venv/lib/python3.12/site-packages/own_plugin-1.0.dist-info"
    d.mkdir()
    (d / "METADATA").touch()
    world.release("1.1.0")
    assert any("own-plugin" in x for x in world.plan().problems)
    assert world.plan(allow_removals=True).problems == []


def test_new_version_asks_for_another_extra(world, monkeypatch):
    probe_file = "src/personal_claude_assistant/instances/update/probe.py"
    (world.origin / probe_file).parent.mkdir(parents=True)
    world.release("1.1.0", files={probe_file: ""})

    def ask(_host, name, code=None):
        info, err = world.fast_probe(name)
        return (info | {"needs": {"desktop": "a new feature"}} if code else info), err

    monkeypatch.setattr(planning.Host, "probe", ask)
    result, text = world.run()
    assert result == "ok" and "extra 'desktop' added: a new feature" in text
    assert "pywebview" in world.packages()


def test_every_extra_of_the_project_is_known():
    extras = tomllib.loads((SRC.parent / "pyproject.toml").read_text())["project"]["optional-dependencies"]
    assert set(extras) - {"all"} == {*probe.FROM_CONFIG, *probe.NOT_FROM_CONFIG}


def test_needed_extras_follow_the_config(tmp_path):
    s = Settings.model_validate(
        {
            "agent": {"workspace": "w"},
            "data_dir": str(tmp_path),
            "media": {"enabled": True},
            "kiosk": {"wake_word": {"enabled": True}},
            "tts": {"enabled": True, "engine": "qwen3"},
        }
    )
    assert set(probe.needed_extras(s, "linux", "x86_64")) == {"voice", "wake"}
    assert set(probe.needed_extras(s, "darwin", "arm64")) == {"voice-mlx"}


def test_installed_extras_ignore_default_and_other_platform_packages():
    text = pyproject("1", {"a": ["httpx", "one"], "mac": ["two ; sys_platform == 'darwin'"], "b": ["x", "y"]})
    assert deps.installed_extras(text, {"httpx", "x"}) == []
    assert deps.installed_extras(text, {"httpx", "one", "two"}) == ["a", "mac"]


def add_household(world) -> None:
    (world.root / "instances.yaml").write_text(
        "instances:\n- {name: alice, port: 18787}\n- {name: bob, port: 18788}\n"
        "- {name: home, port: 18789, role: household}\n"
    )
    (world.home("home") / "data").mkdir(parents=True)
    (world.home("home") / "config.yaml").write_text(f"logging: {{dir: {world.log_dir('home')}}}\n")
    with sqlite3.connect(world.db("home")) as con:
        con.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT)")
    con.close()
    world.running.add("home")
    world.app_starts("home")
    world.started.clear()


def test_the_households_instance_is_updated_like_the_others(world):
    add_household(world)
    info, err = world.real_probe(world.host(), "home")
    assert err == "" and info["start_check"] is True and info["port"] == 18789
    world.release("1.1.0")
    result, text = world.run()
    assert result == "ok", text
    assert world.started == ["alice 1.1.0", "bob 1.1.0", "home 1.1.0"] and "home: start check ok" in text
    copies = list((world.root / "updates").glob("*/backup/home/*/data/state.db"))
    assert copies


def test_the_household_failing_its_start_check_takes_everybody_back(world):
    add_household(world)
    world.release("1.1.0")
    world.on_start["1.1.0"] = lambda name: world.broken.add("1.1.0") if name == "home" else None
    result, text = world.run()
    assert result == "rolled_back", text
    assert {f"{n} 1.0.0" for n in ("alice", "bob", "home")} <= set(world.started)
    assert world.version() == "1.0.0"


# --- rollback --------------------------------------------------------------------------------------


def test_failed_start_check_rolls_back(world):
    prev = git(world.repo, "rev-parse", "HEAD")
    world.release("1.1.0", httpx="1.2")
    world.broken.add("1.1.0")
    result, text = world.run()
    assert result == "rolled_back", text
    assert "ROLLED BACK: 1.1.0 did not work, 1.0.0" in text and "agent not built" in text
    assert git(world.repo, "rev-parse", "HEAD") == prev and git(world.repo, "status", "--porcelain") == ""
    assert world.started == ["alice 1.1.0", "alice 1.0.0"]  # bob was never touched
    assert world.uv_log.read_text().splitlines()[-1] == "sync --frozen --extra voice --extra wake"
    assert world.run("rollback")[0] == "refused"  # nothing left to undo


def test_failed_sync_goes_back_without_a_restart(world):
    world.release("1.1.0", files={"UV_FAILS": "x"})
    result, text = world.run()
    assert result == "rolled_back" and "failed to download" in text and "no instance was restarted" in text
    assert world.version() == "1.0.0" and world.started == [] and "faster-whisper" in world.packages()


def test_feature_that_ran_before_and_is_missing_rolls_back(world):
    world.release("1.1.0")
    world.on_start["1.1.0"] = lambda n: world.log(n, "feature notes_x on")
    world.wake = True
    real = world.app_starts

    def start(name):
        world.wake = world.version() == "1.0.0"
        real(name)

    world.app_starts = start
    result, text = world.run()
    assert result == "rolled_back" and "missing now: kiosk_wake, wake word listening" in text
    result, _ = world.run(accept_missing=["kiosk_wake", logs.WAKE])
    assert result == "ok"


def test_feature_switched_off_in_the_config_is_no_reason_to_go_back(world):
    os.utime(world.home("alice") / "config.yaml", (time.time() + 60,) * 2)
    os.utime(world.home("bob") / "config.yaml", (time.time() + 60,) * 2)
    world.release("1.1.0")
    world.wake = False
    result, text = world.run()
    assert result == "ok" and "off since the config changed: kiosk_wake" in text


def test_crash_after_the_start_rolls_back(world):
    world.release("1.1.0")
    world.broken.add("1.1.0")
    world.on_start["1.1.0"] = lambda n: (
        world.log(n, "KeyError: 'x'", level="ERROR"),
        world.running.discard(n),
    )
    result, text = world.run()
    assert result == "rolled_back" and "crashed after the start (error: KeyError" in text


def test_rollback_by_hand(world):
    world.release("1.1.0")
    assert world.run()[0] == "ok"
    result, text = world.run("rollback")
    assert result == "ok" and "went back from 1.1.0 to 1.0.0" in text
    assert world.version() == "1.0.0" and world.started[-2:] == ["alice 1.0.0", "bob 1.0.0"]
    assert world.run()[0] == "ok"  # and forward again


def test_rollback_refuses_to_lose_later_commits(world):
    world.release("1.1.0")
    world.run()
    (world.repo / "own.txt").write_text("x")
    git(world.repo, "add", "own.txt")
    git(world.repo, "commit", "-q", "-m", "own")
    result, text = world.run("rollback")
    assert result == "refused" and "moved on" in text and (world.repo / "own.txt").exists()


# --- databases --------------------------------------------------------------------------------------


def _sql(world, name: str, *statements: str) -> None:
    con = sqlite3.connect(world.db(name))
    for s in statements:
        con.execute(s)
    con.commit()
    con.close()


def _texts(world, name: str) -> list[str]:
    con = sqlite3.connect(world.db(name))
    try:
        return [r[0] for r in con.execute("SELECT text FROM notes ORDER BY id")]
    finally:
        con.close()


ADD_COLUMN = "ALTER TABLE notes ADD COLUMN extra TEXT"
NEW_NOTE = "INSERT INTO notes (text) VALUES ('written by the new version')"


def test_rollback_keeps_migrated_databases_and_new_data(world):
    world.release("1.1.0")
    world.broken.add("1.1.0")
    world.on_start["1.1.0"] = lambda n: _sql(world, n, ADD_COLUMN, NEW_NOTE)
    result, text = world.run()
    assert result == "rolled_back" and "databases kept with all data; 1 got new" in text
    assert _texts(world, "alice") == ["kept", "written by the new version"]


def _old_version_needs_old_tables(world) -> None:
    def start(name):
        if "extra" in dbs.schema(world.db(name))["notes"]:
            world.log(name, "start check failed: db: OperationalError", level="WARNING")

    world.on_start["1.0.0"] = start


def test_database_goes_back_when_needed_and_nothing_is_lost(world):
    world.release("1.1.0")
    world.broken.add("1.1.0")
    _old_version_needs_old_tables(world)
    world.on_start["1.1.0"] = lambda n: _sql(world, n, ADD_COLUMN)
    _sql(world, "alice", "INSERT INTO notes (text) VALUES ('just before')")
    result, text = world.run()
    assert result == "rolled_back" and "state.db: restored from the backup, nothing lost" in text
    assert _texts(world, "alice") == ["kept", "just before"]


def test_database_with_new_data_only_goes_back_on_request(world):
    world.release("1.1.0")
    world.broken.add("1.1.0")
    _old_version_needs_old_tables(world)
    world.on_start["1.1.0"] = lambda n: _sql(world, n, ADD_COLUMN, NEW_NOTE)
    result, text = world.run()
    assert result == "failed" and "databases NOT restored: state.db" in text
    assert _texts(world, "alice")[-1] == "written by the new version"
    result, text = world.run("rollback", restore_db=True)
    assert result == "ok" and "DATA WRITTEN SINCE THE UPDATE IS NOT IN IT" in text
    assert _texts(world, "alice") == ["kept"]
    aside = next((records(world.root)[0][0] / "replaced").glob("*state.db"))
    assert sqlite3.connect(aside).execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 2


# --- one at a time, interrupted, detached ------------------------------------------------------------


def test_second_update_at_the_same_time_is_refused(world):
    world.release("1.1.0")
    lock = lock_of(world.root)
    assert lock.acquire()
    try:
        result, text = world.run()
        assert result == "refused" and "another update is running" in text
        assert cli.status(world.root) == cli.STILL_RUNNING
    finally:
        lock.release()
    assert world.version() == "1.0.0"


class PowerCut(BaseException):
    pass


def test_interrupted_update_is_noticed_and_undone(world, monkeypatch, capsys):
    world.release("1.1.0")
    with monkeypatch.context() as m:
        m.setattr(Updater, "_sync", lambda *_a: (_ for _ in ()).throw(PowerCut()))
        with pytest.raises(PowerCut):
            world.run()
    assert world.version() == "1.1.0"
    assert cli.status(world.root) == cli.INTERRUPTED and "--rollback" in capsys.readouterr().out
    result, text = world.run()
    assert result == "refused" and "was interrupted" in text
    result, text = world.run("rollback")
    assert result == "ok" and world.version() == "1.0.0" and world.running == {"alice", "bob"}
    assert world.run()[0] == "ok"


def test_worker_runs_detached_and_the_result_can_be_read_later(world, capsys):
    """The real process: started in its own session, it works on its own copy and leaves a verdict."""
    world.release("1.1.0")
    (world.repo / "VERSION").write_text("mine\n")  # refused before any service is looked at
    (world.root / "instances.yaml").write_text("instances: []\n")
    fake = world.tmp / "bin/systemd-run"
    fake.write_text("#!/bin/sh\nexit 1\n")  # no user manager: falls back to a plain detached process
    fake.chmod(0o755)
    folder = cli.launch(world.root, world.repo, "update", {})
    assert cli.follow(world.root, folder, quiet=True) == 1
    first = capsys.readouterr().out
    assert first.startswith("NOT UPDATED, nothing was changed:") and "VERSION" in first
    assert (folder / "code/personal_claude_assistant/instances/update/worker.py").is_file()
    assert cli.status(world.root) == 1 and "VERSION" in capsys.readouterr().out


# --- log reading ------------------------------------------------------------------------------------


def test_last_start_reads_only_the_newest_start(tmp_path):
    def lines(day: str, *msgs: str) -> None:
        text = "".join(f"{day} 10:00:00,1 INFO    assistant: {m}\n" for m in msgs)
        (tmp_path / f"assistant-{day}.log").write_text(text)

    lines("2026-01-01", "feature a on", "feature b on", "wake word: listening for 'x' (threshold 0.5)")
    lines("2026-01-02", "feature a on", "feature b unavailable: skipped", "start check ok (db)")
    on, started = logs.last_start(tmp_path)
    assert on == {"a"} and started == datetime(2026, 1, 2, 10).timestamp()
    assert logs.last_start(tmp_path / "none") == (set(), 0.0)


# --- the script for the developer's machine -----------------------------------------------------------


def _script(world, *args: str, ssh: str = 'shift 7; exec sh -c "$1"', **env: str):
    fake = world.tmp / "bin/ssh"
    fake.write_text(f"#!/bin/sh\n{ssh}\n")
    fake.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env={**os.environ, **env}, timeout=60
    )


def test_script_passes_arguments_and_exit_code(world):
    python = world.repo / ".venv/bin/python"
    python.write_text('#!/bin/sh\nshift 2\nprintf "<%s>" "$@"\nexit 3\n')
    code = world.repo / "src/personal_claude_assistant/instances/update"
    code.mkdir(parents=True)
    (code / "cli.py").touch()
    r = _script(
        world, "--to", "v1.1.0", "a b; false", JARVIS_UPDATE_HOST="server", JARVIS_UPDATE_DIR=str(world.repo)
    )
    assert r.returncode == 3, r.stderr
    assert r.stdout == f"<update><--repo><{world.repo.resolve()}><--quiet><--to><v1.1.0><a b; false>"


def test_script_brings_the_updater_to_an_older_server(world):
    shutil.copytree(
        SRC / "personal_claude_assistant",
        world.origin / "src/personal_claude_assistant",
        ignore=shutil.ignore_patterns("__pycache__", "web", "static"),
    )
    world.release("1.1.0")
    env = {"XDG_CACHE_HOME": str(world.tmp / "cache")}
    r = _script(world, "--host", "server", "--dir", str(world.repo), "--status", **env)
    assert r.returncode == 0 and "no update has run here yet" in r.stdout, r.stderr
    assert world.version() == "1.0.0" and git(world.repo, "status", "--porcelain") == ""


def test_script_explains_a_dropped_connection_and_missing_host(world):
    r = _script(world, "--host", "server", ssh="exit 255")
    assert r.returncode == 255 and "--status" in r.stderr
    assert _script(world, JARVIS_UPDATE_HOST="").returncode == 2


def test_systemctl_finds_the_user_manager_in_a_bare_ssh_session(monkeypatch):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="linux"))
    env = {}
    cli.user_bus(env)
    assert env["XDG_RUNTIME_DIR"] == f"/run/user/{os.getuid()}"
