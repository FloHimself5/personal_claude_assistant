# Moving instances to another machine

`jarvis-instances migrate pack | unpack | pack-root | unpack-root | rollback` (code: `instances/transfer.py`).
Example: Mac -> Linux box / Raspberry Pi. The tool never starts an instance and never deletes anything: a folder it
replaces is moved to `<name>.pre-migrate-<timestamp>` (`shared.pre-migrate-<timestamp>` for the shared folder).

What goes where:

| Archive | Command | Contains |
| --- | --- | --- |
| one per instance | `pack <name>` / `unpack <file> --as <name>` | the instance folder, SQLite files via `VACUUM INTO`, symlinks (as manifest entries), the instance's registry entry; secrets only with age |
| one for the root | `pack-root` / `unpack-root <file>` | `<root>/shared/` (without `locks/`), the top-level `admin:` and `shared:` of `instances.yaml`, every instance's registry entry |

Every archive has a manifest with a sha256 per file; `unpack` / `unpack-root` verify it, are a dry run unless `--apply`,
work in a staging folder and swap last.

## Runbook (in order)

1. **Rehearse** while the source runs: `pack` each instance and `pack-root` into scratch archives, copy them over,
   run every `unpack` / `unpack-root` WITHOUT `--apply`. The dry run lists the target, free space, every path rewrite,
   every symlink, registry changes, the features unavailable on this OS and the HINT lines (below). Nothing changes.
2. **Stop the source**: `jarvis-instances stop all`. Keep it stopped from now on: two live servers for one set of phones
   is the failure to avoid. (A pack of a running instance is consistent too, but later writes are lost.)
3. **Pack both** (all instances, then the root):
   `jarvis-instances migrate pack <name> --out <name>.tar.gz` per instance, and
   `jarvis-instances migrate pack-root --out root.tar.gz`. Secrets: see step 7.
4. **Copy** the archives to the target (scp, rsync, USB). Install the same version of the repo there
   (`uv sync`), and set `JARVIS_ROOT` or pass `--root` if the root is not `~/Jarvis`.
5. **Unpack, root first** (the instances' symlinks point into `shared/`):
   `jarvis-instances migrate unpack-root root.tar.gz --apply`, then per instance
   `jarvis-instances migrate unpack <name>.tar.gz --as <name> --apply`.
   - Symlinks: the manifest records each link (`path`, original `target`). A link is recreated when its target resolves
     under the target root (the instance, `shared/`, ...); an absolute target inside the old instance folder is
     rewritten like the config paths; anything else is printed as a `WARNING` with the exact `ln -s` command. The tool
     never follows a link out of the instance while packing.
   - Registry: `unpack-root` merges `admin:` and `shared:` into the existing `instances.yaml`. Existing instance entries
     are kept (a port clash gets the next free port). If `admin:` or a `shared:` feature differs from what is already
     registered here, the dry run lists the difference and `--apply` refuses until you pass `--force-registry` (the
     archive's value then wins). `unpack` registers its instance too (an existing entry is kept; a port clash patches
     the restored `config.yaml`).
   - An existing `shared/` folder is moved to `shared.pre-migrate-<time>`; `shared/locks/` is recreated empty.
6. **Path rewrites**. Absolute paths into the old instance folder are rewritten in `config.yaml`, `agents.yaml` and every
   `data/*.yaml` (e.g. `data/agents_dynamic.yaml`). Paths OUTSIDE the instance folder (an agent's project folder, a repo
   path) are only flagged, unless you map them: `--rewrite-home OLD=NEW` (repeatable) on `unpack`, for example
   `--rewrite-home /old/user/home=/new/user/home`. It applies to absolute paths in `config.yaml`, `agents.yaml` and
   `data/agents_dynamic.yaml` (and to absolute link targets) and every rewrite is shown in the dry run. `data/*_state.json`
   caches are never touched; the dry run flags those that still mention an old path.
7. **Secrets** are not in the archives by default. To move them: `pack <name> --include-secrets --age-recipient <age
   public key> --out <name>.tar.gz.age` (needs the `age` binary; refused for a plain archive name). On the target:
   `unpack <name>.tar.gz.age --as <name> --age-identity <key file> --apply`. Included: `.env` and `data/secrets.json`
   (file backend). Items in the macOS Keychain cannot be listed or moved: enter them again on the target. Values are
   never printed. Root archives hold no secrets.
8. **Read the HINT lines** of each unpack (never failures, they name what the tool cannot carry):
   - agents with `mcp_servers:`: register those servers with Claude Code on the target (`claude mcp add ...`, run inside
     each agent's project folder). Wrapper scripts, Node and Keychain items are not moved.
   - config values that read the macOS Keychain (`password_keychain`);
   - agent `path:` folders that do not exist on the target;
   - `dashboard.public_url` (probably still the source machine's name) and `backup.offsite` paths that do not exist;
   - one ready-to-paste `tailscale serve --bg --https=<port> http://127.0.0.1:<port>` line per registered instance.
9. **Services**: `jarvis-instances start <name>` writes the launchd/systemd unit and starts it (the tool itself
   installs nothing). Check `jarvis-instances list` and each instance's doctor.
10. **Tailscale**: the target needs its own tailnet node. Run the `tailscale serve` lines from step 8 and set
    `dashboard.public_url` in each `config.yaml` to the new name. If the target should take over the old name, remove or
    rename the old node first (a name is unique in the tailnet).
11. **Phones (Android app)**: the app stores the server address and the device token in app preferences (`TokenStore`:
    `baseUrl` + a Keystore-encrypted token, one pairing per phone). The server keeps only a hash of the token and the
    paired-devices table is restored by `unpack`, so existing tokens stay valid; only the address changes. In the app
    open Connections, card "Jarvis server", **Change server**, and enter the new address. The app checks `GET /healthz`
    and an authenticated `GET /status` there; only if both succeed it saves the address, keeps the token, reconnects and
    sends queued items. On 401/403 it offers the QR pairing flow; on a network failure the old address stays. Install an
    app version with this action on every phone BEFORE the cutover.

## Rollback

- Instance: `jarvis-instances migrate rollback <name>` puts the newest `<name>.pre-migrate-*` folder back (the migrated
  copy is kept as `<name>.rolled-back-<timestamp>`). The shared folder: move `shared.pre-migrate-*` back by hand.
- The whole move: stop the target and restart the source; it was never changed. Keep the source copy for a week.

## Notes

- **Platform differences**: macOS-only features are listed as inactive by the dry run and the doctor; the Claude CLI
  login and `age`/`piper` etc. have to be installed on the target.
- **Offsite backups**: `disk_path` and the age recipient/identity files are machine-local; check them.
