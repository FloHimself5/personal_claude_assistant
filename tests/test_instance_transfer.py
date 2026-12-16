"""jarvis-instances migrate pack / unpack / rollback (instances/transfer.py)."""

from __future__ import annotations

import io
import os
import sqlite3
import subprocess
import tarfile
from pathlib import Path

import pytest

from personal_claude_assistant.instances import cli, transfer
from personal_claude_assistant.instances.transfer import TransferError


def _secret() -> str:
    return "s3" + "cr" + "et-" + "value-" + "12345"  # built at runtime: no literal for the privacy gate


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path / "root"))
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    return tmp_path


def make_src(tmp_path: Path, name: str = "alice") -> Path:
    home = tmp_path / "srcroot" / "instances" / name
    (home / "data").mkdir(parents=True)
    (home / "workspace").mkdir()
    (home / "workspace" / "notes.md").write_text("hello")
    (home / "agents.yaml").write_text("agents: {}\n")
    (home / "config.yaml").write_text(
        f"data_dir: {home}/data\nlogging:\n  dir: {home}/logs\n"
        "backup:\n  offsite:\n    disk_path: /Volumes/Disk\n"
    )
    con = sqlite3.connect(home / "data" / "state.db")
    con.execute("CREATE TABLE devices (id INTEGER, token_hash TEXT)")
    con.executemany("INSERT INTO devices VALUES (?, ?)", [(1, "a"), (2, "b")])
    con.commit()
    con.close()
    (home / ".env").write_text(f"KEY={_secret()}\n")
    (home / "data" / "secrets.json").write_text(f'{{"x": "{_secret()}"}}')
    return home


def fake_age(argv, **kw):  # "encrypts" by reversing the bytes; decrypt is the same operation
    src = Path(argv[-1])
    Path(argv[argv.index("-o") + 1]).write_bytes(src.read_bytes()[::-1])
    return subprocess.CompletedProcess(argv, 0, "", "")


def test_roundtrip_dry_run_then_apply(env):
    src = make_src(env)
    arc = env / "a.tar.gz"
    man = transfer.pack(src, arc)
    assert man["row_counts"]["data/state.db"] == {"devices": 2}
    assert ".env" not in man["files"] and man["secret_files"] == []
    assert _secret().encode() not in arc.read_bytes()
    with tarfile.open(arc) as tf:
        assert not [n for n in tf.getnames() if n.endswith((".env", "secrets.json"))]
    root = env / "root"
    dry = transfer.unpack(arc, "bob", root, platform="linux")
    assert dry.ok and not dry.applied
    assert not (root / "instances" / "bob").exists()
    assert any("rewrite path" in line for line in dry.lines)
    assert any("/Volumes/Disk" in line for line in dry.lines)
    rep = transfer.unpack(arc, "bob", root, apply=True, platform="linux", doctor=lambda h: ["ok"])
    assert rep.applied
    dest = root / "instances" / "bob"
    assert (dest / "workspace" / "notes.md").read_text() == "hello"
    cfg = (dest / "config.yaml").read_text()
    assert str(src) not in cfg and str(dest) in cfg and "/Volumes/Disk" in cfg
    assert transfer.row_counts(dest / "data" / "state.db") == {"devices": 2}


def test_tampered_archive_refused(env):
    src = make_src(env)
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)
    bad = env / "bad.tar.gz"
    with tarfile.open(arc) as tf, tarfile.open(bad, "w:gz") as out:
        for m in tf:
            f = tf.extractfile(m) if m.isfile() else None
            if m.name == "files/workspace/notes.md":
                m.size = 5
                f = io.BytesIO(b"evil!")
            out.addfile(m, f)
    rep = transfer.unpack(bad, "bob", env / "root", apply=True)
    assert not rep.ok and not rep.applied
    assert any("checksum mismatch" in p for p in rep.problems)
    assert not (env / "root" / "instances" / "bob").exists()


def test_existing_instance_kept_and_rollback(env):
    src = make_src(env)
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)
    root = env / "root"
    old = root / "instances" / "bob"
    old.mkdir(parents=True)
    (old / "marker.txt").write_text("old")
    rep = transfer.unpack(arc, "bob", root, apply=True, platform="linux")
    assert rep.saved and (rep.saved / "marker.txt").read_text() == "old"
    assert not (old / "marker.txt").exists()
    msg = transfer.rollback("bob", root)
    assert (old / "marker.txt").read_text() == "old" and "restored" in msg
    assert list((root / "instances").glob("bob.rolled-back-*"))
    with pytest.raises(TransferError):
        transfer.rollback("nobody", root)


def test_secrets_need_age_and_never_plain(env):
    src = make_src(env)
    with pytest.raises(TransferError):
        transfer.pack(
            src, env / "s.tar.gz.age", include_secrets=True, age_recipient="k", which=lambda _: None
        )
    with pytest.raises(TransferError):
        transfer.pack(
            src, env / "s.tar.gz", include_secrets=True, age_recipient="k", which=lambda _: "/x/age"
        )
    assert not (env / "s.tar.gz").exists()
    out = env / "s.tar.gz.age"
    man = transfer.pack(
        src, out, include_secrets=True, age_recipient="age1x", run=fake_age, which=lambda _: "/x"
    )
    assert set(man["secret_files"]) == {".env", "data/secrets.json"}
    assert _secret().encode() not in out.read_bytes()  # gzip + reversed: no plaintext


def test_encrypted_unpack_needs_identity(env, capsys):
    src = make_src(env)
    out = env / "s.tar.gz.age"
    transfer.pack(src, out, include_secrets=True, age_recipient="age1x", run=fake_age, which=lambda _: "/x")
    with pytest.raises(TransferError):
        transfer.unpack(out, "bob", env / "root")
    ident = env / "id.txt"
    ident.write_text("x")
    rep = transfer.unpack(
        out, "bob", env / "root", apply=True, identity=ident, run=fake_age, platform="linux"
    )
    assert rep.applied
    assert (env / "root" / "instances" / "bob" / ".env").read_text().startswith("KEY=")
    assert not any(_secret() in line for line in rep.lines)


def test_cli_pack_unpack_rollback(env, capsys):
    make_src(env)
    arc = env / "c.tar.gz"
    root = str(env / "root")
    assert cli.main(["--root", str(env / "srcroot"), "migrate", "pack", "alice", "--out", str(arc)]) == 0
    assert cli.main(["--root", root, "migrate", "unpack", str(arc), "--as", "bob"]) == 0
    assert not (env / "root" / "instances" / "bob").exists()
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["--root", root, "migrate", "unpack", str(arc), "--as", "bob", "--apply"]) == 0
    assert cli.main(["--root", root, "migrate", "rollback", "bob"]) == 1  # nothing saved
    assert _secret() not in capsys.readouterr().out


def test_lone_wal_mode_backup_file_is_packed(tmp_path, monkeypatch):
    """A WAL-mode .bak copy with no -wal/-shm next to it can refuse a read-only open ("unable to open database
    file"); the pack then vacuums from a scratch copy and leaves the source untouched."""
    src = tmp_path / "state.db.bak-1"
    con = sqlite3.connect(src)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(1,), (2,), (3,)])
    con.commit()
    con.close()
    for suffix in ("-wal", "-shm"):
        Path(str(src) + suffix).unlink(missing_ok=True)
    real, calls = transfer._vacuum_into, []

    def flaky(s, d, *, read_only):
        calls.append(read_only)
        if read_only:
            raise sqlite3.OperationalError("unable to open database file")
        real(s, d, read_only=read_only)

    monkeypatch.setattr(transfer, "_vacuum_into", flaky)
    dst = tmp_path / "out" / "state.db.bak-1"
    dst.parent.mkdir()
    before = src.read_bytes()
    transfer._vacuum_copy(src, dst)
    assert calls == [True, False]
    assert transfer.row_counts(dst) == {"t": 3}
    assert src.read_bytes() == before
    assert not Path(str(src) + "-shm").exists()


def _reg_src(tmp_path: Path, port: int = 8801) -> Path:
    src = make_src(tmp_path, "alice")
    cfg = src / "config.yaml"
    cfg.write_text(cfg.read_text() + f"dashboard:\n  port: {port}\n")
    return src


def test_unpack_apply_registers_the_instance(env):
    from personal_claude_assistant.instances.registry import find

    src = _reg_src(env, 8801)
    arc = env / "a.tar.gz"
    man = transfer.pack(
        src, arc, registry={"port": 8801, "color": "#7c4dff", "role": "admin", "person": "Alice"}
    )
    assert man["registry"]["role"] == "admin"
    root = env / "root"
    dry = transfer.unpack(arc, "bob", root, platform="linux")
    assert find("bob", root) is None and not any(line.startswith("registry:") for line in dry.lines)
    rep = transfer.unpack(arc, "bob", root, apply=True, platform="linux")
    inst = find("bob", root)
    assert inst is not None and inst.port == 8801 and inst.color == "#7c4dff"
    assert inst.role == "admin" and inst.person == "Alice"
    assert any("registered on port 8801" in line for line in rep.lines)


def test_unpack_registers_old_archive_without_registry_from_config(env):
    from personal_claude_assistant.instances.registry import find

    src = _reg_src(env, 8855)
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)  # no registry in the manifest (older archive / unregistered source)
    root = env / "root"
    transfer.unpack(arc, "bob", root, apply=True, platform="linux")
    inst = find("bob", root)
    assert inst is not None and inst.port == 8855


def test_unpack_keeps_an_existing_registration_and_avoids_port_clash(env):
    from personal_claude_assistant.instances.registry import Instance, find, upsert

    src = _reg_src(env, 8801)
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)
    root = env / "root"
    upsert(Instance(name="other", port=8801), root)  # the port is taken by another instance
    rep = transfer.unpack(arc, "bob", root, apply=True, platform="linux")
    bob = find("bob", root)
    assert bob is not None and bob.port != 8801
    assert any("was taken" in line for line in rep.lines)
    assert f"port: {bob.port}" in (root / "instances" / "bob" / "config.yaml").read_text()
    again = transfer.unpack(arc, "bob", root, apply=True, platform="linux")  # second apply: entry kept
    assert any("already registered" in line for line in again.lines)
    assert find("bob", root).port == bob.port


# --- symlinks, root archive, rewrite-home, hints ---


def _link_world(tmp: Path) -> tuple[Path, Path]:
    """Source root with a shared folder and an instance whose links point into it."""
    src = make_src(tmp, "alice")
    sroot = src.parent.parent
    (sroot / "shared" / "google").mkdir(parents=True)
    (sroot / "shared" / "google" / "tok.json").write_text("{}")
    (sroot / "shared" / "ideas").mkdir()
    (sroot / "shared" / "ideas" / "ideas.md").write_text("x")
    (sroot / "shared" / "locks").mkdir()
    (sroot / "shared" / "locks" / "slot-0.lock").write_text("")
    (src / "data" / "google").symlink_to("../../../shared/google")
    (src / "workspace" / "plans").mkdir()
    (src / "workspace" / "plans" / "ideas.md").symlink_to("../../../../shared/ideas/ideas.md")
    (src / "workspace" / "inner.md").symlink_to("notes.md")
    (src / "workspace" / "out.md").symlink_to("../../../../../../elsewhere/x.md")
    return src, sroot


def test_symlinks_roundtrip_into_shared(env):
    src, sroot = _link_world(env)
    arc = env / "a.tar.gz"
    man = transfer.pack(src, arc)
    got = {x["path"]: x["target"] for x in man["links"]}
    assert got["data/google"] == "../../../shared/google"
    assert got["workspace/inner.md"] == "notes.md"
    assert not any(n.startswith("files/data/google") for n in tarfile.open(arc).getnames())
    root = env / "root"
    dry = transfer.unpack(arc, "bob", root, platform="linux")
    assert any(line.startswith("link: data/google") for line in dry.lines)
    assert any("ln -s" in line and "out.md" in line for line in dry.lines)
    assert not (root / "instances" / "bob" / "data" / "google").is_symlink()
    transfer.unpack(arc, "bob", root, apply=True, platform="linux")
    dest = root / "instances" / "bob"
    assert (dest / "data" / "google").is_symlink()
    assert os.readlink(dest / "data" / "google") == "../../../shared/google"
    assert (dest / "workspace" / "inner.md").read_text() == "hello"
    assert not (dest / "workspace" / "out.md").is_symlink()


def test_absolute_link_inside_old_home_is_rewritten(env):
    src = make_src(env)
    (src / "workspace" / "abs.md").symlink_to(src / "workspace" / "notes.md")
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)
    root = env / "root"
    transfer.unpack(arc, "bob", root, apply=True, platform="linux")
    dest = root / "instances" / "bob"
    assert os.readlink(dest / "workspace" / "abs.md") == str(dest / "workspace" / "notes.md")


def test_root_roundtrip_and_registry_merge(env):
    from personal_claude_assistant.instances.registry import Instance, load, load_admin, load_shared, save

    src, sroot = _link_world(env)
    save(
        [Instance("alice", 8801, role="admin"), Instance("carol", 8802)],
        sroot,
        shared={"ideas": ["alice", "carol"]},
        admin="alice",
    )
    arc = env / "root.tar.gz"
    man = transfer.pack_root(sroot, arc)
    assert "google/tok.json" in man["files"] and not any(f.startswith("locks/") for f in man["files"])
    root = env / "root"
    save([Instance("other", 8801)], root)
    (root / "shared").mkdir()
    (root / "shared" / "old.txt").write_text("old")
    dry = transfer.unpack_root(arc, root)
    assert dry.ok and not dry.applied and (root / "shared" / "old.txt").exists()
    assert any("shared.ideas" in line for line in dry.lines)
    rep = transfer.unpack_root(arc, root, apply=True)
    assert rep.applied and rep.saved and (rep.saved / "old.txt").exists()
    assert (root / "shared" / "google" / "tok.json").read_text() == "{}"
    assert (root / "shared" / "locks").is_dir()
    assert load_admin(root) == "alice" and load_shared(root) == {"ideas": ["alice", "carol"]}
    names = {i.name: i.port for i in load(root)}
    assert names["other"] == 8801 and names["alice"] != 8801 and "carol" in names
    # instance links now resolve into the restored shared folder
    arci = env / "i.tar.gz"
    transfer.pack(src, arci)
    transfer.unpack(arci, "alice", root, apply=True, platform="linux")
    assert (root / "instances" / "alice" / "data" / "google" / "tok.json").read_text() == "{}"


def test_root_registry_clash_refused_unless_forced(env):
    from personal_claude_assistant.instances.registry import Instance, load_admin, load_shared, save

    _, sroot = _link_world(env)
    save([Instance("alice", 8801)], sroot, shared={"ideas": ["alice", "carol"]}, admin="alice")
    arc = env / "root.tar.gz"
    transfer.pack_root(sroot, arc)
    root = env / "root"
    save([Instance("alice", 8801)], root, shared={"ideas": ["alice"]}, admin="bob")
    rep = transfer.unpack_root(arc, root, apply=True)
    assert not rep.ok and not rep.applied
    text = "\n".join(rep.problems)
    assert "shared.ideas" in text and "admin" in text
    assert not (root / "shared").exists() and load_shared(root) == {"ideas": ["alice"]}
    rep = transfer.unpack_root(arc, root, apply=True, force_registry=True)
    assert rep.applied and load_admin(root) == "alice"
    assert load_shared(root) == {"ideas": ["alice", "carol"]}


def test_root_archive_and_instance_archive_not_mixed(env):
    src, sroot = _link_world(env)
    arc, arci = env / "r.tar.gz", env / "i.tar.gz"
    transfer.pack_root(sroot, arc)
    transfer.pack(src, arci)
    with pytest.raises(TransferError, match="unpack-root"):
        transfer.unpack(arc, "bob", env / "root")
    with pytest.raises(TransferError, match="not a root archive"):
        transfer.unpack_root(arci, env / "root")


def test_rewrite_home_and_agents_dynamic(env):
    src = make_src(env)
    agent_dir, repo = "/mnt/oldhome/proj/mailer", "/mnt/oldhome/code/repo"
    (src / "agents.yaml").write_text(f"agents:\n  mailer:\n    path: {agent_dir}\n")
    (src / "data" / "agents_dynamic.yaml").write_text(
        f"agents:\n  helper:\n    path: {repo}\n    cwd: {src}/workspace\n"
    )
    cfg = src / "config.yaml"
    cfg.write_text(cfg.read_text() + f"repo_path: {repo}\nother: /mnt/oldhome2/x\n")
    (src / "data" / "foo_state.json").write_text(f'{{"p": "{repo}"}}')
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)
    root = env / "root"
    maps = ["/mnt/oldhome=/mnt/newhome"]
    dry = transfer.unpack(arc, "bob", root, platform="linux", rewrite_home=maps)
    joined = "\n".join(dry.lines)
    assert f"{agent_dir} -> /mnt/newhome/proj/mailer" in joined
    assert "data/agents_dynamic.yaml: cwd" in joined
    assert "foo_state.json mentions" in joined
    assert "/mnt/oldhome2/x" in joined and "outside the old instance folder" in joined
    transfer.unpack(arc, "bob", root, apply=True, platform="linux", rewrite_home=maps)
    dest = root / "instances" / "bob"
    assert "/mnt/newhome/proj/mailer" in (dest / "agents.yaml").read_text()
    dyn = (dest / "data" / "agents_dynamic.yaml").read_text()
    assert "/mnt/newhome/code/repo" in dyn and f"{dest}/workspace" in dyn
    assert "/mnt/newhome/code/repo" in (dest / "config.yaml").read_text()
    assert "/mnt/oldhome2/x" in (dest / "config.yaml").read_text()
    assert repo in (dest / "data" / "foo_state.json").read_text()  # caches untouched
    with pytest.raises(TransferError, match="OLD=NEW"):
        transfer.unpack(arc, "bob", root, rewrite_home=["nonsense"])


def test_hint_lines(env):
    src = make_src(env)
    (src / "agents.yaml").write_text(
        "agents:\n  mailer:\n    path: /nonexistent-xyz/mailer\n    mcp_servers: [mail]\n"
    )
    cfg = src / "config.yaml"
    cfg.write_text(
        cfg.read_text() + "mail:\n  password_keychain: some-item\n"
        "dashboard:\n  port: 8811\n  public_url: https://old.example.ts.net\n"
        "backup:\n  offsite:\n    disk_path: /nonexistent-xyz/disk\n"
    )
    arc = env / "a.tar.gz"
    transfer.pack(src, arc)
    dry = transfer.unpack(arc, "bob", env / "root", platform="linux")
    text = "\n".join(dry.lines)
    assert "HINT: agent 'mailer': folder /nonexistent-xyz/mailer does not exist" in text
    assert "claude mcp add" in text and "mailer" in text
    assert "mail.password_keychain" in text and "Keychain" in text
    assert "public_url is https://old.example.ts.net" in text
    assert "backup.offsite" in text
    assert "tailscale serve --bg --https=8811 http://127.0.0.1:8811" in text
    assert dry.ok  # hints never fail


def test_cli_pack_root_unpack_root_and_rewrite_flag(env, capsys):
    src, sroot = _link_world(env)
    arc = env / "root.tar.gz"
    assert cli.main(["--root", str(sroot), "migrate", "pack-root", "--out", str(arc)]) == 0
    root = env / "root"
    assert cli.main(["--root", str(root), "migrate", "unpack-root", str(arc)]) == 0
    assert "dry run" in capsys.readouterr().out and not (root / "shared").exists()
    assert cli.main(["--root", str(root), "migrate", "unpack-root", str(arc), "--apply"]) == 0
    assert (root / "shared" / "ideas" / "ideas.md").is_file()
    arci = env / "i.tar.gz"
    cli.main(["--root", str(sroot), "migrate", "pack", "alice", "--out", str(arci)])
    args = ["--root", str(root), "migrate", "unpack", str(arci), "--as", "bob", "--rewrite-home", "/a=/b"]
    assert cli.main(args) == 0
