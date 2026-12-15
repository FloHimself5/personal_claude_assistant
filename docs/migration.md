# Moving an instance to another machine

`jarvis-instances migrate pack | unpack | rollback` (code: `instances/transfer.py`). Example: Mac -> Steam Deck / Linux.
The tool never starts an instance and never deletes the old one.

## Steps

1. **Rehearse** while the source runs: `jarvis-instances migrate pack <name> --out x.tar.gz`, copy it over,
   `jarvis-instances migrate unpack x.tar.gz --as <name>` (dry run: target, free space, path rewrites, features that
   are unavailable here, secrets present). Nothing changes without `--apply`.
2. **Final pack**: stop the source instance first (`jarvis-instances stop <name>`), then pack again. SQLite files are
   copied with `VACUUM INTO`, so a pack of a running instance is consistent too, but anything written afterwards is
   lost. Keep the source stopped from then on: two live servers for one set of phones is the failure to avoid.
3. **Secrets** are not in the archive by default. To move them: `pack --include-secrets --age-recipient <age public key>
   --out x.tar.gz.age` (needs the `age` binary; refused otherwise, and refused for a plain archive). On the target:
   `unpack x.tar.gz.age --as <name> --age-identity <key file> --apply`. Included: `.env` and `data/secrets.json`
   (file backend). Items in the macOS Keychain cannot be listed: copy them with `python -m
   personal_claude_assistant.util.secrets` (migration helper) or enter them again on the target. Values are never printed.
4. **Apply**: `unpack ... --apply` verifies sha256 of every file, restores in a staging folder, rewrites absolute
   paths that point into the old instance folder (data, log, workspace dirs), runs `PRAGMA integrity_check`, compares
   row counts with the manifest, swaps, then runs the doctor's platform check. An existing `<name>` is moved to
   `<name>.pre-migrate-<timestamp>`. Other absolute paths (for example `backup.offsite.disk_path`) are only flagged:
   fix them by hand. Then read the doctor line and start the instance yourself.
5. **Rollback** on the target: `jarvis-instances migrate rollback <name>` puts the newest `.pre-migrate-*` folder back
   (the migrated copy is kept as `<name>.rolled-back-<timestamp>`). Rollback of the whole move: stop the target and
   restart the source; it was never changed. Keep the source copy untouched for a week.

## Outside the tool

- **Tailscale name**: the target needs its own tailnet node and `tailscale serve` for the dashboard/app API; set
  `dashboard.public_url` in `config.yaml` to the new name. If the target should take over the old name, remove/rename
  the old node first (a name is unique in the tailnet).
- **Phones (Android app)**: the app stores the server address and the device token in app preferences
  (`TokenStore`: `baseUrl` + a Keystore-encrypted token, one pairing per phone). The server keeps only a hash of
  the token, and the paired-devices table is restored by `unpack`, so existing tokens stay valid; only the address
  changes. In the app open Connections, card "Jarvis server", **Change server** (Server wechseln), and enter the new
  address (host, host:port or full URL). The app checks `GET /healthz` and an authenticated `GET /status` on the new
  address with the existing token; only if both succeed it saves the address, keeps the token, reconnects the live
  stream and sends queued items to the new server (cache and outbox are kept). On 401/403 it offers the QR pairing
  flow (`app-pair`); on a network failure the old address stays. Install an app version with this action on every
  phone BEFORE the cutover. Only one server should be live for the phones at a time.
- **Services**: `unpack --apply` registers the instance in this machine's `instances.yaml` (port, color, person and role
  from the manifest; for older archives the port comes from `dashboard.port`; an existing entry is kept, a port clash gets
  the next free port and the restored `config.yaml` is patched). It does not install or start the service: run
  `jarvis-instances start <name>`, which writes the launchd/systemd unit and starts it.
- **Platform differences**: macOS-only features are listed as inactive by the dry run and the doctor; Claude CLI login
  and `age`/`piper` etc. have to be installed on the target.
- **Offsite backups**: `disk_path` and the age recipient/identity files are machine-local; check them.
