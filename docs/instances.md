# Several Jarvis on one machine

One repo (code + venv), one process per Jarvis, each with its own folder. Memory, library, sessions,
tokens and usage stay in that folder; only the Claude login and the run-slot limit below are shared.

```
~/Jarvis/                        root (override: JARVIS_ROOT)
  instances.yaml                 registry: name, port, color, enabled, person (optional)
  limits.yaml                    shared limits for all instances (optional)
  shared/locks/slot-<n>.lock     run slots (flock), see "Shared Claude login"
  shared/kitchen/ home/ messages/ ideas/ car/  share points (see "Share points")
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

## Shared Claude login

All instances use one Claude subscription, so they share its rate limits.

- **Simultaneous runs** (global): `<root>/limits.yaml`

  ```yaml
  limits:
    max_concurrent_turns: 2   # default 2; re-read on every run
  ```

  Every Claude run (chat turn, routine phrasing, summary, sub-agent job) takes one of these slots, a
  `flock` on `<root>/shared/locks/slot-<n>.lock`. A run without a free slot waits; after 20 s the chat
  shows "Waiting for the other Jarvis…". A sub-agent job waits behind the instance's own
  `delegation.max_concurrent` first and gives its slot back while it waits for a question/approval.
  Classic mode (no `JARVIS_HOME`) has no slots.
- **Daily soft cap** (per instance): `agent.daily_budget_usd` in the instance's `config.yaml` (default
  off) counts all recorded usage since local midnight. Once reached: chat still answers (with a short
  notice, once per chat and day), no new sub-agent jobs start, scheduled routines skip the model (one
  notice per day; reports fall back to the plain template). It resets at local midnight. The usage page
  of the dashboard shows the instance name and today's spend against the cap.

## jarvis-instances

```
uv run jarvis-instances new alice [--color "#7c4dff"] [--port N] [--no-service]
uv run jarvis-instances list
uv run jarvis-instances start|stop|restart <name|all> [--timeout 600] [--force]
uv run jarvis-instances remove alice
uv run jarvis-instances share kitchen|home|messages|ideas|car|jokes alice bob [--apply] [--restart]
```

- `new`: next free port from 8787, folder from the repo's `*.example` templates and `workspace.example/`,
  launchd job installed. Fill in `.env` + `config.yaml`, then `restart`. It prints the pairing command.
- `restart` waits until the instance's `data/state.db` has no queued/running/waiting sub-agent job.
- `remove`: unloads the job, moves the folder to `archive/`, drops it from the registry.

## Share points

Some features can be shared by several instances; everything else (memory, library, chats, usage) never is.
`instances.yaml` lists the members per feature:

```yaml
shared:
  kitchen: [alice, bob]   # one <root>/shared/kitchen/kitchen.db
  home: [alice, bob]      # one Hue bridge key: <root>/shared/home/hue/credentials.json
  messages: [alice, bob]  # messages between the members' Jarvis: <root>/shared/messages/messages.db
  ideas: [alice, bob]     # one ideas list: <root>/shared/ideas/ideas.md
  car: [alice, bob]       # one car: <root>/shared/car/parking.db
  jokes: [alice, bob]     # inside jokes: <root>/shared/jokes/jokes.db
```

For a member, `kitchen.db` and `smarthome.hue.credentials` (when relative) resolve under
`<root>/shared/<feature>/` instead of its own `data/`; non-members keep their own. The kitchen db uses SQLite
WAL with a 5 s busy timeout, so both processes can write. Shopping, stock and cook-log rows record
`added_by_instance`; Jarvis says "(added by bob)" and the app shows a "by bob" chip for rows another instance
added. No notifications when the other instance changes something.

`jarvis-instances share <feature> <names…>` writes the `shared:` entry and moves the data once (dry run
unless `--apply`; tar.gz backup of every touched file to `<root>/backups/` first):

- `kitchen`: the first listed instance's `data/kitchen.db` (+ `-wal`/`-shm`, checkpointed first) moves to
  `shared/kitchen/`; the other members' `kitchen.db` files are renamed `*.pre-share`.
- `home`: the first member's `data/hue/credentials.json` is copied to `shared/home/hue/`; the others' are
  renamed `*.pre-share`.

- `messages`: nothing to move; registry entry + `shared/messages/` (the db is created on first use).
  Running members need not be stopped; restart them to turn it on (or pass `--restart`).
- `car`: nothing to move; registry entry + `shared/car/` (`parking.db` is created on first use). Members need
  not be stopped; restart them to turn it on. The members drive the same car: the parking spot lives in one
  db, each spot records who parked (the instance's `person` name, see `instances.yaml`), whoever disconnects
  last sets the spot, the next connect by any member marks it as left for everyone. `where_did_i_park`,
  `/park` and `GET /car/parking` then say "parked by <person>" when it was not you. The route hint on connect
  goes only to the instance whose phone sent the connect. Non-members keep their own `data/parking.db`.
  Enable: `uv run jarvis-instances share car alice bob --apply`.
- `ideas`: the first member's real `workspace/plans/ideas.md` moves to `shared/ideas/ideas.md`; the other
  members' files are appended to it (lines already there are skipped) and renamed `ideas.md.pre-share`.
  Then every member's `workspace/plans/ideas.md` becomes a relative symlink to the shared file (`plans/`
  is created if missing), so instructions mentioning `plans/ideas.md` and the library view keep working.
  Like `messages`, running members need not be stopped; restart them (or `--restart`) so their guard
  allows the shared file.

- `jokes`: nothing to move; registry entry + `shared/jokes/` (`jokes.db` is created on first use). Members need
  not be stopped; restart them to turn it on. Enable: `uv run jarvis-instances share jokes alice bob --apply`.

### Inside jokes

Members share one database of inside jokes (non-members: no tools, no command, no API). Entry: title (the
punchline), story, who added it, origin date, tags, people ("both", "with friends"), last used, use count.

- Tools `joke_add`, `joke_find` (FTS5 + tag), `joke_random`, `joke_edit`, `joke_delete` (needs confirmation);
  `/jokes` (recent), `/jokes add <punchline> | <story>`, `/jokes random`, `/jokes <search>`,
  `/jokes pause` (no jokes in replies for the rest of today; `/jokes pause off`).
- Saving: when you say "that's an inside joke now" / "merk dir den Insider", Jarvis offers to save it.
- Using them: before a user turn a local check (FTS on your message) may add one matching joke as context; Claude
  never sees the whole list. Budget per instance (`jokes.frequency`): at most one reference per 10 replies in a
  chat and 2 per day; only when the message is casual (no errors/alerts, health, money, applications, safety,
  bad news, approvals), never the same joke within `repeat_days` (7), less-used jokes first. "Not now" / "stop
  with the jokes" pauses it for the day. Uses are logged in `jokes.db`.
- When one member saves a joke, the others' Jarvis posts "😄 Alice saved a new inside joke: <title>" (via the
  proactive alert path, so it is not silent).
- `jokes.weekly_throwback: true` adds a "Remember when…" line to the weekly review.
- App API: `GET /api/v1/jokes?q=&limit=` -> `{"jokes": [...]}`, `POST /api/v1/jokes` body `{title, story?,
  tags?: [..], date?, people?}` -> `{"ok", "joke"}`; status flag `features.jokes`.

### Ideas file and the workspace guard

The file tools (Read/Write/Edit/Glob/Grep) are locked to the workspace with symlinks resolved, so the link
alone would be denied. For an `ideas` member, `agent.extra_paths` gets `<root>/shared/ideas/ideas.md` at
load time: that exact file is allowed, nothing else outside the workspace (not even the rest of
`shared/ideas/`). Non-members get no extra path. `agent.extra_paths` in `config.yaml` can list further single
files. Suggested line format, so everyone sees who had an idea: `- YYYY-MM-DD — idea (Person, short context)`.

An existing shared file is kept (all members' own copies are then renamed). For kitchen/home, members must be
stopped (`jarvis-instances stop <name>`), or `--restart` stops the running ones, migrates and starts them again.

### Messages between instances

With `shared.messages`, each member's Jarvis can pass messages to the others (non-members: no tools, no
command). Optional display names per instance in the registry (default: the name capitalised):

```yaml
instances:
  - {name: alice, port: 8787, person: Alice}
  - {name: bob, port: 8788, person: Robert}
```

- Send: tell Jarvis ("tell Robert dinner's at 7", "remind Alice at 18:00 to …": tool `send_message` with
  optional `at` = ISO local time or `HH:MM`) or type `/tell <name> <text>`; `/tell` alone lists the members.
  Names match the instance or person name, case-insensitive.
- Receive: every 5 s (`messages.poll_seconds`) each member posts its due messages to its proactive target
  (`notify.target`) as a card "💬 From Alice: …" with buttons 👍 and "Got it"; a button sends that answer back
  and marks the message read. Writing to your Jarvis after delivery also counts as read. Answer in words
  ("tell her …"): Jarvis finds the message (`recent_messages`) and replies with `reply_to`.
- Sender: "Sent to Robert." at once, then quiet lines (no push) "✓ delivered to Robert" and "👁 read by Robert".
- Todos for someone else: "put milk on Robert's todo list" (tool `add_todo_for`, optional `due` =
  `YYYY-MM-DD[ HH:MM]`) or `/todo-for <name> <text>`. The todo travels through the shared mailbox (kind
  `todo`); the recipient's poller adds it to its own todo list as "… (from Alice)" (never another
  instance's `state.db` directly) and posts one quiet line "📝 Alice added: …". The sender gets "Sent to
  Robert's todo list." at once, then the quiet line "✓ on Robert's todo list".
- `messages.enabled: false` in a member's `config.yaml` turns it off there.
- Older `messages.db` files get the `kind`/`due` columns added on start (ALTER TABLE, no data moves).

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
