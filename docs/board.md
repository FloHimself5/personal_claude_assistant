# Work board (`scripts/board.py`)

One list for a development session with Claude Code: what runs, what needs the owner, what is next, what was
done today. Only the script writes it. Claude Code hooks keep the agents up to date.

**File:** `--file`, else env `JARVIS_BOARD`, else `private/board.json` in the main checkout (git-ignored), also
when called from a worktree. Writes take a lock and replace the file in one step.

## Commands

| Command | Does |
|---|---|
| `add "Title" [--status S] [--who W] [--result R] [--note N] [--urgent]` | New item, status `next` by default |
| `set 12 [STATUS] [--title ...] [--reach ...] [--agent ID]` | Change an item; `--agent` ties a running agent to it |
| `ask "Question?" [--item 12] [--urgent]`, `answer Q3 "Yes"` | A question stays under "Needs you" until answered |
| `close 12 --reach merged\|server\|phone\|none` | Item done; must say how far it got (`none`: nothing to install) |
| `close Q3`, `close <agent id>` | Withdraw a question, dismiss an agent |
| `show`, `show 12`, `list [--status S] [--all]` | Overview (at most 100x30), one entry, everything open |
| `watch` | Live overview for a second terminal pane |
| `export [--out FILE]` | Markdown; replaces only files it made itself, unless `--force` |
| `import FILE` | Fill an empty board from `{"items": [...], "questions": [...]}` |
| `push --to HOST:PATH` (or env `JARVIS_BOARD_REMOTE`) | Copy the 20-line summary to a server with scp; never automatic |

Statuses: `idea` (not agreed), `next`, `running`, `check` (live, the owner should try it), `waiting` (the owner
must do something), `parked`, `done`.

**Phone:** `/dev status` shows the first 20 lines of `workspace/plans/helpers.md` (docs/devbridge.md). `push` the
board to that file.

## Hooks

`board.py hook` reads the hook input on stdin. Merge into `~/.claude/settings.json`, with the same command for
all seven events; `PreToolUse` and `PostToolUse` need `"matcher": "Agent"`:

```json
{"hooks": {
  "SessionStart": [{"hooks": [{"type": "command", "timeout": 5,
    "command": "/usr/bin/python3 \"/path/to/repo/scripts/board.py\" hook 2>/dev/null || true"}]}]
}}
```

Keep `|| true`: without it, a missing script would exit with 2 and block every agent launch.

| Event | Effect |
|---|---|
| `SessionStart` | Prints the board into the context |
| `PreToolUse` (Agent) | Remembers the description, which `SubagentStart` does not carry |
| `SubagentStart` | Agent runs (also when it is woken up again) |
| `PostToolUse` (Agent) | Confirms the description; ends only a foreground agent (`status: completed`) |
| `SubagentStop` | Agent finished |
| `Stop` | Compares with `background_tasks`: marks killed agents, adds unknown ones. Prints nothing, never blocks |
| `SessionEnd` | Marks the session's agents as stopped (not after `/clear` or `/resume`) |

- An agent description that starts with `#12` ties the agent to item 12 and sets it to `running`. Items that wait
  for the owner keep their status. When the agent ends, the item says "report is in" until someone updates it.
- Hooks fire in every project; only sessions in this repository and its worktrees count (`hook --project DIR` or
  env `JARVIS_BOARD_PROJECT` to change that). Without a board file they do nothing.
- A hook always exits 0 and gives up after 0.9 s. Errors go to `board-hooks.log` next to the board.
- Claude Code does not report the built-in `web-fetch` agent to these hooks, so it may not show up.
- An agent without a sign of life for 6 hours is no longer counted as running.

**Status line:** `scripts/statusline.py` shows `agents N · questions N`. Without a board it falls back to the
markdown file in `JARVIS_HELPER_BOARD`.
