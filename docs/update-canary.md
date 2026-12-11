# Update canary

Dependency updates are tested overnight and arrive as one card with **Apply** or **Skip**. They never auto-apply
and nothing is pushed. Admin instance only; off by default (`update_canary.enabled: true`).

Once a week (`day`, `time`; default Sunday 06:00, the end of Saturday night, and it waits while the
[night shift](nightshift.md) is running) it creates a worktree on `deps/<date>` from `base_branch` and runs, in
that worktree's own venv (the live checkout and its venv are never touched):

1. `uv lock --upgrade`, then `uv sync`
2. `uv run pytest -q` (includes the app boot test) and `uv run ruff check .`
3. optional, report only: `gradle_command` in `android/` (empty = off)

The whole run is capped by `max_minutes` (60). Result card (report tier, so quiet hours and digests apply):
"Updates: 7 packages (3 minor, 4 patch) · tests green", the list old -> new, and the buttons:

- **Apply**: the lock change is committed on `deps/<date>`, merged into `base_branch` locally (fast-forward, or a
  merge commit if the branch moved without conflict; a conflict aborts and changes nothing). Then a restart is
  needed; on a managed instance the card has a **Restart now** button (`jarvis-instances restart`, waits for jobs).
- **Skip**: worktree and branch are removed.
- **Show details**: command output (redacted) and the package list.

If tests or lint fail the card names the failing tests and offers only Skip / Show details.
Worktrees and `deps/*` branches older than `keep_days` (7) are removed. `/updates` shows the last result,
`/updates now` runs a check. The admin console's Security & backups page shows "Last update check".
