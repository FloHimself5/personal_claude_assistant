# Restore from a backup

`<root>` is the Jarvis folder (default `~/Jarvis`), `<name>` the instance, `<day>` a dated backup folder.
Backups are in `<root>/backups/<name>/<day>/` (or `backup.dir`), one folder per night.

| In the backup | Goes back to |
|---|---|
| `data/` | the instance's `data/` (databases, small state files, vault blobs, `library/`, own `receipts/`) |
| `workspace/` | the instance's `workspace/` (memory, files) |
| `config/` | the instance folder: `config.yaml`, `agents.yaml`, `admin.overrides.yaml` |
| `shared/` | `<root>/shared/` (only when instances share features; receipts are in `expenses/receipts/`) |
| `library/` | the folder in `library.dir` (only when that is outside `data/`) |
| `DOCUMENTS.json` | nowhere: size, times and sha256 of every library and receipt file |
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
   A library outside `data/`: copy `$B/library/` to the folder in `library.dir`.
7. Put back by hand what the backup leaves out (next section). Search the config for `<redacted>`.
8. Start and check: `uv run jarvis-instances start <name>`, then `/doctor`, `/backup now`, one chat message, and
   ask for something Jarvis should remember.

Always **copy** out of a backup folder, never move or edit files in it: the days share their documents.

## Documents, pictures and receipts

`backup.documents` (on by default) saves the files of the library and the receipt files next to the expenses
ledger byte for byte. Every dated folder shows all of them, but a file that did not change since an earlier day is a
hard link to that copy and takes no space again, also after renaming. The rotation can delete any day: a
file goes with the last day that has it.

- **Space:** 1 GB of documents takes about 1 GB, not 1 GB per day. Changed files are stored again, and deleted ones
  stay until the last day with them is gone. Each instance has its own copy, also of shared receipts. A backup disk
  without hard links (exFAT, some network drives) stores everything every day.
- **Full disk:** everything else is saved first. New documents are then copied, small ones first, while at least 1 GB
  stays free. The rest is listed in `BACKUP.json` as `no disk space`, `/backup` shows how many are missing, and
  the admin gets an alert until they fit.
- **Restore test:** the monthly test reads every document and compares its sha256. As the days share one
  copy, damage to it affects all of them: the next backup stores the file anew, and the off-machine copy is the
  second one.
- **Not encrypted:** like the rest of the local backup. Keep `backup.dir` on a private disk of the server and do
  not sync it to a cloud; `docs/backup-offsite.md` is the way off the machine.
- **Vault:** only the encrypted blobs are saved. The library's trash is left out, as it can hold the readable
  original of a file that is in the vault now. If a file was in the library before it went to the vault, the
  backups from before that day still have it until they are rotated out.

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
- library files that hold a secret (keys, credentials; by name or content), and the library's trash.
- `instances.yaml` in `<root>` (roles, sharing), and other files in `data/` and `shared/`, such as chat uploads
  (`inbox/`), recipe pictures and the shared copies of contract documents. Copy these yourself if you need them,
  or use `jarvis-instances migrate pack` (`docs/migration.md`).

## When backups fail

The admin gets an alert the next day between 08:00 and 21:00 and again every 3 days, and "Needs you" keeps an entry
(also for the other instances on the machine) until a backup works. Send `/backup now` after fixing the cause.
