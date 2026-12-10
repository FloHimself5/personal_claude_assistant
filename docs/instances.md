# Several Jarvis on one machine

One repo (code + venv), one process per Jarvis, each with its own folder. Nothing is shared: memory,
library, sessions, tokens and usage stay in that folder.

```
~/Jarvis/                        root (override: JARVIS_ROOT)
  instances.yaml                 registry: name, port, color, enabled
  instances/<name>/              config.yaml agents.yaml .env workspace/ data/
  backups/                       tar.gz made by the migration
  archive/                       removed instances (never deleted)
```

Without any of this, Jarvis runs from the repo root exactly as before (`uv run assistant`,
`scripts/install_service.py`).

## Running one instance

- `uv run assistant --instance alice` (a name under `<root>/instances/`, or a folder path) changes into
  that folder and reads `config.yaml`, `.env`, `data/` and `workspace/` from there.
- `JARVIS_HOME=<folder>` does the same for every command (`app-pair`, `calendar-auth`, `assistant-debug`,
  `owntracks-setup`, …): `JARVIS_HOME=~/Jarvis/instances/alice uv run app-pair`.

Per instance (defaults when running with `JARVIS_HOME`; explicit config values win):

| Thing | Value |
|---|---|
| Dashboard port | `port` from `instances.yaml` |
| launchd label | `com.personal-claude-assistant.<name>` (`debugger.service_label`) |
| Service log | `~/Library/Logs/personal-claude-assistant-<name>.log` |
| App logs | `~/Library/Logs/personal-claude-assistant-<name>/` (`logging.dir`) |
| Tailscale serve | HTTPS port 443 for dashboard port 8787, else the dashboard port (`connectivity.serve_https_port`) |
| Finder link | `library.finder_link: "~/Jarvis Library ({instance})"` |
| Debugger | fixes go to the code repo; worktrees under `<worktrees_dir>/<name>` |
| App header | `instance.name` (default: folder name) and `instance.color` (`#rrggbb`) via `GET /api/v1/status` |

## jarvis-instances

```
uv run jarvis-instances new alice [--color "#7c4dff"] [--port N] [--no-service]
uv run jarvis-instances list
uv run jarvis-instances start|stop|restart <name|all> [--timeout 600] [--force]
uv run jarvis-instances remove alice
```

- `new`: next free port from 8787, folder from the repo's `*.example` templates and `workspace.example/`,
  launchd job installed. Fill in `.env` + `config.yaml`, then `restart`. It prints the pairing command.
- `restart` waits until the instance's `data/state.db` has no queued/running/waiting sub-agent job.
- `remove`: unloads the job, moves the folder to `archive/`, drops it from the registry.

## Moving an existing repo-root Jarvis

```
uv run python scripts/migrate_to_instance.py alice            # dry run: plan, links, paths to check
python3 scripts/install_service.py uninstall                  # stop the old repo-root service
uv run python scripts/migrate_to_instance.py alice --apply    # backup to <root>/backups, then move
uv run jarvis-instances start alice
```

The migration moves `config.yaml`, `agents.yaml`, `.env`, `data/`, `workspace/` (`private/` stays),
keeps symlinks (relative links inside the moved set stay; broken or absolute ones are rewritten),
re-points `library.finder_link` and lists absolute paths in the YAML files that point into the repo.
