# personal_claude_assistant — notes for Claude

Roadmap and design: `PLAN.md` (read only the section your task needs).

## Map (src/personal_claude_assistant/ — open only what your task needs)
**Core:** `config.py` (pydantic settings from `config.yaml` + `.env`; one `*Config` class per feature) · `main.py` (entry: `amain`
→ `wiring/` phases core/tools/assemble/run + `_make_<feature>` builders in ops/features/services/web) · `core/`: `interfaces.py` (IncomingMessage/OutgoingMessage/Card/Channel/Plugin),
`feature.py` (Feature base class: every contribution point) + `features_registry.py` (built-ins, entry points) → `docs/plugins.md`, `router.py` (allowlist, /commands, per-chat lock), `agent.py` (MasterAgent, SDK client, usage), `limits.py`
(cross-instance run slots, daily budget), `prompt.py`, `guard.py`
(workspace lock), `sessions.py`, `streaming.py`, `notify.py` (proactive target app|discord|both, FanoutChannel)
**Instances:** `instances/` home (`--instance`/`JARVIS_HOME`/`JARVIS_ROOT`), registry (`instances.yaml`),
launchd/systemd/service (stdlib; `make_service` picks per OS), migrate (`scripts/migrate_to_instance.py`), cli
(`jarvis-instances`) · `docs/instances.md`
**Platforms:** `util/osinfo.py` (OS, log folder), `util/filelock.py`, `doctor/platform.py` (Platform check), `Brewfile`,
`scripts/bootstrap/`, `Dockerfile` + `docker-compose.yml` + `docker/entrypoint.sh` · `docs/platforms.md` (support matrix,
dependency inventory, extras, migration). macOS-only code must guard itself and show up in the Platform check.
**Channels:** `channels/` discord_ch, discord_cards (Components V2), discord_commands (slash), app_ch (phone app chat), text
**Sub-agents:** `delegation/` registry (agents.yaml schema), manager (jobs), bridge (approvals/questions), live (live
status), watchdog, report/reports/results/items (report cards), dynamic (on-demand agents) · Jarvis tools: `tools/tasks.py`
**Jarvis tools (MCP):** `tools/` + `<feature>/tools.py` · direct commands: `<feature>/commands.py`
**Features (one package each):** app_api (phone API: api, today, widgets, devices, pairing) · dashboard (FastAPI+HTMX) ·
routines (briefing: collectors → compose; memory_upkeep nightly) · kitchen (kitchen.db: stock/shopping/recipes, Open Food Facts) ·
messages (between instances: shared messages.db, `send_message`, `/tell`) · smarthome (Hue) ·
transit (VRR EFA; HAFAS fallback) · driving (TomTom) · location (zones, owntracks) · health · checkups (A25 doctor/long-interval reminders) · calendar_g · mail_listener
(IMAP IDLE; system-Python bridge) · library (file library; `library/vault.py` E2E vault: ciphertext + names only, `docs/vault.md`) · media (voice/photo/PDF intake) · todos · reminders · board ·
portfolio · football · warnings (DWD) · connectivity · debugger · doctor · diagnostics (logs, redaction, errors) · usage ·
notify (web push) · context (day facts) · util/qr
**Newer packages:** connections (services linked from the phone: api, service, calendar/contacts/music/Hue/mail) ·
notifications (digest loop) + `core/notice.py` (kinds, tiers, texts) + `core/noticegate.py` (quiet hours, digests, driving hold) ·
security (nightly local scan, `/security`) · backup (nightly sqlite backup, restore test, smoke test, disk watch, `/backup`) ·
regression (weekly dry-run tool-choice set, `regression/requests.yaml`) · feedback (thumbs, weekly review) · lidl (receipt
sync, unofficial, off by default; `docs/lidl.md`) · memory (local fact store, topics, recall eval; tool search in
`core/tool_search.py`) · roles + instances ops (`instances/ops.py`, `admin_only`; `docs/instances.md`) · driving
(TomTom, keyless estimate, live leave-by; `core/driving.py` = driving-mode flag) · `app_api/update.py` (app self-update) ·
nightshift · expenses · learning · spotify · interests (interests.db, `sources/` plugins: football first; local score -> brief "For you", My day) · mail_auto (mail.* autonomy kinds: parcels, appointments, invoices, rules, newsletters, reply drafts) · `docs/notifications.md`
· autonomy (what Jarvis does on its own: `core/autonomy.py` kinds/levels/policy, `core/autonomy_service.py` propose/undo/ask,
`core/donelog.py` "Jarvis did" log, `core/usage_gate.py` 5 h deferral, `core/supervise.py` loop restarts, `core/events.py` bus;
`/autonomy/*` API, `/auto`; docs/plugins.md "Autonomy")
· overview (`/status all`, `overview_get`, `automation_set_level`; `core/feature_labels.py` = shared feature labels/areas)
· admin_console (Mac admin app: `/admin` console + API, `jarvis-admin` + `install-app` bundle + menu-bar popover, audit log, control, monitor screens, `/admin/events` SSE;
`instances/overrides.py` overlay + `instances/control.py` `/ops/control`; `core/notice_count.py` sent counter; `docs/instances.md`)
**Android app:** `android/app/src/main/java/io/github/jarvis/companion/` ui/ (Theme.kt, ChatScreen, TodayScreen, Home,
AgentsStrip, …), data/, voice/, share/, widget/, tile/, health/, location/, notify/, files/ · API contract: `docs/app-api.md`
**Tests:** `tests/test_<feature>.py` (pytest, asyncio auto); fakes only, never real network; shared fakes (`FakeChannel`, `FakeAgent`) live in `tests/fakes.py` (imported by `tests/conftest.py`) — extend them, don't re-declare; `tests/test_app_boot.py` boots the whole app offline and must stay green

## Commands
- `uv run pytest -q` · `uv run ruff check . --fix && uv run ruff format .` · `uv run assistant -v`

## Rules
- **Public repo: never commit personal data.** Personal config lives only in git-ignored `config.yaml`, `.env`,
  `agents.yaml`, `workspace/`, `data/`, `private/`. Commit `*.example*` templates instead. No real names,
  emails, IDs, tokens or local paths in code, tests, docs or commit messages.
- Channels and plugins depend only on `core/interfaces.py`; keep the core channel-agnostic.
- New features = a `Feature` (core/feature.py), registered in the registry (core/features_registry.py), or an MCP entry / skill / `agents.yaml` entry; not core changes, unless the core truly lacks a hook.
- Every change: tests for the new behavior, ruff clean, tests green.
- Python 3.12+, type hints, small modules, no new dependencies without saying why.

## Working as a subagent
Stay within the files your brief names; don't scan the repo. Finish with a ≤10-line report: what changed,
test/lint result, anything open. Don't commit or push unless your brief says so (worktree helpers commit on
their own branch; the main session merges and pushes).
- **Tests while working:** run only the tests for what you touched (`uv run pytest -q tests/test_<feature>.py`
  plus `tests/test_app_boot.py` if you changed wiring/config). Run gradle only if you changed `android/`
  (`:app:testDebugUnitTest --tests '*<Name>*'` while iterating, one `:app:assembleDebug` at the end). The main
  session runs the full suite, ruff and gradle once at merge — don't repeat full runs.
- **Read narrowly:** open the files the brief names and follow imports from there; use `grep -n` for a symbol
  instead of reading whole large files; read long files in ranges.
- **Keep output short:** pipe long command output through `tail`/`grep`; don't paste whole files or logs into
  your report.
