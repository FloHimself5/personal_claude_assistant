# Migrating to a new host: lessons learned

Companion to `docs/migration.md` (the command reference and runbook). This page is the short checklist of what
`jarvis-instances migrate pack | unpack | pack-root | unpack-root | rollback` does NOT carry, plus the traps found
when a backend moved from a laptop to a Linux home server. `<deck-host>` stands for the new machine.

## What migrate carries

Instance folders (SQLite via `VACUUM INTO`, symlinks as manifest entries), the shared folder and the `admin:` /
`shared:` registry settings (`pack-root` / `unpack-root`), path rewrites inside the instance (`--rewrite-home
OLD=NEW` for paths outside it), registry entries, and secrets only when packed with `--include-secrets` and age.
Always run `unpack` as a dry run first and read the HINT lines.

## What it does NOT carry (check each one)

- [ ] **Per-project MCP servers.** They live in the Claude CLI's per-user config, not in the instance. On the new
      host run `claude mcp add ...` inside each agent's project folder, then `claude mcp list` to confirm.
- [ ] **Wrapper scripts** an MCP entry or agent points to: copy them, fix their paths, `chmod +x`.
- [ ] **OS keychain secrets** (macOS Keychain items cannot be listed or moved). Re-enter them on the new host in the
      secrets backend, or put them in a `0600` file (`chmod 600`). Never paste values into logs or chat.
- [ ] **Node runtime** for MCP servers started through `npx`: install Node and make sure the service's `PATH`
      contains it (a systemd user unit does not read your shell profile).
- [ ] **Tailnet sharing is per machine.** The new host is its own node: join it, run the `tailscale serve` lines
      from the HINTs, re-share the node with the people who used the old one, update `dashboard.public_url`.
- [ ] **Hue bridge discovery** needs a fixed host: give the bridge a DHCP reservation or set its address in the
      config; discovery from another subnet fails.
- [ ] **OwnTracks and phone app addresses** are set by hand on each phone (OwnTracks endpoint URL; the Jarvis app
      via Connections > Jarvis server > Change server). One phone at a time.
- [ ] **Machine-local files**: offsite backup paths, age identity files, the Claude CLI login, `piper`/`age`.
- [ ] **Restart services after new asset files.** If you copy models, sounds or web assets after the first start,
      run `jarvis-instances restart <name>` so they are picked up.

## Gotchas

- **Two concurrent `npx` runs corrupt the npx cache** (half-extracted packages, `ENOTEMPTY` errors). Start MCP
  servers one at a time on the first run; if it broke, delete `~/.npm/_npx` and run once, serially.
- **`~` in `ssh <deck-host> ~/x` expands on your local machine**, not on the remote. Quote it
  (`ssh <deck-host> '~/x'`) or use `$HOME` inside single quotes.
- **Never `pkill -f <pattern>` when the pattern also appears in your own ssh command line**: the remote shell
  running your command matches itself and kills your session. Use a pid file, `systemctl --user stop`, or
  `pgrep -f` with a bracket trick (`[p]attern`).
- Two live servers for one set of phones is the failure to avoid: stop the source before unpacking for real.
- An existing `shared/` on the target is moved aside, not merged; check the dry run.

## Rollback

1. Target misbehaves, source untouched: stop the target (`jarvis-instances stop all`), start the source again. The
   source was never changed; keep it for a week.
2. One instance on the target is wrong: `jarvis-instances migrate rollback <name>` restores the newest
   `<name>.pre-migrate-*` folder (the migrated copy is kept as `<name>.rolled-back-<timestamp>`).
3. Shared folder: stop the instances, then move `shared.pre-migrate-<timestamp>` back by hand.
4. Phones: switch the server address back (Change server) and re-point OwnTracks.
5. Remove the new node's `tailscale serve` entries if the old name must come back.

## Verify after the move

`jarvis-instances list`, each instance's doctor, `claude mcp list` in the project folders, one chat message, one
tool call per MCP server, one reminder, and the app's "server not reachable" banner gone.
