"""``jarvis-instances``: create, list, start/stop/restart and archive Jarvis instances (docs/instances.md)."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ..todos.wall import forget as forget_wall
from ..util.db import read_only_uri
from . import household
from .control import audit_cli, set_role
from .home import instance_dir, jarvis_root, valid_name
from .launchd import REPO
from .registry import (
    HOUSEHOLD,
    ROLES,
    Instance,
    find,
    load,
    load_people,
    load_shared,
    next_free_port,
    role_of,
    save,
    upsert,
)
from .service import make_service
from .shared import FEATURES

ACTIVE = ("queued", "running", "waiting")  # delegation.store.ACTIVE (not imported: keeps this light)


SERVICE_KW: dict = {}
"""Extra service arguments (tests: a fake ``launchctl`` and ``agents_dir``, or ``platform``)."""


def service(inst: Instance, root: Path):
    """launchd job (macOS) or systemd user unit (Linux) of an instance; see ``service.make_service``."""
    return make_service(name=inst.name, home=instance_dir(inst.name, root), **SERVICE_KW)


def active_jobs(home: Path) -> int:
    """Sub-agent jobs still queued/running/waiting in the instance's state.db (0 without one)."""
    db = home / "data" / "state.db"
    if not db.exists():
        return 0
    try:
        with sqlite3.connect(read_only_uri(db), uri=True, timeout=5) as con:
            q = f"SELECT COUNT(*) FROM jobs WHERE status IN ({', '.join('?' * len(ACTIVE))})"
            return int(con.execute(q, ACTIVE).fetchone()[0])
    except sqlite3.Error:
        return 0


def healthy(port: int, timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as r:
            return r.status == 200
    except OSError:
        return False


def patch_config(text: str, port: int) -> str:
    """config.example.yaml -> this instance: dashboard port, per-instance Finder link."""
    text = re.sub(r"(?m)^(dashboard:\n(?:[ \t]+.*\n|[ \t]*\n)*?[ \t]+port:[ \t]*)\d+", rf"\g<1>{port}", text)
    return re.sub(
        r'(?m)^([ \t]+)#[ \t]*finder_link:[ \t]*"~/Jarvis Library"',
        r'\1finder_link: "~/Jarvis Library ({instance})"',
        text,
    )


def create_folder(home: Path, port: int, repo: Path = REPO) -> list[str]:
    """Instance folder from the repo's *.example templates; returns what was created.

    The folder is for its owner only (0700): notes, receipts, health data and databases below it are written
    with the default mode, so the folder is what keeps other accounts on the machine out."""
    home.mkdir(parents=True)
    home.chmod(0o700)  # not mkdir(mode=): the umask cuts that one; no effect on Windows
    made = []
    templates = {
        "config.yaml": "config.example.yaml",
        "agents.yaml": "agents.example.yaml",
        ".env": ".env.example",
    }
    for dst, src in templates.items():
        if (repo / src).is_file():
            text = (repo / src).read_text(encoding="utf-8")
            if dst == "config.yaml":
                text = patch_config(text, port)
            (home / dst).write_text(text, encoding="utf-8")
            made.append(dst)
    if (home / ".env").exists():
        os.chmod(home / ".env", 0o600)
    if (repo / "workspace.example").is_dir():
        shutil.copytree(repo / "workspace.example", home / "workspace", symlinks=True)
        made.append("workspace/")
    else:
        (home / "workspace").mkdir()
    (home / "data").mkdir()
    made.append("data/")
    return made


def pairing_hint(home: Path) -> str:
    return (
        "Pair the phone app: set app.enabled: true and dashboard.public_url in "
        f"{home / 'config.yaml'}, start it, then run:\n"
        f"  JARVIS_HOME={home} uv run app-pair      # prints a one-time QR code"
    )


def _targets(arg: str, root: Path) -> list[Instance]:
    items = load(root)
    if arg == "all":
        return [i for i in items if i.enabled]
    inst = next((i for i in items if i.name == arg), None)
    if inst is None:
        raise SystemExit(f"unknown instance {arg!r} (see: jarvis-instances list)")
    return [inst]


def cmd_new(args, root: Path) -> int:
    name = args.name
    if not valid_name(name):
        print(f"invalid name {name!r}: lowercase letters, digits, - and _", file=sys.stderr)
        return 2
    if find(name, root) is not None or instance_dir(name, root).exists():
        print(f"instance {name} already exists", file=sys.stderr)
        return 1
    items = load(root)
    port = args.port or next_free_port(items)
    if any(i.port == port for i in items):
        print(f"port {port} is used by another instance", file=sys.stderr)
        return 1
    home = instance_dir(name, root)
    if args.like and not args.household:
        print("--like goes with --household", file=sys.stderr)
        return 2
    if args.like and (find(args.like, root) is None or not instance_dir(args.like, root).is_dir()):
        print(f"unknown instance {args.like!r} (see: jarvis-instances list)", file=sys.stderr)
        return 1
    if args.household:
        made = household.create(home, port, instance_dir(args.like, root) if args.like else None)
    else:
        made = create_folder(home, port)
    inst = Instance(name=name, port=port, color=args.color or "", role=HOUSEHOLD if args.household else "")
    upsert(inst, root)
    joined = household.join_existing(name, root) if args.household else []
    audit_cli(root, "instance.new", name, f"created, port {port}" + (", household" if args.household else ""))
    print(f"created {home} ({', '.join(made)}); port {port}")
    if not args.no_service:
        svc = service(inst, root)
        if err := svc.install():
            print(f"service not installed: {err}", file=sys.stderr)
        else:
            print(f"{svc.kind} {svc.label} installed; log {svc.log}")
            if svc.note:
                print(svc.note)
    if args.household:
        print("\n".join(_household_hints(name, home, joined, root)))
        return 0
    print(f"Fill in {home / '.env'} and {home / 'config.yaml'}, then: jarvis-instances restart {name}")
    print(pairing_hint(home))
    return 0


def _household_hints(name: str, home: Path, joined: list[str], root: Path) -> list[str]:
    """What is left to do for a new household instance (docs/kiosk.md "The household's own Jarvis")."""
    people = " ".join(i.name for i in load_people(root))
    out = [f"shares joined: {', '.join(joined) or 'none'}"]
    for point, what in (("kitchen", "shopping list"), ("home", "lights")):
        if point not in joined:
            out.append(
                f"no shared {point} yet, so no {what}: "
                f"jarvis-instances share {point} {people} {name} --apply --restart"
            )
    if household.listens(home):
        out.append(
            "both would listen for the wake word: set kiosk.wake_word.enabled: false on the other instance"
        )
    return [
        *out,
        f"check {home / 'config.yaml'} (place, stop, plugs), then: jarvis-instances restart {name}",
        f"to-dos of everybody on the display: jarvis-instances share wall {people} {name} --apply",
        f"find a phone from the display: jarvis-instances share ring {people} {name} --apply",
        f"pair the display: JARVIS_HOME={home} uv run assistant kiosk create <name>",
    ]


def cmd_list(args, root: Path) -> int:
    items = load(root)
    if not items:
        print(f"no instances in {root / 'instances.yaml'}")
        return 0
    print(f"{'NAME':<12} {'PORT':<6} {'ROLE':<9} {'ON':<4} {'SERVICE':<16} HEALTH")
    for i in items:
        st = service(i, root).status()
        state = f"{st.get('state', '?')} {st.get('pid', '')}".strip() if st else "not loaded"
        health = "ok" if st and healthy(i.port) else "-"
        on = "yes" if i.enabled else "no"
        print(f"{i.name:<12} {i.port:<6} {role_of(i.name, root):<9} {on:<4} {state:<16} {health}")
    return 0


def wait_idle(home: Path, timeout: float, sleep: Callable[[float], None] = time.sleep) -> bool:
    deadline = time.monotonic() + timeout
    while (n := active_jobs(home)) > 0:
        if time.monotonic() >= deadline:
            return False
        print(f"  waiting for {n} sub-agent job(s) in {home.name} …")
        sleep(5)
    return True


def cmd_start_stop(args, root: Path) -> int:
    rc = 0
    for inst in _targets(args.name, root):
        svc = service(inst, root)
        if args.cmd == "stop":
            svc.stop()
            print(f"{inst.name}: stopped")
            audit_cli(root, "instance.stop", inst.name, "stopped")
            continue
        if args.cmd == "restart" and not args.force:
            if not wait_idle(instance_dir(inst.name, root), args.timeout):
                print(f"{inst.name}: jobs still running after {args.timeout:.0f}s; not restarted (--force)")
                rc = 1
                continue
        if not svc.installed():
            err = svc.install()
        elif args.cmd == "restart" and svc.loaded():
            err = svc.restart()
        else:
            err = svc.start()
        print(f"{inst.name}: {err or args.cmd + 'ed'}")
        audit_cli(root, f"instance.{args.cmd}", inst.name, err or f"{args.cmd}ed")
        rc = rc or (1 if err else 0)
    return rc


def cmd_remove(args, root: Path) -> int:
    inst = find(args.name, root)
    if inst is None:
        print(f"unknown instance {args.name!r}", file=sys.stderr)
        return 1
    service(inst, root).uninstall()
    home = instance_dir(inst.name, root)
    if home.exists():
        dest = root / "archive" / f"{inst.name}-{time.strftime('%Y%m%d-%H%M%S')}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(home), str(dest))
        print(f"{inst.name}: service removed, folder archived to {dest} (nothing deleted)")
    left = [i for i in load(root) if i.name != inst.name]
    if inst.household:  # nobody's data hangs on its memberships
        shared = {p: [n for n in names if n != inst.name] for p, names in load_shared(root).items()}
        save(left, root, shared=shared)
    else:
        save(left, root)
    forget_wall(inst.name, root)
    audit_cli(root, "instance.remove", inst.name, "service removed, folder archived")
    return 0


def cmd_role(args, root: Path) -> int:
    """Set an instance's role. One admin: making one admin turns a previous admin into a user."""
    try:
        lines = set_role(args.name, args.role, root)
    except LookupError:
        print(f"unknown instance {args.name!r} (see: jarvis-instances list)", file=sys.stderr)
        return 1
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print("\n".join(lines))
    audit_cli(root, "instance.role", args.name, "; ".join(lines), {"role": args.role})
    print(f"Restart to apply: jarvis-instances restart {args.name}")
    return 0


def cmd_app_release(args, root: Path) -> int:
    """Copy the newest app build into an instance's release store (its phone is offered that copy)."""
    from .appupdate import release_to

    try:
        print(release_to(args.name, root, actor="cli"))  # audited inside
    except LookupError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def cmd_share(args, root: Path) -> int:
    from .share import run as share_run

    def svc(name: str):
        inst = find(name, root) or Instance(name=name, port=0)
        return service(inst, root)

    rc = share_run(args.feature, args.names, root, do_apply=args.apply, restart=args.restart, service=svc)
    if args.apply:
        detail = {"feature": args.feature, "members": list(args.names)}
        audit_cli(root, "instance.share", ",".join(args.names), f"exit {rc}", detail)
    return rc


def cmd_migrate(args: argparse.Namespace, root: Path) -> int:
    """pack / unpack / rollback between machines (docs/migration.md)."""
    from . import transfer

    try:
        if args.action == "pack":
            home = instance_dir(args.name, root)
            sec = args.include_secrets
            suffix = transfer.AGE_SUFFIX if sec else transfer.SUFFIX
            out = args.out or Path(f"{args.name}-{time.strftime('%Y%m%d-%H%M%S')}{suffix}")
            inst = find(args.name, root)
            reg = (
                {
                    "port": inst.port,
                    "color": inst.color,
                    "enabled": inst.enabled,
                    "person": inst.person,
                    "role": inst.role,
                }
                if inst
                else None
            )
            m = transfer.pack(home, out, include_secrets=sec, age_recipient=args.age_recipient, registry=reg)
            kind = "age-encrypted, with secrets" if sec else "no secrets"
            print(f"packed {len(m['files'])} files -> {out} ({kind})")
            if m["absolute_paths"]:
                print(
                    f"{len(m['absolute_paths'])} absolute path(s) in the config; unpack rewrites/flags them"
                )
            return 0
        if args.action == "pack-root":
            out = args.out or Path(f"root-{time.strftime('%Y%m%d-%H%M%S')}{transfer.SUFFIX}")
            m = transfer.pack_root(root, out)
            print(f"packed {len(m['files'])} shared files + registry ({len(m['links'])} links) -> {out}")
            return 0
        if args.action == "rollback":
            print(transfer.rollback(args.name, root))
            return 0
        if args.action == "unpack-root":
            rep = transfer.unpack_root(
                args.archive,
                root,
                apply=args.apply,
                force_registry=args.force_registry,
                rewrite_home=args.rewrite_home,
            )
        else:
            rep = transfer.unpack(
                args.archive,
                args.name_as,
                root,
                apply=args.apply,
                identity=args.age_identity,
                doctor=transfer.default_doctor if args.apply else None,
                rewrite_home=args.rewrite_home,
            )
    except (transfer.TransferError, ValueError, OSError) as e:
        print(f"migrate: {e}")
        return 1
    print("\n".join(rep.lines))
    for p in rep.problems:
        print(f"PROBLEM: {p}")
    if not rep.ok:
        return 1
    if not args.apply:
        print("dry run: nothing changed. Add --apply to restore.")
    return 0


def cmd_update(args: argparse.Namespace, root: Path) -> int:
    from .update.cli import run as update_run

    return update_run(args, root)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="jarvis-instances", description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, help="default: $JARVIS_ROOT or ~/Jarvis")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="create an instance folder + service (launchd/systemd)")
    p.add_argument("name")
    p.add_argument("--color", default="", help="#rrggbb accent for the app")
    p.add_argument("--port", type=int, default=0, help="default: next free from 8787")
    p.add_argument(
        "--household", action="store_true", help="for the shared display, without a person (docs/kiosk.md)"
    )
    p.add_argument(
        "--like", metavar="NAME", default="", help="--household: copy the home's equipment from this instance"
    )
    p.add_argument("--no-service", action="store_true", help="don't install the service")
    sub.add_parser("list", help="instances with service state and health")
    for c in ("start", "stop", "restart"):
        p = sub.add_parser(c, help=f"{c} one instance or all enabled ones")
        p.add_argument("name", help="instance name or 'all'")
        if c == "restart":
            p.add_argument("--timeout", type=float, default=600, help="max seconds to wait for jobs")
            p.add_argument("--force", action="store_true", help="don't wait for running jobs")
    from .update.cli import add_arguments

    add_arguments(sub.add_parser("update", help="update the code, check every instance, undo on failure"))
    p = sub.add_parser("role", help="set an instance's role (admin gets system notices; docs/instances.md)")
    p.add_argument("name")
    p.add_argument("role", choices=ROLES)
    p = sub.add_parser(
        "app-release", help="release the newest app build to an instance's phone (update channels)"
    )
    p.add_argument("name")
    p.add_argument("--latest", action="store_true", help="the newest build (the default; kept for clarity)")
    p = sub.add_parser("remove", help="stop, unload and archive an instance (never deletes)")
    p.add_argument("name")
    p = sub.add_parser("share", help="share a feature between instances (dry run by default)")
    p.add_argument("feature", choices=FEATURES)
    p.add_argument("names", nargs="+", help="member instances; the first one's data becomes the shared data")
    p.add_argument("--apply", action="store_true", help="do it (default: show the plan)")
    p.add_argument("--restart", action="store_true", help="stop running members, migrate, start them again")
    p = sub.add_parser("migrate", help="move an instance to another machine: pack / unpack / rollback")
    ms = p.add_subparsers(dest="action", required=True)
    q = ms.add_parser("pack", help="one archive of an instance (no secrets unless --include-secrets)")
    q.add_argument("name")
    q.add_argument("--out", type=Path, help="archive file (default: ./<name>-<time>.tar.gz[.age])")
    q.add_argument("--include-secrets", action="store_true", help="add .env + secrets file; needs age")
    q.add_argument(
        "--age-recipient", default="", help="age public key to encrypt to (with --include-secrets)"
    )
    q = ms.add_parser("unpack", help="dry run by default; --apply restores (never starts the instance)")
    q.add_argument("archive", type=Path)
    q.add_argument("--as", dest="name_as", required=True, help="instance name on this machine")
    q.add_argument("--apply", action="store_true", help="do it (default: show the plan)")
    q.add_argument("--age-identity", type=Path, help="age identity file for an encrypted archive")
    q.add_argument(
        "--rewrite-home",
        action="append",
        metavar="OLD=NEW",
        help="also rewrite this absolute prefix outside the instance folder (repeatable)",
    )
    q = ms.add_parser("pack-root", help="archive <root>/shared/ (no locks) + admin/shared/instances settings")
    q.add_argument("--out", type=Path, help="archive file (default: ./root-<time>.tar.gz)")
    q = ms.add_parser("unpack-root", help="restore shared/ and merge the registry (dry run by default)")
    q.add_argument("archive", type=Path)
    q.add_argument("--apply", action="store_true", help="do it (default: show the plan)")
    q.add_argument(
        "--force-registry", action="store_true", help="on a clash the archive's admin:/shared: wins"
    )
    q.add_argument("--rewrite-home", action="append", metavar="OLD=NEW", help="rewrite absolute link targets")
    q = ms.add_parser("rollback", help="put the newest <name>.pre-migrate-* folder back")
    q.add_argument("name")
    return ap


def main(argv: list[str] | None = None) -> int:
    from ..util.console import tolerant_stdout

    tolerant_stdout()  # status lines carry check marks; a Windows file or pipe cannot encode them
    args = build_parser().parse_args(argv)
    root = (args.root or jarvis_root()).expanduser().resolve()
    handlers = {
        "new": cmd_new,
        "list": cmd_list,
        "remove": cmd_remove,
        "share": cmd_share,
        "migrate": cmd_migrate,
        "role": cmd_role,
        "update": cmd_update,
        "app-release": cmd_app_release,
    }
    handler = handlers.get(args.cmd, cmd_start_stop)
    return handler(args, root)


def run() -> None:
    sys.exit(main())


if __name__ == "__main__":
    run()
