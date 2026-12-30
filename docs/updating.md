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

The script prints the verdict only and takes the same options. The update runs outside the ssh session: when the
connection drops it goes on, and `--status` shows the result.

A dry run changes nothing: no file or git ref in the checkout, nothing in the Jarvis folder. It looks at the new
version in a temporary folder that it removes again; only uv may add to its download cache.

## The phone app

The server has no Android build, so the app is built elsewhere and copied over. On the machine with the build:

```
cd android && ./gradlew :app:assembleDebug && cd ..
scripts/publish_app.py <ssh-host> --dry-run      # checks everything, changes nothing
scripts/publish_app.py <ssh-host>                # host also from JARVIS_UPDATE_HOST
```

It goes to `<root>/shared/app/`, where all instances of that server find it without a restart. The script reads
version and signing certificate from the APK (it needs the Android build-tools) and refuses an older app or one with
another certificate. The file is checked on the server before it is switched, so a broken connection changes nothing.
"What's new" comes from `CHANGELOG.md`; `--notes "..."` and `--notes-de "..."` replace it.

- **On the phone**: a banner on the start page and the row More > App update, with Update and Later. Later hides the
  banner for that version; the row stays. Nothing is installed without a tap. The first time, Android asks for
  the permission to install apps from Jarvis; the app opens that setting.
- **Order**: the app is offered once the server runs the app's own version, so either order works. `--min-server
  0.8.15` names an older server version when that is enough.
- **A phone without the app**, or with a very old one: More > App update > "Get the app on another phone" on a paired
  phone, `/app download` in the chat or `uv run app-pair --download` show a QR code. It opens a page that downloads
  the app; the code works once, for 10 minutes. No cable and no wireless debugging. Pair a new phone afterwards.
- **Fewer updates for one person**: `app.app_update.channel: major` or `manual` ([instances.md](instances.md)).

## The first update of a server without this command

A version from before this command has no `jarvis-instances update`. The script brings the updater from `origin/main`
into a temporary folder on the server, so everything starts from the other machine:

1. The updater must be on `origin/main` (merged and pushed). Otherwise the script says so and stops.
2. Preferably tag a release that contains it, before the first use. The default target is the newest tag; a version
   without the updater works too, but it does not log *why* a start check failed (the update then waits for the
   timeout, 200 seconds, before it goes back), and the server still lacks the command afterwards.
3. Plug the server in and keep it awake. If it needs a password for ssh, the script asks for it as usual.
4. Dry run: `scripts/update_server.sh --host <ssh-host> --dir '~/jarvis' --dry-run`. Before you go on, check that
   - `now` is the version you expect and `next` the one you want;
   - `extras kept` names all of the server's extras, for a kiosk with wake word `voice, wake`;
   - `restart` names every instance;
   - there is no `PROBLEM` line. It ends with exit code 0.
5. The update: the same command without `--dry-run`. It takes a few minutes and ends with `OK: old -> new`.
6. Look at it once yourself: open the dashboard of each instance, say the wake word.
7. To go back: `scripts/update_server.sh --host <ssh-host> --dir '~/jarvis' --rollback`. This also works when the
   installed version has no updater, and without internet (it then uses the copy in `<root>/updates/`).

`<root>` is `~/Jarvis`. A server with another one needs `JARVIS_ROOT` in the environment of a plain ssh command
(`ssh <ssh-host> 'echo $JARVIS_ROOT'` must show it); without it the dry run says there is no enabled instance.

## What it does

1. **Checks.** Clean checkout, fast-forward possible, enough disk space, no other update, no running or waiting agent
   job, the last start of every instance passed its start check (`--force` skips these two), no debugger fix on trial,
   readable settings, not on battery below 30 %. A problem ends it here; only `git fetch` has run.
2. **Backup** into `<root>/updates/<time>/backup/`: databases, small state files and config (secrets masked, as in
   the nightly backup) of every running instance and of `shared/`. The databases are copied again when their
   instance is stopped, so the copy has everything the old version wrote. The workspace is not in it (the nightly
   backup has it). The newest 3 updates are kept. With it goes a copy of the installed packages (hard links, hardly
   any space) and 64 MB in reserve, so that the way back works without internet and on a full disk. All of this is
   finished before the code changes.
3. **Code and packages**: `git merge --ff-only`, then `uv sync --frozen` with the right extras. The new version then
   reads every instance's settings before anything restarts.
4. **Restart**, one instance after the other. Each must log `start check ok` (an
   unreachable Tailscale address alone is only a warning; within `--timeout` seconds, default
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
before is missing: previous commit, previous packages, restart, same checks. All instances
that were already on the new version go back too, not only the one that failed. If uv cannot restore the packages, the
copy from the backup takes their place. When a release drops a feature on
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
refuses until `--rollback` has cleaned up, also when git was stopped halfway through the files (what differed is kept
in `<root>/updates/<time>/interrupted/`). The server is asked to stay awake during an update; if it sleeps anyway, the
update goes on when it wakes up. If the command itself does not start any more, use the updater's own copy:

```
cd <checkout>
PYTHONPATH=<root>/updates/<time>/code .venv/bin/python -m personal_claude_assistant.instances.cli update --repo . --rollback
```

The steps are in `<root>/updates/<time>/worker.log`. On a server without a screen, `loginctl enable-linger "$USER"`
must be on (it is needed for the instances too): without it the update ends with the ssh session.
