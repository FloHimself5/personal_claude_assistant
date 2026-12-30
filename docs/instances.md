# Several Jarvis on one machine

One repo (code + venv), one process per Jarvis, each with its own folder. Memory, library, sessions,
tokens and usage stay in that folder; only the Claude login and the run-slot limit below are shared.

```
~/Jarvis/                        root (override: JARVIS_ROOT)
  instances.yaml                 registry: name, port, color, enabled, person (optional)
  limits.yaml                    shared limits for all instances (optional)
  shared/locks/slot-<n>.lock     run slots (flock), see "Shared Claude login"
  shared/kitchen/ home/ messages/ ideas/       share points (see "Share points")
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
| systemd unit (Linux) | `personal-claude-assistant-<name>.service` (user unit; see [platforms.md](platforms.md)) |
| Task Scheduler task (Windows) | `personal-claude-assistant-<name>` (starts at logon; see [platforms.md](platforms.md)) |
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
uv run jarvis-instances new home --household [--like alice]   # for a shared display, without a person
uv run jarvis-instances list
uv run jarvis-instances start|stop|restart <name|all> [--timeout 600] [--force]
uv run jarvis-instances remove alice
uv run jarvis-instances share kitchen|home|messages|ideas|jokes|expenses|us|contracts|mealplan|wall|ring alice bob [--apply] [--restart]
uv run jarvis-instances role alice admin|user
.venv/bin/jarvis-instances update [--dry-run] [--to <tag>|main] [--status] [--rollback]
```

- `new`: next free port from 8787, folder from the repo's `*.example` templates and `workspace.example/`,
  launchd job (macOS), systemd user unit (Linux) or Task Scheduler task (Windows) installed. Fill in `.env` + `config.yaml`, then `restart`. It prints the pairing command.
  The new folder is readable by its owner only (mode 700; no effect on Windows); folders made before this
  rule keep their mode (`chmod 700 <folder>` does the same by hand).
- `restart` waits until the instance's `data/state.db` has no queued/running/waiting sub-agent job.
- `update`: new version for all instances of this checkout, with a backup, a check of every restarted instance
  and an automatic way back: [updating.md](updating.md). Don't update by hand with a bare `uv sync`: it removes
  the extras you do not name. `restart` only restarts, it does not look at the start check.
- `remove`: unloads the job, moves the folder to `archive/`, drops it from the registry.
- `role`: sets `role:` on the instance (see Roles); `admin` also sets the top-level `admin:` (one admin: a
  previous admin becomes a user). Restart the instance to apply.

## App update channels

All phones are offered the app published for this machine ([updating.md](updating.md#the-phone-app)).
`app.app_update.channel` changes that per instance: `every` (default for everyone), `major` (only a higher
minor/major version, e.g. 0.5.x -> 0.6.0, released into the instance by itself) or `manual` (only what the admin
released). For `major` and `manual`, releasing copies the published app (else the newest Gradle build) into
`<instance>/data/app_release/`; the phone is offered that copy until the next release. Release with
`uv run jarvis-instances app-release <name> [--latest]`, the console (System › Updates or the person's Phone & app tab,
typed confirmation) or the admin chat command `/app release <name>`; all are audited (`app.release`). A user can
ask `/app updates` to see their channel.

## Roles

One person runs the machine and the code (the **admin**); others have an instance of their own (a **user**).
`instances.yaml` holds the role per instance and which instance is the admin:

```yaml
admin: alex
instances:
  - {name: alex, port: 8787, person: Alex, role: admin}
  - {name: sam, port: 8788, person: Sam, role: user}
```

An instance without `role:` is admin when it is the `admin:` instance or when no `admin:` is set (registries
from before roles keep working); a classic single Jarvis is always admin. `/status` of the app API returns
`role` and `admin_name`.

The admin **operates** the other instances but never **reads** them: status, version, uptime, error counts,
budget and app versions, restart and update; never chats, memory, notes, health, Us, money or files.

On a **user** instance:

- Admin-only commands (`/night`, `/errors`, `/security`, `/credits`, `/rules`, `/backup`, `/instances`,
  `/restart`, `/app pair <other instance>`) are hidden from `/help` and the Discord slash list and answered with
  "That one is for Alex. Want me to tell them?"; the button (or "yes") sends a `/tell` to the admin. A feature
  marks its own commands with `core.interfaces.admin_only(handler)`.
- `/status` and `/doctor` work; `/doctor` lists only the user's own connection checks (not Claude, credits,
  errors, Tailscale, platform, disk, Discord, MCP or backup). `/model` offers only `agent.user_models`.
- The dashboard answers 403 for the plan, credits, usage, Claude Code and errors panels and hides them (also
  from the nav); the machine's Claude Code projects are never scanned there.
- Sub-agents never get shell, code, repo or system tools (Bash, NotebookEdit, `mcp__*git*`, `*repo*`,
  `*shell*`, `*terminal*`, `*exec*`, `*system*`, `*docker*`, `*ssh*`): "ask Alex to enable"; the admin can
  enable some with `delegation.user_enabled_tools`. Own-data, web and workspace tools ask the user as before.
- **System notices** (new error kinds, the doctor's system checks, the security check, connectivity /
  Tailscale, backup failures, the disk watch, the smoke test, the self-check, plan alerts) are not posted to
  the user. They go through the `messages` share point (kind `system`) to the admin, who sees
  "Sam's Jarvis: calendar_g: token expired (×6)" with **Restart** and **Details** (counts only) buttons.
  The user sees a plain line only when a feature they use is hit ("Calendar is not working right now. Alex has
  been told."), or "Jarvis is being fixed" for faults that hit the chat. Reaching the daily budget cap also
  sends the admin a short note "Sam reached today's budget cap". So a user instance can keep
  `logging.notify_errors`, `security` and `connectivity` on; it needs to share `messages` with the admin
  (without it, system notices are dropped with a log line). Code: `Notify.send(..., audience="system",
  user_text=...)` in `core/notify.py`.

On the **admin** instance everything is delivered as before. Its dashboard has an **Instances** page (`/instances`):
one row per instance with up/down, version, uptime, error counts, budget used and the app versions of paired
phones, plus **Restart** (and **Update** when the instance runs an older version), which run
`jarvis-instances restart <name>` (waits for running jobs). `/instances` and `/restart [name]` do the same
in chat. The data comes from each instance's `GET /ops/summary` (counts only, dashboard token as Bearer; the
admin reads the other instances' `data/dashboard_token` on this machine; `instances/ops.py`).

## Household: an instance without a person

`role: household` makes an instance that belongs to nobody, for a shared display (steps to create it, pair the
display and go back: [kiosk.md](kiosk.md#the-households-own-jarvis-instanceshouseholdpy-todoswallpy)). It is a fixed
profile (`instances/household.py`), not a list of switches:

- **Has:** the shared shopping list, lights, plugs (switching), room pictures, weather, departures, timers, guest Wi-Fi, the party,
  spoken questions with a chat of its own, everybody's published to-dos, making a member's phone ring.
- **Has not:** mail, calendar, health, location, notes, memory, learning, briefing, reminders, routines, sub-agents, files,
  messages, money, "Us", a meal plan, a phone app. Neither its `config.yaml` nor the admin console can add them: settings
  outside the profile are ignored, only the features on its list are built, every session has the kiosk's tools and
  rules, and every path but the display's answers 404 (also the dashboard). A phone cannot be paired with it.
- **Is nobody:** no admin rights, no role change, no app release. It is not counted among the people, and the only shares it
  can join are `kitchen`, `home`, `wall` and `ring`; a hand-written entry elsewhere in `shared:` is ignored.
- The Instances page and the admin console show it like any other instance (state, version, cost, Restart), and
  `jarvis-instances update` updates it.
- Rules, alerts and the power log of plugs, and lights that follow somebody, stay with the instance that has them.
- **Memory:** about 120 MB when it runs, more during a question (Claude Code) and, with local speech recognition, the speech
  model from the first voice message on. Its questions count into the shared run slots.
- **Backup and update** as for the others: a nightly copy in `~/Jarvis/backups/<name>/` of its own folder with the room pictures (not of
  the shared folder, which is in every person's backup), and `jarvis-instances update` restarts it, waits for its start check and
  takes it back with the rest. A failed backup shows up for the admin. The copy outside the machine is not taken over by `--like`: add
  `backup.offsite` to its config if you want one. Before going back to a version older than this role
  (`update --rollback`), stop it: the old version does not know it.

## Admin console (Mac admin app)

The admin instance serves a console for the admin: `/admin` pages and a JSON API under `/admin/api/v1`
(`admin_console/`, a `Feature`; config `admin_console:`, on by default, never built on a user instance).
It shows every instance from the same counts-only `GET /ops/summary` as the Instances page, so the privacy
rule above holds: states, counts, versions, feature names and costs, never content.

- **Network**: `/admin` answers only to loopback and the tailnet (`admin_console.networks`, default
  `127.0.0.0/8`, `::1/128`, `100.64.0.0/10`, `fd7a:115c:a1e0::/48`); a forwarded client must be inside too,
  Tailscale Funnel requests are refused. Everything else gets 404.
- **Pairing**: send `/console` in chat (admin only) or open `/admin/pairing` on the admin dashboard
  (dashboard login; shows a QR code and the paired console devices with **Revoke**). The one-time code
  (10 minutes) is redeemed in a browser at `/admin/pair?code=…` or on the Mac with
  `uv run jarvis-admin pair <link>`. Console tokens are separate from the dashboard token and the phones'
  tokens and are stored hashed in `data/admin_console.db`.
- **Mac app**: `uv run jarvis-admin install-app` creates `~/Applications/Jarvis Admin.app` (generated on this
  Mac, never committed: its launcher holds the repo and `uv` paths, no token). Open it from Launchpad,
  Spotlight or the Dock: it runs the repo's `uv run --extra desktop` and then the console window as the app's
  own process (Jarvis icon in the Dock, a status item in the menu bar whose popover shows each instance's
  status and spend and what needs the admin). Closing the window keeps it in the menu bar; clicking the app again shows it;
  Cmd-Q quits. `uv run jarvis-admin` opens the same window from Terminal. An unpaired Mac pairs itself with
  the admin Jarvis on the same machine (`POST /admin/api/v1/pair/local`: loopback only, the dashboard token
  from the instance folder as Bearer), else the window asks for the pair link. It never starts a Jarvis, so
  it works the same against a Jarvis on another machine on the tailnet. The token lives in
  `~/Library/Application Support/Jarvis Admin/console.json` (mode 600); the window signs in with a one-time
  nonce, never with the token in a URL. `jarvis-admin status` prints the menu text; `jarvis-admin forget`
  removes the token. Log: `~/Library/Logs/Jarvis Admin/app.log`.
- **Audit log**: `<root>/shared/admin/audit.db` (classic mode: `data/admin_audit.db`), append-only with a
  hash chain (`GET /admin/api/v1/audit` returns the entries and whether the chain verifies). It records
  console pairings and revocations, every restart (dashboard, app, `/restart`, console), every console change
  (also refused and failed ones) and the `jarvis-instances` actions `new`, `start`, `stop`, `restart`, `role`,
  `share --apply` and `remove` (actor `cli`).
- **Summary v2**: `/ops/summary` also carries `features` (config section -> on), `connections` (service ->
  state and last sync time only), `backup` (ok, last success), `security` (last scan: time, files, new
  findings), `devices_count`, `usage_7d` (spend per day) and `control` (pending overrides, `restart_needed`,
  the permission settings in effect: model aliases, `user_models`, `user_enabled_tools`, daily budget,
  `max_concurrent`).
- **Layout**: a Mac-style window (system font, light/dark follow the system, the accent follows macOS via
  CSS `AccentColor` with a blue fallback): a sidebar grouped by thing, a grouped list in the middle and, on
  the Compare screens, an inspector for the selected row. The sidebar holds **Overview** (start screen:
  "Needs attention" first, each with a link to where it is fixed; one compact row per person with status
  and spend against the cap; a Today strip; the Ideas list), **People** (one page per instance,
  `/admin/people/<name>/<tab>`: header with role and the one Restart button, tabs Status, Features,
  Permissions, Automations, Connections, Secrets, Phone & app), **Compare** (Features, Permissions,
  Automations, Connections side by side), **Activity** (Jobs in one table with a person filter, Jarvis did,
  Usage with a 7/30-day range, Audit log) and
  **System** (Health: scan, backup, restore test, disk; Updates: server update checks and app releases;
  This Mac & devices: console devices and pairing). Count badges show what needs the admin. The first
  layout's paths (`/admin/users`, `/admin/features`, `/admin/permissions`, `/admin/connections`,
  `/admin/insights`, `/admin/agents`, `/admin/security`, `/admin/secrets`, `/admin/audit`) redirect to
  the new screens with their query kept. Footnotes moved into an "About this data" popover per screen.
- **Control (P2)**: role per instance (person page header), Permissions (`agent.user_models`,
  `delegation.user_enabled_tools`, `agent.daily_budget_usd`, `delegation.max_concurrent`) as a form on the
  person page: model checkboxes from the instance's own aliases, the tool groups a user instance denies
  (`delegation.registry.USER_DENIED_TOOLS`) as checkboxes plus a field for other patterns, the budget in
  dollars (empty = no cap) and a number for parallel jobs; saving sends only the changed fields, each as
  its own audited `perm` action. `GET /admin/api/v1/permissions/options` returns the same lists per
  instance. Features (every config section with `enabled`, plus `plugins.<name>`; `dashboard` and
  `admin_console` are locked) are switches, grouped and searchable, and Connections (state + last sync;
  pause, resume, disconnect).
  Feature and permission changes go to `admin.overrides.yaml` in the instance's folder through the instance's
  own `POST /ops/control/overrides` (dashboard token as Bearer only; allow-listed keys and checked values);
  `load_settings` merges the file over `config.yaml` at start (an overlay that does not validate is ignored and
  logged). When the instance is down the console writes the file in its folder directly. The summary's
  `restart_needed` is true until the instance restarts with the new file (or a new role). A paused connection
  keeps its settings and data, shows `paused` and takes nothing in (calendar sync refused, sync log not
  updated) until resumed. Role changes use the same function as `jarvis-instances role`.
- **Pending changes and restart**: each person page shows one apply bar while changes wait for a
  restart (each change with Undo, which resets it to `config.yaml`) with the only Restart button for that
  instance ("Restart <name> to apply…"); without pending changes the header has a plain "Restart…". The
  Compare screens show one bar per person that links to the person page. All post the same `restart`
  action to `/admin/do` (typed name, audit log). The Mac menu-bar popover lists "Restart <name> to apply…"
  for instances that need it; it opens `/admin/restart/<name>` (the person page with the confirm sheet)
  and never restarts by itself. Afterwards the page shows "Restarting <name>…", then "<name> is back · start check ok" (or the issue,
  or a failure after 15 min), polling `GET /admin/restart-status`; "restart needed" clears once the instance
  has started with the new settings. Restarting the admin instance from its own console answers first and
  starts the restart 1.5 s later; the page keeps polling and reconnects.
- **Typed confirmation**: role change, restart, device revoke, app release and connection disconnect first
  return a one-time nonce (5 minutes, bound to action, target and value); the admin types the target's name to
  confirm, in a sheet over the current screen (`POST /admin/do` with `X-Jarvis-Sheet: 1` answers the sheet
  alone; without JavaScript the same form comes as a page).
  JSON: `POST /admin/api/v1/control {action, target, args}` answers `{ok: false, confirm: {nonce, phrase}}`;
  send it again with `confirm` and `typed`. The affected user gets one plain line through the messages share
  point ("Your admin turned kitchen off for your Jarvis (from the next restart).").
- **Automations** (`admin_console/automations.py`): the person's Automations tab lists every automation kind with a
  plain label, the level in effect after the next restart, its cap (hard-never kinds are locked), hints (lowered
  itself after undos / could go one level up) and the last action. A level is changed with a select limited to
  the cap (`autolevel` action: the whole `autonomy.levels` map is rewritten from config + overlay, an empty level
  is "Undo"), the kill switch with a typed confirmation (`autokill`). Both go to the person's overlay (also the
  other instance's: it applies when that instance restarts; the apply bar offers the restart), with an audit
  entry and a note to the person. Compare › Automations is the kinds × people matrix. Activity › Jarvis did
  merges every instance's `autonomy.db` (opened read-only; kind, level, state, time and the content-free title
  only) with person / kind / state filters. The Overview's "Needs attention" adds asks waiting more than 24 h and
  kinds that lowered themselves.
- **Monitor (P3)**: Activity › Usage (spend, sub-agent runs and notifications sent per day, 7 or 30 days, inline SVG;
  per instance also runs, held notifications and kind totals), Activity › Jobs (queued / running / waiting and
  the latest jobs: id, agent, status, mode, times, turns, cost; never the task, result, error or chat),
  System › Health (last scan: time, files, new and known findings; last backup; restore test result
  without its detail; free disk space against `backup.disk_min_gb`) and Audit log (filter by actor, action and
  text, hash-chain status, CSV export with spreadsheet formulas neutralised). JSON: `/admin/api/v1/{insights,
  agents,security}`; `/admin/api/v1/audit` takes `q`, `actor`, `action`. The summary carries the new parts as
  `insights` (30-day series) and `jobs`; `backup` gains `restore` and `disk`. Notifications are counted per
  day, kind, tier and outcome (sent / held for quiet hours or a digest) in `data/notices.db`
  (`core/notice_count.py`, counts only, 120 days).
- **Live updates**: `GET /admin/events` (console token, network guard) is a server-sent-events stream with
  `overview` (states, spend, needs, job counts changed) and `audit` (a new audit row). Console pages swap in a
  fresh page body (and the sidebar's badges) on an event; the Mac app's menu-bar popover refreshes on
  `overview` and falls back to polling every 30 s when the stream is unavailable.
- **Menu-bar popover**: clicking the status item opens a panel (AppKit `NSPopover` via the PyObjC that
  pywebview already brings) in sections: status ("All good" / "N need you"), spend today with a meter
  against the caps, each person with status and spend against their cap, Needs you (with "Restart <name>
  to apply…"), running jobs (instance, agent, status from `/admin/api/v1/menubar`'s `jobs`) and quick
  actions: Open Jarvis Admin (Cmd-O), Back up all (one audited `backup` control action per running
  instance), Jobs and Quit (Cmd-Q).
- **Dashboard revoke**: Revoke on `/admin/pairing` also asks to type the device name first.

## Share points

Some features can be shared by several instances; everything else (memory, library, chats, usage) never is.
`instances.yaml` lists the members per feature:

```yaml
shared:
  kitchen: [alice, bob]   # one <root>/shared/kitchen/kitchen.db
  home: [alice, bob]      # one Hue bridge key: <root>/shared/home/hue/credentials.json
  messages: [alice, bob]  # messages between the members' Jarvis: <root>/shared/messages/messages.db
  ideas: [alice, bob]     # one ideas list: <root>/shared/ideas/ideas.md (each plans/ideas.md links to it)
  jokes: [alice, bob]     # inside jokes: <root>/shared/jokes/jokes.db
  expenses: [alice, bob]  # shared ledger: <root>/shared/expenses/expenses.db
  us: [alice, bob]        # a couple: <root>/shared/us/us.db (see "Us")
  contracts: [alice, bob] # contracts: <root>/shared/contracts/contracts.db + docs/
  mealplan: [alice, bob]  # one dinner plan: <root>/shared/mealplan/mealplan.db (needs a shared kitchen)
  wall: [alice, bob, home] # due to-dos on the household's display (docs/kiosk.md); needs a household instance
  ring: [alice, bob, home] # the household's display can make these people's phones ring (docs/kiosk.md "Find a phone")
```

For a member, `kitchen.db` and `smarthome.hue.credentials` (when relative) resolve under
`<root>/shared/<feature>/` instead of its own `data/`; non-members keep their own. The kitchen db uses SQLite
WAL with a 5 s busy timeout, so both processes can write. Shopping, stock and cook-log rows record
`added_by_instance`; Jarvis says "(added by bob)" and the app shows a "by bob" chip for rows another instance
added. No notifications when the other instance changes something; an open app reloads the shopping list, stock and
meal plan by itself (`data.changed`, docs/app-api.md).

`jarvis-instances share <feature> <names…>` writes the `shared:` entry and moves the data once (dry run
unless `--apply`; tar.gz backup of every touched file to `<root>/backups/` first):

- `kitchen`: the first listed instance's `data/kitchen.db` (+ `-wal`/`-shm`, checkpointed first) moves to
  `shared/kitchen/`; the other members' `kitchen.db` files are renamed `*.pre-share`.
- `home`: the first member's `data/hue/credentials.json` is copied to `shared/home/hue/`; the others' are
  renamed `*.pre-share`.

- `mealplan`: one week plan for the household (docs/app-api.md "Shared plan"); see "Shared meal plan" below.
- `messages`: nothing to move; registry entry + `shared/messages/` (the db is created on first use).
  Running members need not be stopped; restart them to turn it on (or pass `--restart`).
- `car` is gone (up to 0.8.15 the members shared one parking spot): it told where the other person had parked. Every
  instance keeps its own `data/parking.db`; at the next start each takes its own spots back out of
  `shared/car/parking.db`. An old `car:` line in `instances.yaml` is ignored and can be deleted.
- `ideas`: the first member's real `workspace/plans/ideas.md` moves to `shared/ideas/ideas.md`; the other
  members' files are appended to it (lines already there are skipped) and renamed `ideas.md.pre-share`.
  Then every member's `workspace/plans/ideas.md` becomes a relative symlink to the shared file (`plans/`
  is created if missing), so instructions mentioning `plans/ideas.md` and the library view keep working.
  Like `messages`, running members need not be stopped; restart them (or `--restart`) so their guard
  allows the shared file.

- `jokes`: nothing to move; registry entry + `shared/jokes/` (`jokes.db` is created on first use). Members need
  not be stopped; restart them to turn it on. Enable: `uv run jarvis-instances share jokes alice bob --apply`.

### Shared meal plan

The members' own `data/mealplan.db` are merged into `shared/mealplan/mealplan.db`. An evening both planned differently
keeps both dinners, and the app asks which one it should be (Kitchen → Week). Personal stays personal: who usually
cooks, nudge and proposal times and the budget hint come from each `config.yaml`; calendar titles are not stored in the
shared plan ("busy evening" and "eating out" are). Past weeks are shared too.

Needs, in each member's `config.yaml`: `kitchen: {enabled: true}` and `mealplan: {enabled: true}` (optional
`mealplan.partner` with more than two members), and `shared.kitchen` with the same members. Until the command below ran
with `--apply`, everybody keeps an own plan and nothing changes. Update the server first; apps up to 0.8.7 keep working
with a shared plan, they only do not show the second dinner of an evening and do not refresh by themselves.

```bash
uv run jarvis-instances share mealplan alice bob --restart           # look: writes nothing
uv run jarvis-instances share mealplan alice bob --restart --apply   # stops both, backup, merge, starts both
```

The merge is one transaction: when a dinner would be missing, or it is interrupted, the shared plan stays as it was.
After it the `shared:` entry is written, then the own files are renamed to `mealplan.db.pre-share`. Whatever step it was
stopped at, run the same command again: it adds nothing twice and finishes the rest. The backup is
`<root>/backups/share-mealplan-<time>.tar.gz`.

**Going back** to two separate plans:

1. `jarvis-instances stop alice` and `stop bob`.
2. Take the `mealplan:` line out of `shared:` in `<root>/instances.yaml`.
3. For each member: `mv instances/<name>/data/mealplan.db.pre-share instances/<name>/data/mealplan.db`. When there are
   several (`.pre-share-2`, ...), the highest number is the latest. Without one, take the file from the backup.
4. `jarvis-instances start alice` and `start bob`.

Both then have the plan they had before sharing. What was planned since then is only in
`shared/mealplan/mealplan.db`, which stays there. Sharing again later merges into that file and its dinners come first;
move it away before if you want to start from the two own plans. Go back like this before you return to a server
version that does not know the shared plan (up to 0.8.12): it would show an empty own plan.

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

### Shared expenses

Tricount-style ledger in integer cents (`expenses/`). Off by default: set `expenses.enabled: true` in the
instance's `config.yaml`. Members of the `expenses` share point use one `<root>/shared/expenses/expenses.db`
(WAL, 5 s busy timeout); everyone else (also a plain repo-root run) keeps a private `<data_dir>/expenses.db`.
Enable: `uv run jarvis-instances share expenses alice bob --apply` (nothing to move; restart to turn on).

- Groups: `household` (all members) and trips; entries have payer, split (equal / shares / percent / amounts /
  mixed such as "12 for my wine, rest 50/50"), category (local keyword rules, `expenses.category_rules` first),
  currency, source (chat, receipt, kitchen, tile, import, recurring, app); income/refunds are negative.
  Rounding is largest-remainder, so allocations always add up exactly.
- Chat: "I paid 42.50 for groceries, split 50/50, yesterday" / "ich hab 42,50 für Einkauf bezahlt" is parsed
  locally (tool `expense_add` with `text`); the entry is saved at once and a card with Edit / Undo is shown.
- Tools: `expense_add|balance|settle|mark_paid|edit|delete|undo|trip_start|trip_end|recurring_add|
  recurring_list`. `expenses_query` (views rows|top|recent|breakdown|summary|recurring) returns capped rows or aggregates; Claude never
  gets the raw ledger. Every change is kept as an event (who, when, old/new); `undo` reverts the last step.
- Settle-up: balances per member and currency; the fewest transfers (exact search for up to 10 open members,
  greedy beyond); `mark_paid` records a transfer entry. Trip mode (`expense_trip_start`) routes chat entries
  into a trip group until it ends. Recurring costs (monthly on day N) are booked by a background task, once per
  month (derived entry id).
- `/money` (balance + last 10), `/money settle|list|add <sentence>|undo [id]|paid <name> [amount]|export|import`.
  Export writes `entries.csv` + `allocations.csv` (neutral format, also read by the importers) to
  `<library>/Finances/<group>/`. Import (Tricount snapshot, CSV): `/money import` shows the steps.
- When an entry affects another member their Jarvis posts a quiet line (no push), e.g.
  "💶 Alice added Groceries 42.50 € (you 21.25 €)".
- App API: `docs/app-api.md` ("Money"); status flag `features.expenses`.

### Us (a couple)

Two members of `shared.us` get the `us` feature (non-members: nothing; status flag `features.us`). Enable:
`uv run jarvis-instances share us alice bob --apply`, restart both. `config.yaml` section `us:`
(`config.example.yaml`). Data: `<root>/shared/us/us.db`; surprises stay in the owner's own `data/us_private.db`.

- **Hard wall.** Every row has `owner` + `visible_to` (`both` or named instances); the store filters every read by
  the calling instance. No tool, prompt or notification reads the partner's workspace or memory
  (`tests/test_us.py` checks this with a marker string). `/us log` lists everything that crossed to the partner
  (notes, shared dates, revealed answers, surprises). Dates are private unless added as `shared`.
- **Surprise mode.** `us_surprise(action=create, title, reveal_at, notes?, event_start?, event_end?)`: kept only in the
  owner's private db until reveal; an optional calendar event is created with `visibility: private` (others see
  busy). At `reveal_at` Jarvis asks "Reveal now?" (Reveal now / Later; asks again after 2 h or 24 h) and then tells the
  partner. Planner hook: `UsService.busy_slots()`. TODO: the expenses feature has no "hidden until" field yet.
- **Question with reveal.** `/us questions daily|3x|weekly|off [HH:MM]` (default off; the frequency is visible to the
  partner so both compute the same schedule). Questions are asked on days that fit both persons' frequency, from a
  local pool of ~160 (`us/questions.txt`, EN+DE, tags light/deep/fun/future; no repeat within a year). Card with
  Answer / Skip; one gentle re-ask (`us.reask_hours`); skipping is silent. Answers are visible to the partner only
  after both answered, then both get "You both answered: ...". `/us answer <text>`, `/us skip`, `/us lang en|de`.
- **Dates.** `/us dates`, `/us date <YYYY-MM-DD|MM-DD> <title> [anniversary|birthday|trip|concert]`, `/us remove <id>`,
  tool `us_dates` (action add/list/remove). Yearly for birthdays/anniversaries; reminders `us.lead_days` (21, 7) and on the
  day, only to who added it (both when shared). Countdowns in the Today feed and `GET /api/v1/us/countdowns?days=`.
- **Appreciation.** "Tell <partner> thanks for ..." (`us_thanks_send`, `/us thanks <text>`): delivered by the
  partner's Jarvis as "💛 from <person>: ..." at a calm moment (not at night `us.night_*`, not in
  `notify.quiet_hours`, not during a calendar event). Transport is `us.db` itself (the messages share point is not
  needed). `us.appreciation_prompt: true` adds a private Sunday prompt.
- **Pause.** `/us pause` (or `/us pause off`) stops questions, reminders, notes and surprise prompts for you. `/us`
  shows the status.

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
- Kind `system` carries a user instance's system notices to the admin (see Roles); these are not shown in
  `/tell` listings or as "latest message", and they have no receipt lines.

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

`share ideas` also folds each member's own inbox file (`workspace/ideas.md`, where chat/voice/app notes went before
sharing) into the shared file (by timestamp, existing lines skipped) and renames it `ideas.md.pre-share-<date>`, so the
shared file works from the first message. A member who is not migrated this way gets the same merge on its next start.
