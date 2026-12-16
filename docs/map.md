# Code map

Where things live in `src/personal_claude_assistant/`. Open only what your task needs; prefer `grep -n` over reading this whole file.

**Core:** `config.py` (pydantic settings from `config.yaml` + `.env`; one `*Config` class per feature) · `main.py` (entry: `amain`
→ `wiring/` phases core/tools/assemble/run + `_make_<feature>` builders in ops/features/services/web) · `core/`: `interfaces.py` (IncomingMessage/OutgoingMessage/Card/Channel/Plugin),
`feature.py` (Feature base class: every contribution point) + `features_registry.py` (built-ins, entry points) → `docs/plugins.md`, `router.py` (allowlist, /commands, per-chat lock), `agent.py` (MasterAgent, SDK client, usage), `limits.py`
(cross-instance run slots, daily budget), `prompt.py`, `guard.py`
(workspace lock), `sessions.py`, `streaming.py`, `notify.py` (proactive target app|discord|both, FanoutChannel)
**Instances:** `instances/` home (`--instance`/`JARVIS_HOME`/`JARVIS_ROOT`), registry (`instances.yaml`),
launchd/systemd/service (systemd: Type=notify + watchdog via util/sdnotify.py, doctor linger note; stdlib; `make_service` picks per OS), migrate (`scripts/migrate_to_instance.py`), transfer (`jarvis-instances migrate pack/unpack/rollback`, machine-to-machine move, `docs/migration.md`), cli
(`jarvis-instances`) · `docs/instances.md`
**Platforms:** `util/osinfo.py` (OS, log folder), `util/secrets.py` (Keychain or 0600 file backend, `secrets.backend`, migration `python -m personal_claude_assistant.util.secrets`), `util/filelock.py`, `util/console.py` (stdout that cannot fail on a character), `doctor/platform.py` (Platform check), `Brewfile`,
`scripts/bootstrap/`, `Dockerfile` + `docker-compose.yml` + `docker/entrypoint.sh` · `docs/platforms.md` (support matrix,
dependency inventory, extras, migration). macOS-only code must guard itself and show up in the Platform check. Linux core boot: `test_full_app_boots_with_linux_platform`; `connectivity/tailscale.find_cli` (PATH, ~/.local/bin).
**Channels:** `channels/` discord_ch, discord_cards (Components V2), discord_commands (slash), app_ch (phone app chat), text
**Sub-agents:** `delegation/` registry (agents.yaml schema), manager (jobs), bridge (approvals/questions), live (live
status), watchdog, report/reports/results/items (report cards), dynamic (on-demand agents) · Jarvis tools: `tools/tasks.py`
**Jarvis tools (MCP):** `tools/` + `<feature>/tools.py` · direct commands: `<feature>/commands.py`
**Features (one package each):** app_api (phone API: api, today, widgets, devices, pairing) · dashboard (FastAPI+HTMX) ·
routines (briefing: collectors → compose; sectioned brief in `routines/brief_sections.py`: order, day type, switches, spoken text; `brief_collectors.py`: parcels (mail_auto) + money (contracts) facts; `brief_tools.py`: chat tool `briefing_sections`; memory_upkeep nightly) · kitchen (kitchen.db: stock/shopping/recipes, Open Food Facts) ·
ideas (ideas inbox `ideas.md`: store.py line format incl. `by`, service.py prefixes `idea:`/annoyance, digest.py weekly line `ideas.weekly_line`, tools, `/idea`, `/ideas`, GET/POST /ideas) · messages (between instances: shared messages.db, `send_message`, `/tell`) · smarthome (Hue) · plugs (Shelly plugs: shelly.py client, service, tools, `/plug`, GET/POST /plugs; readings.py plugs.db store + GET /plugs/readings, sampler.py background polling, `/plug readings`; push.py Gen2+/3 websocket push -> rules (rules_push); rules.py plug power drives lights, edge-triggered, `/plug rules|pause|resume`, tool plug_rule_pause; energy.py kWh/day/week + standby: GET /plugs/energy, `/plug energy`, tool plug_energy, weekly line; alerts.py `plugs.alerts` cycle_done/still_on notices; lights.py `light: true` plugs count as lights: hook `HomeService.light_plugs`, "all lights" + leave automation + GET /home `extra_lights`) ·
transit (VRR EFA; HAFAS fallback) · driving (TomTom) · location (zones, owntracks) · health · checkups (A25 doctor/long-interval reminders) · calendar_g · mail_listener
(IMAP IDLE; system-Python bridge) · library (file library; `library/vault.py` E2E vault: ciphertext + names only, `docs/vault.md`) · media (voice/photo/PDF intake; speech recognition tuning `media/stt_text.py`, `docs/stt.md`) · todos (projects, priority, repeat, remind_at, quick add `todos/parse.py`, focus card `todos/format.py`; reminders fire `remind_at` once) · reminders · board ·
portfolio · football · warnings (DWD) · connectivity · debugger (`debugger/hints.py`: read-only status + untrusted hints, `/debugger`, admin only) · doctor · diagnostics (logs, redaction, errors) · usage ·
findphone (`phone.ring` command, `find_phone` tool, `/findphone`, POST /devices/ring[/stop]; app: connections/PhoneRing.kt) · notify (web push) · context (day facts) · util/qr
monitoring (`scripts/jarvis_watch.py` external watchdog, edge-triggered macOS/ntfy/webhook sinks; `/healthz` ok+ready, `?ready=1` 503; sdnotify skips pings when the loop is starved; app `ServerDownBanner`/`ServerReach`; `docs/monitoring.md`)
devbridge (admin-only dev inbox `workspace/dev-inbox.jsonl`: store.py JSONL + lock, tools `dev_note`/`dev_status`, `/dev`, GET/POST /dev/inbox; dev side `scripts/dev_inbox.py`, `docs/devbridge.md`)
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
- Kiosk role (shared display): `core/kiosk.py` (tool allow-list, prompt, guard), `app_api/kiosk_routes.py` (route allow-list, checked in `device_auth`), `app_api/kiosk_cli.py` (`assistant kiosk create|list|revoke`), role column in `app_api/devices.py`; tests `tests/test_kiosk.py`; docs/app-api.md "Kiosk". Web page + glance: `kiosk/` (`web.py` static shell from `kiosk/web/`, `glance.py`, `sun.py` sunrise/sunset); tests `tests/test_kiosk_web.py`; docs/kiosk.md.
- Kiosk role (shared display): `core/kiosk.py` (tool allow-list, prompt, guard), `app_api/kiosk_routes.py` (route allow-list, checked in `device_auth`), `app_api/kiosk_cli.py` (`assistant kiosk create|list|revoke`), role column in `app_api/devices.py`; tests `tests/test_kiosk.py`; docs/app-api.md "Kiosk". Web page + glance: `kiosk/` (`web.py` static shell from `kiosk/web/`, `glance.py` (`weather.days` from `routines/collectors.py:week_forecast` via `wiring/features.py:_forecast_fn`; tests `tests/test_kiosk_forecast.py`), `wifi.py` guest Wi-Fi QR payload + SVG + `current_wifi` (nmcli, `source: current`)); tests `tests/test_kiosk_web.py`, `tests/test_kiosk_wifi.py`; docs/kiosk.md. Wake word: `kiosk/wake.py` (listener), `kiosk/feature.py` (Feature), `AppChannel.broadcast_kiosk`, `util/extras.py`; tests `tests/test_kiosk_wake.py`. Real night sky: `kiosk/web/sky.js` (math + canvas) + `skydata.js` (catalogue), lat/lon in `glance.sun`; tests `tests/test_kiosk_sky.py` + `tests/js/sky_test.js`. Orb: `kiosk/web/orb.js` = port of the app's `ui/Orb*.kt` (mirror changes), tests `tests/test_kiosk_orb.py` + `tests/js/orb_test.js`.
