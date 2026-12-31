# Changelog

## 0.8.23 (2026-12-31) — Things that are always there, and Jarvis repairs badly read recipes
- **Always there**: tap a stock entry and mark it (salt, oil, onions). It keeps no amount, recipes count it as at home, and cooking takes nothing out. Entering an amount counts it again.
- **Let Jarvis tidy it**: a button when you edit a recipe or check a new one (or "tidy the mushroom soup recipe" in chat). It moves ingredients that ended up in the steps, units that ended up in names, and splits glued steps. You look it over before it is saved, and an answer that lost an ingredient or an amount is refused.
- **Reading recipes**: ingredients without an amount (salt, butter, soy sauce) are no longer taken for steps, and a reading where that happened is repaired by itself.

## 0.8.22 (2026-12-31) — A stock that only holds what you put in it
- **Storage room only** (`kitchen.storage_only: true`, off by default): the stock is the storage room and is kept by hand. Ticking off the shopping list and receipts no longer add anything; receipts still tick off the list. There is no fridge or freezer, and "Cooked" still takes the ingredients out.
- **Recipes and the dinner plan** then judge only what is kept in the storage room. Everything else is marked "not tracked" instead of missing and does not lower the percentage; "Shop missing" still offers it.

## 0.8.21 (2026-12-31) — Edit and delete recipes, Back goes where it should, and a kiosk for the household
- **Recipes**: a saved recipe can be edited and deleted in the app (photo, notes and cook log stay with an edited one). Amounts stay as the recipe says them: two tablespoons stay two tablespoons, while the stock still calculates in g and ml.
- **Recipe photos** are made smaller on the phone before they are sent, so saving is quick on a weak Wi-Fi too.
- **Back in the app**: a page opened from More always goes back to More, and every page returns to where it was opened from. Back closes the topmost thing first, the arrow and the phone's back do the same, lists stay where they were, and receipts open in front of their sheet. Forms ask before typed words are lost. A photo for the vault survives turning the phone, and unsent words never show up for another account.
- **Colour glide in the app and on the kiosk**: a button on lamps, groups and the room picture, with five palettes and three speeds.
- **A kiosk for the household**: the wall screen can have its own Jarvis without a person (`jarvis-instances new <name> --household`). It knows only what everybody may see: shopping, lights, plugs, weather, departures, timers and everybody's due to-dos, each with a badge that says whose it is. Each person can take their own off the wall with `/wall off`.
- **Find a phone from the kiosk**: "find Sam's phone", or Settings > Find a phone. The person's own Jarvis rings it, on silent too. Each phone has to allow it once (Settings > Notifications > Let others ring my phone); `/kioskring off` switches it off.
- **Misheard words**: the kiosk can start the party and the colour glide also when speech recognition got the words slightly wrong.
- **First start without Discord**: the configuration template starts with the app and the dashboard; a Discord token is optional. Reminders and routines run before the first phone is paired.

## 0.8.20 (2026-12-30) — Whole answers on the kiosk
- **Kiosk**: a longer answer that is written bit by bit is shown to its end; until now the screen kept only its first words. A late change to an earlier answer no longer appears under a new question.

## 0.8.19 (2026-12-30) — Colour glide
- **Colour glide, a new light mode**: Hue colour lamps move softly from one colour to the next, each taking over its neighbour's. Five palettes (candle-warm, sunset, ocean, forest, party) and three speeds. "Colour glide ocean slow", "Farbverlauf an", "Farbverlauf aus": typed, spoken or at the kiosk, without a model call; the chat can do it too, and the app has it in the light controls. Switching a lamp off or choosing another colour ends it for that lamp; afterwards the lamps look as before. It ends by itself after six hours, or at night when nobody uses it (`smarthome.glide`).

## 0.8.18 (2026-12-30) — Party party
- **Party**: "Hey Jarvis, party party" makes a plug of your choice blink about once a second, for example the Christmas tree, while Hue lamps glide slowly through strong colours. At the kiosk, in the app and in every chat, without a model call. "Party stop" ends it; afterwards everything is as it was before. At most one minute and six parties an hour, because the plug has a mechanical switch. Off by default: config section `party`.

## 0.8.17 (2026-12-30) — The glass orb as the app icon
- **New app icon**: the glass orb with the dot drawing its trail, on the phone (also as a one-colour themed icon and in notifications), in the browser tab and on the Mac. It follows your accent colour, now all six of them. All sizes come from `scripts/make_icons.py`.

## 0.8.16 (2026-12-30) — Updates with one button, and nobody's location is shared
- **App updates with one button**: every release is offered to every phone. The start page shows what is new, with Update and Later; nothing is installed before you tap Update, and Later hides that version for good (it stays under More > App update). No cable and no wireless debugging. A phone without the app gets it through a QR code (More > App update, or `/app download`). The app checks that an update has the same name and signature as itself. For whoever runs a server: `scripts/publish_app.py <ssh-host>` puts a build there, and an app newer than its server is held back until the server is updated.
- **Location is no longer shared**: "home / away / on the way" is gone from the app, chat, briefing and settings, and so is the shared parking spot. What was stored is deleted at the first start. Your own location still works for your own routes and leave-by times. Turning lights off when you leave now needs `unknown_is_away: true`, because Jarvis no longer knows whether somebody else is still home.
- **The living room in the app**: Home opens with the picture of the room, like the kiosk. Tap a lamp in it to switch it; one switch per lamp and "Room off" are below, then the list as before.
- **Three new widgets (app)**: the Jarvis board, "Needs you" and Scan. The board shows appointment titles and no money; both have a switch in Settings > Notifications.
- **Reminders ring in quiet hours** when you set them for a certain time. Everything else still waits.
- **Files in the chat**: finding, renaming, moving and deleting files works again. Renaming, moving and deleting always ask on a card first.
- **Kiosk**: one tap on Send or Pair is enough while the keyboard is open. Asked for the to-dos, it says only what its screen shows, never private ones.
- **A screen on another machine**: the kiosk can run on a machine without a Jarvis server. A small program there listens for the wake word, sets the brightness, shows the page and waits when the server is away. Install steps in docs/kiosk.md.
- **Backup**: library documents, pictures and receipts are saved too, each stored once. A copy sent to another machine contains them only encrypted. New switches: `backup.documents` and `backup.offsite.documents`.
- **Fixes**: a one-time routine missed by more than two hours is reported instead of vanishing; a monthly expense report that no channel took is sent again without a second model call; being offline no longer looks like an expired Google login; two instances starting at the same moment no longer crash one of them. The unused setting `mcp_servers` is gone; old configs still load.

## 0.8.15 (2026-12-27) — The kiosk on a small screen
- **Small screens (kiosk)**: the page now fits the 7 inch Raspberry Pi display (800x480), by itself and without a setting. The clock, Jarvis's line, the next departure and the timer stay large, all six tiles stay, and every button is big enough for a finger. Small tiles show one figure instead of two lines. Also for 1024x600, 800x600 and upright 720x1280. Screens from 1280x720 look as before.
- **Typing on a small screen (kiosk)**: the input stays visible above the keyboard, with the first items of the shopping list below it.

## 0.8.14 (2026-12-26) — The app looks like the kiosk
- **The app looks like the kiosk**: the same quiet dark surfaces without outlines, one font (Manrope), one set of line icons instead of mixed icons and emoji. Blue is Jarvis and the action to take, amber means "on" or "needs you". Nothing moved and nothing was removed; Classic and the front page both have it.
- **Always dark (app)**: the app stays dark whatever the phone says, also where the old default "System" was set. Settings > Appearance > Look offers "Follow the phone". Late in the evening the colours are a little calmer, like the kiosk's.
- **The new orb (app)**: the kiosk's sphere with moving light inside, on Android 13 and newer. Older phones, battery saver and "remove animations" keep the previous orb.

## 0.8.13 (2026-12-26) — A shared household: one meal plan, live lists
- **One meal plan for two**: `jarvis-instances share mealplan <names>` merges both plans into one that both can change. An evening both planned keeps both dinners until one is chosen. It looks first and writes only with `--apply`, makes a backup, can be run again after an interruption, and docs/instances.md says how to go back. Without the command everybody keeps an own plan.
- **Live refresh (app)**: shopping list, stock and meal plan follow within a few seconds when the other person changes them. Own changes that are not sent yet, or can still be undone, stay as they are.
- **Presence switch (app, Us)**: each person switches their own "home, away, on the way" on or off, also with `/presence on | off`. Off deletes the shared state at once and stays off. `us.presence.share` in the config is only the starting value now.
- **Who sees what (app: Us, Settings, first start)**: a page that says per area what the other person sees, what lies on the computer, what a display at home shows and what stays on the phone.
- **Order of updates**: update the server first. Older apps keep working; the new app hides the new parts on an older server.

## 0.8.12 (2026-12-26) — A dark kiosk, and a TV in standby is off
- **Dark look (kiosk)**: the page, the idle screen and the room picture stay dark all day; the screen brightness and the weather line still follow the sun. "By the sun" and "Day" are in the settings under "Look".
- **Standby (kiosk rooms)**: `standby_w` in `room.json` names the power below which a plugged device counts as off. Switching it on cuts its plug for 3 seconds, for devices that start by themselves when power returns; never for a critical plug.
- **Fix (kiosk rooms)**: "All off / All on" no longer acts on the state of an earlier visit, and its label changes at once.

## 0.8.11 (2026-12-25) — Offline changes are not lost, a new idle screen
- **Offline (app)**: shopping changes, to-dos, notes, ideas, journal lines, list changes, quick captures, quick expenses, replies typed into a notification and mail archiving are kept on the phone first and sent from there, once, also when the app is not opened again. Not kept: buttons, lights, calendar, settings and more; the list is in docs/app-api.md, "Offline".
- **Late messages (app)**: a chat message that waited more than 5 minutes is sent only after you say so. "Tomorrow" counts from when it was written. Buttons in a notification are never sent later.
- **Undo (app)**: for about 9 seconds after deleting a shopping item, to-do or list item and after archiving mail. Leaving the page does not cancel the delete.
- **Mail replies (app)**: a reply you changed but did not send is kept on the phone, encrypted, until you send or discard it.
- **Unpair (app)**: unsent changes stay on the phone for the same person and server. Before another one is paired, the app says how many it would delete.
- **Offline is not empty (app)**: Kitchen, Contracts, Mail and Inbox say how old their data is, or that it was not loaded yet.
- **Retries (server)**: a repeated request counts as a duplicate only when the first one was saved, for 60 days.
- **Order of updates**: update the server first. Phones from 0.8.7 on keep working with it and stay paired.
- **Idle screen (kiosk)**: by day the sky outside with the real position of the sun, clouds, rain, snow and fog from the kiosk's weather, and hills; at night coloured stars, constellations, the Milky Way and the moon in its phase, looking south. Dusk and dawn fade between them, and the clock moves aside for sun and moon.
- **One quiet line (kiosk)**: a running timer, a late train, a lamp left on at night, rain or snow soon, a change tomorrow; else the weather by day and nothing at night. The former glow can still be chosen in the settings.

## 0.8.10 (2026-12-25) — A new look for the kiosk
- **Kiosk**: calmer surfaces without outlines, tile sizes that fit their content, one bundled font (Manrope, OFL), one set of line icons, larger type on big screens. Blue belongs to Jarvis, amber means "on" or "needs you". One clock, Jarvis's line under the orb.
- **Orb**: drawn with WebGL, with light moving inside, dots that light the sphere and soft trails; same states and colours. The former orb takes over without WebGL or when the machine is too slow.
- **Rooms** (optional): a picture of a room in the lights panel whose lamps switch and show their real state. Pictures and names stay in the private instance folder and are served to kiosk devices only. See docs/kiosk.md.
- **Fix**: a critical plug that counts as a light can be switched off from the lights list again, after the confirmation.
- **Style sheet**: tokens, day and night colours and rules updated (docs/design-system).

## 0.8.9 (2026-12-25) — A server that looks after itself
- **After an outage**: a missed backup, security check and memory upkeep are caught up after the start or after a sleep; one notice says "I was offline from X to Y" (gaps over 15 minutes).
- **Battery** (Linux servers with one): a notice when the server runs on battery for 5 minutes, an urgent one at 30 %, one when power is back. New settings under `power:`; machines without a battery notice nothing.
- **One-command update**: `scripts/update_server.sh` checks, backs up, updates, waits for the start check of every instance and rolls back by itself; `--dry-run`, `--status`, `--rollback`. See docs/updating.md.
- **Watchdog**: `scripts/jarvis_watch.py install` keeps the outside check running after a reboot (macOS, Linux). The job watchdog no longer counts sleep as a stalled job.
- **To-dos and parcels**: a monthly to-do from the 31st stays on the last day; a delayed parcel is tracked again when a mail names a new day.
- **Channels**: a refused Discord token switches off only Discord, not the server. Notices that no channel took are sent again.
- **Ideas**: the ideas file is written safely, also with a full disk. Calendar network errors are reported clearly.
- **Tests**: no longer depend on today's date.

## 0.8.8 (2026-12-25) — Classic start screen by default
- **Start screen (app)**: the bottom bar with the chat as start screen is the default again. The tile front page stays available under Settings > Start screen > New. A layout someone picked themselves stays as it is.

## 0.8.7 (2026-12-22) — A new front page, with Jarvis at your side
- **Front page (app)**: the app opens on a page in the look of the kiosk instead of the chat: the orb, one line from Jarvis, a wide "My day" tile, six section tiles, the conversation, and "More" for everything else. It fits one screen without scrolling at normal font sizes. Tiles open their section and can be rearranged by holding them or in the settings.
- **Jarvis in every section**: a small orb in the corner; tap or hold to talk, or type. The answer appears over the section. An open question turns the orb amber. Not in the vault or in drive mode.
- **Back** returns to where you came from, also after a notification.
- **Start screen setting**: "Classic" brings back the bottom bar and the chat as the start.
- **Known limits**: open recipes and a running workout still cover the small orb; the weather shows the day's high.

## 0.8.6 (2026-12-22) — 23 server fixes
- **Reminders, medication and deadlines** count as sent only when a channel really took them; app notices still arrive when Discord is down; an old reminder is not repeated after 30 days; a repeating to-do is reminded again after a late completion.
- **Backup and memory**: a failed backup no longer replaces the day's good copy or pushes good ones out; a full disk can't empty memory files.
- **Shared money**: one broken recurring expense no longer stops the others; fixes for undo, dates around New Year, a missed monthly report and the 12-month view.
- **Contracts**: yearly total and end date corrected.
- **To-dos**: undo no longer deletes one you already had; undone ones don't come back; no daily prescription to-do once a pack is empty.
- **Mail**: sorting is more robust against malformed mails.
- **Schedules**: nightly jobs run on time after the machine slept; leave-by reminders come even when the timetable service is down.
- **Notices**: quiet hours and digests no longer repeat or lose items; night items are briefed once.
- **Start**: a missing Discord token no longer stops the server.

## 0.8.5 (2026-12-22) — Opus 5.6 and Sonnet 5.6
- **Models**: `opus` and `sonnet` now mean Opus 5.6 and Sonnet 5.6 everywhere; Jarvis turns the names into full model IDs himself (Agent SDK 0.2.203, Claude Code 2.1.356).
- **Which model answered**: usage records, the log and `/status` show the model that really answered; `/doctor` ("Models") and a start warning report a different or older one.
- **Upgrading an instance**: `scripts/update_models.py <instance folder>` lists old model IDs, `--apply` changes them and writes a backup. Chats that picked a model with `/model` keep it until `/model` is used again.
- **Model comparison**: 10 question-only regression requests (no writing tool allowed) and `scripts/compare_models.py`.
- **Changed instructions reach a running chat**: a new persona, setting or helper agent is told in the next turn instead of after a restart of the conversation.
- **Approvals**: a few more read-only shell commands (with `$`, brackets or `xargs`) may ask first.

## 0.8.4 (2026-12-22) — Talk to Jarvis from the home screen
- **Talk widget (app)**: tap the orb on the phone's home screen, speak, and see and hear the answer in a sheet over the home screen; the app stays closed. Typing, follow-up questions, interrupting, approvals, stop and "Open in app" work there too. A new 1x1 orb widget; the Ask widget becomes the wide "Talk to Jarvis" widget.
- **Privacy**: "Show message text on widgets" is off by default, so the Messages widget shows only the name and "New message".
- **All widgets**: readable in the light theme, old data shows its time, larger touch targets, German texts; personal widgets opt out of the lock screen on Android 16 and later.
- **Not yet tried on a real phone** when this was tagged: microphone, sound, calls, rotation and TalkBack in the new sheet.

## 0.8.3 (2026-12-22) — Backups that work, and eight fixes
- **Backup**: works on a new machine (missing folders are created); copies are plain files that open without side files, with a restore-and-read test. It now includes the workspace (memory), `config.yaml` and `agents.yaml`; secrets are left out or masked and skipped files are listed. A failing backup alerts the admin and stays under "Needs you". New guide: `docs/restore.md`.
- **Night shift (app)**: the settings row shows the status; starting a shift is its own row with a confirmation.
- **Approvals**: the whole command is shown in chat and inbox (secrets masked); notifications say when it is shortened.
- **Paperwork**: deadlines like "15.1." or "15 Jan" are understood; lines that can't be read are marked instead of dropped.
- **Post**: a mail stays in the list until you confirm it was sent; drafts with gaps like `[?]` can't be sent.
- **Learn**: "5 min" is a short session of at most 10 cards.
- **Contracts**: a failed save keeps the form open and shows the error.
- **Language (app)**: follows the phone's language until you pick one.
- **Upgrade note**: update the server and the app together; an older app shows answered mails again.

## 0.8.2 (2026-12-22) — Training, kitchen, to-dos and a calmer inbox
- **Training (app)**: its own section with Today, Plan and History; the running workout is one scrolling list with set tables, inline edit, supersets and rest per exercise; plans with rules and revisions; a finish summary with proposals to apply; cardio fields (speed, incline, level) kept apart from weight; plan-aware logging and corrections by chat.
- **Kitchen**: recipe search with a "cookable" share, dish photos with a crop step, staples that count as in stock, similar products that stand in for each other, merging of duplicates, a fridge list ("eat soon", used up, thrown away with undo) and a separate place for household items. Guessed best-before dates are gone.
- **To-dos**: snooze, a "slipped" list, duplicates caught, an inbox to confirm captured items and an opt-in weekly review.
- **Inbox**: only real questions stay, info expires after a day, and "Clear info" has an undo.
- **Kiosk**: a real night sky for the idle screen, the "Hey Jarvis" page hook with a setup script, a quieter idle screen, and "All lights" includes plug lights.
- **Post and money (app)**: leaving an edited draft asks before discarding it; contract documents open again.
- **Models**: the `opus` and `sonnet` aliases point to `claude-opus-5-6` and `claude-sonnet-5-6`, with prices for both. Agents that use the bare words `opus` or `sonnet`, and instances that name an older model in their own config, stay on 5.5 for now.
- **Fewer chat tools**: the couple, expense and file tools are merged into fewer ones. Finished files from agents (`output/`, `reports/`) can be sent.
- **For developers**: code map generator and viewer (`scripts/codemap/`), a draft design system from the kiosk (`docs/design-system/`), a config migration for the slim install, and a guide for moving to a new host.
- **Fixes**: a dropped mail connection is retried.
- **Known problem**: on a new machine the nightly backup fails until the folder `~/Jarvis/backups` exists. Create it by hand; the fix follows in 0.8.3.

## 0.8.1 (2026-12-16) — The Steam Deck home server and the household kiosk
- **Home server on Linux**: Jarvis now runs as a systemd user service on a Steam Deck (always on, Desktop mode, a watchdog that restarts hangs, linger so it survives logouts) and the household moved there from the Mac. New pieces: a portable secrets backend (Keychain on macOS, a 0600 file elsewhere), Linux guards and Tailscale CLI lookup, `Type=notify` units, an external watchdog script (`scripts/jarvis_watch.py`) with ntfy/webhook/macOS sinks, an app banner "server not reachable", and a **Change server** action in the app settings that keeps the pairing token. Guide: `docs/steamdeck.md`.
- **Moving an instance** (`jarvis-instances migrate`): `pack`, `unpack` (dry run first, checksums, integrity checks, rollback), `--rewrite-home`, symlinks into the shared folder, `pack-root`/`unpack-root` for the shared data and the `admin:`/`shared:` registry settings, registration of the moved instance, and hints for what a tool cannot carry (per-project MCP tools, Keychain items, Node, Tailscale serve). Runbook: `docs/migration.md`.
- **Household kiosk** (`/kiosk`, a full-screen web page for a shared display): its own device role with deny-by-default route and tool allow-lists and its own chat session; self-pairing on the machine itself (opt-in), reconnect with back-off, and a self-update check. The look is the "Bento" layout with the app's own orb ported 1:1 (hold the orb to talk, slide away to cancel), tiles that grow into panels (Today, Weather with a 7-day swipe, Lights with brightness presets and scenes, Shopping, Plugs, Timer) that can be rearranged by long-press and drag, an in-page keyboard (DE/EN, symbols, number pad), an "I heard" block with the transcript (fades after 5 s), Settings with Exit at the bottom, a departures line filter, a guest Wi-Fi QR that follows the network the machine is on, screen brightness presets (KDE), idle screens (embers by day, stars at night, switched by the sun) with a night brightness schedule, and an optional wake-on-voice. A laptop sandbox: `scripts/screenshots/run_kiosk_demo.sh`. Docs: `docs/kiosk.md`.
- **Wake word and speech**: an optional "Hey Jarvis" listener (openWakeWord, local, extra `wake`, event `kiosk.wake` to kiosk devices only); speech recognition tuning (hotwords, language hint, voice filter and a start-of-sentence correction of "Java" to "Jarvis", `docs/stt.md`); silent recordings are answered at once; the Android dictation gets biasing words (Android 13+, Settings > Language).
- **Plugs and lights**: plugs flagged `light: true` count as lights ("turn off all lights" includes the Christmas tree); plug energy per day and week, standby report and optional done/still-on alerts; the state of lights and plugs is fresh right after any change.
- **Workouts and chat**: a focus-mode workout screen and start/finish events; compact list cards in the chat (todos, shopping, reminders, briefing summary); a chat session whose stored Claude history is gone (after a move) starts a fresh one instead of failing; the Inbox no longer crashes on mixed timestamp types.
- **Ideas inbox for the household**: one shared file for everyone sharing it, every note carries who wrote it, "annoying:"/"nervt:" prefixes file annoyances, the admin gets a weekly summary of the others' notes, and the app's Notes go through the same code.
- **Debugger contact** (admin): read-only status and hints, never code changes.
- **Fixes and hardening**: the phone calendar window uses its injectable clock (a midnight-flaky test), the `voice` extra pins `av<19`, privacy gate clean again, CI green.
- **Not in this release**: the Pi image and installer (0.9), the desktop app (0.10), a real star sky for the idle screen, and the style sheet derived from the kiosk.

## 0.8.0 (2026-12-15) — Everyday: list cards, workout focus mode, plug energy
- **Chat list cards (app)**: `/todos` sends a compact list card (rows grouped by day or area, first 5 rows, "Show all (N)", one Done button per row through the offline outbox); `/shop` and the morning reminders use the same card; a briefing of 8 or more lines opens as a summary card (one line, 2 rows per section, "show all"). Other channels keep the text. Mail and search card builders exist but stay unused until chat tools can attach a card.
- **Workout focus mode (app)**: one exercise in focus with chips to switch, big steppers and a full-width "Log set", the rest bar pinned on top, Finish in the header and Discard in the menu, one mic button, the exercise history as a bottom sheet. The Training tab leads with the next template and a Start button and has List / Charts / Records. Kg/lb and partner share moved to the Sync tab; a Training shortcut sits on Health Today.
- **Workout events**: `workouts.started` and `workouts.finished` on the core bus (title, times, minutes, exercise and set counts; no weights or notes), published from the app, `/workout finish`, chat tools and offline sync. No consumer yet.
- **Plug energy**: kWh per plug per day and week from the stored readings, a standby report, `GET /plugs/energy`, `/plug energy [name] [days]`, the tool `plug_energy` and a weekly-review line (`plugs.weekly_line`). No price setting.
- **Plug alerts** (off by default, `plugs.alerts`): `cycle_done` notice after a sustained run and a sustained low; `still_on` nudge with Switch off / Leave on buttons when everyone is away.
- **Debugger contact (admin only)**: `debugger_status` and `debugger_hint` tools and `/debugger status|hint [job <id>] <text>`; read-only, hints are redacted, capped at 500 characters and handed to the next diagnosis as untrusted data. Nothing here starts or applies a fix.
- **Night shift**: `nightshift.mode: auto | ask | off`. In `ask` mode a weekly evening question ("Needs you", yes/no in chat and the app inbox, `ask_weekday`, `ask_time`) must be answered yes before the shift runs; no answer means no shift. Capped at 4 sessions per night by default, no question while the last night branch is unmerged (`skip_if_unmerged`). `/night` works in every mode. See docs/nightshift.md.
- **Hardening and fixes** (from the night branches of 12-12 and 12-13): stronger mail and log redaction (names in capitals, accents, commas, phone numbers, www links), privacy gate checks for Windows home paths and file names, UTF-8 safe command-line output, debug bundle masking, SQLite side-file permission check, and a number of small race and logging fixes.
- **Not in 0.8**: home automation leftovers, "running late" to the partner, the agent eval gate, the interests digest and the release signing key are dropped from this release. The restore of the off-machine backup copy was not run before the release.

## 0.7.5 (2026-12-14) — Needs you tab, find my phone, off-machine backup, CI
- **Backup**: optional off-machine copy (`backup.offsite`): the newest backup is packed with a checksum manifest, encrypted with `age` and copied to an external disk (skipped while unmounted) and/or an rclone-style command, 7 daily / 4 weekly kept; `/backup verify` decrypts the newest remote copy and checks checksums and databases; failures use the normal backup notice path. See docs/backup-offsite.md.
- **CI**: GitHub Actions workflow (ruff, pytest, Android unit tests + debug APK artifact), a privacy gate (gitleaks plus `scripts/privacy_gate.py` with optional `PRIVACY_PATTERNS` secret and a no-telemetry check), CONTRIBUTING.md, SECURITY.md and `docs/ci.md`.
- **Inbox as the single "Needs you" list (server)**: `GET /inbox` items are uniform (`source`, `urgency`, `answer` = approve_deny | options | text | open), ordered by urgency then oldest first; new `POST /inbox/<id>/answer` routes to the sub-agent prompt, held autonomy ask or feature handler (`Feature.inbox_answer`), idempotent by `client_id`. Answers show in `GET /autonomy/feed` as "answered by you" (additive fields); My day waiting jobs, the autonomy feed and `needs_you` notices carry `inbox_id`.
- **Admin console**: a "Find my phone" control (Ring / Stop, optional device name) on System > This Mac & devices; it calls the findphone service in-process, rings only this instance's own user's phones and shows the real result (ringing, not reachable, rate limit). Audited as `console.ring`.
- **Find my phone**: "find my phone" in chat or `/findphone` (and `POST /devices/ring`) makes a paired phone ring loudly on the alarm volume with a Stop button; success is reported only after the phone confirms; works while the app's live connection is up.
- **App**: the Inbox tab switches between "Needs you" (inline approve / pick / short answer, count badge) and "Jarvis did"; My day, the chat strip and `needs_you` notifications link into the item.
- **Agents**: example `jobhunt` agent rules (read-only mail lookup, one script via Bash).
- **Fixes**: the first progress line of a sub-agent job was throttled right after a start; CI gitleaks config and Android SDK step.

## 0.7.4 (2026-12-14) — briefing, todos, IR plugs, chat delete
- **Briefing**: one sectioned card (fixed order, per-section switches, weekday / weekend / travel adaptive) with parcels and money sections, a "Read it to me" button, a short chat pointer and a chat tool to switch sections.
- **Todos**: projects, priority, repeat, reminders, quick add, focus top 3 on Today, offline queue; chat card with Done buttons.
- **Plugs**: plug power can drive lights (rules with hysteresis and off delay), checked every second; Shelly websocket push feeds the rules at once.
- **Plugs**: IR/RF-controlled devices via a generic HTTP blaster provider (`provider: http_ir`, per-device on/off/toggle requests, optimistic state); see docs/plugins.md.
- **Dev inbox**: admin-only notes from the phone to the dev session (`dev_note`, `/dev`, `scripts/dev_inbox.py`).
- **Fixes**: a feature shutdown error in travel_auto; network timeouts in the live driving updates now log one line instead of a traceback; `aiohttp` is declared as a dependency.
- **Chat**: delete single messages (long-press in the app, works offline; `DELETE /messages/{id}`); suggested reply chips under Jarvis' last answer.
- **Todos**: due date and time pickers in the app; offline adds are deduplicated by `client_id`.
- **Workouts**: live elapsed clock, bottom bar (discard / add exercise / finish), finishing an empty workout offers to discard.
- **Fixes**: the Health Training tab no longer draws all its items on top of each other.
- **Tools**: `scripts/merge_plug_readings.py` merges renamed plug readings (idempotent, backs up first); README stats count tests via pytest collection.

## 0.7.3 (2026-12-12) — smart plugs, media pause, fresher light state
- **Smart plugs**: Shelly plugs (Gen2+/Gen3, Gen1 fallback) with chat tools, `/plug`, a Plugs card in the Home tab, "all lights off" includes plugs (critical plugs stay on), and every electricity reading kept in a database (`/plug readings`, CSV export).
- **Recording**: music and media pause while you record a voice message (Settings switch, on by default).
- **Lights**: Jarvis reads fresh light state, so it no longer says "already off" for a light that is on.
- **Money and lists**: native Lidl receipt card; list changes work offline; quiet connection notification; custom exercises get muscle group and equipment.

## 0.7.2 (2026-12-12) — works offline, buttons act directly, Health dashboard
- **Offline**: the app keeps a copy of what it last loaded (with an "as of" marker), queues your changes in one outbox with a sync chip (Retry / Discard), uploads in the background and keeps the chat history; widgets show their age. Mail is never cached.
- **Buttons act directly**: todos, commute, messages and briefing open their own sheets; lights off with Undo; cookable recipes view; scan entry; Home scene suggestions. New `/todos` endpoints and `POST /messages/send`.
- **Health dashboard**: native Today | Training | Sync tabs with sleep, steps, resting heart rate and weight (7/30 days), a health card in My day, kept offline (`GET /health/summary`).
- **Screens**: edit notes; rename lists and edit items; Files pull-to-refresh and multi-select (move, delete); Jarvis did filter by kind and expandable entries; Interests "For you" with Open / More like this / Dismiss and an empty state; Learn "Find my level" starts right away.

## 0.7.1 (2026-12-11) — fixes after the 0.7.0 survey
- **Money fully shared**: receipts live in a shared folder and open for both partners (old attachments moved over once); contracts are a shared store with their documents; receipt photos sent in chat attach to the booked expense; "Add receipt" (camera, photo, file) in the expense sheet; contract documents open in the file viewer.
- **Health page**: one header, Training | Sync switch, Health Connect settings in one card with the write toggle, dismissable Zepp tip, Back from trends returns to Health.
- **Chat**: a failed send stays as "not sent" with Retry / Discard; no jump to the bottom while you read older messages.
- **Routing**: My day and Inbox cards open the right page (never the chat for unknown targets); unavailable pages say why.
- **Drive mode**: Talk listens inside the drive screen and the reply shows there.
- **Small fixes**: Undo for list deletes, confirm for note deletes, Us swipe follows your finger, Interests form stays open on errors, Back on Levels returns to Jarvis did, Home empty state, lazy stock list, friendly Money errors, Post errors in the error colour + pull-to-refresh.
- **German**: every app text now has a German version (about 100 added); a test keeps it that way.

## 0.7.0 (2026-12-11) — Jarvis does things on its own, knows what you like, and the app is reorganised
Summary of 0.6.1–0.6.11, plus the new Apps tab and Files library.

**Apps tab and Files (new in 0.7.0)**
- **Apps** (was More): six spaces — Household, Papers, Us & people, Me, On the go, Jarvis — each a hub with its areas and tools; search over pages, tools, settings and files; recents, favourites, badges; long-press to pin to the bottom bar or launcher; one Settings page with its own search; the separate Tools screen is gone (old links still work). The Mac admin console, `/status all` and the dashboard menu use the same spaces.
- **Files**: one native library for reports, uploads, scanned letters, receipts, contracts and the vault (locked folder, names only). By kind first, then sender / year / tag chips, a Senders view, full-text search (local SQLite FTS5 index), Needs attention and Recents, thumbnails, grid/list; rename, re-tag, move, delete with Undo, trash and storage view; "Ask about this file" sends only that file to Claude.
- **Jarvis manages files with permission**: `files_find`, `files_rename`, `files_move`, `files_delete` propose a change (autonomy kind `files.manage`, ask first), every change is undoable and listed in Jarvis did; vault deletes always ask.

**My day and app**
- **My day** (was Today): up to 7 small cards that reorder by time of day, a "This week" card, hideable cards, briefing in a sheet; "More › page" breadcrumbs, scroll-to-top on tab re-tap, settings links from chat that highlight the section.
- **Command sheet**: a ⊞ button opens quick actions, pins and all tools (Voice memo, Photo, Scan letter included); suggestion chips appear only when time or place fits; pins become launcher shortcuts.
- **Notes and workouts**: Learned and Ideas tabs; custom exercises and voice-logged sets work offline and sync later.
- **Mail**: contacts count as known senders (hashes only on the server), new mail is sorted on arrival (IMAP IDLE), reply drafts show in the editor and are only sent after "I checked the draft".

**Automation and autonomy**
- **Autonomy framework**: every automatic action is a kind with a level (off, ask first, tell with 24 h Undo, silent); hard limits (never pay, delete data or read the partner's data; outside mail only after approval); kill switch `/auto off`; adaptive drop after repeated undos.
- **"Jarvis did"**: a feed of everything done on its own, by day, with Undo countdown and Do it / Skip for open asks; a Levels page and a My day card.
- **Usage-aware**: at 90 % of the 5-hour window background model work waits for the reset; chat always runs. Crashed feature loops restart on their own (1/5/15 min, then a notice).
- **Automations**: kitchen (low stock to list, meal plan ingredients, use-it-up swap, Lidl receipts), mail (deliveries, appointments to calendar, invoices, folder rules, newsletter unsubscribe), calendar and travel (travel blocks, commute check, packing list), health (checkups, refill reminders), money (receipts to split expenses, price changes, cancellation drafts), contracts (keep / cancel / unused), system (security fixes in a worktree, weekly disk tidy). "Off" also stops the older direct behaviour.
- **Notification gate**: quiet hours, digests and a driving hold; held items show up in the briefing's "while you slept" block.

**Interests**
- **Interests**: tell Jarvis what you like; a "For you" block in the brief (max 3, scored locally, no push). Sources: football, TV shows (TVmaze), stocks and crypto. Interests screen with stars, watch-for, mute, forget, "why did I get this?" and a spoiler guard; match-day live card.
- **Learned suggestions**: a nightly local pass offers at most 3 interests a week as Yes / No / Never cards.
- **Small talk and shared interests**: replies may use up to 3 fitting interests (per-user switch); an interest is shared only when both partners confirm; date and gift ideas use shared interests only.

**Vault and files**
- **Vault**: secret files encrypted on the phone (PBKDF2-SHA256 600k + AES-256-GCM); the server stores ciphertext and names only; Jarvis can list names but never read them; excluded from memory, search, OCR and plaintext backups. Passphrase or fingerprint unlock, auto-lock, send from chat or the share target, read-only browser decrypt at `/vault`. Threat model in docs/vault.md.
- **Scans**: confident scans file themselves with "Filed as ..." and Undo.

**Home and presence**
- **Presence**: home / away / on the way with a rounded ETA, shared only as these words, pausable (`/presence pause 2h`); lights on when you arrive after dark, off when everyone left.
- **Light groups**: name lights that go together and control them as one in chat, fast path and app; an alias that matches exactly a room's lights replaces that room in lists.
- **On/off overview**: `/status all` lists features, automations with levels, settings and sharing.

**Voice and orb**
- **Orb**: animated body and orbiting dots per state, smooth eased transitions, red when recording, six orb app icons.
- **Voice**: a designed voice (Qwen3-TTS on Apple Silicon, optional extra) with Piper and the phone voice as fallbacks; times, dates, units and money are spoken properly.

**Admin and instances**
- **Admin app**: sidebar (Overview, People, Compare, Activity, System), a page per person, permissions as a form, typed confirms, Automations tab with levels, kill switch and a compared matrix, activity across both instances.

**Quality**
- Tests no longer start the real Claude CLI; TV listings use the configured country; German titles for automation kinds; partner messages show full text in notifications.

## 0.6.11 (2026-12-11) — interests wave 3, cleanups
- **Learned interests**: a nightly local pass over Spotify top artists, chat facts, newsletter senders and recurring calendar entries offers at most 3 interests a week as Yes / No / Never cards; candidates are matched against the football, TV and market catalogs where possible.
- **Interest small talk**: replies may pick up to 3 interests that fit the message (only those names go to Claude); per-user switch in settings.
- **Shared "us" interests**: an interest becomes shared only when both partners confirm; unshare any time; declined proposals show as declined, unanswered ones expire after 30 days. "Shared with partner" section in the Interests screen.
- **Date and gift ideas**: date plans suggest ideas from shared interests; birthday gift ideas for the partner use shared interests only.
- **Cleanups**: TV listings use the configured country (default Germany); German titles for automation kinds; undoing a filed scan marks the "Jarvis did" row undone; command sheet quick actions include Voice memo, Photo, Scan letter; pinned launcher shortcuts use the orb icon; no more "Event loop is closed" at test exit.

## 0.6.10 (2026-12-11) — interests, vault rework
- **Interests**: tell Jarvis what you like ("ich mag X" → confirm card); `/interests`; a "For you" block in the morning brief (max 3, scored locally, no push); the football club is the first interest (`/football` kept). Sources: football (results, next match, table), TV shows (TVmaze: episode tonight, premieres, show ended; "Watch tonight" on My day from 17:00), stocks/crypto (big daily moves, 52-week highs/lows). Match-day live card on My day. Interests screen in the app (stars, watch-for, mute, forget, "why did I get this?") with a spoiler guard ("Result available — tap to reveal").
- **Vault**: readable in light and dark mode (contrast-tested), app-style layout (list, Add sheet, item sheet, menu), labelled setup checkbox; Jarvis can list vault names (`vault_list`, `/vault`) but never read them.

## 0.6.9 (2026-12-11) — automation control
- **Jarvis did (app)**: everything Jarvis did on its own, by day, with Undo countdown and Do it / Skip for open asks; on/paused switch; usage line; a Levels page; a My day card (amber when asks wait).
- **Admin app**: Automations tab per person (levels up to each cap, kill switch with confirm, apply bar), Compare › Automations matrix, Activity › Jarvis did across both instances, old asks under Needs attention.
- **Post tab**: reply drafts show in the editor (persisted across restarts), sent only after "I checked the draft"; Discard draft.
- **Scans**: a scan that filed itself shows "Filed as …" with Undo instead of the form.
- **Contracts**: a real keep / cancel / unused choice (chat + app); cancellation letters use it; German Kündigung template.

## 0.6.8 (2026-12-11)
- **Vault**: any non-empty passphrase is accepted (no minimum length); Jarvis now knows the vault exists and explains how to add and open files.

## 0.6.7 (2026-12-11) — vault
- **Vault**: secret files (recovery codes, keys) encrypted on the phone (PBKDF2-SHA256 600k + AES-256-GCM); the server stores ciphertext and names only, Jarvis sees names with 🔒 and can never read them; excluded from memory, search, OCR and plaintext backups. Unlock with passphrase or fingerprint, auto-lock, screenshots blocked. Send to the vault from chat ("in den Tresor", "🔒 To vault") or the "Jarvis Vault" share target. Read-only browser decrypt on the Mac at /vault. Threat model in docs/vault.md.

## 0.6.6 (2026-12-11)
- **Orb**: recording now turns clearly red (still eased, no size pop).

## 0.6.5 (2026-12-11) — smoother orb
- **Orb transitions**: the orb now morphs as one object — size, glow, colour (OKLab), breathing and moons ease from the current look (~0.5 s), can be interrupted mid-way and never restart their rhythm; the big/small collapse uses the same spring.
- **Recording**: no colour jump or size pop — slightly larger and warmer, glow follows a smoothed mic level; the lightest haptic tick on press-down only.
- **Preview**: "auto-cycle transitions" in the orb gallery (long-press the version line in More).

## 0.6.4 (2026-12-11) — animated orb, orb icons, light groups, on/off overview
- **Animated orb**: breathing body, orbiting dots or both, chosen per state (idle, listening, recording, thinking, speaking, tools, needs-you, offline); crossfades between states, light haptics when recording starts, a reply arrives or Jarvis needs you; follows the accent colour; reduced motion keeps it still. Long-press the version line in More to preview all states.
- **Orb app icons**: six new orb icons (one per accent) next to the classic cyan and rose ones; optional "App icon matches accent".
- **Light groups**: name lights that always go together ("TV lights") and control them as one, in chat, the fast path and the app; arrival/leave lights use them.
- **On/off overview**: `/status all` shows features, automations with their levels, settings and sharing; "set X to ask first" changes an automation level with Undo.

## 0.6.3 (2026-12-11) — automations group 2, mail automations, new voice, shortcuts
- **New voice**: a designed "butler" voice (Qwen3-TTS on Apple Silicon, optional extra `voice-mlx`), cloned from one saved reference clip so it stays the same; Piper Thorsten high and the phone voice as fallbacks; times, dates, units and money are spoken properly; `/voice`, `/voice redesign`.
- **Shortcuts**: the rows under the orb are gone; a ⊞ button in the input bar opens a command sheet (quick actions, pins, all tools, edit pins); up to 3 suggestion chips appear only when time or place fits; pins also become launcher shortcuts.
- **Mail automations**: deliveries on My day, appointments → calendar (ask), invoices → paperwork + pay-by todo, learned folder rules (ask), unsubscribe ignored newsletters (ask), reply drafts that are never sent without your check.
- **Calendar & travel**: travel-time blocks, morning commute check, trip packing list + todos, birthday gift ideas.
- **Health**: checkups with intervals (`/checkups`, also learned from calendar), calmer mornings after short sleep, medication refill reminders.
- **Home**: lights on when you arrive after dark, off when everyone left (uses presence).
- **Money & paperwork**: grocery receipts become split expenses (photos too), subscription price change line, cancellation letter drafts before notice deadlines (ask), confident scans file themselves.
- **"Off" means off**: an automation set to off also stops the older direct behaviour (min stock auto-add, meal plan card, Lidl stocking).

## 0.6.2 (2026-12-11) — autonomy, kitchen and system automations, presence
- **Autonomy framework**: every automatic action has a level (silent / tell with 24 h undo / ask first), hard limits (never pay, delete data or read the partner's data; outside mail only after approval), kill switch `/auto off`, "Jarvis did" feed API, audit log entries.
- **Usage-aware**: at 90 % of the 5-hour window background work waits for the reset; chat always runs. Crashed feature loops restart on their own (1/5/15 min, then a notice).
- **Kitchen automations**: low stock → shopping list, accepted meal plan → missing ingredients on the list, use-it-up dinner swap (ask), Lidl receipt ticks off the list and fills stock.
- **System automations**: security fixes tested right away in a worktree (ask), weekly disk tidy with a 24 h trash.
- **Us presence**: home / away / on the way with a rounded ETA, shared only as these words; pause any time (`/presence pause 2h`); card on the Us screen and a line on My day.
- **Admin app overhaul**: sidebar (Overview · People · Compare · Activity · System), a page per person, permissions as a form, typed confirms in a sheet, popover in sections.
- **Fix**: partner messages show the full text in the notification.

## 0.6.1 (2026-12-11) — after-0.6 wave 1
- **My day** (was Today): up to 7 small cards that reorder by time of day (morning: weather, leave-by, agenda; evening: tonight, tomorrow, done today, wrap-up); empty cards disappear; "This week" card for the next 7 days; briefing opens in a sheet; cards can be hidden (⋮ or long-press); shortcuts moved under the orb on the Jarvis tab.
- **Notes**: new "Learned" tab with an Edit dialog (edit, forget) and an "Ideas" tab (add, delete).
- **Navigation**: "More › page" breadcrumb; re-tapping the active tab scrolls to the top; settings links from chat scroll to and highlight the section.
- **Mail**: senders in your contacts count as known (only hashes kept on the server); new mail is sorted right when it arrives (IMAP IDLE).
- **Workouts offline**: custom exercises and voice-logged sets ("bench press 80 kg 8 reps") work without a connection and sync later.

## 0.6.0 (2026-12-11)
**Jarvis runs itself, anywhere — and does a lot more of daily life.** Summary of 0.5.1–0.5.10:

**Runs itself**
- **Admin console + Mac app** (`/admin`, Jarvis Admin.app, menu-bar popover): Overview, Users & roles, Permissions, Features, Connections, Insights (spend, runs, notifications), Agents & jobs, Security & backups (Scan now, Backup now), secrets status (set/missing only), Ideas, audit log with hash chain; restart buttons, per-instance overrides, typed confirmations; loopback/tailnet only.
- **Sub-agent jobs survive restarts** (checkpoints; resume, re-run or Retry/Drop card, never twice).
- **Claude login from the app** (status, "login needed" notice, URL + code or setup token; subscription only).
- **App update channels**: admin gets every build, user instances major releases or what the admin releases.
- **Self-check catches soft failures** ("I can't", repeated requests) for the weekly review; **update canary** tests dependency updates overnight (off by default).
- **Offline-first app**: messages, shopping, notes, lists and whole workouts work without a connection and sync once.

**Faster and smarter**
- **Fast path**: lights, shopping, timers, reminders, calendar entries, lists, notes, ideas, workout sets and settings handled locally without a model (⚡).
- **Settings from chat** with Undo and "open settings" deep links; **saved places** as directions targets; **week agenda** and events by phrase; **voice memo → todos/shopping/dates**; **"what Jarvis learned"** weekly review; **ideas inbox** per person.

**Kitchen and money**
- **Recipes in from anywhere**: link (schema.org, local), photo, PDF, files, text/dictation, manual — one review with product matching.
- **Weekly meal plan** with Week tab, who cooks, partner ask, missing items to the list; **use-it-up** suggestions; **price history** from receipts; **Lidl review** (map all, remembered mappings); **stock moves** between places and duplicate tidy; Pantry/Vorrat labels.
- **Contracts & subscriptions** with notice reminders; **paperwork scanner** (on-device scanner, filed by type/year, deadline reminders).

**Life**
- **Workout tracking** (private per person, offline): logger with last values, steppers, rest timer, PRs, charts, templates, Health Connect write; **Health as a full page**; **weekly health card**.
- **Lists** (shared with the partner per list), **notes and journal**, **birthdays and gift ideas**, **bucket list with private swipes** and **date-night planner**.
- **Post tab**: mail sorted locally into needs reply / info / bulk, summaries and drafts only for opened mail (redacted), never auto-send.

**App**
- Decluttered Jarvis tab (orb, "Now" strip), swipe everywhere incl. More pages, predictive back, inbox snooze/dismiss on every item, help requests with a description, OpenStreetMap tiles (soft light / brighter dark), chat freeze on route cards fixed.

## 0.5.10 (2026-12-11) — 0.6 wave 5–6
- **Inbox**: every item can be snoozed (later today / tomorrow / next week / date) or dismissed; swipes, long-press menu, Undo, "Snoozed" section; settle-up gets Settle now / Remind me later / Dismiss.
- **Contracts & subscriptions**: Money → Verträge with totals, suggestions from recurring expenses and contract letters, notice-deadline reminders 30 and 7 days ahead.
- **Offline-first**: workouts (whole session incl. app restart), list ticks/adds and notes work without a connection and sync once.
- **Claude login from the app**: login status on the Server page, "Claude login needed" notice, sign-in via URL + code or a setup token (subscription only, never an API key).
- **Us**: bucket list with private swipes (only mutual matches visible) and a date-night planner with ask-partner and surprise mode.
- **Ideas inbox**: "idea: …" / `/idea` saves feature wishes per instance; admin console shows them.
- **Update canary** (off by default): weekly dependency updates tested in a worktree, Apply / Skip card.

## 0.5.9 (2026-12-11) — 0.6 wave 4
- **Weekly meal plan**: Sunday proposal of 7 dinners from your recipes (expiring stock first, fits your own calendar, a leftovers day, budget hint), plan card with Accept / Swap / Regenerate / Ask partner, Week tab in Kitchen with who cooks per day, missing items to the shopping list, tonight's dinner on Today and in the briefing, an afternoon nudge for the cook.
- **Post tab (mail triage)**: needs reply / info / bulk sorted locally from headers; summary and draft only for the opened mail (redacted); sending stays locked until you confirm you checked the draft and then opens your mail app; archive-all for bulk, unsubscribe helper; reply mail in the action inbox.
- **Settings from chat**: Jarvis changes everyday settings ("Sprachausgabe aus", "dark mode on", quiet hours …) with Undo, asks first for some, and points to the exact page (with an "Open settings" button) for permissions, logins and admin settings.
- **Health is a full page**: Health Connect, today, trends and Training in one place; every entry point (More, Today shortcut, bottom tab, Connections, deep links) opens it.
- **Navigation**: swipe between tabs inside More pages too, re-tap More to return to its list, predictive back gesture.

## 0.5.8 (2026-12-11) — 0.6 waves 3–4
- **Workout tracking** (both instances, private per person): Training in Health with an active-workout logger (last time's values, +/- steppers, mic per exercise, rest timer notification, PR badge), history and exercise charts (weight, e1RM, volume, reps; 4W/3M/1Y/All), templates from sessions, optional Health Connect write, optional partner summary (sessions per week only, off by default). Chat and fast path: "Bankdrücken 3×8 mit 60" with Undo.
- **Lists**: named checklists by chat or app (More → Lists), quick adds on the fast path, optional per-list sharing with the partner.
- **Paperwork scanner**: scan a letter (on-device ML Kit scanner), confirm the fields, filed into the library by type and year, deadline reminders 7 days and 1 day ahead, letter search.
- **Notes and journal**: quick notes ("notiz: …"), optional evening journal line, search.
- **Recipe import from PDF and files**, multi-page photos.
- **Offline queue**: messages, shopping adds and notes typed while the server is unreachable are sent once it's back (server-side de-duplication).

## 0.5.7 (2026-12-11) — 0.6 wave 2 + extras
- **Recipes in, smoothly**: Recipes → Add recipe (Link · Photo · Text · Manual) and "Save as recipe" in the share sheet. Links read schema.org data locally (model only without it), photos are read once and deleted, ingredient lines ("200 g Mehl", "1/2 TL Salz") are parsed locally. Every path ends in one review draft with product matching and a duplicate check.
- **What Jarvis learned**: weekly card (Sunday 18:00) with Keep / Edit / Forget per new fact; `/learned`.
- **Week agenda and events by phrase**: "what's my week?", "Zahnarzt Dienstag 15 Uhr" → draft with confirm (also on the fast path).
- **Voice memo to tasks**: long voice messages (or "Notiz…", `/memo`) are split into todos, shopping, appointments, reminders and notes on one confirm card.
- **Birthdays and gift ideas** (phone contacts: name + birthday only), reminders a week ahead and on the day; **weekly health card** (Sunday 19:00).
- **Admin console**: secrets screen (set/missing only), Scan now / Backup now; the self-check lists soft failures in the weekly review.
- **App update channels**: admin every build, user instances major updates or what the admin releases (`/app release <name>`).

## 0.5.6 (2026-12-11) — 0.6 wave 1
- **Quick local commands (fast path)**: lights, shopping list adds, timers/reminders and "where is X" are handled instantly without a Claude run, in German and English (replies start with ⚡); anything unsure goes to Claude as before. `/fast`, `fastpath.*` config, `docs/fastpath.md`.
- **Sub-agent jobs survive restarts**: job state and checkpoints are saved; after a restart queued jobs start again, waiting ones keep waiting, running ones follow `on_restart: rerun|ask|drop` (default ask → Retry / Drop card); at most two runs, never twice.
- **Kitchen**: Pantry/Vorrat labels everywhere, Lidl "Map all suggested", "Use it up" (recipes ranked by expiring stock, briefing hint), price history from receipts with a sparkline and a quiet note on price jumps.

## 0.5.5 (2026-12-11)
- **Map looks**: Auto uses "OSM Soft" in light theme (calmer colours, close to the old CARTO Voyager look) and a brighter inverted dark look; the plain tiles stay available as "OpenStreetMap classic". Cached previews are redrawn.

## 0.5.4 (2026-12-11)
- **Maps on OpenStreetMap**: CARTO basemaps now require an API key, so map previews and the fullscreen map use standard OSM tiles (no key); dark theme darkens them in the app. Specific User-Agent, 7-day tile cache, attribution shown.
- **Get help**: the help button opens a sheet — "What's wrong?" plus a topic (App, Kitchen, Money, Learning, Lidl, Calendar, Other); the admin gets one message with the text and a short status note (`POST /api/v1/help-request`).
- **Admin console (phase 2)**: editable Users & roles, Permissions, Features and Connections screens, typed confirmations, full audit; `jarvis-admin install-app` builds a Mac app; connections can be paused.
- **Tests**: 31 new safety tests, shared fakes, an expenses insert fix.

## 0.5.3 (2026-12-11)
- **Fix: chat froze while scrolling** past route cards. Chat route previews are now a cached map image (tiles fetched off the main thread, route drawn on top) instead of a live map view; coordinates, sizes and zoom are validated; the fullscreen map has repetition off and clamped zoom/scroll.
- **Orb**: collapses only after a real upward drag and grows back at the newest message once scrolling stops, so it no longer flickers.

## 0.5.2 (2026-12-11)
- **Jarvis tab, decluttered**: greeting line, the orb (shrinks while you scroll back), a "Now" strip with at most three chips that appear only when relevant (a job that needs you, leave-by, a new message from the other instance, the morning briefing, open todos), the agents strip only while a job runs, then the chat. Shortcuts and pinned tools moved to a Shortcuts section on Today. Chips and placeholder are localized (EN/DE).
- **Kitchen moves**: the stock take offers Move / Keep both for items stored at another place; an "In two places" list tidies duplicates; the stock item dialog has "Move to" chips. Chat tool `stock_move`; API `/kitchen/stock/move`, `/kitchen/duplicates`.
- **Admin console (phase 1)**: `/admin` on the admin instance (Overview, Users & roles), paired with `/console`; `jarvis-admin` Mac client; audit log.
- **Fixes**: the app no longer crashes when the server drops a connection while Kitchen or Money refreshes; `/status` sends `instance.person` for the greeting; the admin-only argument check ignores command case; faster tests.

## 0.5.1 (2026-12-11)
- **Lidl review**: unclear receipt items can be mapped to a stock product, added as new, or ignored — from chat (`/lidl review` now shows "maybe" matches; `/lidl map` creates a missing product) and in the app (Connections → Lidl → Review). Mappings are remembered. New API `GET/POST /api/v1/lidl/review`; the Lidl status carries a `review` count. Matching tolerates umlaut spellings and more receipt abbreviations.
- **Kitchen**: the storage place is called "Pantry" / "Vorrat" in the app and in chat.

## 0.5.0 (2026-12-11)
**Ready for a second person, and steady on its own.** Summary of 0.4.1–0.4.18:
- **Roles**: admin and user instances; operator notices (errors, security, backup, disk) go to the admin, the user gets plain status lines; admin-only commands, dashboard panels and an Instances page with counts only; the app shows a System section and Server tab to the admin.
- **Memory**: stable system prompt, session caps, limit-aware nightly upkeep; SDK tool search (12 core tools per call, ~70% fewer tokens); a local fact store with a `recall` tool, topic files and a short profile; a recall eval and a weekly dry-run regression set for tool choice.
- **Notifications v2**: three tiers, quiet hours and digests, clean sub-agent notifications (conversations, progress, full approval buttons), live leave-by (train and car), lock-screen privacy, deep links, an action inbox, buttons that survive restarts.
- **Connections from the phone**: calendar sync and writes, contacts lookup, music control, Hue pairing, guided mail setup, set home, zones-only location, keyless driving estimate, Lidl Plus receipts (unofficial, off by default) into expenses and kitchen stock.
- **App**: self-update banner, More in three groups with setup card and badges, English/German UI, Appearance (instance color, theme mode), maps with route preview and styles, driving mode, vocabulary list, money receipts/quick-add/reports, kitchen stock take and stock search, thumbs feedback.
- **Ops**: nightly local backups with restore test, smoke test after restart, disk watch, nightly security check, night shift that resumes after limits and restarts, one VERSION file for server and app, README auto-refresh on 0.x bumps.

- **Kitchen**: search in the stock list (name, alias, brand, category; place chips with counts; add a missing item to the shopping list).

## 0.4.18 (2026-12-11)
- **Kitchen stock take**: Kitchen → Stock take: photos (or text) per place → a check list matched to the existing stock (quantities are set, not added; unseen items stay unless you remove them); photos are deleted after recognition. Also as a chat tool.
- **Lidl**: the keyring entry for the token is per instance.
- **Buttons that survive restarts (M12)**: important card buttons are durable actions stored in `data/actions.db` ({kind, payload, created, expires, used}); features register a handler per kind at startup (`register_action`) that rebuilds the work from the payload. Migrated: Lidl and receipt (`expense_propose`) Save/Discard, night-shift Merge/Discard, message quick replies, sub-agent approvals and questions, calendar-write confirm; the inbox lists them while they are open. A button answers once across channels (Save closes Discard); a used one says "Already done", an expired one (or one whose waiting sub-agent or calendar write is gone) "expired, ask again". Discord buttons get stable custom ids resolved after a restart; the app's `POST /actions` adds `409` already done. Ad-hoc lambdas keep the in-memory path.
- **Lidl food rules**: cheeses (Parmigiano, grated Mozzarella, Gouda, Hirtenkäse), spices and baking (Zimt, Kurkuma, Muskat, Vanillinzucker, salt), seafood (mussels, prawns), dried fruit and nuts, winter drinks (Glühwein, Sekt, Wintertee, "heißer Winterapf."), salads (Romana, Röschen mixes) and ready meals (`meals`: bowls). Household and decor (Amaryllis, ribbons, plates, foil rolls, blenders, vacuum sealers, spoon scales, WC cleaner) are non-food: skipped, not reviewed.
- **Lidl duplicate account**: managed instances note a hashed account fingerprint in `shared/lidl/accounts.json`; when the same Lidl account is connected on two instances, the Lidl card and `GET /connections` (`settings.warning`, `settings.duplicate`) warn that receipts would be imported twice, and the instance that connected later skips its sync.

## 0.4.17 (2026-12-11)
- **Lidl receipts, local name matching**: receipt names are normalized without a model (abbreviations, pack sizes, brands, origin) and get a category guess. Matching order: your `/lidl map`, then existing kitchen products (exact, token set, difflib >= 0.85), then food and drinks become new stock items (kg for weighed goods), non-food is ignored (`lidl.stock_nonfood`), and only names without a category go to `/lidl review`. `/lidl reprocess` (and `reprocess_review()`) re-runs this over the review list. Optional `lidl.model_normalize` sends only the bare unclear names in one call per sync.
- **Lidl expenses**: `lidl.first_sync_days` (default 0): on a fresh connection older receipts get no expense card; a discarded receipt can no longer be saved from an old card.
- **Lidl "Sync now"**: `POST /api/v1/connections/lidl/sync` (any paired device, 60 s cooldown, 429 when too soon) and a button on the Lidl Plus card with a short result line; `/lidl` commands now work on user instances.

## 0.4.16 (2026-12-11)
- **Lidl Plus login**: the sign-in page showed only its skip link inside the app; the login view now presents as the normal mobile browser, fills the screen and uses a white page background.

## 0.4.15 (2026-12-11)
- **Lidl Plus login**: the in-app sign-in page rendered blank; the login view now enables DOM storage and cookies the page needs.
- **Fix**: the Lidl feature is built after Connections, so it registers as a connection (the app said "not found").

## 0.4.14 (2026-12-11)
- **Maps (app)**: every route card shows a non-interactive 16:9 map preview (route line, start and end markers; tap = fullscreen map; "Map unavailable" when no tiles arrive). Settings > Map style: Auto (CARTO Voyager in light, Dark Matter in dark; the default), OpenStreetMap, Humanitarian, OpenTopoMap, with an attribution line; the hard-coded colour inversion is gone.
- **Appearance (app)**: Settings > Appearance: colour scheme "Instance colour" (follows `instance.color` from `/status`, the default) or Blue, Pink, Green, Purple, Orange, Teal, each with a generated light and dark Material 3 palette checked for AA contrast; theme mode System, Light or Dark (also drives the map style Auto). The launcher icon keeps following the instance colour.
- **Driving mode**: when the car Bluetooth connects the app tells the server (`POST /api/v1/context/driving {on}`, `GET` reads it; the flag expires after 6 h if a disconnect is missed). While driving the agent gets a short per-turn hint (short spoken-style answers, route first, no lists; added to the user turn, not the system prompt) and `core/noticegate.py` holds whenever/for_you notices, releasing them as one digest when driving ends; safety, time-critical, approvals and replies still pass. The app offers a big-button Drive screen on connect (Talk, Navigate home, Next appointment route, Read last message) and plays spoken replies while it is open.
- **Lidl receipts, share fallback**: the share sheet has "Lidl receipt" (same confirm card as receipts). `expense_propose` takes optional `items`; after Save they go into the kitchen stock via `purchases_add` when the kitchen is on (expense only otherwise).
- **Lidl Plus card (app)**: Connections > Accounts: status, last sync, Connect with an in-app WebView login (the redirect to the Lidl app scheme is intercepted and posted to `/connections/lidl/callback`; cookies are cleared afterwards), a risk note and "Disconnect deletes receipts".

## 0.4.13 (2026-12-11)
- **Action inbox (app + server)**: `GET /api/v1/inbox` lists everything waiting for you: sub-agent approvals and questions, calendar confirmations, the night-shift merge card, Us questions, unread digests, and money needing action (a settle-up you owe, uncategorised entries). Each item has its own buttons, which are the card's real callbacks (`POST /actions`). App: an "Inbox" section (pinnable, in More by default), a count badge on Today and More, "Nothing waiting" when empty.
- **Thumbs and a weekly review**: thumbs up/down under Jarvis replies (`POST /chat/feedback`, stored in the instance db). On Sunday evening (`feedback.day` / `feedback.time`) the thumbs-down turns (only your request and the reply text, redacted locally) go to the model once for at most five concrete fixes; one report card to the admin only; nothing happens without feedback.
- **Expenses**: a receipt photo (chat, share sheet "Add as expense", or Money > Scan receipt) is read by the model and shown as a confirm card (`expense_propose`) before anything is saved. After you check off the last shopping item, the kitchen offers "Add 23,40 EUR groceries?" (usual amount from `GET /money/suggest`). A Quick Settings tile and a home-screen widget open a small add-expense dialog.
- **Monthly report**: on the 1st a report card for last month (category totals plus a two-sentence model comment; only the category totals leave the machine) and a PDF in the library folder `Finances/<group>/reports/` (drawn with Pillow, no new dependency; not indexed in the library database yet). The dashboard has an Expenses > Stats page (12 months, categories, paid vs consumed, largest entries). `expenses.monthly_report`, `expenses.report_hour`.
- **Languages**: the logic classes (job states, vocabulary labels, kitchen badge, widget formatters, Money/Kitchen notices, learn labels, percent texts) take string resources through a small `Strings` interface; the JVM tests stay pure and a new test scans them for hard-coded phrases.

## 0.4.11 (2026-12-11)
- **Roles (app)**: the app reads `role` / `admin_name` from `/status`. The admin sees a "System" group on More (Instances with an issues badge, Night shift, Errors & security, Usage & plan, Updates) and may add an optional **Server** tab (instances with status dot, version, issues, Restart with confirm; available, not pinned by default). A user has no System group; Tools hides the admin tools (Dashboard, Agents & jobs); Help & info offers "Get help from <admin>", a status-only `/tell` (versions and connection state, never chat content).
- **App version**: every API call sends `X-App-Version`, so the Instances page lists the phone app versions.
- **Languages**: the remaining visible texts (Today, Chat, Home, Kitchen, Money, Learn, Car, Health, Location, pairing, widgets, notification texts built in the app, update and capture UI) use string resources (`values/` English, `values-de/` German). A JVM test fails on hard-coded UI literals and on keys missing in German.
- **Quiet hours**: Settings > Notifications shows the quiet window and digest times from the server and lets you edit them.
- **Learn widget**: due count plus the next 2-3 due words; a tap starts a 5-minute session.
- **Server**: `GET/POST /api/v1/app/notifications {quiet, digests}` (validated, stored in `app_settings.json`, preferred by `core/noticegate.py` over `notifications.quiet/digests`, live without restart); admin-only `GET /api/v1/admin/instances` and `POST /api/v1/admin/instances/<name>/restart` (counts only; 403 for a user); `features.instances` in `/status`. Documented in `docs/app-api.md`.

## 0.4.10 (2026-12-11)
- **One version**: the `VERSION` file at the repo root is the single source of truth; the Android `versionName` and the server's reported version read it, `pyproject.toml` mirrors it (checked by `tests/test_version.py`). Release steps: `docs/release.md`.
- **Driving live leave-by**: for located events that transit does not track, the phone app gets the same live leave-by (`mode: "car"`, id `leave:car:<event id>`, extra `live_traffic` flag; keyless estimates are marked no live traffic). `driving.live_leave_by` / `driving.live_check_seconds`.
- **Tech debt**: recipe import drafts survive a restart; recipe and expense writes are one transaction (rolled back on error); a replaced recipe is only deleted after the new one is saved; the messages database is closed on shutdown; the agent timeout now includes the wait for a run slot.

## 0.4.9 (2026-12-11)
- **Live leave-by (app)**: from about 30 min before departure one ongoing notification "Leave 8:12 · S6 8:21 from X" with on time / delay, the arrival time and a progress bar, updated in place; sound only for the first post and when the leave time moves by more than 3 min. Android 16 promotes it (ProgressStyle, status-bar chip), older versions show a plain ongoing notification. Actions Route / Navigate (Google Maps) / Skip. The same row sits at the top of Today and its empty state shows the next appointment with a "Plan something" button.
- **Quick wins**: the expense date is a date picker with Today / Yesterday chips; "Learn 5 min today to keep it" starts a short session; the chat folds a sub-agent's progress lines into one expandable row per job.
- **Files on the phone**: a file requested in the app chat downloads and opens in the default app (ACTION_VIEW via FileProvider); above `files.auto_open_max_mb` (default 20) the app asks "Download 45 MB?" first. Discord requests keep the Mac buttons.
- **Languages**: the Connections sheets, onboarding and the location text use string resources (English default, Deutsch via values-de).
- **Server**: `Notice.live` (stable id, `depart_at`, state `done` at departure) for the transit leave-by, posted to the app only and updated in place; `files.auto_open_max_mb`; notification quiz answers already count in the learning history and XP (test added). Documented in `docs/app-api.md`.

## 0.4.8 (2026-12-11)
- **More (app)**: three headed groups in compact inset lists (Areas, Settings, Help & info); subtitles wrap instead of being cut. A status header shows instance, connection, server and app version in one tappable line (amber "offline · VPN off" when broken) and opens Connections. A "Setup" card (paired, notifications, calendar, assistant, music; "3 of 5 done") hides when done or dismissed. Row badges ("needs you" amber, "new" accent) with a dot on the More tab. A search icon in the Settings header searches settings pages and Connections cards.
- **Connections**: pairing moved here as the top "Jarvis server" card (status, VPN, live updates, server URL, re-pair by QR, unpair); "Connection & pairing" left More. Files moved into the Dashboard (tabs Overview / Files / Jobs / Errors); Tools lost its Settings group.
- **Language**: the app is English by default (also for existing installs); Settings > Language switches to Deutsch. More, Connections, Setup, Update, Notifications, Tools and the bottom bar use string resources (`values/`, `values-de/`). The connection detail sheets and other screens are not translated yet.
- **Server**: `POST /api/v1/app/settings {language}` stores the app's language in `<data_dir>/app_settings.json`; fixed notification texts prefer it over `notifications.language`.

## 0.4.7 (2026-12-11)
- **Verbindungen (app)**: new screen under More with cards for Kalender, Gesundheit, Orte, Musik, Kontakte, Hue, Zuhause festlegen, Mail and Verkehr. Status chips combine the server state with the phone permission; each card opens a sheet (what is shared, last sent, sync now, Trennen with a link to the Android settings). Health and Location moved into their cards.
- **Calendar**: pick which phone calendars to share (all off by default, new ones too), window past 0/1/7 and ahead 7/30/90 days, notes and attendees off by default; a WorkManager sync on calendar change (debounced 1 min), every 30 min and on app open; Jarvis can add, change and delete events (`calendar.write`).
- **Commands**: the app runs server commands from the SSE `command` event and `GET /commands` (calendar, contacts lookup, media control/now playing/open) and acks each one, unknown ones with an error. Contacts need READ_CONTACTS; music uses a notification listener, with a step-by-step coach for "restricted settings" on sideloaded apps.
- **Setup**: Zuhause festlegen (current place or address), Hue pairing with countdown, mail wizard with per-provider app-password steps, onboarding after QR pairing (home, then a connect checklist ending at the calendar picker). "Navigieren" on route cards opens Google Maps navigation.
- **Location**: the new default "Nur Orte" uses system proximity alerts for arrive/leave: no foreground service and no notification. Continuous tracking keeps a foreground service but on a silent minimum-importance channel ("Standort aktiv", only a Stoppen action). Installs that already shared positions keep continuous tracking.
- **Updates**: the server sends `app_update` when the APK changes (checked every 5 min); the app then runs its update check immediately.
- **Server**: `DELETE /connections/health` and `/location` also delete the stored health data and location history.

## 0.4.6 (2026-12-11)
- **More**: the update row now shows the installed app version ("App-Version 0.4.6").

## 0.4.5 (2026-12-11)
- **Notifications v2 (app)**: three channels by tier (Jetzt handeln / Für dich / Irgendwann; the old Alerts/Messages channels are removed on upgrade). Titles and bodies come from the notice, no generic Reply chip; approvals with all three buttons (Deny in red), reminders with Erledigt / Snooze 30 min / Morgen, the briefing as three lines with Tag planen / Anhören / Öffnen, the learning quiz with an inline answer field.
- Sub-agent questions and results are conversations (one Person per agent) with inline reply to that task; one silent ongoing progress notification per task; grouping per channel with a summary; lock screen shows content only for time-critical and safety items; taps open Today / Learn / Money / chat.
- **Settings**: Benachrichtigungen has "Test senden" and a link to the Android channel settings per channel.
- **Server**: `POST /chat` accepts an optional `reply_to` message id (answers a sub-agent's question).

## 0.4.4 (2026-12-11)
- **App self-update**: the app checks `GET /app/update` on start/resume (at most every 6 h) and shows "Update x.y.z bereit" on Today and under More. Installieren downloads with progress, verifies the sha256 and installs through the system installer (no adb); "Spaeter" hides the banner for 24 h. Optional quiet notification (off by default).
- **Server**: `GET /app/update` and `GET /app/apk` (device auth), `app.app_update: {enabled, apk_path}`.

## 0.4.3 (2026-12-11)
- **Learn**: new Vokabeln tab: search (French, English, German; accent-insensitive), status chips (Alle/Neu/Lernen/Gelernt/Faellig with counts), source chips (Lektion/Alltag/Fehler), word sheet with all three languages and a speaker, and select mode with "Diese ueben" (picked words come first in the next session). EN/DE switch for the language shown under the French word.
- **Server**: `GET /learn/vocab`, `POST /learn/practice`, cards carry an English meaning (old cards are filled by one batched, bare-words-only model call), `base_language` learn setting.

## 0.4.0 (2026-12-11)
Server and Android app now share one version.

- **Shared expenses**: a Tricount-style ledger between instances (splits, settle-up, recurring costs, trips, natural-language entry, CSV export), one-time Tricount/CSV importer with a balance check, analysis (sort/filter, breakdowns, top, recurring, recategorizer), `/money` commands and a dashboard page.
- **App**: Money tab (balance, add, settle, entries, analysis charts) and a customizable bottom bar (pin sections or keep them in More).
- **Us**: couple share point with a hard privacy wall, surprise mode, important dates with countdowns, appreciation notes.
- **Portability**: optional extras, systemd/Windows services, keyring secrets, Docker image and bootstrap scripts (see `docs/platforms.md`).
- **Also since 0.3**: Ask Jarvis widget, device actions, Spotify, inside jokes, learning (French), new icon, README screenshots and demo GIF.
