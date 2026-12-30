#!/usr/bin/env python3
"""Publish the built companion app on a server: every instance there offers it (docs/updating.md).

  scripts/publish_app.py <ssh-host> --dry-run     # checks everything, changes nothing
  scripts/publish_app.py <ssh-host>

Run it after `./gradlew :app:assembleDebug`. The host also comes from JARVIS_UPDATE_HOST; --root names the
Jarvis folder on the server (default: its JARVIS_ROOT, else ~/Jarvis).

It reads version and signing certificate from the APK itself. It refuses a lower versionCode or another
certificate than the app on the server has (Android would refuse that update). The file is sent under a
temporary name, its hash is checked on the server, then it is renamed; the last step replaces the small
`output-metadata.json` that names the file: a phone gets the old app or the new one, never half of one.

"What's new" comes from CHANGELOG.md (--notes / --notes-de replace it). The app is offered once the server
runs the app's own version; --min-server <version> names an older one when that is enough.
Stdlib only. Exit codes: 0 published or nothing to do, 1 refused, 2 usage, 4 connection or transfer failed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
APK = REPO / "android/app/build/outputs/apk/debug/app-debug.apk"
PACKAGE = "io.github.jarvis.companion"
NOTES_MAX = 400
SSH = ["ssh", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]

# $1: the Jarvis folder ("": the server's default). Prints the app folder, then the metadata there, if any.
LOOK = r"""
root="${1:-${JARVIS_ROOT:-$HOME/Jarvis}}"
case "$root" in "~") root="$HOME" ;; "~/"*) root="$HOME/${root#"~/"}" ;; esac
[ -d "$root" ] || { echo "no Jarvis folder $root on the server (--root)" >&2; exit 3; }
printf '%s\n' "$root/shared/app"
[ ! -f "$root/shared/app/output-metadata.json" ] || cat "$root/shared/app/output-metadata.json"
"""
# $1 folder, $2 file name, $3 sha256, $4 metadata, $5 file name of the app before; the APK on stdin.
# The app before stays, for a phone that is downloading it right now.
SEND = r"""
set -eu
umask 022
mkdir -p "$1"
cd "$1"
tmp=".incoming.$$"
trap 'rm -f "$tmp" "$tmp.json"' EXIT
trap 'exit 1' HUP INT TERM
cat >"$tmp"
sum="$(if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi <"$tmp")"
[ "${sum%% *}" = "$3" ] || { echo "the file arrived damaged; the server is unchanged" >&2; exit 4; }
printf '%s\n' "$4" >"$tmp.json"
mv -f "$tmp" "$2"
mv -f "$tmp.json" output-metadata.json
for f in jarvis-*.apk; do
  case "$f" in "$2"|"$5") ;; *) rm -f "$f" ;; esac
done
"""


class Refused(Exception):
    """Nothing was changed; the message says why."""


class Failed(Exception):
    """Connection or transfer failed; the server still offers what it did."""


# ---- the APK -----------------------------------------------------------------------------------


def _build_tools(env: dict[str, str]) -> Path:
    """The newest build-tools folder of the Android SDK (aapt2, apksigner)."""
    roots = [env.get("ANDROID_HOME"), env.get("ANDROID_SDK_ROOT")]
    props = REPO / "android" / "local.properties"
    if props.is_file() and (m := re.search(r"^sdk\.dir=(.+)$", props.read_text("utf-8"), re.M)):
        roots.append(m[1].strip().replace("\\:", ":"))
    roots += ["~/Library/Android/sdk", "~/Android/Sdk"]
    for root in roots:
        if root:
            found = [d for d in Path(root).expanduser().glob("build-tools/*") if (d / "apksigner").exists()]
            if found:
                return max(found, key=lambda d: [int(n) for n in re.findall(r"\d+", d.name)])
    raise Refused("no Android build-tools found (set ANDROID_HOME): cannot check version and certificate")


def _tool(cmd: list[str], env: dict[str, str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"{Path(cmd[0]).name} did not run: {e}") from e
    if r.returncode != 0:
        why = (r.stderr or r.stdout).strip().splitlines()
        raise Refused(f"{Path(cmd[0]).name}: {why[0] if why else 'failed'}")
    return r.stdout


def read_apk(apk: Path, env: dict[str, str]) -> dict[str, Any]:
    """``{version, code, cert, sha256}`` from the APK itself."""
    if not apk.is_file():
        raise Refused(f"no APK at {apk} (build it: cd android && ./gradlew :app:assembleDebug)")
    tools = _build_tools(env)
    jbr = Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
    if not env.get("JAVA_HOME") and jbr.is_dir():
        env = {**env, "JAVA_HOME": str(jbr)}  # apksigner needs Java
    badging = _tool([str(tools / "aapt2"), "dump", "badging", str(apk)], env)
    m = re.search(r"^package: name='([^']*)' versionCode='(\d+)' versionName='([^']*)'", badging, re.M)
    if m is None or m[1] != PACKAGE:
        raise Refused(f"{apk.name} is not the companion app")
    certs = re.findall(
        r"^Signer .*certificate SHA-256 digest: ([0-9a-f]{64})\s*$",
        _tool([str(tools / "apksigner"), "verify", "--print-certs", str(apk)], env),
        re.M,
    )
    if len(set(certs)) != 1:
        raise Refused(f"expected one signing certificate, found {len(set(certs))}")
    with apk.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    return {"version": m[3], "code": int(m[2]), "cert": certs[0], "sha256": sha}


def changelog_notes(text: str, version: str) -> str:
    """The release's title and the names of its first changes: ``Title. One, Two, Three.``"""
    m = re.search(rf"^## {re.escape(version)}\b([^\n]*)\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if m is None:
        return ""
    title = m[1].partition("—")[2].strip().rstrip(".")
    points = [re.sub(r"\s*\([^)]*\)$", "", p.strip()) for p in re.findall(r"^- \*\*(.+?)\*\*", m[2], re.M)]
    parts = [title, ", ".join(p for p in points[:3] if p != title)]
    return " ".join(f"{p}." for p in parts if p)[:NOTES_MAX]


# ---- the server --------------------------------------------------------------------------------


def ssh(host: str, script: str, args: Sequence[str], stdin: Path | None = None) -> str:
    """Run a shell script on the server; ``stdin`` is sent to it. Its output."""
    remote = " ".join(["sh", "-c", shlex.quote(script), "publish", *map(shlex.quote, args)])
    try:
        with (stdin or Path(os.devnull)).open("rb") as f:
            r = subprocess.run(
                [*SSH, host, remote], stdin=f, capture_output=True, encoding="utf-8", errors="replace"
            )
    except OSError as e:
        raise Failed(f"ssh did not run: {e}") from e
    if r.returncode != 0:
        why = r.stderr.strip().splitlines()
        text = why[-1] if why else f"ssh ended with {r.returncode}"
        raise Refused(text) if r.returncode == 3 else Failed(text)
    return r.stdout


def current(meta_text: str, folder: str) -> dict[str, Any] | None:
    """What the server has now; None: nothing yet."""
    if not meta_text.strip():
        return None
    try:
        meta = json.loads(meta_text)
        el, pub = meta["elements"][0], meta["published"]
        return {
            "version": str(el["versionName"]),
            "code": int(el["versionCode"]),
            "file": str(el["outputFile"]),
            "cert": str(pub["cert_sha256"]),
            "sha256": str(pub["sha256"]),
            "notes": pub.get("notes"),
            "min_server": pub.get("min_server"),
        }
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise Refused(
            f"version or certificate of the app there is unreadable; remove output-metadata.json in {folder}"
        ) from e


def check(new: dict[str, Any], old: dict[str, Any] | None) -> None:
    if old is None:
        return
    if new["cert"] != old["cert"]:
        raise Refused("signed with another certificate than the app on the server: phones would refuse it")
    if new["code"] < old["code"]:
        raise Refused(f"the server has the newer app {old['version']} (code {old['code']} > {new['code']})")


def metadata(app: dict[str, Any], notes: dict[str, str], min_server: str, name: str) -> dict[str, Any]:
    return {
        "elements": [{"versionCode": app["code"], "versionName": app["version"], "outputFile": name}],
        "published": {
            "sha256": app["sha256"],
            "cert_sha256": app["cert"],
            "min_server": min_server,
            "notes": notes,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        },
    }


def publish(a: argparse.Namespace) -> None:
    apk = a.apk or APK
    app = read_apk(apk, dict(os.environ))
    if a.apk is None and app["version"] != (want := (REPO / "VERSION").read_text("utf-8").strip()):
        raise Refused(f"the APK is {app['version']}, VERSION says {want}: build it first")
    changelog = REPO / "CHANGELOG.md"
    auto = changelog_notes(changelog.read_text("utf-8"), app["version"]) if changelog.is_file() else ""
    notes = {"en": a.notes or auto, "de": a.notes_de}
    notes = {k: " ".join(v.split())[:NOTES_MAX] for k, v in notes.items() if v.strip()}
    min_server = a.min_server or app["version"]

    folder, _, meta_text = ssh(a.host, LOOK, [a.root]).partition("\n")
    old = current(meta_text, folder)
    check(app, old)
    name = f"jarvis-{app['code']}-{app['sha256'][:12]}.apk"
    now = f"{old['version']} ({old['code']})" if old else "nothing"
    line = f"app {now} -> {app['version']} ({app['code']}), {apk.stat().st_size / 1e6:.0f} MB, {folder}"
    same = old and (old["sha256"], old["notes"], old["min_server"]) == (app["sha256"], notes, min_server)
    if same:
        print(f"nothing to do: app {app['version']} ({app['code']}) is already published")
        return
    if a.dry_run:
        print(f"dry run, nothing changed: {line}")
    else:
        meta = json.dumps(metadata(app, notes, min_server, name), ensure_ascii=False)
        ssh(a.host, SEND, [folder, name, app["sha256"], meta, old["file"] if old else ""], stdin=apk)
        print(f"published: {line}")
    print(f"offered to every phone within 5 minutes, once the server runs {min_server} or newer")
    print(f"what's new: {notes.get('en') or '(none)'}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Publish the companion app on a server (docs/updating.md)")
    p.add_argument("host", nargs="?", default=os.environ.get("JARVIS_UPDATE_HOST", ""), help="ssh host")
    p.add_argument(
        "--root", default="", help="Jarvis folder on the server (default: JARVIS_ROOT or ~/Jarvis)"
    )
    p.add_argument("--apk", type=Path, help="another APK than the Gradle debug build")
    p.add_argument(
        "--notes", default="", help="what's new, one or two sentences (default: from CHANGELOG.md)"
    )
    p.add_argument("--notes-de", default="", help="the same in German")
    p.add_argument("--min-server", default="", help="oldest server version for this app (default: the app's)")
    p.add_argument("--dry-run", action="store_true", help="check everything, change nothing")
    a = p.parse_args(argv)
    if not a.host or a.host.startswith("-"):
        print("which server? name the ssh host or set JARVIS_UPDATE_HOST", file=sys.stderr)
        return 2
    if a.min_server and not re.fullmatch(r"\d+\.\d+(\.\d+)?", a.min_server):
        print("--min-server needs a version like 0.8.15", file=sys.stderr)
        return 2
    try:
        publish(a)
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    except Failed as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
