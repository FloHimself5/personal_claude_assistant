# Architecture

This document describes how personal_claude_assistant is put together: the components, how a message flows
through them, how sub-agents are supervised, how several instances share one machine, and the design decisions
behind it. For the companion app protocol see [app-api.md](app-api.md); for instances see
[instances.md](instances.md); for writing features see [plugins.md](plugins.md).

## 1. Overview

One instance is one Python process (asyncio) that owns:

- **Channels**: adapters that turn platform events into `IncomingMessage`s and render `OutgoingMessage`s and
  `Card`s (the companion app, which also carries the kiosk; Discord, optional).
- **Router**: allowlist, direct `/commands`, and one model turn at a time per conversation.
- **Master agent**: one Claude Agent SDK session per chat, with the workspace as its working directory and a set
  of in-process MCP tool servers.
- **Delegation**: a registry of Claude Code project folders and a job manager that runs each task as its own SDK
  session under a permission bridge.
- **Feature services**: one package per capability (calendar, kitchen, smarthome, transit, …), each with its
  own config model, store, tools, commands and API routes.
- **Background services**: routines, reminders, watchdogs, listeners and self-checks, most of which make no
  model calls.
- **Web server**: FastAPI app serving the dashboard (HTMX) and the app API (`/api/v1`, JSON + server-sent
  events), bound to `127.0.0.1` and exposed to the owner's devices through `tailscale serve`.

```mermaid
flowchart TB
    subgraph Channels
        D[discord_ch<br/>messages · cards · slash commands]
        A[app_ch<br/>AppLog in SQLite · SSE]
    end
    subgraph Core
        R[Router]
        M[MasterAgent]
        S[(SessionStore)]
        P[Prompt builder]
        GU[Workspace guard]
        NF[FanoutChannel 'notify']
    end
    subgraph Tools["MCP servers (in-process)"]
        T1[memory · web]
        T2[todos · calendar · files · library]
        T3[feature tools<br/>home · transit · driving · kitchen · location · …]
        T4[tasks: delegate · status · cancel]
    end
    subgraph Delegation
        JM[JobManager]
        BR[ChatBridge<br/>questions · approvals · results]
        LJ[LiveJobs]
        WD[Watchdog]
    end
    D & A --> R --> M
    M --> S
    M --> P
    M --> GU
    M --> T1 & T2 & T3 & T4
    T4 --> JM --> BR --> NF
    JM --> LJ
    WD --> LJ
    NF --> D & A
```

## 2. Startup and wiring

`main.py` resolves the instance (`--instance` or `JARVIS_HOME`), takes a single-instance lock (non-blocking
`flock` on a pid file) and runs four wiring phases:

1. **Core** (`wiring/core.py`): channels, proactive routing (`notify`), error tracking, stores, core services.
2. **Tools** (`wiring/tools.py`): delegation and the per-turn MCP server chain (tools that need to know which
   chat they serve, e.g. to post cards there), credits, routine store, alert sender.
3. **Assemble** (`wiring/assemble.py`): feature services, the `MasterAgent`, routines, and the `Router` with its
   direct commands.
4. **Run** (`wiring/run.py`): start channels and background tasks, wait for a stop signal or crash, shut down in
   reverse order.

Built-in features are constructed by small `_make_<feature>` builders; third-party features implement the
`Feature` contract (`core/feature.py`) and are discovered through the entry-point group
`personal_claude_assistant.features`. Every contribution point (prompt fragment, MCP servers, commands, API
routes, dashboard panels, briefing collectors, background tasks, doctor checks, hooks) defaults to a no-op. A
contribution that raises is logged and skipped; a name clash with a built-in keeps the built-in.

`tests/test_app_boot.py` runs these four phases offline against a feature-complete temporary config, so a
wiring regression (missing route, tool or command; wrong argument) fails the test suite.

## 3. A conversation turn

1. A channel builds an `IncomingMessage` (channel name, chat id, user id, text, attachments, reply reference).
2. The router drops messages from users outside the allowlist, transcribes voice attachments locally, and
   answers `/commands` directly without a model turn.
3. Otherwise it takes the chat's turn. Messages that arrive while a turn is running are batched into the next
   turn instead of starting parallel ones.
4. In multi-instance mode the turn also takes a cross-process **run slot** (section 6) and checks the instance's
   daily soft budget.
5. `MasterAgent` resumes the chat's SDK session. The system prompt is built from the workspace files
   (`IDENTITY.md`, `SOUL.md`, `USER.md`, `AGENTS.md`, `TOOLS.md`) and frozen per session so the prompt cache
   stays warm. A fresh session's first turn carries a `<memory_context>` block: `memory/profile.md` (under
   1.5k chars), `memory/open.md` and today's/yesterday's notes; everything else is found with `recall`. A short
   computed context line and a glance block (open todos, next events) save tool round trips for ordinary questions.
6. Replies stream: a `StreamWriter` edits the reply message in place on channels that support it (Discord
   edits; SSE events in the app).
7. Usage per turn (tokens, API-equivalent cost, model) is recorded in `state.db` and drives the dashboard,
   the daily budget and plan-usage alerts. If the chat asked for spoken replies, audio is synthesised locally
   (Qwen3 voice or Piper) after the text was posted.

Sessions reset daily at a configured hour, after 20 turns and after 60 minutes idle (all configurable): longer
conversations are summarised into daily notes first. If the summary call fails, the session is kept and tried again.

**Memory** (`memory/` package) is Markdown in the workspace plus a local index:

- `memory/store.py`: a SQLite fact store (`memory/facts.db`, FTS5 with a LIKE fallback) over daily notes,
  conversation summaries, archived notes, `open.md` and the topic files, reindexed incrementally (mtime, then
  hash). Facts carry source, date, tier (profile/project/episodic/archive), confidence and tags. The `recall`
  tool (always loaded) returns short dated snippets; `remember` also writes a fact row. Nothing leaves the
  machine except the snippets the model asks for.
- `memory/topics.py`: long-term memory in `memory/people|places|preferences|projects.md` plus a short
  `memory/profile.md`. A hand-kept `MEMORY.md` is split into these once (backup in `memory/archive/`);
  afterwards `MEMORY.md` is a generated index.
- The nightly **memory upkeep** does dedupe, archiving, the index and reindexing locally. One model call
  condenses only the diff (notes not seen before, facts saved since, and the topic facts they touch, found in
  the fact store) into profile, topic additions/removals and open follow-ups. Removals are limited to the
  touched facts, the profile is capped, a failed call changes nothing and is retried after the usage limit.
- `memory/recall_eval.py` scores recall@k with no model call (`tests/test_recall_eval.py`,
  `scripts/recall_eval.py` for a real workspace, read-only, printing only the score and missed ids).
- `core/tool_watch.py` counts ToolSearch use (which deferred tool followed) and "can't" replies without any
  tool call; `/tools stats` (admin) shows the last 7 days for tuning `DEFAULT_CORE_TOOLS`.

## 4. Delegation

### Registry

`agents.yaml` lists project folders that are also used with Claude Code directly. Each entry defines the
folder, model (optionally per task mode), built-in tools, MCP servers (the folder's own `.mcp.json` and local
scope; user-level connectors are not loaded), ordered permission rules, turn and budget limits, and an optional
`card` that tells the master what the agent does, what context it needs and how its report is shaped.
Additional helper agents can be created on request (`DynamicAgents`) within fixed model, budget, folder-root
and file-size limits; they expire when unused.

### Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: slot free (delegation.max_concurrent, run slot)
    running --> waiting: question / confirm
    waiting --> running: user answers (button or reply)
    running --> done
    running --> failed
    queued --> cancelled
    running --> cancelled
    waiting --> cancelled: user / watchdog
    queued --> interrupted: process stops
    running --> interrupted: process stops (after a short grace)
    waiting --> interrupted: process stops
    interrupted --> queued: next start (queued, waiting, or on_restart rerun)
    interrupted --> cancelled: on_restart drop / user drops
```

- `JobManager` starts each task as a separate `ClaudeSDKClient` with `cwd` set to the agent folder and a
  `can_use_tool` callback. The SDK session id is stored as soon as it is known, so an interrupted job can
  continue after a restart.
- **Restarts.** Jobs live in the `jobs` table of `data/state.db` (status, attempts, last checkpoint = the last
  progress note or tool step, the status a restart interrupted, the run's prompt). On SIGTERM the manager
  starts no new run, waits up to 10 s for running jobs to finish, then marks every active job `interrupted`
  with its previous status (a crash: the next start does the same). Once the channels are up, recovery runs:
  - **queued**: started again with its stored prompt (it never ran: safe);
  - **waiting** (approval or question): its session continues; the tool did not run, so the agent asks again
    and the new prompt is posted (an old button still answers it once the job waits again);
  - **running**: the agent's `on_restart` in `agents.yaml`: `rerun` (safe to repeat: continue the session,
    else start from scratch), `ask` (default: a card with **Retry** / **Drop**, durable buttons that also
    work after another restart) or `drop`.
  - At most 2 runs per request (`attempts`): an interrupted job past that, one older than 6 h, one over
    budget or of a removed agent gets the Retry / Drop card instead. Each job gets the card once, and a
    status check before every start means no job runs twice.
  - `recovery` (`requeued`, `resumed`, `rerun`, `interrupted`, `dropped`) shows in the live status
    (`GET /jobs`), the app's agents strip, the dashboard's tasks list and the admin console's jobs list.
- **Permission bridge.** Every tool call is matched against the agent's rules (first match wins):
  `allow`, `confirm` (buttons in the chat) or `deny`; no match falls back to `delegation.default_action`.
  Rules can require paths inside the agent folder, and Bash rules match command globs but never a command
  containing `;`, `&`, `|`, `$`, backticks, redirects or `..`.
- **Questions.** Agents get an `ask_user` tool. `ChatBridge` posts questions and approvals to the origin chat
  with an `[agent · id]` prefix; the user answers with a button or by replying. When memory already settles a
  question, Jarvis can answer it (`auto_answer`); permission questions always go to the user.
- **While waiting**, a job gives its run slot back, so a pending approval never blocks other instances.
- **Live state.** `LiveJobs` tracks activity and counters from the SDK stream (zero tokens) for the app's
  agents strip and widget.
- **Watchdog.** Re-posts an unanswered prompt after a few minutes, cancels jobs that wait too long or show no
  activity, and reports each action through the notify path.

### Report cards

Agents end their final message with a fenced `REPORT` block (`status`, `headline`, `counts`, `actions`,
optional `items`, …). The parser turns it into a card with number tiles, a headline and up to five item rows
with decision buttons defined in the agent's `card.item_actions` (filter expressions, follow-up goals, routing
to another agent, automatic follow-ups). A finished task with nothing to decide is posted as one quiet line.

## 5. Proactive messages

Routines, reminders, alerts, job results and messages from other instances are posted to the channel name
`notify`. `FanoutChannel` resolves `notify.target` (`discord`, `app` or `both`) on every post, so pairing the app
later takes effect without a restart and an unusable channel falls back to the next one. A one-shot button
answered in one channel is closed in the others.

Each post carries a notification kind and tier; `core/noticegate.py` holds items during quiet hours or driving and
collects low-tier ones into digests ([notifications.md](notifications.md)). System notices of a user instance go to
the admin instance ([instances.md](instances.md)).

### Background services

| Service | Model calls | What it does |
|---|---|---|
| Routines | one small call per message | Briefing, wrap-up, weekly review; collectors gather facts in code |
| Memory upkeep | one call per night (only when there are new notes) | Condenses the new notes into profile and topic files |
| Reminders | none | Todo deadlines and a morning list |
| Delegation watchdog | none | Stuck-job reminders and cancellation |
| Doctor | none | Daily integration checks; posts only on failure and recovery |
| Connectivity | none | Tailscale and `tailscale serve` health, stale phone location |
| Warnings, transit leave-by, location events | none | Alerts from external data |
| Mail listener | only for mail the rules don't cover | IMAP IDLE, batch sort by rules, rest to the mail agent |
| Nightly self-check | debugger agent runs | Diagnoses top recent errors, prepares fixes, one summary card |
| Discord board | none | Auto-edited status message and daily usage chart |
| Backup | none | Nightly backup of databases, memory, config and documents with rotation, monthly restore test, smoke test after start, disk watch |
| Security check | none | Nightly local scan for secrets, loose permissions and repo leaks in new files |
| Regression set | one cheap dry run per request, weekly | Admin only; reports only when tool choice changed |
| Feedback review | one call per week | Thumbs-down turns, redacted, to the admin; skipped without feedback |
| Lidl sync | none (optional bare-name call) | Off by default; nightly receipt import ([lidl.md](lidl.md)) |

## 6. Several instances on one machine

```
<root>/
  instances.yaml               registry: name, port, colour, members of each share point
  limits.yaml                  max_concurrent_turns (global)
  shared/locks/slot-<n>.lock   run slots
  shared/kitchen/ home/ messages/ ideas/ expenses/ mealplan/ ...   share points
  shared/app/                  the phone app this machine offers
  instances/<name>/            config.yaml · agents.yaml · .env · workspace/ · data/
```

- **Isolation.** Each instance has its own process, folder, dashboard port, service, logs, memory, library,
  sessions, device tokens and usage. Nothing is shared unless listed under a share point.
- **Run slots.** All instances use one Claude subscription and therefore one set of rate limits. Every Claude
  run (chat turn, routine phrasing, summary, sub-agent job) holds one of N slot files with `fcntl.flock`;
  N is re-read from `limits.yaml` on every acquire. After 20 seconds of waiting, the chat shows a notice. Locks
  are released by the kernel if a process dies, so a crash never leaks a slot.
- **Daily soft budget.** Per instance, from recorded usage since local midnight: once reached, chat still
  answers with a notice, new sub-agent jobs and scheduled model runs are skipped.
- **Share points.** `kitchen` (one `kitchen.db`, rows record which instance added them), `home` (one Hue
  bridge key), `mealplan`, `expenses`, `contracts`, `jokes`, `us` (one database each), `messages` (a mailbox database for messages and todos between instances, with delivery and read
  receipts) and `ideas` (one Markdown file, symlinked into each member's workspace and allow-listed in the
  workspace guard as a single file). `jarvis-instances share` migrates existing data with a backup first.
- **Cross-instance writes** go through the shared mailbox; no instance writes another instance's `state.db`.

## 7. Storage and concurrency

| Store | Content |
|---|---|
| `data/state.db` | sessions, jobs, todos, usage events, error groups, library index, routines |
| `data/app.db` | companion app message log (SSE replay) and paired devices |
| `data/kitchen.db` (or shared) | products (barcode lookups), stock, shopping list, recipes, cook log |
| `data/health/health.db` | health archive (summaries never pruned; intraday detail by retention) |
| `shared/messages/messages.db` | messages between instances |
| `workspace/` | personality, memory topic files and profile, daily notes, plans (Markdown); `memory/facts.db` index |

- **Locked connections.** `util/db.py` wraps a SQLite connection in an `RLock` and materialises every result,
  so no cursor escapes the lock. This matters because FastAPI runs sync dependencies in a thread pool while the
  asyncio loop uses the same stores; unsynchronised sharing can corrupt connection state.
- **Cross-process databases** use WAL mode with a busy timeout, so two instances can write the shared kitchen
  database.
- Schema changes are additive and applied on start (e.g. new columns via `ALTER TABLE`), so older databases keep
  working without a migration step.

## 8. Security boundaries

- **Roles:** an instance is admin or user; the admin operates other instances through counts only and never reads their data ([instances.md](instances.md)).
- **A shared screen** is a device with its own role: its routes and tools are allow-lists, everything else is denied
  ([kiosk.md](kiosk.md), [app-api.md](app-api.md#kiosk)).
- **Who can talk to it:** Discord user allowlist; paired app devices (bearer token, SHA-256 hash at rest,
  per-device rate limits, a global lockout after repeated failed token checks); dashboard token.
- **Where it is reachable:** `127.0.0.1` only; remote access through the owner's tailnet (`tailscale serve`).
- **What the master can touch:** file tools only inside `workspace/` (a `PreToolUse` hook resolves symlinks
  before checking) plus explicitly listed single files; no shell; MCP tools that ask for confirmation before
  writes to external systems such as the calendar.
- **What sub-agents can touch:** their own folder, their own MCP servers, their rules; unmatched tool calls
  need confirmation by default; per-task, per-day and per-instance budgets.
- **What leaves the machine:** model requests through the Claude Code CLI; narrowly scoped requests to the
  integrations the owner enabled ([data-flows.md](data-flows.md) lists each one and what it carries). Logs are redacted at write time; the debugger agent works from masked bundles
  and is denied access to secrets and personal data.

## 9. Self-repair

1. Errors are grouped by fingerprint in `state.db`; a new error kind produces a rate-limited note with an
   **Investigate** button.
2. Investigation builds a masked debug bundle and starts the `debugger` agent read-only. **Prepare fix** runs it
   in a git worktree outside the repo; it must add a regression test, and the fix is committed only if the
   assistant's own `pytest` run in the worktree passes.
3. **Apply** merges the fix and restarts the service. `bootguard.py` (stdlib only, imported before the app)
   counts starts while a fix is pending; if the app does not report healthy in time, it reverts the merge and
   exits so the service manager starts the previous code, even when the new code fails on import.
4. A nightly self-check runs this pipeline for the top errors of the last 24 hours (one instance at a time per
   machine) and posts one summary card. Nothing is ever pushed.

## 10. Testing strategy

- Unit tests per feature (`tests/test_<feature>.py`) with fakes for channels, the agent and all network
  clients; no test touches the network.
- The offline boot test exercises the real wiring end to end.
- The Android app has JVM unit tests for its pure logic (widget logic, notification rules, payloads, health
  math, …).

## 11. What the model sees

The system prompt is static (base prompt, persona files, feature fragments), so Claude's prompt cache stays valid across
turns. Everything that changes lives in the user turn: the `<memory_context>` block of a fresh session, then on every
turn the day facts line and the `[glance: ...]` block. Memory itself is described in section 3.

Scores of interests, the "Jarvis did" log and digests are computed locally and stay out of the prompt; Claude sees only
the few interest names or card texts a reply needs.

## 12. Design decisions

All parts of one instance and what it shares:

```mermaid
flowchart LR
    subgraph Clients
        APP[Android app<br/>chat, widgets, tiles]
        KI[Kiosk page<br/>own device role]
        DC[Discord<br/>optional]
        WEB[Dashboard / PWA]
        ADM[Mac admin app]
    end

    subgraph Instance["One instance (own process, folder, data)"]
        direction LR
        API[Web server<br/>/api/v1 · /kiosk · /admin · SSE]
        CH[Channel adapters<br/>app · discord]
        R[Router<br/>allowlist · commands · per-chat lock]
        FP[Fast path<br/>local EN/DE intents, no model]
        MA[Master agent<br/>Claude Agent SDK]
        G[Workspace guard<br/>PreToolUse hook]
        T[In-process MCP tools<br/>one set per feature]
        D[Delegation<br/>jobs · approvals · watchdog]
        BG[Background services<br/>routines · reminders · checks]
        AUT[Autonomy policy<br/>levels · undo · log]
        N[Notices<br/>routing · quiet hours · digests]
        DB[(SQLite)]
        WS[[workspace/<br/>personality + memory]]
    end

    subgraph Agents["Claude Code project folders"]
        A1[agent A]
        A2[agent B]
    end

    subgraph Shared["Shared across instances"]
        SL[Run slots]
        SP[(Share points<br/>kitchen · meal plan · home · money · messages ...)]
        AU[(Admin audit log)]
    end

    APP & KI & WEB & ADM --> API
    API --> CH
    DC --> CH
    CH --> R --> MA
    R -- unambiguous command --> FP --> T
    API -. admin actions .-> AU
    MA --> G --> WS
    MA --> T
    MA --> D --> A1 & A2
    D -- questions, approvals --> N
    BG --> AUT --> N --> CH
    T --> DB
    T --> SP
    MA & D -. acquire .-> SL
    MA --> CL([Claude via the bundled Claude Code CLI])
```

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
  process, port, service and logs. Only the Claude login and explicitly opted-in share points are shared.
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
  backups ([vault.md](vault.md)).
- **Workspace guard.** A `PreToolUse` hook locks the master agent's file tools to its workspace, with symlinks
  resolved; individual extra files can be allow-listed. The master has no shell.

## 13. Tech stack

| Area | Technology |
|---|---|
| Runtime | Python 3.12+, asyncio, [uv](https://docs.astral.sh/uv/), Pydantic settings |
| Agent | [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) driving the Claude Code CLI; in-process MCP servers |
| Channels | discord.py (Components V2 cards, slash commands); own JSON + SSE app API |
| Web | FastAPI, Uvicorn, Jinja2, HTMX; PWA with Web Push (pywebpush, VAPID) |
| Storage | SQLite (WAL where shared), Markdown files for personality and memory |
| Speech | mlx-whisper (Apple Silicon) or faster-whisper, Piper or Qwen3-TTS, openWakeWord (kiosk), ffmpeg |
| Kiosk | One page of plain JavaScript, WebGL orb, strict CSP, no external requests |
| Integrations | httpx, Google Calendar API (OAuth), IMAP IDLE, Philips Hue CLIP v2, VRR EFA / HAFAS, TomTom, Open-Meteo, Bright Sky, Open Food Facts, OpenLigaDB, Yahoo Finance |
| Android | Kotlin, Jetpack Compose (Material 3), Jetpack Glance, WorkManager, OkHttp + SSE, Health Connect, ML Kit code and document scanner, osmdroid; minSdk 29 |
| Operations | launchd (macOS) or systemd (Linux), Tailscale (`tailscale serve`), Docker image, optional pywebview window |
| Quality | pytest + pytest-asyncio, ruff (lint + format), JUnit for the Android app |
