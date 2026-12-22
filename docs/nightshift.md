# Night shift

While the owner sleeps, Jarvis runs Claude Code headless (the bundled CLI, the subscription login, no API key)
in a dedicated git worktree and commits small, tested improvements to a branch `night/YYYY-MM-DD`. In the
morning a report card offers **Merge** or **Discard**. Nothing is ever pushed.

Off by default. Enable it on **one** instance (the owner's); a lock file under `<root>/shared/locks/` makes
sure only one night shift runs per machine.

## Enable

```yaml
nightshift:
  enabled: true
```

All options and defaults are in `config.example.yaml` (`start`, `end`, `wake_from`, `model`, `repo`,
`base_branch`, `max_turns`, `reserve_morning_minutes`, `keep_branches`, ...). The repo defaults to the config
directory; the worktrees live under `~/.cache/personal-claude-assistant/nightshift/`. Restart the service.

## When it runs

- **Start**: at `start` (default 22:30), or earlier when you say "good night" / send `/night`, whichever comes
  first. `/night off` skips tonight.
- **Stop**: at `end` (default 07:30), or with your first chat message after `wake_from` (default 05:00). The
  current CLI step gets SIGINT and up to 2 minutes (`grace_seconds`) to write its summary. Earlier night
  messages do not stop it.
- **Run slots**: the shift holds at most one cross-instance run slot, only while a session runs. If your own turn
  needs the last free slot, the session is interrupted and resumes `yield_minutes` later.
- **Morning budget**: no new session starts within `reserve_morning_minutes` (default 60) of the end.
- **Usage limits**: when the CLI reports a usage/rate limit, the shift parses the reset time ("resets at 3am",
  "resets in 2 hours", `limit reached|<epoch>`, JSON fields containing "reset"), sleeps until reset + 2 minutes
  and continues. Without a reset time it retries every `limit_retry_minutes` (30).

## Weekly ask mode

`nightshift.mode` is `auto` (default: every night at `start`), `ask` or `off` (only `/night`). In `ask` mode
the shift runs at most once per `ask_weekday` (default `sun`, a list is allowed) and only after a yes:

- At `ask_time` (default 20:00) one "Needs you" question is sent ("Run the night shift tonight? Last run: N
  commits waiting, used about X sessions", EN/DE) with Yes / No buttons in chat and inline in the app inbox
  (`nightshift:ask`). It is asked once per day, also across restarts (state in `nightshift.json`).
- Yes: the shift starts at `start` that night (at once when answered later). No, or no answer by `start`: no
  shift, no new question until the next ask weekday.
- `skip_if_unmerged` (default true): while the newest night branch still has commits not merged into
  `base_branch`, no question is sent, only one short notice that the branch waits for review.
- A night in ask mode runs at most `max_sessions` sessions (4 unless set explicitly).
- `/night` starts a shift in every mode, regardless of weekday; "good night" only starts one after a yes.
- The morning briefing's "while you slept" block is unchanged (`morning_info` additionally carries `sessions`).

## What it does

Sessions of `claude -p --model <model> --output-format json --max-turns N` run in the worktree with the mission
in [`src/personal_claude_assistant/nightshift/prompt.md`](../src/personal_claude_assistant/nightshift/prompt.md):
focus areas **portability**, **privacy**, **efficiency** (rotating per session and night), small commits on the
night branch only, tests + ruff green before each commit, no pushes, no personal files, no new dependencies,
and a running `NIGHT_REPORT.md` (excluded from git) that each new session reads first.

Permissions are explicit: `--permission-mode acceptEdits` with the worktree as working directory, Bash limited
to `uv run pytest`, `uv run ruff` and `git add/commit/diff/status/log`; `git push`, `rm`, network tools, web
tools, dependency installs and branch switching are denied (see `nightshift/cli.py`).

## Morning

A report card (branch, commits, test status, diffstat, open questions) with buttons **Show diff** (dashboard
page `/nightshift`, needs `dashboard.public_url`), **Merge** (tests re-run, then local fast-forward or merge
commit into `base_branch`; the repo must be clean on that branch) and **Discard**. The last 7 night branches
are kept; older merged ones are deleted, older unmerged ones only after you confirm.

## Commands

`/night` start now · `/night off` skip tonight · `/night stop` · `/night status` (state and what the last shift did) · `/night diff` ·
`/night merge` · `/night discard` (the last two act on the newest night branch). Status also shows on the
dashboard. Logs: `nightshift-<date>.log` and per-session output (redacted) in the instance log directory.
