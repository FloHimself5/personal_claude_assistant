# Updating a server

One command updates the code, checks every instance and goes back by itself when something is wrong. It works on
Linux (systemd) and macOS (launchd), for managed instances (`jarvis-instances`, [instances.md](instances.md)).

On the server, in the checkout:

```
.venv/bin/jarvis-instances update --dry-run      # versions, commits, packages, restarts; changes nothing
.venv/bin/jarvis-instances update                # to the newest version tag
.venv/bin/jarvis-instances update --to v1.2.3    # another tag, or: --to main
.venv/bin/jarvis-instances update --status       # what is running, or the last result
.venv/bin/jarvis-instances update --rollback     # undo the last update
```

From another machine, over ssh (host and folder also from `JARVIS_UPDATE_HOST` and `JARVIS_UPDATE_DIR`):

```
scripts/update_server.sh --host <ssh-host> --dir '~/jarvis' --dry-run
scripts/update_server.sh --host <ssh-host> --dir '~/jarvis'
```

The script prints the verdict only and takes the same options. A server that is older than this command gets the
updater's code from `origin/main` into `~/.cache/jarvis-updater`; its checkout stays as it is until the update.
The update runs outside the ssh session: when the connection drops it goes on, and `--status` shows the result.

## What it does

1. **Checks.** Clean checkout, fast-forward possible, enough disk space, no other update, no running or waiting agent
   job (`--force` skips this one), no debugger fix on trial, readable settings. A problem ends it here; nothing was
   changed.
2. **Backup** into `<root>/updates/<time>/backup/`: databases, small state files and config (secrets masked, as in
   the nightly backup) of every running instance and of `shared/`. The databases are copied again when their
   instance is stopped, so the copy has everything the old version wrote. The workspace is not in it (the nightly
   backup has it). The newest 3 updates are kept.
3. **Code and packages**: `git merge --ff-only`, then `uv sync --frozen` with the right extras. The new version then
   reads every instance's settings before anything restarts.
4. **Restart**, one instance after the other. Each must log `start check ok` (within `--timeout` seconds, default
   180, plus its delay) and bring up every feature that ran before. Instances that were stopped stay stopped.
   Without a start check (`backup.smoke_test: false`) 30 seconds up with an answering port count.
5. **Verdict**: `OK`, `ROLLED BACK`, `FAILED` or `NOT UPDATED`, and warnings that were never in the log before.

Exit codes: 0 fine, 1 refused, 3 rolled back, 4 needs you, 5 interrupted, 6 still running.

## Extras

`uv sync` removes every extra that is not on its command line, without a warning. So `uv sync --extra voice` by hand
switches off the wake word. The update keeps the extras that are installed and adds those an enabled setting needs
(wake word, voice messages, Qwen3 voice, system keyring, speaker power-on), also when the version stays the same. It
refuses when the new version no longer has such an extra, or when a package installed by hand would go;
`--allow-removals` accepts that, but never for an enabled feature.

By hand, name all of them: `uv sync --extra voice --extra wake`. Error hints name only the missing one.

## Going back

The update goes back on its own when the sync fails, an instance does not pass its start check, or a feature that ran
before is missing: previous commit, previous packages, restart, same checks. When a release drops a feature on
purpose, pass `--accept-missing <feature>`.

**Databases stay as they are.** Migrations only add tables and columns, which the older version ignores, so nothing
written in between is lost. Only when the old version does not start with them either:

- nothing was written since the backup: the changed databases are put back, and the verdict says so;
- otherwise they are left alone and the verdict names them. `update --rollback --restore-db` puts the backup back
  anyway. What was written since the update is then missing; the replaced files are in
  `<root>/updates/<time>/replaced/`.

`--rollback` refuses when the checkout has commits newer than the update.

## When it is interrupted

After a power cut in the middle, `--status` says `INTERRUPTED`. If the code was already changed the next update
refuses until `--rollback` has cleaned up. If the command itself does not start any more, use the updater's own copy:

```
cd <checkout>
PYTHONPATH=<root>/updates/<time>/code .venv/bin/python -m personal_claude_assistant.instances.cli update --repo . --rollback
```

The steps are in `<root>/updates/<time>/worker.log`. On a server without a screen, `loginctl enable-linger "$USER"`
must be on (it is needed for the instances too): without it the update ends with the ssh session.
