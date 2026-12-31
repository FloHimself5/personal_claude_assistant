# Features in detail

The long version of the list in the [README](../README.md). Most connections and devices are off until you set them
up; `config.example.yaml` documents the options inline.

## More pictures

Invented demo data, like all pictures in this repository.

| Chat with a route card | Training | A running workout | French | Home screen widgets |
|:---:|:---:|:---:|:---:|:---:|
| <img src="images/app-chat.webp" width="180" alt="Chat: a question about the next appointment, the answer and a route card"> | <img src="images/app-training.webp" width="180" alt="Training page that suggests the next workout and lists the plans"> | <img src="images/app-workout.webp" width="180" alt="Running workout: sets ticked off, rest timer running"> | <img src="images/app-learn.webp" width="180" alt="French progress: weeks of activity, level per skill, cards due"> | <img src="images/app-widgets.webp" width="180" alt="Android home screen with Jarvis widgets"> |

## Talking to Jarvis

| Feature | What it does |
|---|---|
| Chat | Streamed replies, cards with buttons, attachments; one conversation per chat, summarised into daily notes and restarted |
| Fast path | Clear commands in German or English (lights, shopping, timers, lists, notes, workout sets, settings) run locally, without Claude ([fastpath.md](fastpath.md)) |
| Voice | Voice messages become text on the computer (mlx-whisper on Apple Silicon, faster-whisper elsewhere, [stt.md](stt.md)); replies can be spoken with Piper or a Qwen3 voice, also locally |
| Memory | Plain Markdown files plus a local search index; Claude gets a short profile and looks up the rest with `recall`; tidied up at night |
| Web | Search (DuckDuckGo by default, Brave or SearXNG) and readable text of a page |
| Settings by chat | Reads and changes settings, or says where they are ([settings.md](settings.md)) |

## Your day

| Feature | What it does |
|---|---|
| Briefing, evening, weekly review | Facts are collected locally, one small Claude call phrases them; one card with sections you can switch off, different on weekends and trips, "Read it to me" |
| To-dos and reminders | Projects, priority, repeat, time, snooze, a "slipped" list, a focus of three; reminders use no Claude call |
| Calendar | The phone's calendar or Google Calendar; writes only after you confirm |
| Transit and driving | Departures, journeys, "leave by" for appointments (VRR EFA, or HAFAS through transport.rest); car times with live traffic (TomTom) or an estimate without a key; where the car is parked |
| Weather | Forecast, and official DWD warnings for Germany |
| Interests | Football, TV shows, markets: scored locally, at most three lines in the briefing |
| Notifications | Three levels, quiet hours, digests, held while you drive; a reminder you set for a certain time rings in quiet hours too ([notifications.md](notifications.md)) |

## Household

| Feature | What it does |
|---|---|
| Kitchen | Shopping list, stock and fridge with best-before dates, barcodes (Open Food Facts), recipes from links, photos, PDFs or text, dinner plan for the week |
| Money | Shared expenses, receipt photos, who owes whom, monthly report, contracts with notice dates |
| Lights and plugs | Philips Hue rooms, lights and scenes, groups under your own names; Shelly plugs with energy use, alerts and rules; a picture of the room whose lamps can be tapped |
| Lists, notes, ideas | Named checklists, quick notes with tags, a daily journal line, an ideas inbox |
| Papers and mail | Scan a letter, confirm its deadline; mail sorted locally into reply, info and bulk; summaries and drafts with names and numbers replaced; nothing is sent without you |
| Files and vault | A file library; an end-to-end encrypted vault whose contents Jarvis cannot read ([vault.md](vault.md)) |
| Several people | Each person has an own Jarvis; kitchen, dinner plan, home, money, messages and more can be shared. Lists refresh within seconds; "Who sees what" shows what is shared ([instances.md](instances.md)) |
| Lidl Plus | Receipts into stock and expenses; unofficial, off by default ([lidl.md](lidl.md)) |

## For yourself

| Feature | What it does |
|---|---|
| Training | Plans, sets, rest timer, records, suggestions for the next weight; works offline ([workouts.md](workouts.md)) |
| Health | Sleep, heart rate, steps from Health Connect (or Zepp, unofficial); medication and checkup reminders |
| French | Flashcards, short lessons, French replies on days you choose |
| Music | Spotify control; the morning playlist on a Bluetooth speaker ([spotify.md](spotify.md)) |

## The Android app

| Start page with tiles | Home with a picture of the room | An update from your server |
|:---:|:---:|:---:|
| <img src="images/app-front.webp" width="250" alt="Start page of the app: the orb, one sentence about when to leave, and tiles for the day, kitchen, home, training, money and lists"> | <img src="images/app-home.webp" width="250" alt="Home page with a picture of the living room whose lamps can be tapped, and switches below"> | <picture><source media="(prefers-reduced-motion: reduce)" srcset="images/app-update-still.webp"><img src="images/app-update.webp" width="250" alt="Video: the app offers a new version, one tap on Update installs it"></picture> |

| Feature | What it does |
|---|---|
| Two start pages | The chat with a bottom bar (default), or a front page with tiles like the kiosk |
| Offline | Shows what it last loaded with its age; changes wait in one queue and are sent once ([app-api.md](app-api.md#offline)) |
| Widgets | Nineteen, among them Talk to Jarvis, the board, "Needs you", Scan, next appointment, to-dos, shopping, rooms |
| System | Digital assistant (long-press power), share target, quick settings tiles, timers and alarms, notifications without Google push |
| Location | Your own only: arrival at and departure from saved places, for your routes and leave-by times. Not shown to anybody else |
| Drive mode | A Drive screen while the car's Bluetooth is connected, short answers, notices held |
| Updates | Offered by your server, installed after one tap; a phone without the app gets it through a QR code ([updating.md](updating.md#the-phone-app)) |

More: [android/README.md](../android/README.md).

## The kiosk

| Hold the orb and ask | Lamps in a picture of the room |
|:---:|:---:|
| <picture><source media="(prefers-reduced-motion: reduce)" srcset="images/kiosk-talk-still.webp"><img src="images/kiosk-talk.webp" width="400" alt="Video of the kiosk: a finger holds the orb, the spoken question appears as text, then the answer"></picture> | <img src="images/kiosk-lights.webp" width="400" alt="The kiosk's lights panel: a drawn living room in the evening, every lamp in it lit, one button per lamp"> |

| A large screen, 1280x800 | A 7 inch screen, 800x480 |
|:---:|:---:|
| <img src="images/kiosk.webp" width="400" alt="The kiosk: a clock and the orb, beside them tiles for the next train, to-dos, weather, shopping, lights, plugs and a timer"> | <img src="images/kiosk-small.webp" width="400" alt="The same kiosk on a 7 inch screen, with larger type and fewer words"> |

| Feature | What it does |
|---|---|
| Page | Orb, clock and six tiles (today, weather, shopping, lights, plugs, timer) that grow into panels and can be rearranged |
| Screens | 1280x800 and larger, and a small layout for 800x480 |
| Idle screen | The sky outside by day, stars and constellations at night, brightness by the sun |
| "Hey Jarvis" | A local wake word (Linux) |
| Another machine | The screen can run without a Jarvis server on it |

More: [kiosk.md](kiosk.md).

## Helper agents and things Jarvis does by itself

| Feature | What it does |
|---|---|
| Helper agents | Your own Claude Code project folders, started as separate sessions with their own rules (`allow`, `confirm`, `deny`), budget and turn limit; questions, approvals and results arrive as cards |
| Autonomy | Every automatic action has a level: off, ask, tell, silent. Many can be undone for 24 hours; paying and deleting are never automatic |
| Agents on request | Short-lived helpers with fixed limits; tasks on a schedule |

## Looking after the server

<img src="images/admin.webp" alt="Admin console: two people, what each one's Jarvis is doing, today's cost, errors and jobs">

| Feature | What it does |
|---|---|
| Dashboard | Claude plan usage, jobs, errors, health; works as an installable web app |
| Mac admin app | A window and menu bar item: people, permissions, restarts, updates, an audit log; never chats or secrets ([instances.md](instances.md#admin-console-mac-admin-app)) |
| Backup | Every night, with memory, config and documents; monthly restore test; optional encrypted copy elsewhere ([restore.md](restore.md)) |
| Updates | One command, with a check of every person's Jarvis and an automatic way back ([updating.md](updating.md)) |
| Checks | Daily self-check (`/doctor`), nightly security scan, battery and outage notices, a watchdog on another machine ([monitoring.md](monitoring.md)) |
| Self-repair (optional) | A debugger agent diagnoses errors and prepares tested fixes that you apply ([debugger.md](debugger.md)); a [night shift](nightshift.md) works on the code while you sleep |

## Built-in feature packages

This table is written by `scripts/readme_refresh.py` from the first line of each package's description.

<!-- auto:features -->
| Feature | What it does |
|---|---|
| `parking` | The parking feature: car Bluetooth events -> spot; `where_did_i_park` tool, `/park`, `/api/v1/car/*` |
| `learning` | The learning feature: tools, /learn, immersion, rescue, quiz notifications, briefing, app API |
| `tts` | The tts feature: spoken replies (Qwen3 voice or Piper, locally) |
| `kiosk_wake` | Kiosk wake word as a Feature: the listener runs only when `kiosk.wake_word` is on and the host can |
| `kiosk_rooms` | Pictures of a room with lamps to tap: kiosk lights panel and the app's Home section (private data) |
| `device_actions` | The device_actions feature: `set_timer` / `set_alarm` / `suggest_wake_alarm` tools; the phone app runs the `action` card they post (core/device_actions.py) |
| `capture` | The capture feature: `POST /api/v1/capture {text}` -> {routed_to, id, undo_token}; `POST /capture/undo` |
| `routines_care` | The routines_care feature: medication/routine reminders with a Taken button (`/meds`; local) |
| `checkups` | CheckupsFeature: the checkups list (A25): chat tools, `/checkups`, phone API, My day / This week items and the daily due check (todo "Book ... appointment", visits learned from the calendar) |
| `spotify` | The spotify feature: music tools, /music, /api/v1/music/*, OAuth callback, briefing autoplay, doctor check |
| `jokes` | The jokes feature: shared inside-jokes database (share point `jokes`), tools, `/jokes`, `/api/v1/jokes` |
| `us` | The us feature: two Jarvis, one couple (share point `us`, `<root>/shared/us/us.db`) |
| `expenses` | The expenses feature: shared ledger (share point `expenses`), tools, `/money`, `/api/v1/money/*` |
| `nightshift` | The night shift feature: `/night`, a background scheduler, an incoming hook (good night / first morning message), a dashboard page + panel |
| `security` | Security check feature: nightly scan (04:30) + `/security` |
| `feedback` | Weekly review of thumbs-down replies (M05): the app posts thumbs on Jarvis replies; once a week the thumbs-down turns (user request + reply text, redacted locally) go to the model in ONE call that suggests at most five concrete fixes (prompt tweaks, missing tools, wrong tool choices) |
| `backup` | Backup feature: nightly backup, `/backup`, doctor check, briefing line, start smoke test, disk watch |
| `power` | Power and outages: battery warning (Linux), "I was offline" notice after an outage |
| `notifications` | Feature: runs the digest release loop and exposes the gate (`morning_info()`) to the briefing |
| `connections` | The connections feature: services linked from the phone app (see docs/app-api.md) |
| `lidl` | The lidl feature: nightly Lidl Plus receipt sync, `/lidl`, the in-app login (`/api/v1/connections/lidl/*`) and a `lidl` entry in GET /connections |
| `regression` | Weekly tool-choice regression (Sunday night, admin instance only); `/regression` runs it now |
| `admin_console` | AdminConsoleFeature: the Mac admin app's server side, built only on the admin instance |
| `party` | The party feature: "party party" on the kiosk, in the app or any chat (docs/fastpath.md) |
| `smarthome_glide` | The light mode "Colour glide": phrases, tool `light_glide`, its loop (smarthome/glide.py) |
| `fastpath` | The fastpath feature: an intercept in front of the agent for lights, shopping list, timers, reminders and stock lookups (German + English templates); `/fast` lists the phrases |
| `memo` | The memo feature: a long voice message (or one starting with "memo"/"Notiz", or `/memo <text>`) is split into todos, shopping items, appointments, reminders and notes and confirmed on one card |
| `learned` | The learned feature: weekly "What Jarvis learned" card, `/learned`, the `learned_review` chat tool |
| `birthdays` | The birthdays feature: contacts birthdays, gift ideas, reminders (7 days ahead and on the day) |
| `findphone` | The findphone feature: `find_phone` tool, `/findphone`, `POST /devices/ring` and `/devices/ring/stop` |
| `health_weekly` | One calm weekly health card: steps, sleep and activity of the last 7 days next to the 7 before |
| `recipe_drafts` | Recipe drafts in chat: a compact confirm card (Save / Discard, or Update / Keep both for a duplicate) for a draft from `import_recipe`, and pending drafts in the action inbox |
| `notes` | The notes feature: quick notes (#tags, pin), an optional daily journal line, full-text search |
| `paperwork` | The paperwork feature: scan a letter (app scanner, share sheet or a chat attachment), confirm the extracted fields, file it into the library and get reminded of its deadlines (a week ahead and the day before) |
| `lists` | The lists feature: named checklists (packing list, films to watch, gift ideas, gym plan) |
| `workouts` | The workouts feature: gym logging in this instance's own `<data_dir>/workouts.db` (never a share point), chat tools, `/workout`, the phone API, the weekly-review line and the optional partner summary |
| `mealplan` | The meal plan feature: Sunday proposal card, Kitchen → Week in the app (`/api/v1/kitchen/mealplan`), tonight's dinner on Today and in the briefing, the cook's afternoon nudge, `/mealplan` |
| `mail_triage` | The mail triage feature (R36): the app's Post tab |
| `smarthome_auto` | SmarthomeAutoFeature: lights on when you arrive home after dark, off when you leave (smarthome/automations.py) |
| `smarthome_groups` | Light group aliases from chat: tool `light_group` and `/lightgroup` (smarthome/groups.py) |
| `plugs` | The plugs feature: Shelly smart plugs (tools plug_status/plug_set, `/plug`, GET/POST /api/v1/plugs) |
| `mail_auto` | MailAutoFeature: the mail automations (service.py) on top of mail triage |
| `travel_auto` | TravelAutoFeature: travel blocks, morning commute check, trip prep and birthday gift prep (service.py) |
| `usersettings` | The usersettings feature: Jarvis reads and changes the user's settings from chat (tools settings_get / settings_set / settings_where, the fast path, `/settings`), or points to where to change them (deep link in the app) |
| `inbox` | Chat side of the action inbox: `/inbox` and the `inbox` tool list what waits for a decision and can snooze, dismiss or restore an item (the same state as the app's swipes, kept server-side per instance) |
| `contracts` | The contracts feature: subscriptions and contracts with notice deadlines |
| `claude_login` | ClaudeLoginFeature (R09): notice when Claude's subscription login is gone, and log in again from the app |
| `interests` | The interests feature (C1/C2/C4/C5): `interests.db` per instance, source plugins polled in the background, a local score, the brief's "For you" block (max 3), a My day item, chat capture with one confirm card, `/interests`, the `interests` tools and `/api/v1/interests*` |
| `devbridge` | The devbridge feature (admin instance only): a two-way inbox between Jarvis and the Claude Code dev session, `<workspace>/dev-inbox.jsonl` |
| `todos_upkeep` | Todo upkeep: archives done todos after 7 days and expires stale automation-created ones (no deletes) |
| `kiosk_ring` | Find a phone from the household's display (`kiosk_ring.py`) |
| `wall_todos` | The to-dos on the household's display (`wall.py`): a person's instance publishes its own selection and has the switch for it (`GET/PUT /household/wall`, `/wall on/off`); the household's instance shows and says everybody's |
| `ideas` | The ideas feature: an ideas inbox per instance (`<workspace>/ideas.md`) the developer session reads later |
| `update_canary` | Update canary feature: weekly background check, `/updates` |
| `autonomy` | AutonomyFeature: builds the autonomy service (policy + done-log), the usage gate (A32), the phone API (`/autonomy/*`, docs/app-api.md), `/auto` and inbox items for asks whose card was held |
| `overview` | OverviewFeature: `/status all [group]`, overview_get / automation_set_level, `GET /status/overview` |
| `vault` | Vault feature: the phone API for end-to-end encrypted files (`/api/v1/vault`, docs/app-api.md) |
| `household` | Household feature: always on, needs no configuration (it only reports on what the other features share) |
| `files` | Files feature: the unified Files library for the phone app (`/api/v1/library`, docs/app-api.md "Files") and the Jarvis tools `files_find`, `files_move`, `files_rename`, `files_delete` |
<!-- /auto:features -->

Other capabilities (kitchen, transit, smart home, calendar, ...) are wired in directly. Third parties add theirs through
entry points ([plugins.md](plugins.md)).
