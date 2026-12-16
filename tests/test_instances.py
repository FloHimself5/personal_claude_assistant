"""Several Jarvis instances: resolution, settings per instance, registry, launchd, migration, CLI."""

from __future__ import annotations

import os
import plistlib
import shutil
import sqlite3
import subprocess
import tarfile
from pathlib import Path

import pytest

from personal_claude_assistant import bootguard
from personal_claude_assistant.config import load_settings
from personal_claude_assistant.connectivity.tailscale import Tailscale
from personal_claude_assistant.instances import cli, migrate, registry
from personal_claude_assistant.instances.home import (
    activate,
    active_home,
    instance_dir,
    jarvis_root,
    resolve_instance,
)
from personal_claude_assistant.instances.launchd import Service
from personal_claude_assistant.instances.registry import Instance


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)


def make_instance(root: Path, name: str, config: str = "") -> Path:
    home = root / "instances" / name
    (home / "data").mkdir(parents=True)
    (home / "config.yaml").write_text(config or "agent: {workspace: workspace}\n")
    return home


# --- resolution ------------------------------------------------------------------------------------


def test_resolve_name_and_dir(tmp_path):
    root = tmp_path / "root"
    assert jarvis_root() == root.resolve()
    assert resolve_instance("alice") == root.resolve() / "instances" / "alice"
    assert resolve_instance(str(tmp_path / "x")) == (tmp_path / "x").resolve()
    with pytest.raises(ValueError):
        instance_dir("Bad Name")


def test_resolve_takes_a_forward_slash_path_where_the_separator_is_a_backslash(tmp_path, monkeypatch):
    import personal_claude_assistant.instances.home as home_mod

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(home_mod.os, "sep", "\\")  # as on Windows
    assert resolve_instance("sub/new") == (tmp_path / "sub" / "new").resolve()


def test_activate_sets_home_and_cwd(tmp_path):
    home = make_instance(tmp_path / "root", "alice")
    assert active_home() is None
    activate(home)
    assert active_home() == home.resolve() and Path.cwd() == home.resolve()
    with pytest.raises(FileNotFoundError):
        activate(tmp_path / "missing")


def test_main_instance_flag(tmp_path, monkeypatch):
    from personal_claude_assistant.main import select_instance

    home = make_instance(tmp_path / "root", "bob")
    select_instance("bob")
    assert os.environ["JARVIS_HOME"] == str(home.resolve()) and Path.cwd() == home.resolve()
    with pytest.raises(SystemExit):
        select_instance("nobody")


# --- settings per instance -------------------------------------------------------------------------


def test_classic_mode_unchanged(tmp_path):
    (tmp_path / "config.yaml").write_text("{}\n")
    s = load_settings("config.yaml")
    assert s.base_dir == tmp_path.resolve() and s.data_dir == tmp_path.resolve() / "data"
    assert not s.instance.managed and s.instance.name == tmp_path.name
    assert s.debugger.service_label == "com.personal-claude-assistant.bot"
    assert s.calendar.credentials_dir == tmp_path.resolve() / "data" / "google"
    assert s.connectivity.serve_https_port is None


def test_two_instances_do_not_share_paths(tmp_path, monkeypatch):
    root = tmp_path / "root"
    registry.save([Instance("alice", 8787, "#112233"), Instance("bob", 8788)], root)
    a = make_instance(root, "alice", "library: {finder_link: '~/Jarvis Library ({instance})'}\n")
    b = make_instance(root, "bob", "dashboard: {port: 8787}\n")
    (a / ".env").write_text("JARVIS_TEST_ONLY_A=1\n")
    monkeypatch.delenv("JARVIS_TEST_ONLY_A", raising=False)
    got = {}
    for home in (a, b):
        monkeypatch.setenv("JARVIS_HOME", str(home))
        got[home.name] = load_settings("config.yaml")  # relative: resolved in JARVIS_HOME, not cwd
    sa, sb = got["alice"], got["bob"]
    assert os.environ.get("JARVIS_TEST_ONLY_A") == "1"  # .env read from the instance folder
    monkeypatch.delenv("JARVIS_TEST_ONLY_A")
    assert sa.data_dir == a.resolve() / "data" and sb.data_dir == b.resolve() / "data"
    assert sa.library.dir != sb.library.dir and sa.agent.workspace != sb.agent.workspace
    assert sa.calendar.credentials_dir == a.resolve() / "data" / "google"
    assert sa.instance.managed and sa.instance.name == "alice" and sa.instance.color == "#112233"
    assert sa.dashboard.port == 8787 and sb.dashboard.port == 8788  # registry wins over config.yaml
    assert sa.debugger.service_label == "com.personal-claude-assistant.alice"
    assert sb.debugger.service_label == "com.personal-claude-assistant.bob"
    assert sa.logging.dir != sb.logging.dir and sa.doctor.log_files != sb.doctor.log_files
    assert sa.debugger.worktrees_dir.name == "alice"
    assert str(sa.library.finder_link).endswith("Jarvis Library (alice)")
    assert sa.connectivity.serve_https_port is None and sb.connectivity.serve_https_port == 8788


def test_bad_color_rejected(tmp_path):
    (tmp_path / "config.yaml").write_text("instance: {color: red}\n")
    with pytest.raises(ValueError):
        load_settings("config.yaml")


async def test_tailscale_serve_https_port():
    calls = []

    async def run(args, timeout):
        calls.append(args)
        return 0, "{}"

    ts = Tailscale(Path("/ts"), 8788, https_port=8788, runner=run, platform="darwin", exists=lambda p: True)
    assert ts.serve_command() == ["/ts", "serve", "--bg", "--https=8788", "8788"]
    assert Tailscale(Path("/ts"), 8787).serve_command() == ["/ts", "serve", "--bg", "8787"]


def test_bootguard_flag_in_instance_reverts_code_repo(tmp_path, monkeypatch):
    home, repo = tmp_path / "home", tmp_path / "repo"
    bootguard.save(
        bootguard.flag_path(home),
        {"state": "pending", "boots": 2, "max_boots": 3, "merge_head": "abc", "repo": str(repo)},
    )
    seen = []
    monkeypatch.setattr(bootguard, "revert", lambda r, m: (seen.append(r), (True, ""))[1])
    assert bootguard.check(home) == "rolled_back" and seen == [repo]


# --- registry + ports ------------------------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_new_instance_folder_is_for_the_owner_only(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.example").write_text("DISCORD_TOKEN=\n", encoding="utf-8")
    old = os.umask(0o022)
    try:
        made = cli.create_folder(tmp_path / "root" / "instances" / "kim", 8801, repo=repo)
    finally:
        os.umask(old)
    home = tmp_path / "root" / "instances" / "kim"
    assert made == [".env", "data/"] and (home / "workspace").is_dir()
    assert home.stat().st_mode & 0o777 == 0o700
    assert (home / ".env").stat().st_mode & 0o777 == 0o600


def test_registry_roundtrip_and_ports(tmp_path):
    root = tmp_path / "root"
    assert registry.load(root) == [] and registry.next_free_port([]) == 8787
    registry.save([Instance("alice", 8787), Instance("bob", 8789, "#000000", False)], root)
    items = registry.load(root)
    assert [i.name for i in items] == ["alice", "bob"] and not items[1].enabled
    assert registry.next_free_port(items) == 8788
    registry.upsert(Instance("carol", 8788), root)
    assert registry.next_free_port(registry.load(root)) == 8790
    assert registry.find("carol", root).port == 8788


# --- launchd ---------------------------------------------------------------------------------------


class FakeLaunchctl:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.loaded: set[str] = set()

    def __call__(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        rc, out = 0, ""
        if args[0] == "print":
            rc = 0 if args[1] in self.loaded else 113
            out = "state = running\npid = 42\n"
        elif args[0] == "bootstrap":
            self.loaded.add(f"{args[1]}/{Path(args[2]).stem}")
        elif args[0] == "bootout":
            self.loaded.discard(args[1])
        return subprocess.CompletedProcess(args, rc, out, "")


def test_plist_per_instance(tmp_path):
    svc = Service(name="alice", home=tmp_path / "alice", repo=tmp_path / "repo")
    p = svc.build_plist("/usr/bin/uv")
    assert p["Label"] == "com.personal-claude-assistant.alice"
    assert p["StandardOutPath"].endswith("personal-claude-assistant-alice.log")
    assert p["EnvironmentVariables"]["JARVIS_HOME"] == str(tmp_path / "alice")
    assert repr(str(tmp_path / "alice")) in p["ProgramArguments"][-1]
    classic = Service(repo=tmp_path / "repo").build_plist("/usr/bin/uv")
    assert (
        classic["Label"] == "com.personal-claude-assistant.bot"
        and "JARVIS_HOME" not in classic["EnvironmentVariables"]
    )


# --- migration -------------------------------------------------------------------------------------


def fake_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "data/library").mkdir(parents=True)
    (repo / "workspace/plans").mkdir(parents=True)
    (repo / "private").mkdir()
    (repo / "scripts").mkdir()
    (repo / "scripts/tool").write_text("")
    (repo / "data/state.db").write_text("x")
    (repo / "data/library/plans").symlink_to("../../workspace/plans")  # stays valid (moved together)
    (repo / "data/notes").symlink_to("../private")  # would break: rewritten absolute
    (repo / "workspace/abs").symlink_to(repo / "data/state.db")  # absolute into moved set: rewritten
    (repo / ".env").write_text("A=1\n")
    (repo / "agents.yaml").write_text("agents: {x: {path: scripts/tool}}\n")
    link = tmp_path / "Jarvis Library"
    link.symlink_to(repo / "data/library")
    (repo / "config.yaml").write_text(
        f"dashboard: {{port: 8790}}\nlibrary: {{finder_link: '{link}'}}\n"
        f"mail_listener: {{rules_file: '{repo / 'private/rules.md'}'}}\n"
    )
    return repo


def test_migration_dry_run_plan(tmp_path):
    repo, root = fake_repo(tmp_path), tmp_path / "root"
    pl = migrate.plan(repo, "alice", root)
    assert not pl.problems
    assert pl.items == ["config.yaml", "agents.yaml", ".env", "data", "workspace"]
    fixes = {f.link.name: f.new_target for f in pl.link_fixes}
    assert set(fixes) == {"notes", "abs"}
    assert fixes["notes"] == str(repo.resolve() / "private")
    assert fixes["abs"] == str(pl.dest / "data/state.db")
    assert any("mail_listener.rules_file" in p for p in pl.yaml_paths)
    assert any("agents" in p and "relative" in p for p in pl.yaml_paths)
    assert pl.port == 8790 and pl.finder_link == tmp_path / "Jarvis Library"
    assert (repo / "config.yaml").exists() and not root.exists()  # dry run touches nothing
    assert "move data" in "\n".join(pl.lines())


def test_migration_apply(tmp_path):
    repo, root = fake_repo(tmp_path), tmp_path / "root"
    pl = migrate.plan(repo, "alice", root)
    archive = migrate.apply(pl)
    dest = root / "instances/alice"
    assert not (repo / "config.yaml").exists() and (repo / "private").is_dir()
    assert (dest / "data/state.db").read_text() == "x" and (dest / ".env").exists()
    plans = dest / "data/library/plans"
    assert plans.is_symlink() and os.readlink(plans) == "../../workspace/plans" and plans.is_dir()
    assert (dest / "data/notes").resolve() == (repo / "private").resolve()
    assert (dest / "workspace/abs").read_text() == "x"
    assert Path(os.path.realpath(tmp_path / "Jarvis Library")) == (dest / "data/library").resolve()
    assert registry.find("alice", root).port == 8790
    with tarfile.open(archive) as tar:
        member = tar.getmember("data/library/plans")
        assert member.issym() and "config.yaml" in tar.getnames()
    again = migrate.plan(repo, "alice", root)
    assert again.problems  # nothing left to migrate
    with pytest.raises(RuntimeError):
        migrate.apply(again)


# --- CLI -------------------------------------------------------------------------------------------


@pytest.fixture
def fake_lc(tmp_path, monkeypatch):
    lc = FakeLaunchctl()
    monkeypatch.setattr(
        cli, "SERVICE_KW", {"platform": "darwin", "launchctl": lc, "agents_dir": tmp_path / "LaunchAgents"}
    )
    monkeypatch.setattr("shutil.which", lambda t: "/usr/bin/" + t if t == "uv" else None)
    return lc


def test_cli_new_list_remove(tmp_path, fake_lc, capsys):
    root = tmp_path / "root"
    assert cli.main(["new", "alice", "--color", "#7c4dff"]) == 0
    assert cli.main(["new", "bob"]) == 0
    assert cli.main(["new", "bob"]) == 1  # exists
    items = registry.load(root)
    assert [(i.name, i.port) for i in items] == [("alice", 8787), ("bob", 8788)]
    home = root / "instances/bob"
    assert (home / "config.yaml").is_file() and (home / "data").is_dir() and (home / "workspace").is_dir()
    assert "port: 8788" in (home / "config.yaml").read_text()
    assert oct((home / ".env").stat().st_mode & 0o777) == "0o600"
    plist = plistlib.loads((tmp_path / "LaunchAgents/com.personal-claude-assistant.bob.plist").read_bytes())
    assert plist["EnvironmentVariables"]["JARVIS_HOME"] == str(home)
    out = capsys.readouterr().out
    assert "app-pair" in out
    assert cli.main(["list"]) == 0
    assert "bob" in capsys.readouterr().out
    assert cli.main(["remove", "bob"]) == 0
    assert not home.exists() and list((root / "archive").glob("bob-*"))
    assert [i.name for i in registry.load(root)] == ["alice"]
    assert not (tmp_path / "LaunchAgents/com.personal-claude-assistant.bob.plist").exists()


def test_cli_start_stop_all(tmp_path, fake_lc):
    root = tmp_path / "root"
    for n in ("alice", "bob"):
        assert cli.main(["new", n, "--no-service"]) == 0
    registry.upsert(Instance("bob", 8788, enabled=False), root)
    assert cli.main(["start", "all"]) == 0
    booted = [Path(c[2]).name for c in fake_lc.calls if c[0] == "bootstrap"]
    assert booted == ["com.personal-claude-assistant.alice.plist"]  # bob is disabled
    assert cli.main(["stop", "alice"]) == 0
    assert ("bootout", f"gui/{os.getuid()}/com.personal-claude-assistant.alice") in fake_lc.calls
    with pytest.raises(SystemExit):
        cli.main(["start", "nobody"])


def jobs_db(home: Path, *statuses: str) -> None:
    con = sqlite3.connect(home / "data/state.db")
    con.execute("CREATE TABLE jobs (id TEXT, status TEXT)")
    con.executemany("INSERT INTO jobs VALUES (?, ?)", [(str(i), s) for i, s in enumerate(statuses)])
    con.commit()
    con.close()


def test_restart_waits_for_jobs(tmp_path, fake_lc):
    root = tmp_path / "root"
    assert cli.main(["new", "alice"]) == 0
    home = root / "instances/alice"
    jobs_db(home, "running", "done")
    assert cli.active_jobs(home) == 1
    assert cli.main(["restart", "alice", "--timeout", "0"]) == 1  # busy: not restarted
    assert not any(c[:2] == ("kickstart", "-k") for c in fake_lc.calls)
    assert cli.main(["restart", "alice", "--force"]) == 0
    assert any(c[:2] == ("kickstart", "-k") for c in fake_lc.calls)


def test_wait_idle_polls_until_done(tmp_path):
    home = tmp_path / "h"
    (home / "data").mkdir(parents=True)
    jobs_db(home, "waiting")

    def finish(_s):
        con = sqlite3.connect(home / "data/state.db")
        con.execute("UPDATE jobs SET status = 'done'")
        con.commit()
        con.close()

    assert cli.wait_idle(home, timeout=60, sleep=finish)
    assert cli.active_jobs(tmp_path / "none") == 0


def test_rewrite_stored_paths(tmp_path):
    import sqlite3

    from personal_claude_assistant.instances.migrate import rewrite_stored_paths

    repo, dest = tmp_path / "repo", tmp_path / "inst"
    (dest / "data").mkdir(parents=True)
    (dest / "data" / "agents_dynamic.yaml").write_text(f"a:\n  path: {repo}/data/agents/x\n")
    con = sqlite3.connect(dest / "data" / "app.db")
    con.execute("CREATE TABLE app_files (id TEXT, path TEXT)")
    con.execute("INSERT INTO app_files VALUES ('1', ?)", (f"{repo}/data/library/r.md",))
    con.execute("INSERT INTO app_files VALUES ('2', '/elsewhere/r.md')")
    con.commit()
    con.close()
    assert rewrite_stored_paths(repo, dest) == 2
    assert f"{dest}/data/agents/x" in (dest / "data" / "agents_dynamic.yaml").read_text()
    rows = dict(sqlite3.connect(dest / "data" / "app.db").execute("SELECT id, path FROM app_files"))
    assert rows == {"1": f"{dest}/data/library/r.md", "2": "/elsewhere/r.md"}


# --- share points ----------------------------------------------------------------------------------


def _settings_for(home: Path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(home))
    return load_settings("config.yaml")


def test_shared_paths_for_members_only(tmp_path, monkeypatch):
    from personal_claude_assistant.instances.shared import shared_dir

    root = tmp_path / "root"
    registry.save([Instance("alice", 8787), Instance("bob", 8788), Instance("carol", 8789)], root)
    registry.save(registry.load(root), root, shared={"kitchen": ["alice", "bob"], "home": ["alice"]})
    registry.upsert(Instance("dave", 8790), root)  # a later save keeps the shared block
    assert registry.load_shared(root) == {"kitchen": ["alice", "bob"], "home": ["alice"]}
    homes = {n: make_instance(root, n) for n in ("alice", "bob", "carol")}
    sa, sb, sc = (_settings_for(homes[n], monkeypatch) for n in ("alice", "bob", "carol"))
    shared = root.resolve() / "shared"
    assert sa.kitchen.db == sb.kitchen.db == shared / "kitchen" / "kitchen.db"
    assert sc.kitchen.db == homes["carol"].resolve() / "data" / "kitchen.db"
    assert sa.smarthome.hue.credentials == shared / "home" / "hue" / "credentials.json"
    assert sb.smarthome.hue.credentials == homes["bob"].resolve() / "data" / "hue" / "credentials.json"
    assert shared_dir("kitchen", "carol", root) is None

    from personal_claude_assistant.wiring.services import _make_kitchen

    for s in (sa, sb, sc):
        s.kitchen.enabled = True
    ka, kb, kc = _make_kitchen(sa), _make_kitchen(sb), _make_kitchen(sc)
    ka.store.shopping_add("Milch")
    assert [(i.text, i.added_by_instance) for i in kb.store.shopping()] == [("Milch", "alice")]
    assert kc.store.shopping() == []  # non-member keeps its own list
    for k in (ka, kb, kc):
        k.store.close()


def test_classic_mode_kitchen_and_hue_paths(tmp_path):
    (tmp_path / "config.yaml").write_text("{}\n")
    s = load_settings("config.yaml")
    assert s.kitchen.db == tmp_path.resolve() / "data" / "kitchen.db"
    assert s.smarthome.hue.credentials == tmp_path.resolve() / "data" / "hue" / "credentials.json"

    from personal_claude_assistant.wiring.services import _make_kitchen

    s.kitchen.enabled = True
    k = _make_kitchen(s)
    assert k.store.instance is None
    k.store.close()


def _kitchen_db(path: Path, item: str) -> None:
    from personal_claude_assistant.kitchen.store import KitchenStore

    st = KitchenStore(path)
    st.shopping_add(item)
    st.close()


def test_share_kitchen_dry_run_and_apply(tmp_path, fake_lc, capsys):
    from personal_claude_assistant.kitchen.store import KitchenStore

    root = tmp_path / "root"
    for n in ("alice", "bob", "carol"):
        assert cli.main(["new", n, "--no-service"]) == 0
    a, b = root / "instances/alice/data", root / "instances/bob/data"
    _kitchen_db(a / "kitchen.db", "Milch")
    _kitchen_db(b / "kitchen.db", "Eier")
    capsys.readouterr()
    assert cli.main(["share", "kitchen", "alice", "bob"]) == 0
    out = capsys.readouterr().out
    assert "dry run" in out and "move" in out and "rename" in out
    assert (a / "kitchen.db").exists() and registry.load_shared(root) == {}
    assert not (root / "backups").exists()

    assert cli.main(["share", "kitchen", "alice", "bob", "--apply"]) == 0
    target = root / "shared/kitchen/kitchen.db"
    assert target.exists() and not (a / "kitchen.db").exists()
    assert not (a / "kitchen.db-wal").exists()
    assert (b / "kitchen.db.pre-share").exists() and not (b / "kitchen.db").exists()
    assert registry.load_shared(root) == {"kitchen": ["alice", "bob"]}
    backups = list((root / "backups").glob("share-kitchen-*.tar.gz"))
    assert len(backups) == 1
    with tarfile.open(backups[0]) as tar:
        names = tar.getnames()
    assert "instances/alice/data/kitchen.db" in names and "instances/bob/data/kitchen.db" in names
    st = KitchenStore(target)
    assert [i.text for i in st.shopping()] == ["Milch"]
    st.close()
    assert [i.name for i in registry.load(root)] == ["alice", "bob", "carol"]


def test_share_home_copies_credentials(tmp_path, fake_lc):
    root = tmp_path / "root"
    for n in ("alice", "bob"):
        assert cli.main(["new", n, "--no-service"]) == 0
    for n, key in (("alice", "a"), ("bob", "b")):
        f = root / f"instances/{n}/data/hue/credentials.json"
        f.parent.mkdir(parents=True)
        f.write_text(f'{{"username": "{key}"}}')
    assert cli.main(["share", "home", "alice", "bob", "--apply"]) == 0
    assert (root / "shared/home/hue/credentials.json").read_text() == '{"username": "a"}'
    assert (root / "instances/alice/data/hue/credentials.json").exists()  # copied, not moved
    assert (root / "instances/bob/data/hue/credentials.json.pre-share").exists()
    assert list((root / "backups").glob("share-home-*.tar.gz"))


def test_share_requires_stopped_or_restart(tmp_path, fake_lc, capsys):
    root = tmp_path / "root"
    for n in ("alice", "bob"):
        assert cli.main(["new", n]) == 0  # service installed -> loaded in the fake launchctl
    _kitchen_db(root / "instances/alice/data/kitchen.db", "Milch")
    capsys.readouterr()
    assert cli.main(["share", "kitchen", "alice", "bob", "--apply"]) == 1
    assert "--restart" in capsys.readouterr().out
    assert (root / "instances/alice/data/kitchen.db").exists()
    assert cli.main(["share", "kitchen", "alice", "nobody"]) == 2
    fake_lc.calls.clear()
    assert cli.main(["share", "kitchen", "alice", "bob", "--apply", "--restart"]) == 0
    assert (root / "shared/kitchen/kitchen.db").exists()
    verbs = [c[0] for c in fake_lc.calls if c[0] in ("bootout", "bootstrap")]
    assert verbs.count("bootout") == 2 and verbs.count("bootstrap") == 2


# --- ideas share point -----------------------------------------------------------------------------


def test_guard_allows_shared_ideas_for_members_only(tmp_path, monkeypatch):
    from personal_claude_assistant.core.guard import check_tool_input

    root = tmp_path / "root"
    registry.save([Instance("alice", 8787), Instance("bob", 8788)], root, shared={"ideas": ["alice"]})
    homes = {n: make_instance(root, n) for n in ("alice", "bob")}
    target = root / "shared/ideas/ideas.md"
    target.parent.mkdir(parents=True)
    target.write_text("# Ideas\n")
    for h in homes.values():
        (h / "workspace/plans").mkdir(parents=True)
        (h / "workspace/plans/ideas.md").symlink_to("../../../../shared/ideas/ideas.md")
    (root / "shared/ideas/other.md").write_text("x")
    sa, sb = (_settings_for(homes[n], monkeypatch) for n in ("alice", "bob"))
    assert sa.agent.extra_paths == [root.resolve() / "shared/ideas/ideas.md"]
    assert sb.agent.extra_paths == []
    ws_a, ws_b = sa.agent.workspace, sb.agent.workspace
    for tool, key in (("Read", "file_path"), ("Edit", "file_path"), ("Write", "file_path")):
        assert check_tool_input(tool, {key: "plans/ideas.md"}, ws_a, sa.agent.extra_paths) is None
        assert check_tool_input(tool, {key: str(target)}, ws_a, sa.agent.extra_paths) is None
        assert check_tool_input(tool, {key: "plans/ideas.md"}, ws_b, sb.agent.extra_paths)  # non-member
    other = str(root / "shared/ideas/other.md")
    assert check_tool_input("Read", {"file_path": other}, ws_a, sa.agent.extra_paths)
    assert check_tool_input("Grep", {"path": str(target.parent)}, ws_a, sa.agent.extra_paths)
    assert check_tool_input("Read", {"file_path": "/etc/passwd"}, ws_a, sa.agent.extra_paths)


def test_share_ideas_moves_merges_and_links(tmp_path, fake_lc, capsys):
    root = tmp_path / "root"
    for n in ("alice", "bob", "carol"):
        assert cli.main(["new", n, "--no-service"]) == 0
    ws = {n: root / f"instances/{n}/workspace" for n in ("alice", "bob", "carol")}
    (ws["alice"] / "plans").mkdir(parents=True)
    (ws["alice"] / "plans/ideas.md").write_text("# Ideas\n\n- 2026-01-01 — a (Alice, x)\n")
    (ws["bob"] / "plans").mkdir(parents=True)
    bob = "# Ideas\n\n- 2026-01-01 — a (Alice, x)\n- 2026-01-02 — b (Bob, y)\n"
    (ws["bob"] / "plans/ideas.md").write_text(bob)
    if (ws["carol"] / "plans").exists():
        shutil.rmtree(ws["carol"] / "plans")
    capsys.readouterr()
    assert cli.main(["share", "ideas", "alice", "bob", "carol"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert not (ws["alice"] / "plans/ideas.md").is_symlink() and registry.load_shared(root) == {}

    assert cli.main(["share", "ideas", "alice", "bob", "carol", "--apply"]) == 0
    target = root / "shared/ideas/ideas.md"
    assert target.read_text() == "# Ideas\n\n- 2026-01-01 — a (Alice, x)\n- 2026-01-02 — b (Bob, y)\n"
    for n in ("alice", "bob", "carol"):
        link = ws[n] / "plans/ideas.md"
        assert link.is_symlink() and not Path(os.readlink(link)).is_absolute()
        assert link.resolve() == target.resolve()
    assert (ws["bob"] / "plans/ideas.md.pre-share").exists()
    assert registry.load_shared(root) == {"ideas": ["alice", "bob", "carol"]}
    backups = list((root / "backups").glob("share-ideas-*.tar.gz"))
    assert len(backups) == 1
    with tarfile.open(backups[0]) as tar:
        names = tar.getnames()
    assert "instances/alice/workspace/plans/ideas.md" in names
    assert "instances/bob/workspace/plans/ideas.md" in names
    # running again changes nothing
    assert cli.main(["share", "ideas", "alice", "bob", "carol", "--apply"]) == 0
    assert target.read_text().count("(Bob, y)") == 1


def test_share_ideas_refuses_before_moving_when_symlinks_are_not_allowed(
    tmp_path, fake_lc, capsys, monkeypatch
):
    from personal_claude_assistant.instances import share

    root = tmp_path / "root"
    for n in ("alice", "bob"):
        assert cli.main(["new", n, "--no-service"]) == 0
        plans = root / f"instances/{n}/workspace/plans"
        plans.mkdir(parents=True, exist_ok=True)
        (plans / "ideas.md").write_text(f"# Ideas\n\n- {n}\n")
    assert share.can_symlink(root) and not list(root.glob(".linkcheck-*"))

    def no_links(self, target, target_is_directory=False):  # Windows without Developer Mode
        raise OSError(1314, "A required privilege is not held by the client")

    monkeypatch.setattr(Path, "symlink_to", no_links)
    assert not share.can_symlink(root)
    capsys.readouterr()
    assert cli.main(["share", "ideas", "alice", "bob", "--apply"]) == 1
    assert "cannot create symbolic links" in capsys.readouterr().out
    for n in ("alice", "bob"):
        assert (root / f"instances/{n}/workspace/plans/ideas.md").read_text() == f"# Ideas\n\n- {n}\n"
    assert not (root / "shared/ideas/ideas.md").exists() and not (root / "backups").exists()
    assert registry.load_shared(root) == {}
    assert cli.main(["share", "kitchen", "alice", "--apply"]) == 0  # no links needed: unaffected


def test_share_contracts_dry_run_then_apply(tmp_path, fake_lc, capsys):
    from datetime import datetime

    from personal_claude_assistant.contracts.store import Contract, ContractStore

    root = tmp_path / "root"
    for n in ("alice", "bob"):
        assert cli.main(["new", n, "--no-service"]) == 0
    for n, name in (("alice", "Gym"), ("bob", "Power")):
        st = ContractStore(root / "instances" / n / "data" / "contracts.db")
        st.insert(Contract(0, name, "X", start="2025-01-01"), datetime(2026, 1, 1))
        st.close()
    capsys.readouterr()
    assert cli.main(["share", "contracts", "alice", "bob"]) == 0
    out = capsys.readouterr().out
    assert "new in shared: 2" in out and "dry run" in out and "Gym" not in out
    target = root / "shared/contracts/contracts.db"
    assert not target.exists() and registry.load_shared(root) == {}
    assert cli.main(["share", "contracts", "alice", "bob", "--apply"]) == 0
    assert registry.load_shared(root) == {"contracts": ["alice", "bob"]}
    st = ContractStore(target)
    assert sorted(c.name for c in st.all()) == ["Gym", "Power"]
    st.close()
    assert (root / "instances/alice/data/contracts.db").exists()  # originals stay


def test_share_apply_with_an_older_pre_share_copy_in_the_way(tmp_path, fake_lc, monkeypatch):
    root = tmp_path / "root"
    for n in ("alice", "bob"):
        assert cli.main(["new", n, "--no-service"]) == 0
    a, b = root / "instances/alice/data", root / "instances/bob/data"
    _kitchen_db(a / "kitchen.db", "Milch")
    _kitchen_db(b / "kitchen.db", "Eier")
    (b / "kitchen.db.pre-share").write_bytes(b"left by an earlier share")

    def windows_rename(self, target):  # Windows refuses to rename onto an existing file
        if Path(target).exists():
            raise FileExistsError(183, "Cannot create a file when that file already exists", str(target))
        return os.rename(self, target)

    monkeypatch.setattr(Path, "rename", windows_rename)
    assert cli.main(["share", "kitchen", "alice", "bob", "--apply"]) == 0
    assert not (b / "kitchen.db").exists()
    assert (b / "kitchen.db.pre-share").read_bytes().startswith(b"SQLite format 3")
    assert registry.load_shared(root) == {"kitchen": ["alice", "bob"]}


IDEAS_HDR = "# Ideas inbox\n\n"


def _idea_line(ts, text, by):
    return f"- {ts} — {text} (tags: general; from: chat; by: {by})"


def test_share_ideas_folds_inbox_files(tmp_path, fake_lc, capsys):
    from datetime import datetime

    from personal_claude_assistant.ideas.store import IdeasStore as _IdeasStore

    root = tmp_path / "root"
    for n in ("alex", "sam"):
        assert cli.main(["new", n, "--no-service"]) == 0
    ws = {n: root / f"instances/{n}/workspace" for n in ("alex", "sam")}
    (ws["alex"] / "plans").mkdir(parents=True, exist_ok=True)
    (ws["alex"] / "plans/ideas.md").write_text("# Ideas\n\n- 2026-01-01 — old\n")
    (ws["alex"] / "ideas.md").write_text(IDEAS_HDR + _idea_line("2026-12-02 10:00", "a1", "Alex") + "\n")
    (ws["sam"] / "ideas.md").write_text(IDEAS_HDR + _idea_line("2026-12-01 10:00", "s1", "Sam") + "\n")
    capsys.readouterr()
    assert cli.main(["share", "ideas", "alex", "sam"]) == 0
    out = capsys.readouterr().out
    assert "dry run" in out and "merge" in out and (ws["alex"] / "ideas.md").exists()
    assert registry.load_shared(root) == {}
    assert cli.main(["share", "ideas", "alex", "sam", "--apply"]) == 0
    target = root / "shared/ideas/ideas.md"
    body = target.read_text()
    assert body.index("s1") < body.index("a1") and "\n- 2026-01-01 — old\n" in body
    for n in ("alex", "sam"):
        assert not (ws[n] / "ideas.md").exists()
        assert list(ws[n].glob("ideas.md.pre-share-*"))
    store = _IdeasStore(ws["sam"], clock=lambda: datetime(2026, 12, 11, 14, 3), by="Sam")
    assert store.path == target.resolve() and store.count() == 2  # the plain old line is kept but is no entry
    assert cli.main(["share", "ideas", "alex", "sam", "--apply"]) == 0
    assert target.read_text() == body
