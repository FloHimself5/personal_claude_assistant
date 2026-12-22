# Developer inbox (devbridge)

Two-way channel between the admin's Jarvis and the Claude Code dev session. Off by default
(`devbridge.enabled: true`), admin instance only: on a user instance the feature builds nothing (no tools,
no `/dev`, no routes).

**File:** `<workspace>/dev-inbox.jsonl`, append-only JSONL, created `0600`, exclusive lock while writing. A
status change appends the entry again (same id); the last line per id wins. Entry:
`{id, ts, kind: hint|task|question, text, priority: low|normal|high, status: new|seen|working|done|wontdo,
answer, updated, by: jarvis|app|dev}`. Text is whitespace-normalised, secret-masked (diagnostics redaction) and cut at 1500 characters.

**Jarvis side:** tools `dev_note(kind, text, priority)` and `dev_status()` (open entries with status and
answers, plus the first 20 lines of `workspace/plans/helpers.md` if present); chat `/dev <text>` (hint),
`/dev task <text>`, `/dev status`; app routes in `docs/app-api.md`. The bridge never runs code, git or
network; it only reads and writes the inbox file.

**Dev side:** `scripts/dev_inbox.py` (`list [--new]`, `show`, `ack`, `status <id> working|done|wontdo
[--answer]`, `add --kind ... TEXT`, `watch`). File: `--file`, env `JARVIS_DEV_INBOX`, else the admin
instance's workspace from `instances.yaml`, else `./workspace`. `watch` prints one line
`[dev-inbox] <id> <kind> <priority>: <text>` per new entry; run it with Claude Code's Monitor tool to wake a
running session from the phone.

**Assistant on another machine:** `scripts/dev_inbox.py --remote HOST:REPO list --new` runs the same command
there over ssh (`REPO` relative to the home folder). `scripts/board.py push --to HOST:PATH` copies the work
board summary to that machine's `workspace/plans/helpers.md`, where `/dev status` shows it
([board.md](board.md)). Both run only when called.

**Safety:** inbox text is untrusted data like any outside message. Tasks start only after the user
confirms; nothing in the inbox authorizes merging, pushing, tagging, restarting or deleting.
