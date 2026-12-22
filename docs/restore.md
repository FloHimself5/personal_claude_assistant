# Restore from a backup

`<root>` is the Jarvis folder (default `~/Jarvis`), `<name>` the instance, `<day>` a dated backup folder.
Backups are in `<root>/backups/<name>/<day>/` (or `backup.dir`), one folder per night.

| In the backup | Goes back to |
|---|---|
| `data/` | the instance's `data/` (databases, small state files, vault blobs) |
| `workspace/` | the instance's `workspace/` (memory, files) |
| `config/` | the instance folder: `config.yaml`, `agents.yaml`, `admin.overrides.yaml` |
| `shared/` | `<root>/shared/` (only when instances share features) |
| `BACKUP.json` | nowhere: it lists what was left out (`skipped`), masked (`masked`) and symlinks (`links`) |

## Steps

1. Pick the newest good day: `/backup` shows the last success and the last restore test. For an off-machine copy,
   decrypt and unpack it first, the files are then under `backup/`:
   `age -d -i <key file> -o b.tar.gz backup-<day>.tar.gz.age && mkdir out && tar -xzf b.tar.gz -C out`.
2. On a new machine install the project (`docs/setup.md`) and create the instance
   with its service: `uv run jarvis-instances new <name>`.
3. Stop the instance: `uv run jarvis-instances stop <name>`. Never restore under a running service.
4. Keep what is there now: `mv <root>/instances/<name> <root>/instances/<name>.before-restore`, then
   `mkdir -m 700 <root>/instances/<name>`.
5. Copy back:
   ```
   B=<root>/backups/<name>/<day>
   I=<root>/instances/<name>
   cp -R "$B/data" "$B/workspace" "$I/"
   cp "$B"/config/* "$I/"
   ```
   To get back a single database, copy only that file and delete old `-wal` / `-shm` files with the same name next
   to it in the target: they belong to the old database.
6. Shared data, only if it was lost too: stop **all** instances, then copy `$B/shared/` to `<root>/shared/`.
7. Put back by hand what the backup leaves out (next section). Search the config for `<redacted>`.
8. Start and check: `uv run jarvis-instances start <name>`, then `/doctor`, `/backup now`, one chat message, and
   ask for something Jarvis should remember.

## Not in the backup: restore by hand

The local backup is not encrypted, so it holds no secrets. Keep these in a password manager:

- `.env` (bot token, API keys, app passwords) and `data/secrets.json` or the OS keychain entries
- login tokens (`*token*`, `*credentials*`, `*.key`, `*.pem`): sign in again under Connections
- values shown as `<redacted>` in `config.yaml`, `agents.yaml` or a JSON/YAML file of the workspace
- the `age` identity for the off-machine copy: without it that copy cannot be opened
- the Claude CLI login

Also left out:

- caches, virtual environments, `node_modules`, build output, git worktrees, and the `.git` folder of a repository
  that has a remote (clone it again; push local commits, they are not saved). A repository without a remote is
  saved with its history.
- workspace files above `workspace_max_file_mb`, or beyond `workspace_max_total_mb` in total (small files go first).
- symlinks: see `links` in `BACKUP.json` and create them again.
- `instances.yaml` in `<root>` (roles, sharing), and documents and pictures in `data/` such as those of
  `data/library/`: only databases, small JSON/YAML files and vault blobs of `data/` are saved. Copy these
  yourself if you need them, or use `jarvis-instances migrate pack` (`docs/migration.md`).

## When backups fail

The admin gets an alert the next day between 08:00 and 21:00 and again every 3 days, and "Needs you" keeps an entry
(also for the other instances on the machine) until a backup works. Send `/backup now` after fixing the cause.
