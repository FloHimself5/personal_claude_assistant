# personal_claude_assistant

![Jarvis on Android: chat with a live route card, the Today timeline and home screen widgets (demo data)](docs/images/hero.png)

**A self-hosted, privacy-first personal AI assistant ("Jarvis") built on the Claude Agent SDK, with a native
Android companion app.**

personal_claude_assistant runs as a long-lived service on your own Mac. It talks to you through Discord and a
native Android app, keeps its personality and memory in plain Markdown files, plans your day from your calendar,
transit, traffic, weather and health data, controls your lights, runs your kitchen inventory, and delegates real
work to your existing Claude Code project folders as supervised sub-agents with approvals and report cards.
It uses a Claude subscription through the Claude Code CLI (the Agent SDK drives it), so no API key is required;
an API key is supported as an alternative.

Most of what it does needs no model at all: reminders, collectors, watchdogs, health checks and widgets are
plain code. The model is called when language is actually needed, and every call is metered.

---

## Highlights

- **Chief-of-staff briefings.** Morning briefing, evening wrap-up and weekly review are assembled from local
  collectors (calendar, todos, transit, traffic, weather warnings, health, parcels, money, portfolio, agent
  pipelines) without tokens; one small model call phrases them, leading with at most three prioritised "what
  matters" items. In the app the briefing is one sectioned card (fixed order, per-section switches, adaptive
  for weekday, weekend and travel) with a "Read it to me" button; a chat tool switches sections.
- **Todos.** Projects, priority, repeat, timed reminders, quick add, a focus top 3 on Today and a chat card
  with Done buttons; reminders fire without a model call and changes queue offline.
- **Supervised sub-agents.** Tasks are delegated to Claude Code project folders listed in `agents.yaml`. Every
  tool call passes a per-agent `allow | confirm | deny` rule set; confirmations, questions and results arrive as
  interactive cards with buttons. A zero-token watchdog reminds about and cancels stuck jobs.
- **Native, offline-first Android app.** Kotlin/Jetpack Compose client that keeps a copy of what it last loaded
  (with an "as of" marker) and queues changes in one outbox with a sync chip; live streaming chat (SSE), My day
  and Home tabs,
  kitchen screens with barcode scanning, a share target, an in-app file viewer, thirteen Glance home-screen widgets,
  a quick settings tile, location sharing with geofences and a Health Connect sync.
- **Voice in and out, locally.** Voice memos are transcribed on-device with Whisper (mlx-whisper on Apple
  Silicon); spoken replies are synthesised offline with Piper TTS.
- **Smart home.** Philips Hue (CLIP v2) rooms, lights and scenes from chat, `/light`, the app's Home tab and
  widgets.
- **Mobility.** Public-transport departures and journeys, leave-by reminders for calendar appointments, car
  travel times with live traffic, a daily commute suggestion and "where did I park".
- **Kitchen.** Shopping list, stock with best-before dates, recipes (import from links, photos, PDFs or text),
  Open Food Facts barcode lookup, shared between household members.
- **One instance per household member.** Several fully isolated instances run on one machine and one Claude
  login, with cross-process run slots and opt-in *share points* (kitchen, smart home, messages, ideas).
- **Self-maintaining.** A nightly memory upkeep consolidates daily notes into long-term memory; a daily
  `doctor` checks every integration; a nightly self-check diagnoses recent errors with a debugger agent, prepares
  fixes in a git worktree, and rolls back automatically if an applied fix fails to boot.
- **Night shift (opt-in).** While you sleep, headless Claude Code works through portability, privacy and
  efficiency follow-ups in a git worktree and leaves a branch plus a morning card to merge or discard
  ([docs/nightshift.md](docs/nightshift.md)).
- **Notifications that respect you.** Every message has a kind and a tier (act now, for you, whenever); quiet
  hours, digests and a driving hold keep the phone calm ([docs/notifications.md](docs/notifications.md)).
- **Connections from the phone.** Calendar sync and writes, contacts lookup, music control, home, Hue pairing and
  a mail wizard are set up in the app; disconnecting deletes the data again. Apps tab, action Inbox, setup card.
- **Roles.** One admin instance, the others are users: admin-only commands, system notices go to the admin
  ([docs/instances.md](docs/instances.md)).
- **Memory that scales.** A stable prompt, SDK tool search (a small core tool set instead of every schema), a
  local fact store with a `recall` tool, topic files and a short profile.
- **Money and learning.** Shared expenses with receipt photos (confirm card first), a monthly report and stats
  page; French learning with a vocabulary list and widget.
- **Maps, appearance, driving mode.** Route cards with a map preview, map styles, an always dark look like the kiosk's
  (or like the phone), accent colours;
  a Drive screen and short answers while the car Bluetooth is connected.
- **Lidl Plus sync (unofficial, off by default).** Receipts become stock items and expense cards; it can break and
  may conflict with Lidl's terms ([docs/lidl.md](docs/lidl.md)).
- **Guarded operations.** A nightly local security check, nightly backups with a monthly restore test, a smoke
  test after start, a weekly tool-choice regression set and a weekly review of thumbs-down replies.
- **Self-updating app.** The app finds a new APK on the server, verifies its checksum and installs it.
- **Developer inbox.** An admin-only, off-by-default two-way inbox (`dev_note`, `/dev`,
  `scripts/dev_inbox.py`) lets you send hints and tasks from the phone to a Claude Code dev session
  ([docs/devbridge.md](docs/devbridge.md)); nothing in it can merge, push or restart.
- **Observable.** A FastAPI + HTMX dashboard (installable as a PWA) shows usage, plan limits, tasks, todos,
  health and errors; logs are redacted at write time.

## See it in action

![Demo: asking Jarvis when to leave and getting an answer plus a route card (demo data)](docs/images/demo.gif)

## Screenshots

All images show the fictional demo instance (made-up person, places and numbers), never real data.

| Chat with a route card | Today timeline | Home controls |
|:---:|:---:|:---:|
| ![Chat with a route card and report cards (demo data)](docs/images/app-chat.png) | ![Today timeline with leave-by, todos and agent jobs (demo data)](docs/images/app-today.png) | ![Home screen light controls (demo data)](docs/images/app-home.png) |

| Kitchen | Learn | Home screen widgets |
|:---:|:---:|:---:|
| ![Kitchen shopping list (demo data)](docs/images/app-kitchen.png) | ![Learn progress and levels (demo data)](docs/images/app-learn.png) | ![Today, Shopping and Learn widgets on the home screen (demo data)](docs/images/app-widgets.png) |

![Web dashboard with plan usage, tasks and today's agenda (demo data)](docs/images/dashboard.png)

*Regenerating screenshots:* `scripts/screenshots/make_screens.sh` seeds the demo instance, drives the
`jarvis-shots` emulator and composes everything in `docs/images/` (see the header of that script for the
tools it needs). Only the emulator is used, never a real phone or your real data.

---

## Architecture

<!-- readme-for: 0.8 -->
<!-- auto:stats -->
Version **0.8.19** (Android app 0.8.19) · 57 pluggable built-in features · about 188 MCP tools · about 4306 tests
<!-- /auto:stats -->

```mermaid
flowchart LR
    subgraph Clients
        DC[Discord<br/>text + slash commands]
        APP[Android app<br/>chat, widgets, tile]
        WEB[Dashboard / PWA]
        ADM[Mac admin app<br/>console · menu-bar popover]
    end

    subgraph Instance["One instance (own process, folder, data)"]
        direction LR
        CH[Channel adapters<br/>discord · app]
        API[App API /api/v1<br/>FastAPI · SSE]
        R[Router<br/>allowlist · /commands · per-chat lock]
        FP[Fast path<br/>local EN/DE intents, no model]
        MA[Master agent<br/>Claude Agent SDK, subscription login, no API key]
        FR[Feature registry<br/>one Feature per package: tools, commands, routes, tasks]
        G[Workspace guard<br/>PreToolUse hook]
        T[In-process MCP tools<br/>memory · web · calendar · todos · files · home · transit · kitchen …]
        D[Delegation<br/>registry · job manager · approval bridge · watchdog]
        BG[Background services<br/>routines · reminders · doctor · listeners · nightly self-check]
        AUT[Autonomy policy<br/>kinds · levels · undo · Jarvis did log]
        N[Notify fan-out<br/>discord · app · both<br/>quiet hours · digests]
        DB[(SQLite<br/>state.db, kitchen.db, health.db)]
        WS[[workspace/<br/>personality + memory .md]]
    end

    subgraph Agents["Claude Code project folders"]
        A1[agent A]
        A2[agent B]
    end

    subgraph Shared["Shared across instances"]
        SL[Run slots<br/>flock files]
        SP[(Share points<br/>kitchen · home · messages · us · shared lists)]
        AU[(Admin audit log<br/>hash chain)]
    end

    DC --> CH
    APP --> API --> CH
    WEB --> API
    CH --> R --> MA
    R -- unambiguous command --> FP --> T
    ADM --> API
    API -. admin actions .-> AU
    MA --> G --> WS
    FR -. contributes .-> T & BG & API
    MA --> T
    MA --> D --> A1 & A2
    D -- cards, questions, approvals --> N
    BG --> AUT --> N --> CH
    T --> DB
    D --> DB
    MA -. acquires .-> SL
    D -. acquires .-> SL
    T --> SP
    MA --> CL([Claude via Claude Code CLI])
```

### Memory and context

The system prompt is static (base prompt, persona files, feature fragments), so Claude's prompt cache stays
valid across turns. Everything that changes lives in the user turn:

- **First turn of a fresh session:** a short profile (`memory/profile.md`, under 1.5k chars), the open
  follow-ups and today's/yesterday's notes arrive as one `<memory_context>` block. Everything else is one
  `recall` away.
- **Recall:** a local SQLite fact store (FTS5, LIKE fallback) indexes daily notes, conversation summaries,
  archived notes and the topic files incrementally. The always-loaded `recall` tool returns short dated
  snippets; only those leave the machine. A recall eval (`tests/test_recall_eval.py`, `scripts/recall_eval.py`)
  scores recall@5 without a model call.
- **Every user turn:** the day facts line and the `[glance: ...]` block (open todos, next events).
- **Session resets:** a chat session is summarized into the daily note and restarted after 20 turns, after
  60 minutes idle and at the nightly reset. If the summary call fails the session is kept and retried, so
  nothing is lost.
- **Nightly memory upkeep:** long-term memory is split by topic (`memory/people.md`, `places.md`,
  `preferences.md`, `projects.md`); `MEMORY.md` becomes a generated index (the first run migrates it, with a
  backup). Dedupe, archiving and indexing run locally; one model call condenses only the new notes and the
  facts they touch, retries when a usage limit is hit, and old notes move to `memory/archive/`, never deleted.
- **Tool search watch:** ToolSearch use and "can't" replies without a tool call are counted (no content);
  `/tools stats` (admin) lists the most searched tools of the last 7 days to tune the always-loaded set.
- **Interests and autonomy stay out of the prompt.** Scores, the "Jarvis did" log and digests are computed
  locally; Claude sees only the few interest names or card texts a reply needs.
- **Overnight jobs:** the [night shift](docs/nightshift.md) improves the repo in a worktree, the nightly
  self-check diagnoses recent errors, and the nightly security check scans new files locally (no model) and
  only posts when it finds something; a clean night is one line in the briefing.

Key design decisions (details in [docs/architecture.md](docs/architecture.md)):

- **Channel-agnostic core.** Channels and features depend only on `core/interfaces.py` (`IncomingMessage`,
  `OutgoingMessage`, `Card`, `Channel`). Discord and the phone app are interchangeable adapters; proactive
  messages go through one fan-out channel whose target (`discord`, `app`, `both`) is resolved on every post.
- **Features as packages.** Each capability (kitchen, transit, smarthome, …) is its own package with its own
  config model, tools, commands and API routes. Third-party features plug in through a `Feature` base class and
  a Python entry point, and a failing feature is logged and skipped instead of taking the service down.
- **Delegation registry.** Sub-agents are separate Agent SDK sessions started in their own folders with their
  own `CLAUDE.md`, MCP servers and permissions. The master only sees summaries, which keeps its context small and
  each agent's credentials isolated.
- **Local first.** Deterministic code (collectors, reminders, transcription, TTS) runs on the machine; only what a
  question needs is sent to Claude or a third party.
- **Per-instance isolation.** Each instance has its own folder (`config.yaml`, `.env`, `workspace/`, `data/`),
  process, port, launchd job and logs. Only the Claude login and explicitly opted-in share points are shared.
- **Cross-process turn slots.** All instances share one subscription's rate limits, so every Claude run takes
  one of N `fcntl.flock` slot files (`limits.max_concurrent_turns`); a per-instance daily soft budget caps spend.
- **Thread-safe SQLite.** Stores use a locked connection wrapper that serialises access and materialises rows,
  because FastAPI's thread pool and the asyncio loop share connections. Shared databases use WAL mode with a
  busy timeout so two processes can write.
- **Fast path before the model.** Unambiguous commands (lights, shopping adds, timers, lists, notes, workout sets,
  settings) are matched by local German/English templates and run without a Claude call; anything unsure goes to
  the agent unchanged.
- **Admin console with an audit trail.** The admin instance serves `/admin` (loopback/tailnet only, own hashed
  tokens) and the Mac app wraps it; every change (roles, features, permissions, restarts, releases) is written to an
  append-only, hash-chained audit log. It shows settings and metadata, never chats or secrets.
- **Offline-first phone.** The app caches what it last loaded (shown with an "as of" marker; mail is never
  cached) and keeps one outbox with client ids; the server de-duplicates, so workouts, list ticks, notes, todos
  and messages made without a connection sync exactly once. Failed items offer Retry / Discard.
- **Sectioned briefing.** `routines/brief_sections.py` builds the briefing from collectors in a fixed section
  order with per-section switches and a weekday / weekend / travel variant; the app renders it as one card
  and can read it aloud.
- **Developer inbox.** The admin-only `devbridge` feature appends hints and tasks to a JSONL file in the
  workspace; the dev session reads it with `scripts/dev_inbox.py`. It never runs code or git, and inbox text is
  treated as untrusted data.
- **Durable work.** Card buttons, sub-agent jobs and approvals survive restarts (`data/actions.db`, job
  checkpoints); per-instance app update channels decide which build each phone is offered.
- **Autonomy framework.** Everything Jarvis does on its own is a named *kind* (for example `kitchen.shopping_add`)
  with a level: `off`, `ask` (one Do it / Skip card), `tell` (done, one line with a 24 h Undo) or `silent` (only
  in the "Jarvis did" log). A kind declares its cap and whether it is reversible; irreversible kinds stay at
  `ask`, and paying, deleting data and reading the partner's data are hard-never. The policy adds a kill switch,
  an adaptive drop (undone 3 times in 14 days: one level lower), a daily token budget and a per-day rate cap.
  Work that needs a model is deferred while the 5-hour Claude window is at 90 % or more; user requests never wait.
  Feature loops run under a supervisor (back-off restarts, at most 3 per hour, then an admin notice), and
  features talk to each other over a small in-process event bus (`core/events.py`).
- **Notification gate.** Proactive messages carry a kind and tier. Quiet hours hold everything except safety and
  running approvals; low-tier reports are collected into one digest; held items go into the morning briefing's
  "while you slept" block; the driving flag holds `tell` lines until you stop.
- **Interests.** A local store of what you like (confirmed in chat, learned weekly from Spotify, chat facts,
  newsletters and recurring calendar entries, at most 3 offers a week). Source plugins (football, TV via TVmaze,
  markets) produce events; scoring is local (strength x event weight x freshness x nearness, zero tokens) and
  feeds the briefing's "For you" block and My day. Small talk may name up to 3 fitting interests to Claude.
  An interest becomes shared with a partner only when both confirm.
- **Location stays with its person.** Each instance uses its own person's location only (routes, leave-by times,
  parking, lights on arrival). Nothing of it, not even "home" or "away", reaches the partner's instance.
- **End-to-end vault.** Secret files are encrypted on the phone (PBKDF2-SHA256 600k, AES-256-GCM); the server and
  Jarvis hold ciphertext and names only, and vault items are excluded from memory, search, OCR and plaintext
  backups ([docs/vault.md](docs/vault.md)).
- **Workspace guard.** A `PreToolUse` hook locks the master agent's file tools to its workspace, with symlinks
  resolved; individual extra files can be allow-listed. The master has no shell.

### Built-in features

<!-- auto:features -->
| Feature | What it does |
|---|---|
| `parking` | The parking feature: car Bluetooth events -> spot; `where_did_i_park` tool, `/park`, `/api/v1/car/*` |
| `learning` | The learning feature: tools, /learn, immersion, rescue, quiz notifications, briefing, app API |
| `tts` | The tts feature: spoken replies (Qwen3 voice or Piper, locally). `/speak on/off/voice`, |
| `kiosk_wake` | Kiosk wake word as a Feature: the listener runs only when `kiosk.wake_word` is on and the host can |
| `kiosk_rooms` | Pictures of a room with lamps to tap: kiosk lights panel and the app's Home section (private data) |
| `device_actions` | The device_actions feature: `set_timer` / `set_alarm` / `suggest_wake_alarm` tools; the phone app runs the |
| `capture` | The capture feature: `POST /api/v1/capture {text}` -> {routed_to, id, undo_token}; `POST /capture/undo` |
| `routines_care` | The routines_care feature: medication/routine reminders with a Taken button (`/meds`; local) |
| `checkups` | CheckupsFeature: the checkups list (A25): chat tools, `/checkups`, phone API, My day / This week items and |
| `spotify` | The spotify feature: music tools, /music, /api/v1/music/*, OAuth callback, briefing autoplay, doctor check |
| `jokes` | The jokes feature: shared inside-jokes database (share point `jokes`), tools, `/jokes`, `/api/v1/jokes` |
| `us` | The us feature: two Jarvis, one couple (share point `us`, ``<root>/shared/us/us.db``) |
| `expenses` | The expenses feature: shared ledger (share point `expenses`), tools, `/money`, `/api/v1/money/*` |
| `nightshift` | The night shift feature: `/night`, a background scheduler, an incoming hook (good night / first morning |
| `security` | Security check feature: nightly scan (04:30) + `/security`. Local only, zero tokens |
| `feedback` | Weekly review of thumbs-down replies (M05): the app posts thumbs on Jarvis replies; once a week the |
| `backup` | Backup feature: nightly backup, `/backup`, doctor check, briefing line, start smoke test, disk watch |
| `power` | Power and outages: battery warning (Linux), "I was offline" notice after an outage. Admin instance only |
| `notifications` | Feature: runs the digest release loop and exposes the gate (`morning_info()`) to the briefing |
| `connections` | The connections feature: services linked from the phone app (see docs/app-api.md) |
| `lidl` | The lidl feature: nightly Lidl Plus receipt sync, `/lidl`, the in-app login (`/api/v1/connections/lidl/*`) |
| `regression` | Weekly tool-choice regression (Sunday night, admin instance only); `/regression` runs it now |
| `admin_console` | AdminConsoleFeature: the Mac admin app's server side, built only on the admin instance |
| `party` | The party feature: "party party" on the kiosk, in the app or any chat (docs/fastpath.md) |
| `smarthome_glide` | The light mode "Colour glide": phrases, tool ``light_glide``, its loop (smarthome/glide.py) |
| `fastpath` | The fastpath feature: an intercept in front of the agent for lights, shopping list, timers, reminders |
| `memo` | The memo feature: a long voice message (or one starting with "memo"/"Notiz", or `/memo <text>`) is split |
| `learned` | The learned feature: weekly "What Jarvis learned" card, `/learned`, the `learned_review` chat tool |
| `birthdays` | The birthdays feature: contacts birthdays, gift ideas, reminders (7 days ahead and on the day) |
| `findphone` | The findphone feature: `find_phone` tool, `/findphone`, `POST /devices/ring` and `/devices/ring/stop` |
| `health_weekly` | One calm weekly health card: steps, sleep and activity of the last 7 days next to the 7 before |
| `recipe_drafts` | Recipe drafts in chat: a compact confirm card (Save / Discard, or Update / Keep both for a duplicate) for |
| `notes` | The notes feature: quick notes (#tags, pin), an optional daily journal line, full-text search |
| `paperwork` | The paperwork feature: scan a letter (app scanner, share sheet or a chat attachment), confirm the extracted |
| `lists` | The lists feature: named checklists (packing list, films to watch, gift ideas, gym plan) |
| `workouts` | The workouts feature: gym logging in this instance's own ``<data_dir>/workouts.db`` (never a share point), |
| `mealplan` | The meal plan feature: Sunday proposal card, Kitchen → Week in the app (``/api/v1/kitchen/mealplan``), |
| `mail_triage` | The mail triage feature (R36): the app's Post tab |
| `smarthome_auto` | SmarthomeAutoFeature: lights on when you arrive home after dark, off when you leave |
| `smarthome_groups` | Light group aliases from chat: tool ``light_group`` and ``/lightgroup`` (smarthome/groups.py) |
| `plugs` | The plugs feature: Shelly smart plugs (tools plug_status/plug_set, `/plug`, GET/POST /api/v1/plugs) |
| `mail_auto` | MailAutoFeature: the mail automations (service.py) on top of mail triage. Listens to the mail events on |
| `travel_auto` | TravelAutoFeature: travel blocks, morning commute check, trip prep and birthday gift prep (service.py) |
| `usersettings` | The usersettings feature: Jarvis reads and changes the user's settings from chat (tools settings_get / |
| `inbox` | Chat side of the action inbox: `/inbox` and the `inbox` tool list what waits for a decision and can snooze, |
| `contracts` | The contracts feature: subscriptions and contracts with notice deadlines |
| `claude_login` | ClaudeLoginFeature (R09): notice when Claude's subscription login is gone, and log in again from the app |
| `interests` | The interests feature (C1/C2/C4/C5): `interests.db` per instance, source plugins polled in the background, |
| `devbridge` | The devbridge feature (admin instance only): a two-way inbox between Jarvis and the Claude Code dev |
| `todos_upkeep` | Todo upkeep: archives done todos after 7 days and expires stale automation-created ones (no deletes) |
| `ideas` | The ideas feature: an ideas inbox per instance (`<workspace>/ideas.md`) the developer session reads later |
| `update_canary` | Update canary feature: weekly background check, `/updates`. Admin instance only; off by default |
| `autonomy` | AutonomyFeature: builds the autonomy service (policy + done-log), the usage gate (A32), the phone API |
| `overview` | OverviewFeature: `/status all [group]`, overview_get / automation_set_level, `GET /status/overview` |
| `vault` | Vault feature: the phone API for end-to-end encrypted files (`/api/v1/vault`, docs/app-api.md) |
| `household` | Household feature: always on, needs no configuration (it only reports on what the other features share) |
| `files` | Files feature: the unified Files library for the phone app (`/api/v1/library`, docs/app-api.md "Files") and |
<!-- /auto:features -->

Most other capabilities (kitchen, transit, smarthome, calendar, ...) are wired in directly; all of them use
the same `Feature` contract, and third parties add theirs through entry points ([docs/plugins.md](docs/plugins.md)).

## Privacy and security model

- **Local by default.** Data lives in SQLite and Markdown on your machine. Speech-to-text and text-to-speech run
  locally. Collectors, reminders, the watchdog, the doctor and all widgets are deterministic code without model
  calls. There is no telemetry and no hosted backend.
- **What goes to Claude.** The conversation, the personality/memory prompt files, a short computed context line,
  and tool results the model asks for. Routine messages send only the collected facts for phrasing. Photos are
  re-encoded first, so only the pixels are sent and the file's metadata (position, device, time, comments)
  stays on the machine. Third-party APIs (transit, routing, weather, quotes) receive only the query they need,
  such as an address to route; the weather and the keyless route estimate get a coarse position.
- **Redaction.** Application logs are masked at write time (tokens, passwords, API keys, bearer headers,
  long URL secrets, e-mail addresses, IBANs) and the log files are readable by their owner only. Text that leaves the machine (error notes in chat, debug bundles
  for the debugger agent) additionally loses home folders, coordinates, phone numbers, hardware (MAC)
  addresses and personal config values. That agent is denied access to `.env`, `config.yaml`, `data/`,
  `workspace/` and token files.
- **Secrets.** Secrets live in a git-ignored `.env` or the macOS Keychain, never in the workspace or prompts.
  The repository contains only `*.example*` templates.
- **Network exposure.** The dashboard and app API bind to `127.0.0.1` and are exposed only to your own devices
  through `tailscale serve` (HTTPS on your tailnet). A connectivity watchdog keeps that serve entry in place.
- **Authentication.** Phones pair with a one-time, 10-minute QR code; the server stores only a SHA-256 hash of
  the device token, which the app keeps encrypted with an Android Keystore key and excludes from backups.
  Requests are rate limited per device; file links are HMAC-signed and expire. Discord access is limited to an
  allowlist of user IDs.
- **Roles.** Each instance is an admin or a user. Admin-only commands refuse politely on user instances, system
  notices (errors, security, backup, plan alerts) go to the admin, and the admin's instance overview shows counts
  only, never chat, memory, health or money.
- **Security check and backups.** A nightly local scan (no model) looks for secrets in new files, loose
  permissions, repo leaks and symlinks leaving the workspace. Nightly backups stay on the machine, skip secret
  files, and are restore-tested monthly; an encrypted off-machine copy is optional (docs/backup-offsite.md).
- **Unofficial integrations.** The Lidl Plus sync is off by default and documented as a risk.
- **Least privilege for agents.** Every sub-agent tool call is matched against its rules; unmatched calls need
  confirmation by default. Bash rules match command globs and never match commands containing shell
  metacharacters. Budgets and turn limits apply per task, per day and per instance.

See also [PRIVACY.md](PRIVACY.md).

## Feature tour

**Assistant**

| Feature | What it does |
|---|---|
| Chat and memory | Per-chat Agent SDK sessions, streamed replies, daily reset with summaries into daily notes, memory tools |
| Memory recall | Local fact store over the memory files with a `recall` tool, topic files and profile, nightly upkeep |
| Tool search | A small always-loaded core tool set; the rest is found on demand (`agent.tool_search`) |
| Notifications | Kinds and tiers, quiet hours, digests, deep links, per-tier Android channels ([docs/notifications.md](docs/notifications.md)) |
| Money | Shared expenses, receipt photo to confirm card, monthly report (card + PDF), stats page, quick-add tile |
| Learning | French cards (FSRS), lessons, immersion, vocabulary list with search, Learn widget |
| Lidl Plus (unofficial) | Receipt sync into stock and expenses; off by default ([docs/lidl.md](docs/lidl.md)) |
| Day context | One computed line per day (short night, busy day, …) and a compact glance of todos and next events |
| Todos and reminders | Projects, priority, repeat, timed reminders, quick add, focus top 3 and a chat card with Done buttons; no model calls |
| Briefing | One sectioned card with per-section switches, weekday / weekend / travel variants, parcels and money sections, "Read it to me" |
| Calendar | Google Calendar read access; writes only after confirmation |
| Web | Search (DuckDuckGo by default, Brave or SearXNG) and readable page extraction |
| Media and library | Voice memos, photos and PDFs as input; a categorised file library with Finder link and trash |
| Mail | IMAP IDLE listener that sorts new mail by rules and hands the rest to a mail agent; nightly summary |
| Finance and sport | Portfolio holdings with P/L (Yahoo Finance quotes), favourite clubs' results (OpenLigaDB) |

**Phone app (Android)**

| Feature | What it does |
|---|---|
| Chat | Live SSE stream with resume, cards and buttons, push-to-talk, spoken replies, attachments |
| My day / Home | Day overview with focus todos and the briefing card; Hue rooms, lights and scenes |
| Offline-first | Cached screens with an "as of" marker, one outbox with a sync chip (Retry / Discard), background upload, "needs Tailscale" banner when the server link is down |
| Widgets | Talk to Jarvis (orb, and orb with text line), Next up, Todos, Today, Shopping, Scenes, Rooms, Agents, Messages, Parking, Briefing, Job hunt |
| System integration | Share target, quick settings tile, shortcuts, notifications over its own background connection |
| Sensors | Location sharing with geofences, car Bluetooth events for parking, Health Connect sync |
| Connections | Calendar, contacts, music, home, Hue, mail and health linked from the phone; disconnect deletes the data |
| Apps and Inbox | Six spaces (Household, Papers, Us, Me, On the go, Jarvis), search, one Settings page, one Inbox of everything waiting for you |
| Maps and look | Route-card map preview, map styles, always dark or like the phone, accent colours, English and German |
| Driving mode | Drive screen on car Bluetooth, short answers, held notices, live leave-by notification |

**Home and environment**

| Feature | What it does |
|---|---|
| Smart home | Philips Hue bridge (CLIP v2, mDNS discovery), tools, `/light`, app tab and widgets |
| Weather warnings | Official DWD warnings via Bright Sky, briefing line and alerts above a severity |
| Location | Zones with arrive/leave events, history with retention, pause/resume, OwnTracks or app as source |
| Health | Sleep, heart rate and activity from Health Connect (app) or Zepp; a never-pruned local archive |

**Mobility**

| Feature | What it does |
|---|---|
| Transit | Departures, journeys and leave-by reminders (VRR EFA; HAFAS via transport.rest as alternative) |
| Driving | Travel times with live traffic (TomTom) with a daily request cap and cache |
| Commute | Morning suggestion combining car and public transport to a configured destination |
| Parking | Remembers where the car was parked when the phone disconnects from the car |

**Kitchen**

| Feature | What it does |
|---|---|
| Shopping and stock | Lists, quantities with unit handling, best-before dates, expiring-soon briefing line |
| Recipes | Import from schema.org pages, photos, PDFs or text with a confirm-before-save preview; bulk import folder |
| Barcodes | Scanning in the app with Open Food Facts lookup (cached locally) |

**Agents**

| Feature | What it does |
|---|---|
| Delegation | `delegate`, live status, cancel; questions and approvals as buttons; reply to answer |
| Report cards | Structured `REPORT` block parsed into headline, counts, items and decision buttons |
| Item actions | Per-item buttons that start follow-up tasks, optionally on another agent |
| Auto-answer | Jarvis answers an agent's question when memory settles it (never approvals) |
| Dynamic agents | Helper agents created on request, with model, budget and folder limits and expiry |
| Scheduled delegations | Agent tasks on a schedule; results come back through the normal relay |

**Operations**

| Feature | What it does |
|---|---|
| Dashboard | FastAPI + HTMX panels: plan usage, credits, usage, tasks, todos, health, portfolio, errors; PWA + Web Push |
| Usage and credits | Per-turn usage events, Claude Code log reader, plan-window tracking, extra-usage credit estimate |
| Doctor | Daily integration self-check (calendar, health provider, MCP servers, Claude CLI, credits, disk, …) |
| Error tracking | Grouped error fingerprints, notes for new error kinds, masked debug bundles (`assistant-debug`) |
| Debugger agent | Investigate, fix in a worktree with regression test, apply with readiness check and automatic revert |
| Instances | `jarvis-instances` creates, starts, stops, shares and archives instances (launchd) |
| Roles | Admin and user instances; admin-only commands and panels, system notices routed to the admin |
| Backup | Nightly sqlite backup (7 daily, 4 weekly), monthly restore test, `/backup`, smoke test after start, disk watch |
| Security check | Nightly local scan (no model) for secrets in new files, loose permissions, repo leaks; `/security` |
| Regression set | Weekly dry run of sample requests through the real agent; reports only changes in tool choice |
| Feedback | Thumbs on replies; a weekly model review of the thumbs-down turns, to the admin only |
| Night shift | Opt-in overnight repo work on a branch, merge or discard in the morning |
| Dev inbox | Admin-only, off by default: hints and tasks from the phone to the dev session (`/dev`, `scripts/dev_inbox.py`) |
| Self-update | App update check and install from the server (`GET /app/update`) |
| Messages | Messages and todos between household instances with delivery and read receipts |

## Tech stack

| Area | Technology |
|---|---|
| Runtime | Python 3.12+, asyncio, [uv](https://docs.astral.sh/uv/), Pydantic settings |
| Agent | [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) driving the Claude Code CLI; in-process MCP servers |
| Channels | discord.py (Components V2 cards, slash commands); own JSON + SSE app API |
| Web | FastAPI, Uvicorn, Jinja2, HTMX; PWA with Web Push (pywebpush, VAPID) |
| Storage | SQLite (WAL where shared), Markdown files for personality and memory |
| Speech | mlx-whisper (speech-to-text, Apple Silicon), Piper TTS, ffmpeg |
| Integrations | httpx, Google Calendar API (OAuth), IMAP IDLE, Philips Hue CLIP v2, VRR EFA / HAFAS, TomTom, Open-Meteo, Bright Sky, Open Food Facts, OpenLigaDB, Yahoo Finance |
| Android | Kotlin, Jetpack Compose (Material 3), Jetpack Glance, WorkManager, OkHttp + SSE, Health Connect, ML Kit code scanner, osmdroid; minSdk 29 |
| Operations | macOS launchd, Tailscale (`tailscale serve`), optional pywebview desktop window |
| Quality | pytest + pytest-asyncio, ruff (lint + format), JUnit for the Android app |

## Getting started

### Requirements

- macOS (Apple Silicon recommended), Linux, or Docker; native Windows is untested. The project is developed
  and run on macOS. [docs/platforms.md](docs/platforms.md) has the support matrix, every dependency outside
  `uv sync`, install paths per OS (`Brewfile`, `scripts/bootstrap/linux.sh`, `scripts/bootstrap/windows.ps1`,
  `Dockerfile` + `docker-compose.yml`) and a guide for moving a Mac setup to a Linux box.
- Python 3.12+ and [uv](https://docs.astral.sh/uv/).
- A Claude login for the OS user that runs the service (`uv run jarvis-claude auth status`; the Claude Code
  CLI ships inside the Agent SDK), or an API key. Node.js only for sub-agents with npx/node MCP servers.
- Optional: ffmpeg (voice), Tailscale (phone access), a Discord bot token, the Android SDK (app).

### Quick start

```sh
git clone https://github.com/<you>/personal_claude_assistant.git
cd personal_claude_assistant
uv sync
cp config.example.yaml config.yaml          # enable the features you want
cp .env.example .env                        # tokens and keys
cp agents.example.yaml agents.yaml          # optional: sub-agents
cp -r workspace.example workspace           # personality and memory
uv run assistant -v
```

`config.example.yaml` documents every option inline; each feature is off or harmless until configured.
Discord bot creation and Claude access are described step by step in [docs/setup.md](docs/setup.md).

### Run as a service

```sh
python3 scripts/install_service.py          # single instance from the repo (launchd on macOS, systemd user
                                            # unit on Linux; restarts on crash)
```

or, for one instance per household member:

```sh
uv run jarvis-instances new alice           # folder, port and service (launchd/systemd) from the templates
uv run jarvis-instances start alice
uv run jarvis-instances share kitchen alice bob --apply
```

See [docs/instances.md](docs/instances.md). Docker instead: `docker compose up -d`
([docs/platforms.md](docs/platforms.md#docker)).

### Pair the phone

1. Set `app.enabled: true` and `dashboard.public_url` (your `tailscale serve` HTTPS URL).
2. Build and install the app: see [android/README.md](android/README.md) (`./gradlew assembleDebug`).
3. Run `uv run app-pair` (or `/app pair` in Discord) and scan the QR code in the app.

Other helpers: `uv run calendar-auth` (Google OAuth), `uv run owntracks-setup`, `uv run health-export`,
`uv run assistant-debug` (masked debug bundle).

## Extending it

- **Features / plugins:** subclass `Feature` and contribute tools, commands, API routes, dashboard panels,
  briefing collectors, background tasks or doctor checks. Publish it under the entry-point group
  `personal_claude_assistant.features`. See [docs/plugins.md](docs/plugins.md).
- **Sub-agents:** add a Claude Code project folder to `agents.yaml` with its tools, MCP servers, rules, budgets
  and an optional `card` describing typical tasks, report keys and item actions. See
  [agents.example.yaml](agents.example.yaml).
- **Personality and skills:** edit the Markdown files in `workspace/`; they are loaded into the system prompt.
- **Phone clients:** the app API is documented in [docs/app-api.md](docs/app-api.md).

## Quality

- About **1,500 pytest tests** (`uv run pytest -q`), fakes only and no real network, plus about 110 JVM unit
  tests in the Android app (`./gradlew testDebugUnitTest`).
- An **offline boot test** (`tests/test_app_boot.py`) runs the real wiring phases on a feature-complete config
  to catch integration regressions that unit tests miss.
- `uv run ruff check . --fix && uv run ruff format .` on every change; type hints throughout.
- `scripts/readme_refresh.py` regenerates the auto blocks (feature table, stats, version marker) in this
  README; `--check` reports stale blocks. A 0.x version bump fails `tests/test_readme.py` until the README is
  refreshed and its Architecture section reviewed.
- No CI pipeline yet; tests and lint run locally.

### Documentation

| Document | Content |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, message flow, delegation, concurrency, storage |
| [docs/setup.md](docs/setup.md) | Installation, Discord bot, Claude access |
| [docs/instances.md](docs/instances.md) | Several instances, roles, run slots, share points, messages |
| [docs/updating.md](docs/updating.md) | Updating a server with one command, extras, going back |
| [docs/notifications.md](docs/notifications.md) | Notification kinds and tiers, quiet hours, digests, routing, language |
| [docs/lidl.md](docs/lidl.md) | Lidl Plus receipt sync (unofficial): risks, setup, matching |
| [docs/platforms.md](docs/platforms.md) | macOS/Linux/Windows/Docker: support matrix, dependencies, migration |
| [docs/app-api.md](docs/app-api.md) | Companion app API (`/api/v1`) |
| [docs/plugins.md](docs/plugins.md) | Writing a feature or plugin |
| [docs/debugger.md](docs/debugger.md) | Instructions for the debugger agent |
| [docs/nightshift.md](docs/nightshift.md) | Night shift: Claude Code improves the repo in a worktree while you sleep |
| [android/README.md](android/README.md) | Building and using the Android app |
| [PLAN.md](PLAN.md) | Design notes and roadmap |

## Roadmap

- Continuous integration for the Python and Android test suites.
- More channels behind the existing channel interface.
- More built-ins moved onto the `Feature` plugin interface.
- Health trend analysis once enough history exists.
- After 0.5: developer verification for sideloaded apps, an off-machine backup, a Play internal track,
  a Raspberry Pi as always-on host, Spotify/TomTom/Claude login from the app, push without a permanent notification.

## License

Copyright (C) 2026 FloHimself5

Licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only). You may use, modify and
share it freely, including commercially, as long as any distributed or network-hosted version, including your
changes, is released under the AGPL too.

**Commercial license:** if you want to use this in a closed-source product or service, a separate commercial
license is available on request. Open an issue on GitHub to get in touch.

## Acknowledgements

Built on the [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) and Claude Code by
Anthropic. Uses open data and services from Open Food Facts, Open-Meteo, Bright Sky (DWD), OpenLigaDB and
transport.rest, and the open-source projects Whisper / mlx-whisper and Piper.
