# personal_claude_assistant — Plan

A small, self-hosted, Python-based **master assistant** reachable via **Discord** (later **WhatsApp**), built on the
Claude Agent SDK. It talks to you, does small things itself (web lookups, calendar), and **delegates real work to
your existing Claude project agents** by starting Claude sessions in their folders. Small core, everything else
added as plugins. Intended as a lightweight, self-built alternative to frameworks like OpenClaw.

> Personal configuration (your agents, personality files, memory, IDs, tokens) lives in git-ignored files —
> see §10 "What stays private".

## 0. Status (updated as work lands)

Current release: 0.4.17 (0.5 in preparation). Design details live in the sections below and in `docs/`.

Done before 0.4:
- Phases 1-5: Discord bot, personality/memory files, per-chat sessions, delegation to project agents (`agents.yaml`,
  allow/confirm/deny rules, approvals as buttons), Google Calendar, service install (launchd/systemd).
- Extras: todos and reminders, usage tracking, dashboard (FastAPI + HTMX, PWA), routines, portfolio, voice and
  photo intake, kitchen, transit, driving, Hue, location, health, debugger agent, doctor, error tracking,
  several instances with share points, the `Feature` plugin framework, the Android companion app, Spotify,
  learning (French), shared expenses and the "Us" share point.

Done in 0.4.x (see `CHANGELOG.md`):
- Notifications v2: kinds and tiers, quiet hours, digests, deep links, app notification channels (`docs/notifications.md`).
- Connections from the phone: calendar sync and writes, contacts, music control, set home, Hue pairing, mail wizard,
  zones-only location without a permanent notification; More tab, Inbox (`GET /api/v1/inbox`), Setup card.
- Roles admin/user per instance (admin-only commands, system notices to the admin, admin panels in the app).
- Memory: stable system prompt, SDK tool search with a small core tool set, local fact store with `recall`,
  topic files and profile, recall eval.
- Money: receipt photo to confirm card, shopping-trip expense offer, monthly report (card, PDF, stats page);
  Learn vocabulary list; briefing v2; maps (route card preview, map styles); Appearance; driving mode and live leave-by.
- Lidl Plus receipt sync (unofficial, off by default; `docs/lidl.md`).
- Ops: nightly local backup with restore test, smoke test after start, disk watch; nightly security check;
  weekly tool-choice regression set; thumbs feedback with a weekly review; night shift; app self-update;
  log and error redaction; one `VERSION` file for server and app.

Next, after 0.5:
- Developer verification for sideloaded apps (Android's new rules for apps outside the Play Store).
- Presence (who is home) as an input for the briefing and the smart home.
- Off-machine encrypted backup (the local backup is done; the copy elsewhere is not).
- Google Play internal test track for the app.
- Raspberry Pi as an always-on host (long-term goal; Linux/systemd/Docker paths exist, see `docs/platforms.md`).
- Spotify, TomTom and Claude login from inside the app instead of on the server.
- Push without a permanent notification (the app keeps an SSE connection; a UnifiedPush/FCM route would drop it;
  the old Web Push route on the Android PWA never worked).

Open from earlier plans:
- Health data: the Zepp cloud API is unofficial; Health Connect through the app is the supported route.
- More agents (JobHunt, FotoOrganizer). Later: health patterns, price alerts, email draft replies, monthly look back.

## 1. Scope

**v1:**
- Chat with the assistant (personality + memory) on Discord
- Web search / look things up
- Read your calendar
- **Delegate tasks to project agents** and report results back

**Later (designed for, not built yet):**
- Voice notes → text
- WhatsApp channel
- Reminders, scheduled jobs (e.g. "every morning: let the email agent sort new mail"), proactive check-ins
- More integrations, memory search, cost tracking

## 2. Guiding decisions

| Decision | Choice | Why |
|---|---|---|
| Language | Python 3.12+, `uv` for deps | Good async ecosystem |
| Agent runtime | **Claude Agent SDK** (`claude-agent-sdk`) | Same engine as Claude Code: tool loop, MCP, sessions, compaction, **and it can load a project's `CLAUDE.md`, settings and MCP servers** — exactly what sub-agents need |
| First channel | **Discord** (`discord.py`) | Official, stable bot API; **threads** give each delegated job its own conversation |
| Storage | SQLite (state) + Markdown files (memory/personality) | Simple, inspectable |
| Extensibility | Plugin system + MCP servers + skills + agent registry (§4) | Add features without touching the core |
| Where it runs | **The machine where your agents live** (launchd/systemd service) | Agents need local files, the OS keychain and their local MCP configs |

## 3. Sub-agents: the master delegates (core feature)

### What a "project agent" is
A **folder** you already use with Claude Code: it has a `CLAUDE.md` (instructions), optionally session notes /
logs (state), and its own tools (scripts, project- or local-scope MCP servers, skills, permissions).

Key idea: **the master doesn't need to know how an agent works.** It starts a fresh Claude session with
`cwd` = the agent's folder and that folder's settings, so the agent reads its own `CLAUDE.md` / notes and uses
its own MCP servers — exactly like opening Claude Code in that folder.

### Agent registry (`agents.yaml`, git-ignored; template: `agents.example.yaml`)
Explicit list (no auto-scanning of your disk, so the master can only reach what you allow):

```yaml
agents:
  email:
    path: ~/projects/email-sorter
    description: Sorts the inbox into folders by rules.md; logs every move. Cannot send mail.
    model: sonnet
    allowed_tools: [Read, Edit, Write, "mcp__mail-organize__*"]
    confirm_before_start: true        # master asks you before launching
  photos:
    path: ~/projects/photo-organizer
    description: Analyzes, groups and sorts photo folders.
    model: sonnet
    permission_mode: acceptEdits
    allowed_tools: [Read, Write, Edit, Bash, Glob, Grep]
    max_turns: 200
```

### Master's delegation tools (plugin `delegation`)
| Tool | What it does |
|---|---|
| `list_agents()` | Names + descriptions from `agents.yaml` (also put into the master's system prompt) |
| `delegate(agent, task, resume=false)` | Starts a background job; returns `job_id`. Creates a Discord **thread** for the job |
| `job_status(job_id)` / `list_jobs()` | Running / waiting-for-input / done / failed, last activity, cost so far |
| `send_to_job(job_id, message)` | Follow-up or answer to a job's question (resumes that session) |
| `cancel_job(job_id)` | Stops it |

### How a delegated job runs
1. `delegate` builds `ClaudeAgentOptions(cwd=agent.path, setting_sources=["user","project","local"],
   model, allowed_tools, max_turns, can_use_tool=approval_bridge)` and a prompt:
   > *"You were started by the user's personal assistant. Follow this folder's CLAUDE.md (and session notes) as in
   > a normal session. Task: … When done, update your session notes/logs as your rules say and end with a short
   > summary (≤10 lines). If you need a decision, call `ask_user`."*
2. Runs as an `asyncio` task; job + SDK `session_id` stored in SQLite (resumable later / after restart).
3. Progress (optional, throttled) and the final summary are posted in the job's Discord thread; the master gets a
   short notice and can relay it in the main chat.
4. **Questions / approvals:** the sub-agent gets an `ask_user` tool and a `can_use_tool` callback; both post in
   the job thread and wait for a reply there. Anything written in a job thread goes straight to that job.
5. Limits: max concurrent jobs, `max_turns`, per-job timeout, daily cost cap.

### Why separate sessions (not Claude Code subagents inside the master)
Agents need their own folder, `CLAUDE.md`, MCP servers and permissions. Separate SDK sessions keep each agent's
context and credentials isolated, and the master's context stays small (it only sees summaries). Agents can still
use their own subagents internally.

### Preparing an agent folder
- It needs a `CLAUDE.md`.
- Add a short **"When started by the assistant"** section: no interactive pages/browser UIs unless asked, ask via
  `ask_user`, end with a short summary.
- **Verify early (Phase 3 spike):** local-scope MCP servers load in SDK sessions with `setting_sources` incl.
  `local`, and keychain-based secrets work when running as a background service.

## 4. Extensibility design

| Mechanism | What it is | Use for |
|---|---|---|
| **Skill** | Markdown file in `workspace/.claude/skills/` | Know-how / procedures, no code |
| **MCP server** | Entry in `config.yaml` | Existing integrations (e.g. calendar) |
| **Project agent** | Entry in `agents.yaml` | A whole domain with its own folder/tools |
| **Plugin** | Python package in `src/personal_claude_assistant/plugins/` | Custom code or deep hooks (delegation, calendar, voice, scheduler) |

### Core interfaces (`src/personal_claude_assistant/core/interfaces.py`)

```python
class Channel(Protocol):
    name: str

    async def start(self, on_message: Callable[[IncomingMessage], Awaitable[None]]) -> None: ...
    async def send(self, msg: OutgoingMessage) -> None: ...  # msg.thread_id optional
    async def create_thread(self, chat_id: str, title: str) -> str: ...
    async def stop(self) -> None: ...


class Plugin(Protocol):
    name: str

    def setup(self, ctx: AppContext, config: dict) -> None: ...  # config, db, channels, job manager
    def tools(self) -> list[SdkTool]: ...  # exposed to the master agent
    def prompt_fragment(self) -> str | None: ...
    def commands(self) -> dict[str, CommandHandler]: ...  # e.g. /jobs
    async def on_incoming(self, msg: IncomingMessage) -> IncomingMessage: ...  # e.g. voice → text
    async def on_outgoing(self, msg: OutgoingMessage) -> OutgoingMessage: ...
```

- Messages are channel-agnostic (`chat_id`, `thread_id`, `user_id`, `channel`, `text`, `attachments`).
- Router: messages in a **job thread** go to that job; everything else goes to the master.
- Pipeline: channel → router (allowlist, commands, thread routing) → `on_incoming` hooks → master agent or job →
  `on_outgoing` hooks → channel.

```yaml
# config.yaml (git-ignored; template: config.example.yaml)
channels:
  discord: { enabled: true, allowed_users: [<your discord user id>], main_channel: <channel id> }
agent:
  model: <current Sonnet>
  workspace: ./workspace
  builtin_tools: [WebSearch, WebFetch, Read, Write, Edit, Grep, Glob]   # file tools limited to workspace/
plugins:
  delegation: { enabled: true, registry: ./agents.yaml, max_concurrent: 2, daily_budget_usd: 10 }
  calendar:   { enabled: true }
  # voice:    { enabled: false, engine: faster-whisper }
mcp_servers: {}
```

## 5. Architecture

```
 Discord ─┐                    ┌──────────────────────────── core ─────────────────────────────┐
 (WhatsApp)─► Channel adapter ─► Router ──► Master agent (SDK, cwd=workspace/) ──────────────────┼─► Claude API
          │   (main chat +     │  │           tools: web, calendar, delegate/list/cancel jobs    │
          │    job threads)    │  │                         │                                    │
          │                    │  │                         ▼                                    │
          │                    │  └─ thread msgs ──► Job manager ──► SDK session cwd=agent-a/    │
          │                    │                      (SQLite)  ├──► SDK session cwd=agent-b/    │
          └◄── results, questions, approvals ◄──────────────────┴──► SDK session cwd=agent-c/    │
                               └──────────────────────────────────────────────────────────────┘
```

## 6. Project layout

```
personal_claude_assistant/
  pyproject.toml
  .env.example              # ANTHROPIC_API_KEY, DISCORD_TOKEN, …
  config.example.yaml       # → copy to config.yaml (ignored)
  agents.example.yaml       # → copy to agents.yaml (ignored)
  workspace.example/        # → copy to workspace/ (ignored): SOUL.md USER.md AGENTS.md MEMORY.md memory/ skills
  src/personal_claude_assistant/
    main.py
    config.py
    core/interfaces.py      # Channel, Plugin, message types, AppContext
    core/router.py          # allowlist, /commands, thread → job routing, per-chat queue
    core/agent.py           # master agent: system prompt, SDK, session resume
    core/sessions.py        # SQLite: chat sessions
    core/plugins.py         # plugin loader
    channels/discord_ch.py
    plugins/delegation/     # registry, job manager, ask_user + approval bridge, tools
    plugins/calendar/
  deploy/                   # launchd plist / systemd unit templates
  tests/
```

## 7. Calendar
Reuse an existing calendar integration rather than rebuilding it. Plug it in the way that matches its form:
- MCP server → entry under `mcp_servers` in `config.yaml`
- Script/CLI → thin plugin tool, or a skill telling the master how to call it
- Its own project folder → entry in `agents.yaml`

Read-only at first. Generic fallback: CalDAV via the `caldav` library.

## 8. Phases (each ≈ one or two Claude Code sessions)

**Phase 0 — Prep (manual)**
- Copy your personality/memory files (e.g. from an OpenClaw workspace) into `workspace/`.
- Discord app + bot (*Message Content* intent), private server with a main channel.
- Anthropic API key; note how your calendar integration is started/called.

**Phase 1 — Walking skeleton** _(done)_
- Scaffold, config, core interfaces, Discord adapter (incl. threads), allowlist, master agent with web search.
- ✅ Done when: a DM to the bot gets an answer in the assistant's personality and it can look things up.

**Phase 2 — Sessions & memory** _(done)_
- Per-chat session persistence + resume, `/new`, `/status`; per-chat queue; memory rules in `AGENTS.md`.
- ✅ Done when: it remembers things across restarts.

**Phase 3 — Delegation (the big one)** _(done; threads replaced by inline messages + reply routing)_
- Spike first: run a one-off SDK session in one agent folder from a script; check `CLAUDE.md`, its MCP servers
  and keychain secrets all work headless.
- Plugin system (loader, `AppContext`, hooks), `agents.yaml`, job manager (SQLite, asyncio, limits).
- Tools `delegate` / `list_jobs` / `job_status` / `send_to_job` / `cancel_job`; one Discord thread per job.
- `ask_user` tool + `can_use_tool` approval bridge into the thread; `/jobs` command.
- ✅ Done when: "sort my new emails" starts the email agent in a thread, it asks there if unsure, and a summary
  comes back.

**Phase 4 — Calendar**
- Hook up the existing calendar integration (MCP entry, skill or plugin wrapper), read-only.
- ✅ Done when: "what's on my calendar this week?" works.

**Phase 5 — Run as a service & cutover**
- launchd/systemd service (auto-start, restart on crash, logs).
- Run in parallel with the old assistant for a few days, then switch it off.

**Backlog (each = a plugin, adapter or agents.yaml entry)**
- `voice` plugin: `on_incoming` hook, audio → `faster-whisper` → text.
- `whatsapp` channel: self-hosted WhatsApp Web bridge (e.g. WAHA) + webhook adapter (use a secondary number;
  unofficial). The official Cloud API can't send free-form proactive messages. No threads → job conversations via
  reply-to or `#job` prefixes.
- `scheduler` plugin: reminders + scheduled delegations.
- New agents just by adding a folder with `CLAUDE.md` + an `agents.yaml` entry.
- **Job-search agent integration** (Jarvis as hub; details in private plan):
  1. Token diet in the agent's own folder (externalize embedded CV assets, split instructions per mode,
     script-based lead lookup, Haiku for search, Sonnet for documents) — measure before/after.
  2. Generic "report items with decision buttons": agents return structured items (e.g. leads), Jarvis shows a
     card per item with Interested / Not for me / Later; the choice starts a follow-up delegation.
  3. Apply flow: documents as Discord attachments with Looks good / Revise / Discard + "I sent it" (never sends).
  4. Email bridge: email agent tags mail by tracked counterpart; Jarvis matches it to the agent's tracker,
     informs, drafts a reply with context passed in the brief, proposes calendar entries for invitations.
  5. Briefing sentence, dashboard pipeline panel, weekly review numbers; interview prep pack; daily search.
- **Debugging agent** (decided): Claude Code agent on the assistant repo, launched on request or via an
  "Investigate" button on error notes (no automatic runs). Input: masked debug bundle + source; never .env,
  tokens, keychain or personal data. Modes: `diagnose` (read-only, Sonnet; escalate to Opus when unsure) and `fix`
  (separate git worktree, fix + test, pytest/ruff, then a card with the diff: Apply = merge, commit, restart, health
  check; Discard). Never pushes, never edits private config (suggestions only). Bash: pytest, ruff, read-only git.
  Budget cap per run; big problems → report for a Claude Code session.
- **Portability (Linux / Windows)** — survey 2026-12-10. Core (Discord, Agent SDK, FastAPI dashboard, SQLite,
  routines, delegation, library) is plain Python and portable. macOS-specific parts and replacements:
  | Part | macOS today | Linux | Windows |
  |---|---|---|---|
  | Service | launchd LaunchAgent (`scripts/install_service.py`) | systemd user unit | Task Scheduler / NSSM service |
  | Secrets | Keychain via `security` (mail listener, mail MCP script) | `keyring` lib (Secret Service) or `.env` | `keyring` (Credential Manager) |
  | Single-instance lock | `fcntl.flock` (core/instance.py) | works | needs `msvcrt`/`portalocker` |
  | Voice transcription | `mlx-whisper` (Apple Silicon only) | `faster-whisper` (CPU/CUDA) | `faster-whisper` |
  | Open on Mac | `open` / `open -R` | `xdg-open` | `os.startfile` / `explorer /select,` |
  | Log dir default | `~/Library/Logs/...` | `~/.local/state/...` | `%LOCALAPPDATA%\...` |
  | File modes | `chmod 0o600` | works | no-op (ACLs) |
  | Desktop app | pywebview (WebKit) | pywebview (GTK/Qt) | pywebview (Edge WebView2) |
  | Agents' tooling | bash scripts, nvm node paths, Chrome path in JobHunt `export_pdf.sh` | mostly fine (paths) | needs WSL or PowerShell ports |
  | Remote access | Tailscale serve | same | same |
  Effort: Linux ≈ 1 focused session (platform layer + systemd + faster-whisper + keyring); Windows ≈ 2 sessions
  (plus lock, shell scripts → Python, path quirks) — or run the Linux build under WSL2. Approach: one
  `platform/` module (service install, secrets, open-file, paths, transcription backend) selected by `sys.platform`.
- **Everyday & mobility** (planned 2026-12-10)
  - Transit: Deutsche Bahn + regional transit (VRR/EFA or a transport.rest wrapper, free): departures, delays,
    disruptions; calendar-aware "leave by" reminders using travel time (Google Maps or OpenRouteService), with
    live delay updates before appointments; commute line in the briefing.
  - Weather warnings: DWD alerts (storm, black ice, heat) for the configured location in briefing + push when severe.
  - Fuel prices: Tankerkönig API (free key) for nearby stations, cheapest-now on request / threshold alert.
  - Package tracking: parse shipping mails (carrier + tracking number) and poll carrier status (DHL API etc.);
    briefing line "arrives today", note on delivery.
- **Media** (planned 2026-12-10)
  - Spotify (Web API, OAuth): play/pause/skip, playlists by mood, focus playlist during focus blocks, morning music
    with the briefing, "what's playing", device selection (Spotify Connect).
  - Text-to-speech: spoken briefing and replies (local Piper as default, cloud voice optional); Discord voice
    message or played on the Mac/speaker; ties into the free-flowing spoken briefing note below.
- **Android companion app** (planned 2026-12-10; next big project after reliability work)
  - Kotlin + Jetpack Compose, sideloaded APK (Play Store optional). Talks to Jarvis over Tailscale (dashboard
    API, token/device auth), so no public exposure.
  - Replaces OwnTracks: own background location (foreground service, fused provider, significant-change +
    geofences for saved zones), batching, battery-aware.
  - Health Connect: read sleep, heart rate, steps (Zepp syncs there) → replaces the unofficial Zepp API.
  - Chat with Jarvis in-app (streaming), Discord stays as an option; push notifications (FCM or ntfy/UnifiedPush,
    no Google dependency preferred); share target (links, PDFs, photos → library/intake); home-screen widgets
    (next appointment + leave-by, todos, job-hunt line); Assistant/App Actions shortcut "ask Jarvis".
  - Connectivity guard: detects Tailscale down and opens it; status screen (Jarvis reachable, last location sent).
  - Server side: small authenticated JSON API (chat, files upload, location, health ingest, push registration).
  - Effort ≈ 3–4 sessions; needs Android Studio + SDK on the Mac.
- **Smart home** (target hub: Home Assistant; Hue first as a quick start)
  - Step 1: Hue via the bridge's local CLIP API v2 (one-time link-button pairing → app key in `.env`; `aiohue`).
  - Step 2: Home Assistant (Pi 5 / HA Green / Docker) as the single hub; Jarvis connects through HA's MCP server
    instead of one integration per brand. New devices: Matter/Thread or Zigbee. All local, no cloud; remote via Tailscale.
  - Devices worth adding: door/window, motion, temp/humidity, leak sensors; metering plugs; smart radiator
    thermostats; CO₂ sensor; phone presence; optional vacuum, lock, blinds, doorbell.
  - Automations: wake light before the first appointment; briefing on first motion; softer start after a short
    night; heating follows calendar; leaving-home check (windows/plugs/lights + "turn all off" button); washer done
    + reminder; "good night" routine (lights, windows, heating, tomorrow's first event); evening dimming from sleep
    data; focus light + mute during focus blocks; CO₂/humidity airing hints; sleep vs bedroom temperature insight;
    weekly energy report; leak/smoke push alerts; holiday presence simulation from the calendar.
  - Control: natural language and voice memos; dashboard status card; lights/scenes immediate, locks / whole-home
    heating / "all off" need a confirm button. Cameras: no AI analysis unless explicitly enabled (motion yes/no only).
- Spoken briefing: once Jarvis has full text-to-speech, the whole briefing becomes free-flowing prose (no
  sections or lists), written to be listened to; the card stays as the visual version.
- Dev tooling trial: [graphify](https://github.com/Graphify-Labs/graphify) (code → local knowledge graph, `/graphify`
  skill) to cut subagent exploration tokens. Install as a uv tool (not a project dependency), graph `src/` only,
  git-ignore `graphify-out/`, never scan config/.env/data/workspace/private. Compare one feature's subagent tokens
  (baseline ~70–120k) with and without; keep only if clearly cheaper.

## 9. Security
- Allowlist by Discord user ID; ignore everyone else; job threads only accept the owner's messages.
- Master can only reach agents listed in `agents.yaml`; each agent has its own `allowed_tools` and stays in its folder.
- Master's own file tools limited to `workspace/`; no shell for the master itself.
- Risky actions inside jobs (deleting, sending, anything outside the folder) → approval in the job thread.
- Secrets stay in the OS keychain / `.env`, never in `workspace/` or prompts.
- Mail and web content are untrusted (prompt injection) → keep mail agents on read/move-only tool sets.
- Cost caps per job and per day.

## 10. What stays private (git-ignored)
`.env`, `config.yaml`, `agents.yaml`, `workspace/` (personality, memory), `data/` (sessions, jobs, logs),
`private/` (personal notes). Only `*.example*` templates are committed.

## 11. Open decisions
- Default models for master and agents (check current models/pricing before Phase 1).
- Agent SDK auth: API key assumed — check Anthropic's terms before using a subscription instead.
- Which machine hosts it long-term (needs to be where the agents and calendar integration live, and awake).
