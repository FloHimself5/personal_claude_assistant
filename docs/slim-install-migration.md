# Slim install: migrating an existing config

**Status: prepared, not in use.** The slim install is not part of any release up to 0.8.17: the extras named below
(`discord`, `mail`, `google`, `tts`, `push`, `all`) do not exist yet and nothing has to be done. The script is ready for it.

The slim install turns many features off by default and moves optional libraries (discord, mail, google, tts,
push) out of the core dependencies into extras. An existing `config.yaml` that relied on the old defaults
would silently lose those features at the next restart. `scripts/slim_config_migrate.py` pins them first.

## Steps (per instance, one at a time)

1. Back up: copy `config.yaml` (the tool also does this on `--apply`).
2. Dry run: `uv run python scripts/slim_config_migrate.py path/to/config.yaml` prints a unified diff of
   the `enabled: true` lines it would add. A feature with an explicit `enabled` (true or false) is never
   touched; comments and layout are kept.
3. Apply: add `--apply`. A backup `config.yaml.bak-<timestamp>` is written next to the file first.
4. Merge the slim change, then `uv sync --extra all` (everything), or only the extras you use:
   `--extra discord --extra mail --extra google --extra tts --extra push` (plus `voice` / `desktop` as before).
5. Restart the assistant and check the log for "enable with: uv sync --extra ..." messages.
6. Repeat for every other instance's config.

The list: built in (the 29 sections whose default flips), or `--features a,b`, `--features-file F`, or
computed from the code: `--from-diff OLD..NEW` (git refs; reads `config.py` of both sides).

## Rollback

Copy the `.bak-<timestamp>` file back over `config.yaml`; `git revert` the slim merge and `uv sync` again.
Pinned `enabled: true` lines are harmless on the old code.

## What might still break

- Missing extras: discord (the channel refuses to start and logs the command), IMAP mail, Google Calendar,
  Piper TTS, web push. Lazy imports now raise `MissingExtra` with the command; run `uv sync --extra all`.
- Features the user list may miss: `us` and `routines.mail_review` also flip (the tool includes them).
  `--from-diff` is the check that the list is complete.
- Dependencies between features: paperwork needs library, health_weekly needs health, mail_auto and
  mail_triage need a mail account; pinning one without its base stays inert.
- Docker, CI and `docker-compose.yml` change in the slim diff: images must install the extras they need.
- Football/interests sources now use the machine time zone (`util/localtz.py`) instead of Europe/Berlin;
  set `routines.timezone` if the machine zone differs.
- Tests that assumed the old defaults were edited (admin_console, messages, birthdays, files API); run the
  full suite after the merge.
- A config that sets a section to a non-mapping (`notes: true`) or an inline mapping is reported, not edited.
