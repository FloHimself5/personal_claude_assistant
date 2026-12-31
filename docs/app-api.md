# Companion app API (`/api/v1`)

JSON API for the Android companion app. It runs on the dashboard server (default `127.0.0.1:8787`) and is
reached over the tailnet through `tailscale serve` at `dashboard.public_url`. Enable it with `app.enabled: true`
(see `config.example.yaml`). The app is a regular chat channel named `app`: messages go through the same
router as Discord messages (allowlist, `/commands`, one turn at a time per conversation).

All paths below are relative to `<public_url>/api/v1`.

## Pairing

1. On the server: `/app pair` in Discord (posts a QR code image plus the code as text) or `uv run app-pair`
   (prints the QR code in the terminal). A code is 8 characters (`A-Z` without `I`/`O`, `2-9`), one-time, and
   valid for 10 minutes. The QR code encodes:

   ```
   jarvis://pair?url=<url-encoded public_url>&code=<code>
   ```

2. The app calls `POST /pair` with `{"code": "<code>", "device_name": "Pixel 9"}` (case and `-`/spaces in the
   code are ignored). Response:

   ```json
   {"token": "<long random token>", "device": {"name": "Pixel 9"}, "user": "<owner id>"}
   ```

   The token is shown only once; the server stores only its SHA-256 hash. A device name that is already taken
   gets a suffix (`Pixel 9 (2)`). Wrong, used or expired codes → `401`.

Manage devices: `/app devices`, `/app revoke <name>` (Discord), or `uv run app-pair --list` /
`--revoke <name>`. Pairing and revoking are refused from the app itself.

## Kiosk

A kiosk is a device paired for a shared household display (anybody may use it), so the **server** restricts it.
`uv run assistant kiosk create <name>` prints a one-time pairing code and QR code like the phone pairing (the
token goes only to the device that redeems the code; it is stored hashed and never printed again);
`kiosk list` / `kiosk revoke <name>` manage them, and `/app revoke <name>` works too. Devices carry a `role`
(`owner` default, `kiosk`). There is no PIN or unlock mode.

- **Routes** (deny by default, table in `app_api/kiosk_routes.py`, checked in the shared device auth so routes
  added by features are denied until listed): `GET /status`, `POST /chat`, `POST /chat/stop` (only its own
  turns), `GET /events`, `GET /messages`, `GET|POST /kitchen/shopping`, `GET|POST /home` (switching only; the
  set-home location body is 403), `GET /plugs`, `POST /plugs/{name}`, `GET /todos`, `POST /upload` (one audio clip only, other files `415`;
  transcribed into the kiosk's own chat, the spoken `audio` reply comes with its signed `/files/` URL as for the
  app), `GET /kiosk/rooms` and `GET /kiosk/rooms/{room}/{picture}` (room pictures, kiosk devices only, docs/kiosk.md), `GET /kiosk/glance?lang=de|en` and `GET`/`POST /kiosk/display` (host screen brightness, see below). Everything else is `403`.
- **Wake word** (`kiosk.wake_word.enabled`, Linux, server and kiosk on the same machine): the event `kiosk.wake` `{score, at}` on `GET /events` (see the event table); a kiosk page may react by waking and listening. Owner devices never receive it.
- **Screen agent** (screen and server on different machines, docs/kiosk.md; kiosk devices only, `403` for others): after
  opening `GET /events` the agent sends `POST /kiosk/screen {screen, display}` (`screen` = 32 hex characters, the same id as
  the header `X-Jarvis-Screen` on the page's requests). `POST /kiosk/screen/wake {score, at}` -> `{ok, delivered}` sends
  `kiosk.wake` to the pages with that id (`409` = register first). The event `kiosk.screen.display` `{id, percent|null}` asks
  the agent to set or (null) read the brightness; it answers `POST /kiosk/screen/display {id, percent|null}`.
- **Guest Wi-Fi** (`kiosk.guest_wifi`, guest network only): `GET /kiosk/wifi` -> `{ssid, password, security, hidden, payload, qr_svg}` (`payload` = `WIFI:T:..;S:..;P:..;;` with escaping, `qr_svg` inline SVG); `404` when not configured (or, with `source: current`, when no Wi-Fi is readable from NetworkManager; that result is cached 20 s); `Cache-Control: no-store`.
- **Display** (`kiosk.display_control: true`, Linux with KDE Plasma, server and kiosk on the same machine): `GET /kiosk/display` -> `{available, percent, levels}`; `POST /kiosk/display {percent}` sets the host screen brightness through PowerDevil on the session bus (1..100; `0` is refused so the screen cannot be blacked out; `400` for a bad value, `404` when the option is off or the call fails).
- **Glance:** `{time, timezone, lang, weather, hourly, departures, sun}`; `weather` = `{min, max, rain_pct, sky, summary, days?}`
  (home weather; `days` = up to 7 x `{date, min, max, rain_pct, sky, summary, hourly: [{time, temp, rain_pct}]}`, index 0 = today,
  `hourly` every 3 h, same Open-Meteo position rounding, cached 30 min, absent when unavailable), `hourly` = `[{time, temp, rain_pct}]` (the next 8 hours, `null` without data), `departures` = `{stop, items: [{time, line, direction, delay_min, cancelled}]}` (saved transit
  stop, up to 12 items), `sun` = `{sunrise, sunset, is_day}` (`HH:MM` today in the server timezone at the home location;
  `null` as well on polar day/night); each `null` when not configured. Nothing else (no calendar, jobs, mail, money, health, commute).
- **Language:** `POST /chat` and `POST /upload` accept `lang` (`de`|`en`); the kiosk prompt then adds a one-line
  language rule.
- **Self-healing pairing** (`kiosk.auto_pair_local`, default off): `POST /kiosk/pair/local` (no token; optional
  `{name}`, default `kiosk`, 40 characters) -> `{token, device: {name, role: "kiosk"}, user}` like `POST /pair`.
  `404` unless the peer is loopback, `Host` is `localhost` / `127.0.0.1` / `[::1]` with the dashboard port and
  no proxy header (`X-Forwarded-*`, `Forwarded`, `X-Real-IP`, `Tailscale-User-*`) is present; `400` for a bad
  body; `429` above 6 per minute. One device per name (re-pair replaces the token); audited. Any local process
  can obtain a kiosk token while it is on (kiosk scope only); see docs/kiosk.md.
- **Page:** `GET /kiosk` and `/kiosk/<asset>` (public static shell, no data, strict CSP; see docs/kiosk.md).
- **Own chat and session:** a kiosk reads and writes the chat `kiosk:<device id>` and the session
  `app:kiosk:<device id>`, never the owner's chat or shared session. The router skips slash commands, capture,
  delegation, intercepts, attachments and incoming hooks for it.
- **Tools** (`core/kiosk.py`, exact names, deny by default): shopping add/list/check, lights/scenes, plug
  status/set, timer/alarm, transit departures/journey, `kiosk_todos` `list_todos` (only what its screen shows,
  `todos/kiosk_view.py`; the owner's `list_todos` is denied). No built-in tools (bash, web, files), no
  memory, mail, money, calendar, health, messages, delegation, dev tools. A PreToolUse guard denies anything
  else even if the model asks. Its system prompt is the short kiosk prompt only; no persona, profile, memory
  block or day context, and its session is never summarized into the owner's notes.

## Authentication and limits

Every endpoint except `POST /pair` and `GET /files/…` needs `Authorization: Bearer <token>`.

| Status | Meaning |
|---|---|
| 401 | missing, unknown or revoked token (`WWW-Authenticate: Bearer`) |
| 403 | the device was paired for a different owner (config changed) |
| 413 | body too large |
| 429 | rate limited (`Retry-After: 60`) |
| 503 | the assistant is starting or stopping (chat, actions, upload) |

Limits: `app.rate_per_minute` requests per device (default 120); `POST /pair` 10/min overall; after 30 failed
token checks in a minute every bearer request gets `429` for the rest of that minute. Body caps: 4 KB for
`/pair` and `/actions`, 64 KB for `/chat`, `location.max_body_kb` for `/location`, `app.max_upload_mb` for
`/upload` (multipart; `Content-Length` required).

Errors are JSON: `{"detail": "<text>"}`.

## Endpoints

### `GET /status`

```json
{"ok": true, "name": "jarvis", "version": "0.1.0", "user": "<owner id>", "device": "Pixel 9",
 "ready": true, "features": {"chat": true, "upload": true, "location": false, "streaming": true, "tts": false,
 "dashboard": true, "health": true, "widgets": true, "today": true, "home": true, "kitchen": true, "jobs": true}, "max_upload_bytes": 20971520,
 "instance": {"name": "alice", "color": "#7c4dff", "person": "Alice"}, "role": "admin", "admin_name": "Alice"}
```

`ready` is false while the assistant is starting or stopping. `upload` needs `media.enabled`, `location` needs
`location.enabled`, `health` needs `health.enabled` with `health.provider: app` or `auto`. `widgets` says whether
`GET /widgets` exists, `today` whether `GET /today` does, `home` whether `/home` (Hue, `smarthome.enabled`) does. `kitchen` whether `/kitchen/...` (`kitchen.enabled`) does. `jobs` whether `/jobs` (sub-agents, `delegation.enabled`) does. `max_upload_bytes` is the upload cap (`app.max_upload_mb`; 0 when uploads are off); the
app checks shared files against it before sending. `instance` names this Jarvis when several run on one
machine (`instance.name`, default the instance folder name; `color` is `#rrggbb` or empty); the app shows the
name with the colour as accent (`docs/instances.md`). `person` (optional, may be absent or empty) is the instance's person (registry `person`, else the capitalised name); the app greets with it ("Guten Morgen, <person>"). `role` is `admin` or `user` (`instances.yaml`; a
single classic Jarvis is `admin`) and `admin_name` the admin's display name ("" without one): a user's app
hides the admin's System section and offers "Get help from <admin_name>" (docs/instances.md "Roles").

Optional request header on any call: `X-App-Version: <versionName>`. The server records it per device; the
admin's Instances page shows which app version each paired phone runs (never the device name).

### `GET /app/update`, `GET /app/apk`

Self-update of the companion app. `GET /app/update` returns the app this server offers:
`{"version": "0.4.4", "versionCode": 27, "size": 12345678, "sha256": "<hex>", "built_at": "<ISO UTC>",
"min_server": "0.4.4", "notes": {"en": "...", "de": "..."}, "channel", "channel_label"}`, or
`{"available": false}` (disabled, no APK, or the app needs a newer server). `notes` (a short "what's new") is there
only when it was published with the app. `GET /app/apk` streams that file (404 when unavailable). Both need the
normal device token. The app compares `versionCode` with its own, shows an offer and, only after a tap on Update,
downloads, verifies the hash, the package name and the signing certificate (the installed app's) and hands the file to the system installer.

**Source.** One folder per machine, for all its instances: `<JARVIS_ROOT>/shared/app/`, filled by
`scripts/publish_app.py` ([updating.md](updating.md)). It holds the APK and `output-metadata.json`, which names the
APK file, version, sha256, certificate, notes and `min_server`. A file whose hash differs or is missing there, a link instead of a file and
an unreadable version are not offered. While
nothing is published there, the checkout's own Gradle build is offered. `app.app_update.apk_path` names another APK
(relative to the base dir, `output-metadata.json` beside it) and wins over both; `enabled: false` turns it all off.

**Server first.** An app is offered only when the running server is at least `min_server`; without that entry it is
the app's own version. So publishing before the server update is harmless: the offer appears after the update.

**Update channels** (`app.app_update.channel`, per instance): `every` (default for everyone) offers each published
app; `major` offers a copy in `<data_dir>/app_release/` and releases the newest app into it by itself only when its
minor/major part is higher than the released one (0.5.x -> 0.6.0); `manual` offers only what the admin released.
Before the first release, `major`/`manual` offer nothing. `channel` and `channel_label` are also sent when
`available` is false. The `app_update` ping fires when the offered file changes (checked every 5 minutes).

### `GET /app/get`, `POST /app/get/link`, `GET /app/get/apk`, `POST /app/download-code`

For a phone without the app, or with one that is too old. `POST /app/download-code` (device token, not a kiosk)
returns `{"code", "path", "expires"}`; the app shows `<server><path>#<code>` as a QR code (More > App update).
`/app download` in the chat and `uv run app-pair --download` make the same code. The other phone's browser opens the
page `/app/get` (no data in it), which posts `{"code"}` to `/app/get/link` and gets
`{"url", "version", "size"}`: a signed link, relative to the page, valid for 15 minutes.

The code is one-time, valid for 10 minutes, stored as a hash; 10 wrong codes per minute block that client (its
address, also behind the local proxy), not the others. It is kept apart from the pairing codes: it only downloads the app and never becomes a device token. Errors:
401 wrong, used or expired code; 404 no app to offer (the code stays valid); 429 too many wrong codes; 403 bad link.

### Offline queue and `client_id`

The app keeps chat texts, shopping adds (`POST /kitchen/shopping` with `action: add`) and notes (`POST /notes`)
made while the server is unreachable, and sends them in order when it is back (backoff 1 s to 60 s). Chat texts and
replies older than 5 minutes ("turn on the heater") and notes and shopping adds older than 24 h are only sent after the
user confirms. Each item carries a UUID: `client_msg_id` for `/chat`, an
optional `client_id` (string, ≤ 100 chars) on the shopping add and on `POST /notes`. The server ignores a repeated
id for 60 days (kept in the feature's sqlite db, recorded only after the write was saved, so a failed write is no
duplicate): the shopping add returns the current list without adding again, the note add returns
`{"ok": true, "duplicate": true, "note": ...}`. Servers up to 0.8.9 remember an id for 24 h.
Approvals, calendar confirms and other live-only actions are never queued.

The same outbox (one queue, one "N waiting to send" chip) also carries **state uploads**: one entry per workout
(`POST /workouts/sync`) and per list item change (`PUT /lists/{id}/items/by-client/{client_id}` or a `PATCH` of a
server item). A newer version replaces the queued one in place (the order holds), an entry edited while it was on
the wire goes again, and these entries never wait for the "send old items?" question. Pages read the last good
answers from a local cache while offline (lists, notes and journal, training: pack, list, weeks, history).

### Offline

How the Android app works without a connection (shared core: `data/OfflineCache.kt`, `data/Outbox.kt`,
`data/OfflineQueue.kt`, `data/UploadQueue.kt`). Server contract in short: **every write the app may queue is
idempotent by a client-made id.**

- **Reads.** `OfflineCache.cached(key, ttl) { api call }` returns the fresh answer, or the last good copy with
  `stale = true` and its `asOf` time when the connection fails (the page shows "as of 14:32 · offline"). The cache
  lives in app-private storage, is size-capped (about 3 MB, oldest entries go first) and is wiped on unpair. The unsent
  changes stay then: they go out when the same person pairs with the same server URL again; with another person or
  server the app says how many it would delete and asks first. **Mail
  content, the vault and credentials are never cached**; money and health data are.
- **Writes** go through the outbox: `OfflineController` (chat, shopping, notes, workouts, lists), `MoneyOutbox` and
  the upload queue are three sources behind one interface (`OutboxSource`) and one header chip ("3 waiting · synced 4
  min ago"); its sheet lists every queued item with Retry / Discard. Also queued: todos, shopping ticks and deletes,
  quick captures, quick expenses, replies typed into a notification, ideas, journal lines and mail archiving (ids only).
  In-app to-dos, notes, ideas, journal lines, list and shopping changes and the quick expense are queued first and sent
  from the queue, so an older waiting change never overwrites a newer one. A WorkManager job (`data/OutboxWorker.kt`)
  sends the same things when the app is not opened again (not workouts, plans, reviews and interests: they need the app).
  Items the server refuses (4xx) are kept as "refused" for Retry / Discard; 401 and 5xx are tried again (5 s to 15 min)
  and do not count as refused. Money changes that are refused are dropped with a message.
- **Not kept offline** (they need the server, and say so when it is away): buttons on cards and notifications
  ("say:" buttons and approvals are never sent later), lights, plugs and scenes, calendar entries and confirms, settings,
  messages between people, meal plan, stock and recipes, scanned purchases (kept, but sent by hand), contracts, settling
  up, sending a mail, "for tomorrow" of the brief, new lists, deleting an idea, and everything in the talk overlay.
- **Idempotency (`client_id`).** Each queued write carries its queue id: `client_msg_id` (`/chat`, `/upload`),
  `client_id` (shopping add, notes, list items, workouts and their sets and exercises, `POST /paperwork/scan` as a
  form field) or the entry uuid (`/money/entries`). The server remembers a repeated id for 60 days and answers like the
  first time (`duplicate: true` where there is no object to return again; `/paperwork/scan` then returns the draft
  if it still exists and does not read the scan a second time).
- **Conflicts.** State toggles and edits (tick a list item, a workout, a note edit) are **last write wins**: the
  newest queued version replaces the older one in place. **Deletes: the server wins**; a delete of something that is
  already gone counts as sent, and an edit of the text of a deleted object is refused (404) and shows as "refused". Adds never
  conflict (new id each). Approvals, calendar confirms and other live-only actions are never queued.
- **Undo** exists for four things only: deleting a shopping item, a todo or a list item, and archiving mail. They wait
  10 s in the queue on disk before they are sent (`OfflineController.submitHeld`), the Undo bar shows for 9 s of it; Undo
  takes them out again, closing the page or the app does not cancel them. There is no undo later, and none for notes,
  ideas, journal lines or messages.
- **Taking back an add whose answer got lost.** The server may have it: `{"action": "cancel", "client_id"}` on
  `POST /kitchen/shopping`, `DELETE /todos/by-client/{client_id}`; for list items the upsert by `client_id` finds the id.
  Only what that add created is removed. Servers up to 0.8.9 cannot cancel: the item is then back on the list.
- **Time.** `at` (epoch seconds) on `/chat`, `/todos/quick` and `/capture` is when it was written, so "tomorrow" counts
  from then; older than 30 days or in the future is ignored.
- **Mail.** Only the user's own changed, unsent replies are kept on the phone, sealed with a Keystore key
  (`data/MailDrafts.kt`), until they are sent or discarded.
- **Uploads** (photo, document, paperwork scan, voice memo): the files are copied into app-private storage and sent
  by WorkManager (needs a network, exponential backoff from 15 s, survives app kill and reboot). A voice memo
  with an on-device transcript queues only the text as a chat message; without one the audio goes up and the server
  transcribes it.
- **Chat** keeps the last page of history for offline reading; queued messages show "not sent yet".
- **Widgets** keep the last good data on screen with its age ("updated 12 min ago · offline") and refresh again once
  the connection returns (WorkManager retry with a network constraint).

### `POST /chat`

Body: `{"text": "...", "client_msg_id": "<uuid>", "at"?}` (`text` 1–16000 chars; `client_msg_id` optional, ≤ 100
chars; `at` = epoch seconds when it was typed: from 2 minutes on Jarvis is told the time, and no fast path runs). Returns `{"message": <Message>}` (the stored user message) at once; the reply arrives as events.
Repeating a `client_msg_id` returns the stored message without sending it again (safe retries).
Text starting with `/` is a command (`/status`, `/new`, `/todos`, …) like in Discord.
Optional `reply_to` (a message id, ≤ 40 chars): the text answers that message, e.g. a sub-agent's question
(the same as replying to it in Discord); it reaches that task instead of the master agent.

### `GET /events` (server-sent events)

`text/event-stream` for the user's chat (shared by all the user's devices). Resume with the standard
`Last-Event-ID` header (or `?last_event_id=N`): events after that id are replayed first, then live ones follow.
The server keeps the last `app.keep_events` (200) events. A `: ping` comment comes every 15 s.

```
id: 17
event: message.created
data: {"id": "9", "role": "assistant", "text": "...", ...}
```

| Event | `data` | Has `id` |
|---|---|---|
| `message.created` | Message (user messages from any device, assistant replies, cards) | yes |
| `message.edited` | Message, full new state (streaming updates, buttons closed) | yes |
| `message.deleted` | `{"id": "9"}` | yes |
| `typing` | `{"active": true \| false}` (assistant is working) | no (not replayed) |
| `job.updated` | Job (live sub-agent state, at most one per job every 2 s) | no (not replayed) |
| `job.finished` | Job with final `status` (`done`, `failed`, `cancelled`); the result card follows in chat | no (not replayed) |
| `command` | Command `{id, type, payload, created}` (see Command protocol) | no (not replayed; the phone reads `GET /commands` on connect) |
| `app_update` | `{versionCode}`: the APK on the server changed (checked every 5 min); the app runs its update check at once | no (not replayed) |
| `data.changed` | `{"areas": ["shopping", "stock", "mealplan"]}`: these changed on the server, by this app, in chat or by the other instance of a shared kitchen / meal plan (within about 2 s); reload what is on screen, with own unsent changes kept on top. The app reloads at most every 3 s, waits while it sends a change itself, and also reloads when the stream (re)connects. Older apps ignore the event | no (not replayed) |
| `kiosk.wake` | `{"score": 0.87, "at": "2026-12-16T18:04:05+00:00"}`: the local "Hey Jarvis" wake word was heard (`kiosk.wake_word`, docs/kiosk.md). Sent **only** to the event streams of kiosk-role devices (never to owner devices); no audio, only the score and the UTC time | no (not replayed) |
| `reset` | `{}`: the resume point is older than the kept events; reload `/messages` | no |

Streaming: a long reply is posted early and then edited about every 1.2 s, with ` ▌` at the end while it is
still being written; the last `message.edited` holds the final text. Short replies come as one
`message.created`.

Polling alternative: `GET /events?stream=0` (with `Last-Event-ID` / `last_event_id`) returns
`{"events": [{"id", "type", "data", "ts"}], "reset": bool}` and closes.

### Message object

```json
{
  "id": "9", "role": "user | assistant", "text": "fallback text (markdown)",
  "created": 1765370000.0, "edited": null, "client_msg_id": null, "reply_to": "8",
  "card": null,
  "actions": [{"label": "Later", "action_id": "Later"}],
  "actions_open": true,
  "files": [{"id": "abc", "name": "report.pdf", "size": 12345, "url": "/api/v1/files/abc?exp=…&sig=…"}],
  "audio": {"id": "def", "name": "9f3a.ogg", "size": 6380, "url": "/api/v1/files/def?exp=…&sig=…"},
  "importance": "normal",
  "kind": "report", "tier": "for_you", "open": "task:ab12",
  "title": "Mail: 12 mails sorted", "body": "Two need your answer.", "job": null
}
```

`audio` (assistant messages, optional; `null` when absent) is the spoken version of the reply (Ogg/Opus, or WAV when
the host has no ffmpeg), made by local Piper TTS (`tts.enabled`; `features.tts`). It is attached shortly after the
text, as a `message.edited` event, when the reply answers a voice message (`/speak voice`, the default), always
(`/speak on`) or never (`/speak off`). Fetch it like any file (signed `url`).

`importance` is a hint for phone notifications. Senders may set it explicitly (reminders and alerts —
weather, leave-by, location, connectivity, new errors — are `alert`; the briefing and other routine reports
are `normal`); otherwise it is guessed: `alert` (card accent `error`/`attention`, or the first line
starts with ⚠/❌/🚨/⏱, mentions leave-by or "something went wrong"/"failed"), `job` (task cards: footer
`<agent> · <job id> · <status>`), else `normal`. User messages are always `normal`.

#### Notification fields (notifications v2)

Every message carries these (empty strings / `null` for messages that are not notifications, e.g. user
messages and older ones). Use them to pick the Android channel, group and open the right screen.

| field | values |
|---|---|
| `kind` | `needs_you` (approval or question of a task) · `time_critical` (reminders, leave-by, actionable errors) · `safety` (DWD severe, security findings) · `conversation` (partner messages) · `report` (briefing, task results, night shift, mail) · `nudge` (quiz, jokes, Us, expenses, parking, Spotify, location) · `progress` (a task's progress entry) |
| `tier` | `act_now` (needs_you, time_critical, safety) · `for_you` (conversation, the briefing, task results) · `whenever` (nudge, other reports, progress). The three Android channels. |
| `open` | deep link on tap: `today` · `learn` · `money` · `chat` · `route` · `task:<job id>` ("" = the chat) |
| `title` / `body` | the notification title and one or two short sentences. Approvals: `<Agent> möchte <action>` + a one-line summary (no JSON); questions: `<Agent> fragt` + the question; results: `<Agent>: <what is done>`. Empty = derive from `text`/`card`. |
| `job` | only for `kind: "progress"`: `{"id", "agent", "state", "elapsed", "done"}` |
| `live` | only for a live leave-by (`kind: "time_critical"`, `open: "route"`), see below; else `null` |

`importance` stays for older apps and is derived from the tier (`act_now` = `alert`, `for_you`/`whenever` =
`normal`, `progress` = `low`).

**Progress entries.** A running task has one message with `kind: "progress"` (`importance: "low"`, never
notify): the server updates it in place (`message.edited`, same `id`), `job.done` becomes `true` at the end.
Collapse them per `job.id` (Q07); they are not sent to Discord. Only the result notifies.

**Live leave-by.** About 30 min before departure the server posts one message with `live` set and then
updates that same message in place (`message.edited`, same `id`) whenever the leave time, the ride or the
delay changes (not on every tick); at departure it sends a final update with `state: "done"`. The app shows
one ongoing notification (Android 16: promoted ongoing with a progress bar, older: plain ongoing; sound only
when the leave time moves by more than 3 min) and the same row at the top of Today. Not sent to Discord.

```json
"live": {"id": "leave:<event id>", "state": "active | done", "mode": "transit", "title": "Dentist",
         "depart_at": "2026-12-11T08:12:00+01:00", "starts_at": "2026-12-11T07:42:00+01:00",
         "ride_at": "2026-12-11T08:21:00+01:00", "line": "S6", "from": "Home Stop", "delay_min": 0,
         "arrive_at": "2026-12-11T08:55:00+01:00", "dest": {"name": "Center", "lat": 51.2, "lon": 6.8}}
```

Driving: for located events that transit does not track the server sends the same payload with
`"mode": "car"`, `id` `leave:car:<event id>`, empty `ride_at` / `line` / `from`, `delay_min` = traffic delay (`null`
for the keyless estimate) and an extra `"live_traffic": false` when the time is an estimate without live traffic.

`depart_at` is when to leave, `ride_at` the departure of the first ride, `starts_at` the start of the progress
bar, `arrive_at` the arrive-by time, `delay_min` is `null` when unknown. Skip is local to the app (it ignores
later updates with that `id`). Navigate opens `google.navigation:q=<dest>`; Route opens the route card.

**Files that open on the phone.** A file posted into the app chat by `send_file` (a request that came from the
app) carries `"auto_open": true` and `"auto_open_max_mb": 20` (`files.auto_open_max_mb`) in its `files` entry. The
app downloads it and opens it in the default app; above the limit it asks first ("Download 45 MB?"). Discord
requests get the Mac buttons as before.

**Approvals.** Buttons are, in this order, `Erlauben` / `Für diese Aufgabe erlauben` / `Ablehnen` (English
instance: `Allow` / `Allow for this task` / `Deny`); Deny is always last. Click them with `POST /actions`
like any button. Title and button texts follow `notifications.language` (`de` default, `en`).

**Quiet hours and digests** (`notifications: {quiet: "22:00-07:00", digests: ["12:30", "18:30"]}`): the server
holds items itself. During quiet hours only `safety`, `needs_you` and reminders the user set for a certain time
(`time_critical`, no extra field) arrive; low-tier reports and nudges
arrive as one digest message (`kind: "report"`, `tier: "for_you"`, `title: "Zusammenfassung"`, a bullet list
in `body`). Held night items show in the briefing's "while you slept" block. With target `both`, Discord gets a
silent copy; web push only goes out while no app device is paired.

`card` (optional rich layout; `text` is always the full fallback):

```json
{"title": "...", "subtitle": "...", "accent": "default | attention | ok | error",
 "sections": [{"heading": "...", "lines": ["..."]}],
 "buttons": [{"label": "Approve", "action_id": "approve", "url": ""},
             {"label": "Open report", "action_id": "", "url": "https://…"}],
 "footer": "..."}
```

Card kinds: `quiet` (one muted line), `report` (task report), `route` (below); no `kind` = plain card.

`kind: "route"` (car route checked with `drive_time`; one per distinct route, at most 2 per turn,
`importance: "low"`): `text` is the fallback with a Google Maps link, `buttons` has one link button
("Open in Google Maps"), and `data` holds:

```json
{"origin": "home", "destination": "Main St 1", "minutes": 25, "delay_min": 4, "km": 18.2,
 "leave_by": "09:05", "arrive_by": "09:30",
 "start": [52.52, 13.4], "end": [52.4, 13.1],
 "points": [[52.52, 13.4], [52.51, 13.39]],
 "maps_url": "https://www.google.com/maps/dir/?api=1&origin=52.52000,13.40000&destination=52.40000,13.10000&travelmode=driving"}
```

`points` is the route geometry as `[lat, lon]` (at most 300, simplified; may be empty), `leave_by` /
`arrive_by` are `"HH:MM"` or `""`. Clients without a map show the title/subtitle and the link button.

Buttons: card buttons with a `url` are links (open in the browser, no API call). Other card buttons and the
`actions` list call `POST /actions`. Show buttons only while `actions_open` is true. An `action_id` starting
with `say:` sends the rest as the user's own message. User messages with uploads list
`files: [{"name", "size", "content_type"}]` (no URL).

### `POST /actions`

Body: `{"message_id": "9", "action_id": "approve"}` → `{"ok": true}`. `404` unknown message or button,
`409` already done (a one-shot durable button, or one of its group, was already used, maybe from another
channel; `detail` "already done"), `410` expired (`detail` "expired, ask again": timed out, an ad-hoc
button whose server restarted, or the work can no longer be done, e.g. the sub-agent that asked is gone).
Both close the buttons (`message.edited` with `actions_open: false`). Important buttons (Lidl and receipt
Save/Discard, sub-agent approvals and questions, night-shift Merge/Discard, calendar confirm, message
quick replies) are durable: stored server side, they keep working after a server restart
(`core/actions.py`); the request is the same.

### `GET /messages?before=<id>&limit=<n>`

History, oldest first: the newest `limit` (1–100, default 50) messages with an id below `before` (omit for
the latest). Returns `{"messages": [<Message>], "last_event_id": N}`; open `/events` with that
`Last-Event-ID` to continue without gaps.

### `POST /upload`

`multipart/form-data` with one or more `file` fields (up to 10; their total counts against
`app.max_upload_mb`), `text` and `client_msg_id` (optional). The files are saved to the server's inbox and handled
like Discord attachments of one message (voice memo → transcript, photo → image, PDF → text, the library may keep
them). Returns `{"message": <Message>}`. `404` when uploads are disabled, `413` when too large (nothing is kept).
Repeating a `client_msg_id` returns the stored message (safe retries).

The app's share sheet puts the destination into `text`: *Ask Jarvis* sends the note as is, *Save to library*
prefixes "Save this to my library.", *Job ad → JobHunt* prefixes "Job ad:". Voice memos are `audio/mp4` (`.m4a`)
with an empty `text`.

### `GET /widgets?refresh=0|1`

Compact data for the home-screen widgets, cached on the server for 5 minutes (`refresh=1` rebuilds it):

```json
{"generated": "2026-12-10T09:00:00+01:00",
 "next_up": {"title": "Dentist", "start": "2026-12-10T11:00:00+01:00", "day": "today", "time": "11:00",
             "all_day": false, "location": "Main St 1", "leave_by": "10:12", "ride": "U2 10:17",
             "delay_min": 4, "cancelled": false},
 "todos": {"items": [{"id": 3, "text": "Call the bank", "due": "2026-12-08", "overdue": true, "today": false}],
           "open": 7, "overdue": 1},
 "job_hunt": {"line": "2 new lead(s) since yesterday (A, B)"}}
```

- `next_up`: the next timed event that hasn't ended (today/tomorrow), else today's all-day event; `null` without
  a calendar or when nothing is coming up. `leave_by`/`ride`/`delay_min`/`cancelled` come from the transit
  service (`transit.enabled`) for events with a location, else `null`/`false`.
- `todos`: top 5 open todos (overdue, today, next 7 days, later, undated); `null` if the store failed.
- `job_hunt`: the briefing's job-hunt line from `routines.exports_facts` (else bucket counts); `null` when not
  configured or nothing to say.

`404` on servers without the feed.

### `GET /today?refresh=0|1`

The app's *My day* tab (smart cards): one time-ordered list of today's items, the week ahead and today's
weather, cached on the server for 60 s (`refresh=1` rebuilds it). 404 when the endpoint is off;
`features.today` in `/status` says whether it exists.

```json
{"generated": "2026-12-10T09:00:00+01:00", "date": "2026-12-10",
 "items": [
   {"time": null, "kind": "todo", "title": "Pay rent", "detail": "overdue since 08.12.", "done": false,
    "action": {"label": "Done", "kind": "action", "value": "/done 1"}},
   {"time": "2026-12-10T08:00:00+01:00", "kind": "briefing", "title": "Morning briefing", "detail": "sent",
    "done": true, "action": {"label": "Run now", "kind": "action", "value": "/routine run briefing"}},
   {"time": "2026-12-10T10:12:00+01:00", "kind": "leave", "title": "Leave for Dentist",
    "detail": "U2 10:17 · +4 min", "done": false,
    "action": {"label": "Route", "kind": "url", "value": "https://www.google.com/maps/dir/?api=1&…"}}],
 "week": [
   {"date": "2026-12-11", "time": null, "kind": "event", "title": "Trip", "detail": ""},
   {"date": "2026-12-11", "time": "18:30", "kind": "meal", "title": "Dinner: Soup", "detail": "Sam cooks"},
   {"date": "2026-12-14", "time": null, "kind": "birthday", "title": "🎂 Alex (turns 36)", "detail": "birthday"}],
 "weather": {"city": "Town", "min": 2, "max": 7, "rain_pct": 40, "sky": "cloudy"},
 "sources": {"calendar": true, "todos": true, "jobs": true, "routines": true}}
```

- `time`: ISO local time, or `null` for untimed items (all-day events, overdue todos, waiting jobs), which come
  first; the rest is sorted by time. `done` marks past events, sent routines and past leave-by rows.
- `kind`: `event` (today's calendar), `leave` (leave-by for the next two located events, from transit; car
  via driving when there is no transit plan), `todo` (open, due today or overdue), `job` (delegated job waiting
  for an answer), `decision` (today's finished job whose report has `needs_user`), `briefing`, `routine`
  (built-in and chat routines with a slot today); features add their own (`Feature.today_items`): `meal`
  (tonight's dinner), `us` (Us dates coming up), `paperwork` (letter deadline today), `birthday` (today),
  `delivery` (a parcel on its way, from a shipping mail: title "Package from X", detail "expected Thu 17.12.").
- `week`: notable items of the next 7 days (tomorrow on, max 40), by day, untimed first: `event` (calendar;
  a multi-day all-day event once, on its first day ahead), `todo` (open, due that day) and feature items
  (`Feature.week_items(start, days)`): `meal`, `birthday`, `paperwork`, `us`. `time` is `"HH:MM"` or `null`.
  Older servers send no `week`; the app then hides the "This week" card.
- `weather`: today's forecast from the briefing's weather source (`routines.weather`), cached for 30 min;
  `null` when no place is set or it failed.
- `action` (optional): `chat` prefills the chat composer with `value`, `action` sends `value` as a chat
  command right away, `url` opens the link.
- `sources`: which services answered; a service that is off or failing just contributes no items. There are
  no scheduled smart-home scenes on the server; light routines show up as chat routines.

### `GET /jobs?active=0|1`

Live state of delegated sub-agent jobs (in memory; zero model tokens): active jobs (oldest first), then jobs
finished in the last 2 h (newest first); `active=1` lists active jobs only. Reload it after (re)connecting
`/events`; `job.updated` / `job.finished` events carry the same Job object.

```json
{"jobs": [{"id": "a1b2c3", "agent": "jobhunt", "mode": "search", "title": "find new leads",
  "status": "running", "active": true, "needs_you": false, "started_at": 1765400000.0, "elapsed": 130,
  "turns": 6, "tool_calls": 9, "activity": "fetching example.com", "text": "Found 3 new postings…",
  "note": "2/5 sites", "finished_at": null, "recovery": "", "log": [{"at": 1765400100.0, "text": "reading search.md"}]}]}
```

- `status`: `queued`, `running`, `waiting` (`needs_you`: a question or approval waits in chat; `activity` is
  then `waiting for your approval` / `waiting for your answer`), or a final `done`/`failed`/`cancelled`, or
  `interrupted` (a restart stopped it; a Retry / Drop card is in the chat).
- `recovery`: what the last restart did with the job: `resumed` (continued its session), `rerun` (started
  over), `requeued`, `interrupted` (waits for Retry / Drop), `dropped`; `""` for an undisturbed job.
- `activity`: the last tool use, human-readable; `log`: the last 15 activities; `text`: last assistant text
  (≤ 120 chars); `note`: the agent's own progress note. Tokens/emails are masked, home paths shown as `~`.
- Times are epoch seconds; `elapsed` in seconds (frozen when finished).

### `POST /jobs/<id>/cancel`

Cancels an active job (same as `/cancel` in chat). `{"ok": true, "job": <Job>}`; 409 when it is not active,
404 for an unknown id or when delegation is off.

### `GET /home?refresh=0|1`

Philips Hue state (cached ~30 s on the server, but re-read at once after any write through Jarvis (chat, voice, slash command, automation, API); `refresh=1` asks the bridge). Rooms come first, then zones; a
light can be in a room and a zone. `brightness` is 0–100 (`null` when unknown).

```json
{"groups": [{"id": "<room id>", "kind": "room", "name": "…", "grouped_light": "<id>", "on": true,
   "brightness": 60,
   "lights": [{"id": "<light id>", "name": "…", "on": true, "brightness": 60, "dimmable": true,
               "color": true, "color_temperature": true}],
   "scenes": [{"id": "<scene id>", "name": "…", "active": false}]}],
 "other_lights": [],
 "all": {"grouped_light": "<id>", "on": true},
 "any_on": true,
 "extra_lights": [{"name": "Christmas tree", "on": true, "kind": "plug"}]}
```

`extra_lights` (optional, additive; apps may ignore it) appears only when `plugs.enabled` and at least one plug has
`light: true`: those plugs with their last known state (a switch through Jarvis is visible at once; untouched plugs are re-read after ~15 s). Switch them with `POST /plugs/{name}`;
"all lights" commands (`/light`, chat, fast path, leave automation) switch them too, never `critical` ones.

Light group aliases (`smarthome.aliases`) appear at the end of `groups` as one entry each with `"kind": "alias"`,
`grouped_light` `alias:<name>` (send it as `type: grouped_light`, or `type: alias`), the member `lights` folded in
and the `scenes` of the room the lights are in. Switching the entry switches every member together.

The light mode "Colour glide" (docs/fastpath.md; absent when `smarthome.glide.enabled` is off): every light and group
has `glide`, `{"palette": "ocean", "speed": "slow"}` or `null` (a group: that of its first gliding light), and the
answer carries the choices, in the order to show them:

```json
{"glide": {"palettes": [{"id": "ocean", "name": {"en": "Ocean", "de": "Ozean"}, "colors": ["#0046ff", "…"]}],
           "speeds": [{"id": "slow", "name": {"en": "Slow", "de": "Langsam"}, "seconds": 30.0}],
           "default": {"palette": "candle", "speed": "slow"}}}
```

`POST /home {"action": "glide", "type": "light|grouped_light", "id", "palette"?, "speed"?}` starts or changes it (what is
left out stays, else the default), with `"on": false` ends it. `"with": [{"type", "id"}]` adds more lamps or groups to
the same glide, so neighbours show different colours. `400` for an unknown name or a target without colours.

`404` when `smarthome.enabled` is off, `502` when the bridge is unreachable or refuses (message in `detail`).

### `GET /home/rooms`, `GET /home/rooms/{room}/{picture}`

The room pictures of the Home section, the same as on a kiosk (private folder, manifest and layers: docs/kiosk.md, "Room
picture"). For every paired phone, like `GET /home`; a kiosk device gets `403` and uses its `/kiosk/rooms` routes.

```json
{"rooms": [{"id": "shed", "name": "Garden shed", "width": 1500, "height": 1240, "day": "day.webp", "dusk": "dusk.webp",
  "always": [{"image": "lantern.webp", "day_opacity": 0.25}],
  "lamps": [{"image": "bench.webp", "day_opacity": 0.4, "kind": "light|plug", "target": "<name in Jarvis>",
             "name": "<label>", "standby_w": null}],
  "versions": {"dusk.webp": "<tag>", "bench.webp": "<tag>"}}]}
```

`rooms` is empty when no room is installed; the app then shows only its lists (also on `404` from an older server). A
picture's tag changes with its file: the app keeps each picture on the phone and loads it again only for a new tag, so Home
opens with the picture without a connection (the lamps then rest, their state is unknown). Only pictures the manifest lists
are served, everything else is `404`. Switching: `POST /home` and `POST /plugs/{name}`.

### `GET /plugs`, `POST /plugs/{name}`

Shelly smart plugs (`plugs.enabled`; routes exist only then). `GET` returns
`{"plugs": [{"name", "critical", "light", "reachable", "on", "power_w", "voltage_v", "current_a", "energy_wh", "error"?}]}`
(`reachable: false` plus `error` when a device does not answer). `POST {"on": true|false}` switches (omit `on` to
toggle) and returns the new state of that plug; `{"confirm": true}` is required to switch a `critical` plug off
(`409` otherwise). `404` unknown plug, `400` bad `on`, `502` device unreachable.

### `GET /plugs/energy?plug=&days=7`

`{"energy": ...}`: kWh per plug and day and the standby share, from the stored readings (`days` 1 to 366). Only when
readings are kept (`plugs.readings_interval_seconds`).

### `GET /plugs/readings`

Every stored electricity reading (`plugs.readings_interval_seconds`, default 60 s, 0 = off; kept forever in
`plugs.db`). Query: `plug` (name), `since`/`until` (ISO 8601, UTC), `limit` (default 1000, max 10000), `format=csv`
for a CSV export. Newest first: `{"readings": [{"id", "ts", "plug", "is_on", "power_w", "voltage_v", "current_a",
"energy_wh" (lifetime counter), "reachable"}]}`; unreachable polls have `reachable: false` and null values.
`400` bad timestamp.

### `POST /home`

```json
{"action": "light", "type": "light|grouped_light", "id": "<light or grouped_light id>",
 "on": true, "brightness": 40, "color": "red|warm|#ff8800", "ct": 2700}
{"action": "scene", "id": "<scene id>"}
```

Light actions: send only what changes (`type` defaults to `light`; rooms, zones and "all" use their
`grouped_light` id). `brightness` 0 switches off; `color`/`ct` switch on; nothing at all toggles. `ct` is Kelvin
(≥ 1000), mirek or `warm|neutral|cold`. Reply: `{"ok": true, "text": "<short confirmation>", "home": {…}}` with the
fresh state as in `GET /home`. `400` bad input (unknown color, wrong `type`), `404` unknown id, `502` bridge error.

### Driving mode (`POST /context/driving`)

Body `{"on": true|false}` (400 otherwise); `GET /context/driving` answers `{"on": bool}`. The app sends it when the
chosen car's Bluetooth connects or disconnects. While on, the agent's user turns carry a short `[driving: ...]` hint and
`core/noticegate.py` holds whenever/for_you notices until it is off (safety, time_critical, needs_you and
conversation pass). The flag expires after 6 hours if the phone never sends `off`.

### Car and parking (`POST /car/event`)

`parking.enabled`; `404` when off, flag `features.parking`. The app reports the chosen car's Bluetooth
connect/disconnect: `{"kind": "connected" | "disconnected", "lat", "lon", "accuracy", "ts"}` (`lat`/`lon`/`accuracy`
only on `disconnected`, one fresh fix; `ts` is epoch seconds). A disconnect within `parking.ignore_radius_m` of a saved
place (location zones, incl. home) is ignored; elsewhere it becomes the current parking spot (history 30 days). A
connect marks the spot as left (and, with `parking.route_on_connect`, posts the drive time to the next calendar event
with a location within 3 h). Answer: `{"ok": true, "result": "stored|ignored|left|noop|nofix"}`. Jarvis answers
"where did I park?" with a walking-route `route` card that has only a destination (`start == end`, `points: []`,
`minutes: 0`) and the `/park [clear]` command.

### Device actions (`action` cards)

A reply can hand the phone a small structured command. The message carries a card with `kind: "action"`; its `data`
holds `{"actions": [...], "auto": true|false, "confirm_label": "..."}` (the card `title` is the human summary).
Action objects, each with a `summary` line:

- `{"type": "set_timer", "seconds": 600, "label": "pasta", "ends_at": "18:42", "summary": "⏱ 10 min · pasta · ends 18:42"}`
- `{"type": "open_app", "app": "spotify", "package": "com.spotify.music", "uri": "spotify:playlist:<id>"?, "summary": "Open Spotify"}`
  (whitelisted apps only; the app maps `app` to its own package; `uri` = Spotify deep link)
- `{"type": "set_alarm", "hour": 7, "minute": 30, "days": ["mon", "fri"], "label": "...", "summary": "⏰ 07:30 mon,fri"}`
  (`days` empty = once)

The app runs each with the clock app's `AlarmClock.ACTION_SET_TIMER` / `ACTION_SET_ALARM` and `EXTRA_SKIP_UI=true`
(permission `com.android.alarm.permission.SET_ALARM`). `auto: true` runs at once when the message arrives fresh
(< 2 min old; history never re-runs): in the open app directly, from the assistant overlay by the overlay, otherwise
a notification whose tap runs it (Android blocks starting the clock from the background). `auto: false` shows a
button (`confirm_label`, e.g. "Set 07:30"), used by "wake me for my first appointment". Each message runs once.
Unknown `type`s are ignored, so new actions (open an app, hand over navigation) need only a new type.
Server side: `core/device_actions.py`, tools `set_timer`, `set_alarm`, `suggest_wake_alarm`
(`device_actions` feature, flag `features.device_actions`; app chat only).

### Quick capture (`POST /capture`, `POST /capture/undo`)

`capture.enabled` (default on, needs todos); flag `features.capture`. Body `{"text": "...", "client_id"?, "at"?}` (non-empty text;
a repeated `client_id` answers like the first time plus `"duplicate": true`; `at` = epoch seconds when it was written, for
lines from the phone's offline queue, so "tomorrow" counts from then) ->
`{"routed_to": "shopping|reminder|idea|todo|note", "label", "id": int|null, "undo_token", "via": "rules|model|fallback",
"summary", "note"?}`. Local rules decide first: `idea:`/`Idee:` -> `workspace/plans/ideas.md`; a time phrase ("in 20 min",
"morgen um 9", "at 5pm") -> a timed todo (the reminder service announces it); shopping words, units or known groceries
-> the kitchen shopping list (a todo "Buy: ..." without kitchen); `todo:` or an imperative -> todo; anything else is
a note in today's memory file. Only for such unplaced lines is the model asked (`capture.use_model`, cheap model, one
word); `via` says who decided and `note` says so when it was the model or a plain fallback. `POST /capture/undo
{"undo_token"}` takes it back (`404` when unknown/already undone; tokens live `capture.keep_days`).

### Care reminders (`/meds`)

`care.enabled` (default on, no entries until you add one); flag `features.care`. Recurring medication/routine
reminders live in `data/care.db` (local only). Set by chat ("remind me daily at 8 to take vitamin D": tool
`add_routine_reminder`) or `/meds add HH:MM <text> [daily|weekdays|mon,thu]`, `/meds`, `/meds rm <id>`, `/meds taken
[id|text]`, `/meds log`. Each slot is announced once as a proactive message with a **Taken ✓** button (also a notification
action in the app); unanswered after `care.followup_minutes` (30) it gets exactly one follow-up and is logged `missed`
(a late "taken" still counts). Tool `care_log` feeds the weekly review.

Refill (A28, kind `care.refill`, default silent): `/meds pack <id> <pack size> [per dose] [rx]` (tool
`track_medication_supply`) tracks the stock, `/meds refilled <id> [packs]` (tool `medication_refilled`) adds a pack. The
run-out day is estimated from the dose schedule (`/meds` shows "N left, runs out <day>"); `care.refill_days` (7) before
it the medication goes on the shopping list (kitchen on) and a todo "Get new prescription: ..." is made when it was
marked `rx` (or when there is no kitchen). Once per run-out; undo removes both; level `off` adds nothing.

### Checkups due (`/checkups`, A25)

`checkups.enabled` (default on); flag `features.checkups`. Doctor and long-interval reminders in `data/checkups.db`:
dentist, eye doctor, skin check, GP check-up, vaccination boosters, car inspection (`kind: "other"`), each with an
interval in months and the last visit. By chat ("I was at the dentist today": tool `checkup_done`; "add a skin check
every 2 years": `add_checkup`; also `edit_checkup`, `remove_checkup`, `list_checkups`) or `/checkups`, `/checkups add
<name> every <n> months|years [last YYYY-MM-DD]`, `/checkups done <id|name> [date]`, `/checkups rm <id>`.
Silent automations (levels `checkups.book_todo`, `checkups.learn_done`, both `silent`, `off` disables): a checkup due
within `checkups.lead_days` (28) or overdue gets a todo "Book <name> appointment" (due on its due date, once per due
date; no notification), and a past calendar event whose title holds the name (or the `match` words) sets the last
visit. Overdue / due within a week shows on My day (`kind: "checkup"`), due dates in the week card.

- `GET /checkups` -> `{checkups: [{id, name, kind, every_months, last_done, next_due, days_left, state, match}]}`;
  `state` is `unknown` (no visit recorded) | `ok` | `soon` | `overdue`.
- `POST /checkups` `{name, every_months, last_done?, kind?, match?}` -> the row (`400` on bad input).
- `PATCH /checkups/{id}` any of `name, every_months, last_done, kind, match` -> the row.
- `POST /checkups/{id}/done` `{date?}` (default today) -> the row; closes the open "Book" todo.
- `DELETE /checkups/{id}` -> `{ok: true}`. Unknown ids `404`.

### Calm morning (A27)

Kind `routines.calm_morning` (default silent). When last night's sleep (health sync) is under
`routines.briefing.calm_sleep_hours` (5.5), the wake event answers `{delivered: false, why: "calm_morning"}`, the brief
comes `calm_delay_min` (45) later, shorter, without the goals question, and the notice gate holds non-urgent notices
until `calm_hold_until` (10:00; urgent kinds pass; held lines show in the brief's "while you slept" block). One line in
the "Jarvis did" feed; undo lifts the hold. Level `off` or no sleep data: the normal morning.

### Learning (`/learn/...`)

`learning.enabled`; every route `404`s when off, flag `features.learning` in `/status`. Data lives per instance in
`<data_dir>/learning.db`; only bare words and the level ever go to the model.

- `GET /learn/today`: `{"streak": {"current", "best", "freezes"}, "due": n, "goal_min", "minutes_today",
  "goal_progress": 0..1, "level": "A2", "placed": bool (false until a placement saved levels), "cards": [{"id", "front", "back", "example", "tags"}] (due, max 20; no audio URLs, the app speaks `front` with Android TTS fr-FR),
  "new_item": {"kind": "lesson"|"card", "front", "back", "example", ["id"]} | null, "immersion": <settings>, "french_day": bool (scheduled French day, not skipped), "paused": bool (French switched off until midnight)}`.
- `POST /learn/review` `{"card_id", "rating": 1-4, "seconds": 20}`: schedules the card (FSRS) and counts the time
  (capped at 120 s) toward goal, XP and streak (a day counts from 5 minutes). Answer: `{"card_id", "due", "xp",
  "streak", "goal_progress", "due_left"}`; `404` unknown card, `422` bad rating.
- `GET /learn/progress`: `{"streak", "activity": [{"day", "minutes", "intensity": 0-4}] (84 days, oldest first),
  "levels": {"read", "listen", "speak", "write"} (CEFR), "due_forecast": [{"day", "due"}] (7 days, today = overdue
  included), "week": {"minutes", "sessions", "xp", "new_words", "reviews", "recall_pct", "weak_tags", "levels"}}`.
- `GET /learn/vocab?q=&status=&source=&limit=50&offset=0`: browsable word list, `{"cards": [{"id", "front" (FR), "en", "de" (`back` repeats
  the German), "example", "source": "lesson"|"life"|"mistake" (stored `correction` shows as `mistake`; `story`/`manual` as `lesson`),
  "tags", "status": "new"|"learning"|"known"|"due", "due": ISO | null, "reviews": n}], "total": n (after filters),
  "counts": {"status": {new, learning, known, due}, "source": {lesson, life, mistake}}}`. `known` = review state with
  stability >= 21 days, `due` = due now or earlier (wins over learning/known). `q` matches front, English and German, case- and
  accent-insensitive. Cards without `en` (older ones) are filled lazily by one batched model call (bare words only). Sorted due first, then alphabetical. Counts for one filter respect the other filter and `q`.
  `400` for an unknown status or source.
- `POST /learn/practice` `{"card_ids": [1, 2]}`: makes those cards due now, ahead of the rest (new cards become
  learning), so the next session starts with them. Local schedule only. Answer: `{"updated": n}`.
- `GET /learn/settings` / `POST /learn/settings`: `{"language", "base_language": "en"|"de" (translation shown first, default de), "daily_goal_min", "surfaces": [chat, briefing,
  notifications, widgets, voice], "french_days": ["sat", ...], "french_days_random_per_week": 0-7, "paused_until": ISO | null, "full_switch",
  "rescue_switch", "rescue_active"}`; POST takes any subset of `surfaces`, `french_days`,
  `french_days_random_per_week`, `pause_today` (bool: true = German until local midnight, false = resume),
  `full_switch`, `rescue_switch`, `daily_goal_min`, `base_language` and returns the
  new settings (`400` for an unknown surface or weekday).

### Widget feeds: `GET /commute`, `GET /messages/latest`, `GET /briefing/today`, `GET /car/parking`

Small read-only feeds for the home-screen widgets (each `404` when its feature is off; flags `features.commute`,
`messages`, `briefing`, `parking` in `/status`). They carry only what the widget shows.

- `GET /commute?refresh=0|1` (`commute.enabled`, cached 5 min): `{"label": "Work", "active": true, "until": "09:00",
  "car": {"minutes": 34, "traffic_min": 6, "km": 41, "leave_by": "07:50"} | null,
  "trains": [{"dep": "07:42", "arr": "08:31", "line": "S6", "changes": 1, "delay_min": 2, "minutes": 49}],
  "recommendation": "Recommendation: drive (…)" | null}`. `active`: configured day and before `until`
  (`commute.arrive_by`, else 10:00); outside it no routing happens (`car` null, `trains` empty).
- `GET /messages/latest` (this instance is a `messages` member): `{"message": {"id", "person", "text" (≤ 120
  chars), "at": ISO, "unread": true} | null}`: the last message received from another Jarvis.
  The answer also carries `"sent": {"person", "text", "at"} | null` (the last message this instance sent) and
  `"to": ["Person", …]` (who it can write to).
- `POST /messages/send` (`messages` member): `{"text", "to"?}` -> `{"ok", "message": "Sent to Robert.", "to": "Robert"}`.
  `to` is an instance or person name; it may be left out when there is exactly one other member (`400` otherwise,
  `400` for empty text, `404` unknown recipient or messages off).
- Todos (flag `features.todos`). Todo object: `{"id", "text", "horizon": "short|long", "due": "YYYY-MM-DD[ HH:MM]"|null,
  "done", "overdue", "today", "project": str|null, "priority": "none|low|normal|high", "repeat":
  "none|daily|weekly|monthly|weekdays", "remind_at": "YYYY-MM-DD HH:MM"|null}`.
  - `GET /todos?status=open|done|all&project=Name` -> `{"items": [todo], "open": n}` (`project` case-insensitive).
  - `GET /todos/projects` -> `{"projects": [{"name", "open"}], "none_open": n}` (only projects with open todos;
    projects are free names, created by using them, no areas).
  - `POST /todos` `{"text", "due"?, "horizon"?, "project"?, "priority"?, "repeat"?, "remind_at"?}`;
    `POST /todos/quick` `{"text": "buy milk tomorrow 18:00 !high every week #errands", "at"?}` (day/time EN+DE, `!high|!low`,
    `wichtig`, `every day|week|month|weekday|<weekday>`, `jeden Tag`, `#project`, `remind 17:30`) both answer
    `{"ok", "todo", "items", "open"}`.
  - `PATCH /todos/{id}` `{"done"?, "text"?, "due"? (null clears), "horizon"?, "project"? (null clears), "priority"?,
    "repeat"?, "remind_at"? (null clears)}` -> `{"ok", "todo", "next", "items", "open"}`; completing a repeating
    todo creates the next occurrence (returned as `next`, else `null`). `DELETE /todos/{id}` -> `{"ok", "items", "open"}`.
    `400` bad text/due/priority/repeat/remind_at, `404` unknown id.
  - `remind_at` sends one notification (push + chat) when reached, once, also after a restart.
  - `GET /today` carries `"focus": [todo]` (top 3 open: overdue > priority > due today > soonest reminder) and
    `"more": n` (other open todos). In chat, `/todos` posts the same top 3 as a card with a durable `Done #id`
    button each (`/todos all` = full overview, `/todos <project>` = one project).
- `GET /briefing/today` (`routines.enabled`): `{"items": ["…"], "at": ISO|null, "next_at": "08:00"|null}`: the
  numbered "What matters today" items (max 3) of today's briefing, stored when it is composed; empty before it.
  With `routines.briefing.style: brief2` the items are the three lead lines (day shape + leave-by, the one thing,
  clothing hint).
- Briefing sections (`style: brief2`, `routines.enabled`): the briefing card's `sections[]` carry `key`, `collapsed`
  (show only the header until tapped) and `why` ("why this?": where the section's facts come from, shown when
  expanded); the three lead lines are the card `subtitle`.
  - `GET /briefing/prefs?person=default`: `{"sections": [key…], "modes": ["normal","less","notable","off"],
    "prefs": {section: mode}}` (sections not listed are `normal`).
  - `PUT /briefing/prefs?person=default` with `{"prefs": {section: mode}}`: replaces the person's prefs (`normal`
    clears one); `400` for an unknown section or mode. Answers like the GET.
  - `POST /briefing/opened` with `{"section": key}`: report that the user expanded a section. The server counts
    opens (and button presses) and once a month asks "drop sections you never open?" (a `Drop <section>` button).
  - Sectioned brief (always built with `style: brief2`): `GET /briefing/today` carries
    `"sections": [{"key","title","heading"(=title),"icon","lines":[str],"priority":int,"why","items"?}]` in fixed
    order `alerts, weather, appointments, todos, parcels, mail, health, money, foryou, app` (empty and switched-off
    sections are omitted, never filler), plus `"context"` (one line: day + what matters most), `"switches"`
    `{key: bool}` and `"card_sections"` (the previous `sections` shape `{key,heading,lines,why}`; `leads`, `closing`,
    `leave` etc. are unchanged). `todos` has `"items": [{"id","text","due","priority","project","overdue"}]` (the
    focus top 3; tick one with `PATCH /todos/{id}` `{"done": true}`); icon names: alert,
    weather, calendar, check, box, mail, heart, coins, star, sun. Adaptive by day: weekend = max 2 lines, no mail or
    money, work-tagged events skipped, sections without change since the last run dropped (alerts, appointments,
    todos, mail, app stay); travel day = alerts, weather (destination), timetable, parcels, app only.
  - Switches: `GET /briefing/prefs` also returns `"switch_keys": [...alerts..app, "chat"]` and `"switches": {key: bool}`
    (defaults all true, `chat` false; `routines.briefing.sections` overrides, the person's prefs override that).
    `PUT /briefing/prefs` accepts `{"sections": {key: bool}}` (merged) next to or instead of `{"prefs": {...}}`; `400`
    for an unknown key or a non-boolean. Chat: `/brief off money`, `/brief on chat` (also still sets the old mode for
    keys like mail/health/todos).
  - Delivery: unchanged wake-window delivery. The message sent to the chat is `<context line>\nOpen the app for the
    card.` (the card, with its Done buttons, is attached; nothing is repeated); with `chat` on it is the sections as
    plain lines.
  - `GET /briefing/spoken` -> `{"text": "Good morning. Tuesday: ... Your focus: ...", "at": ISO|null}`: short
    sentences, no emoji or markdown, for the app's TTS behind a "Read it to me" button; `""` before today's brief.
    Never played automatically.
  - "For tomorrow": `POST /briefing/tomorrow` with `{"text": "…"}` -> `{"ok": true, "for": "YYYY-MM-DD"}` (also
    `/brief tomorrow <text>` in chat); `/brief less|notable|off|on <section>` sets prefs.
  - `GET /app/notifications` -> `{"quiet": "22:00-07:00"|"", "digests": ["12:30", ...]}` (the app's saved values, else the
    config's); `POST /app/notifications` with the same body saves them (HH:MM, at most 6 digest times; 400 otherwise) in
    `<data_dir>/app_settings.json`. The notice gate (`core/noticegate.py`) prefers them over `notifications.quiet/digests`
    and re-reads them live. An empty `quiet` and empty `digests` switch both off.
  - Admin only (`role: admin`, `features.instances`): `GET /admin/instances` -> `{issues, instances: [{name, person, role,
    up, enabled, version, errors_24h, jobs_active, doctor_failing, app_versions, issues}]}` (counts only, same data as the
    dashboard's Instances page) and `POST /admin/instances/<name>/restart` -> `{status}` (waits for running jobs). A user
    instance answers 403. Every call may carry `X-App-Version` (the phone app's versionName) for that page.
  - Claude login (R09, admin only, `claude_login`; a user instance has no such routes: 404). Every answer is
    `{status: {logged_in: bool|null, method: subscription|token|api_key|other|"", subscription, expires_at,
    checked_at, error}|null, line: "Claude: logged in (subscription) · checked HH:MM", needs_login, token_stored,
    flow: {state: idle|waiting_code|verifying|done|failed, url?, expires_in?, error?}}`. No e-mail, org, code or
    token is ever in it.
    - `GET /admin/claude`: the status; `POST /admin/claude/check`: check now (`claude auth status`, no model call).
    - `POST /admin/claude/login`: starts `claude auth login --claudeai` on the server; `flow.url` is the sign-in
      page to open. `POST /admin/claude/login/code` with `{"code": "..."}`: the code that page shows (400 when it
      does not look like one, 409 when no login is waiting); the server types it in, then verifies with
      `claude auth status` and one tiny test call. `POST /admin/claude/login/cancel` stops it.
    - `POST /admin/claude/token` with `{"token": "..."}`: a token from `claude setup-token` (400 for an API key or
      junk). Stored with mode 600 and verified; on a failed verification it is removed again.
    - Each of these steps is written to the admin audit log (action `claude_login.*`, result only).
  - `POST /app/settings` with `{"language": "en"|"de"}`: the app's language (picked, else the phone's: German or English; sent again when it changes); the server stores it in `<data_dir>/app_settings.json` and uses it for fixed notification texts instead of `notifications.language`.
  - `POST /briefing/wake` with `{"reason": "alarm_dismissed"|"first_unlock"|"sleep_end"}`: the phone woke up. The
    server prepares the brief at `briefing.prepare_at` (05:30) and delivers it now if the time is inside
    `briefing.wake_window` and none was sent today: `{"ok": true, "delivered": bool, "why": reason|"outside_window"|
    "already_delivered"|"disabled"}`. Only "woke at" leaves the phone. With `briefing.commute_anchor` a weekday
    commute delivers earlier (leave-by minus `commute_lead`) and sends one "Leave in 10 min (08:24): train +4"
    nudge when the leave-by moved after the brief. `latest_weekdays` / `latest_weekends` is the fallback time.
  - `GET /briefing/today?refresh=1` (brief2) adds to `{items, at, next_at}`: `leads: [{text, kind: shape|one|
    weather|evening, until: "HH:MM"|null}]` (the Today hero shows the first lead whose `until` has not passed),
    `sections: [{key, heading, lines, why}]`, `closing`, `leave: {time, via}|null`, `leave_live` (refresh only:
    `{time, via, delay_min}`), `edition` (`day|week|travel|evening`), `prefs`, `tomorrow`, `delivered`.
  - Editions: Monday adds a "Week" section (busy/free strip, free evenings, goals; goal buttons asked once), a
    travel day (calendar trip event, expense group of kind trip, or a `us` trip date) swaps in a "Travel" timetable
    and the destination weather and hides todos/markets/football/kitchen; at `evening.time` the evening shutdown
    card (done, carried over, tomorrow, "Pick tomorrow's one thing", "Set alarm HH:MM?" as a `set_alarm` device
    action) is sent, skipped on empty days.
- `GET /car/parking` (`parking.enabled`): `{"spot": {"ts": epoch, "address", "left": false, "walk_min": 6|null,
  "maps_url": "<Google Maps walking link>"} | null}`; `walk_min` is an estimate from the phone's
  last position; only spots this person parked at (servers up to
  0.8.15 also sent another driver's spot with `by`).

### Music (`/music/...`)

Spotify (`spotify.enabled`; setup in `docs/spotify.md`). The `features.spotify` flag means the feature is on; the
Spotify login itself is reported by `logged_in`. Not logged in: `/music/now` answers `{"logged_in": false,
"playing": false}` and `/music/control` `409`.

- `GET /music/now`: `{"logged_in": true, "playing": bool, "title", "artist", "album", "uri", "image"|null,
  "progress_ms", "duration_ms", "device", "volume", "shuffle", "repeat"}`; only `playing: false` when nothing is
  active.
- `POST /music/control` `{"action": "play|pause|next|previous|volume|shuffle|repeat|queue|transfer", "value"?}` ->
  `{"ok": true, "message": "Paused."}`. `value`: volume `0-100` or `+10`/`-10`, shuffle `on|off`, repeat
  `off|context|track`, queue a song name, transfer a device name. `400` bad input or a Spotify error (for example
  no active device, or Premium missing), `502` Spotify unreachable.

### Kitchen (`/kitchen/...`)

Shopping list, stock and recipes (`kitchen.enabled`; all `404` when off). Quantities are in base units: `g`,
`ml`, `pcs` (shown as "Stk"), or a custom unit as given; requests accept `kg`, `l`, `EL`, `TL`, `Stk` … too.
Locations are `storage`, `fridge`, `freezer` or a custom lowercase name. Errors: `400` bad input, `404` unknown
product/entry/recipe, `502` Open Food Facts unreachable. Bodies up to 64 KB.

Objects: shopping entry `{"id", "product_id", "text", "qty", "unit", "added_by": "user|auto|recipe",
"checked", "created", "added_by_instance"}`; stock row `{"id", "product_id", "name", "location", "qty", "unit",
"best_before", "updated", "added_by_instance"}`. `added_by_instance` is the Jarvis instance that created the
row (`null` outside instance mode and for older rows); when several instances share one kitchen
(`docs/instances.md`) the app shows "by <name>" for rows whose value differs from `/status` `instance.name`; recipe `{"id", "title", "servings", "time_min", "tags", "source_url", "notes", "rating",
"last_cooked"}` (+ `ingredients: [{"product_id", "name", "qty", "unit", "optional", "note"}]`, `steps: [str]`
in full form); product `{"id", "name", "default_unit", "category", "barcode", "min_qty", "aliases", "brand",
"pack_qty", "pack_unit"}`.

- `GET /kitchen/shopping` → `{"items": [entry]}` (open entries).
- `POST /kitchen/shopping` with `{"action": "add", "items": [{"name", "qty"?, "unit"?}]}` (same item again adds
  up), `{"action": "check", "id", "location"?, "qty"?, "unit"?, "best_before"?}` (bought → into stock; location
  defaults by category: dairy/meat/fresh → fridge, frozen → freezer, else storage),
  `{"action": "remove", "id"}` or `{"action": "clear"}` (drop ticked-off) → `{"ok": true, "items": [...]}`.
  `id` may also be a name.
- `GET /kitchen/fridge?location=fridge` → `{"items": [{id, product_id, product, qty, unit, best_before, days_left,
  expired}]}`, soonest first. `POST /kitchen/fridge {action: "ate"|"used_up"|"thrown", id, qty?}` → `{ok, done, items}`;
  `{action: "undo", done: <a previous done>}` takes it back.
- `GET /kitchen/waste?days=90` → `{"items": [{id, product_id, product, qty, unit, date, added_by_instance}]}` (thrown away).
- `POST /kitchen/products/family {ids: [..], family: "<name>"|null}` → `{"products": [..]}`: similar products that stand in
  for each other in recipes; `null` clears it.
- `GET /kitchen/stock?location=` → `{"items": [stock row], "locations": ["storage", "fridge", "freezer", …]}`.
- `POST /kitchen/stock` with `{"action": "add|remove|set", "name", "qty"?, "unit"?, "location"?,
  "best_before"?, "category"?, "min_qty"?}` → `{"ok": true, "items", "locations"}`. `remove` without `qty`
  removes the product (at that location); `set` replaces the amount at the location. Falling below `min_qty`
  puts an `auto` entry on the shopping list (never twice).
- `POST /kitchen/stock/move` with `{"name", "to_location", "from_location"?, "qty"?, "unit"?}` → `{"ok": true,
  "items", "locations"}`. Moves all of the product's stock (or `qty`) from `from_location` (default: wherever it is
  outside `to_location`) to `to_location`, keeping unit and `best_before` and merging into what is already
  there. `404` when nothing is there to move, `400` for a missing place or a unit it is not stocked in.
- `GET /kitchen/duplicates` → `{"items": [{"product_id", "name", "places": [{"location", "qty", "unit"}]}]}`:
  products stocked at more than one place (left by earlier stock takes). `POST /kitchen/duplicates` with
  `{"product_id", "keep": "<location>"|"both"}` clears the other places (`both` changes nothing) →
  `{"ok": true, "items", "locations", "duplicates"}` (`items` is the stock list).
- `GET /kitchen/expiring?days=3` → `{"items": [stock row]}` sorted by best-before.
- `GET /kitchen/use-it-up?days=3` → `{"items": [{name, qty, unit, best_before, days_left}], "recipes": [{recipe, score, uses}]}`:
  stock expiring soon and the top 3 recipes that use it (local ranking, `kitchen/useitup.py`; no model).
- `GET /kitchen/prices?name=butter` → `{"series": [{product, unit (kg|l|Stk), points: [{date, price}], latest, min, max,
  median}]}` from synced Lidl receipts (unit price, pack sizes normalised; EUR). `[]` when Lidl is off or never bought.
- `POST /lidl/review/map-all` `{"confirm": false}` lists `{pairs: [{name, product}]}` (review names with exactly one
  strong suggestion; `/lidl/review` items carry `strong`); `{"confirm": true}` maps them -> `{mapped, pairs, remaining}`.
- **Storage room only** (`kitchen.storage_only: true`): the stock is the storage room, kept by hand. Ticking off a
  shopping entry and receipts (Lidl, photo, "I bought ...") never add stock; `locations` is `["storage",
  "household"]`, other places are refused (`400`), `/kitchen/fridge` answers `404`. A recipe's `coverage` and
  `/cookable` judge only products that are or were kept there: the others are in `"untracked"` (same rows as
  `missing`), not in `missing` or `share`; `"judged"` says how many ingredients `share` is about. `shop-missing`
  adds both. `GET /kitchen/recipes` rows carry `judged` and `untracked` as numbers. Every instance that shares the
  kitchen needs the same value.
- **Always there** (salt, onions): `POST /kitchen/stock` `{"action": "always", "name", "on"?: bool}` keeps no amount;
  the row in `items` has `"always": true`, `qty: null` and a negative `id`. Recipes count it as at home, cooking takes
  nothing out, `set` with an amount counts it again, `on: false` forgets it.
- `GET /kitchen/recipes?q=` → `{"recipes": [recipe]}` (title, tag or ingredient match).
- `GET /kitchen/recipes/<id>?servings=` → full recipe + `"coverage"` (as in `/cookable`).
- Dish photo (one per recipe, set in the app; recipe import never stores one): every recipe JSON has `"image"`
  (null or `/api/v1/kitchen/recipes/<id>/image?v=<hash>`). `PUT /kitchen/recipes/<id>/image` (multipart `file`
  or a raw `image/*` body, ≤ 15 MB) re-encodes it (≤ 1280 px JPEG, EXIF/GPS dropped, plus a 320 px thumb) into
  `<kitchen dir>/recipe-images/` and replaces the old file → `{"ok", "recipe"}`; `DELETE` removes it;
  `GET …/image[?size=thumb]` serves the JPEG (immutable per `v`). Deleting the recipe deletes the files.
- `POST /kitchen/recipes` with `{"title", "ingredients": [{"name", "qty"?, "unit"?, "optional"?}], "steps"?,
  "servings"?, "time_min"?, "tags"?, "source_url"?, "notes"?}` → `{"ok": true, "recipe": {…}}`.
  Ingredient `qty`/`unit` are what the recipe says ("2 EL", "1.5 cups"); stock, `coverage` and `used` calculate in
  g, ml and pcs.
- `POST /kitchen/recipes/<id>/edit` → `{"draft"}` with `edit_id`: the saved recipe as a recipe draft (below). Saving
  it changes the recipe in place (id, photo, notes, cook log stay); such drafts are not in the draft list.
- `DELETE /kitchen/recipes/<id>` → `{"ok": true, "deleted": {"id", "title"}}` (with photo and cook log; `404` when gone).
- `POST /kitchen/recipes/<id>/cooked` with `{"servings"?}` → subtracts the scaled ingredients, logs it:
  `{"ok": true, "recipe", "used": [{"name", "qty", "unit"}]}`.
- `POST /kitchen/recipes/<id>/shop-missing` with `{"servings"?}` → `{"ok": true, "added": [entry], "items"}`.
- `GET /kitchen/cookable?servings=&limit=10` → `{"recipes": [{"recipe", "score", "share", "servings",
  "missing": [{"name", "qty", "unit"}], "expiring": [names]}]}` — `share` is the covered part of the required
  ingredients (0–1, scaled to servings); `score` adds up to 0.3 for using items that expire within 3 days.
- `POST /kitchen/purchases` with `{"items": [{"name"|"barcode", "qty"?, "unit"?, "location"?,
  "best_before"?}]}` (≤ 100; scan mode, receipt) → `{"ok": true, "added": [{"product_id", "name", "location",
  "stock"}], "checked_off": [names], "unknown": [barcodes], "text"}`. A bare count of a product with a known
  pack size means packs. Unknown barcodes without a name land in `unknown`: ask for the name and resend with
  `name` + `barcode` (remembered for next time).
- `POST /kitchen/stocktake/analyze` (multipart: `location` fridge|freezer|pantry|household + 1-3 `file` photos or
  `text`) → `{"location", "rows": [row]}`; nothing is written. A row has `product_id`, `name`, `category`,
  `in_stock_qty`, `seen_qty`, `unit`, `confidence` and an `action`: `update` (stocked here), `new`, `not_seen`, or
  `move` (nothing here yet but stocked elsewhere; `"from": [{"location", "qty", "unit"}]`). An `update` row that
  is also stocked elsewhere carries `"elsewhere": [...]` as a hint.
- `POST /kitchen/stocktake/apply` with `{"location", "rows": [{"product_id"|"name", "qty", "unit", "remove"?,
  "category"?, "move"?, "from_location"?}]}` → `{"ok": true, "summary": {"updated", "created", "removed", "moved",
  "skipped"}, "items", "locations"}`. Quantities are set. A row for an item with no stock here but stock elsewhere
  moves by default (the old place is cleared); `move: false` keeps both, `move: true` also moves a row that already
  has stock here, `from_location` limits which old places are cleared.
- `GET /kitchen/barcode/<ean>` → `{"found", "source": "local|openfoodfacts|null", "product": {…}|null,
  "quantity"?}`; Open Food Facts hits are saved as products.

#### Recipe drafts (`/kitchen/recipe-drafts`)

Every way of adding a recipe (link, photo, text/dictation, manual form, chat `import_recipe`) lands in one
**draft** that the user reviews before anything is saved. Drafts live in `kitchen.db` (`recipe_drafts`, they
survive a restart; at most 30, the oldest goes first) and also show up in the action inbox (`kind: "recipe"`,
`open: "recipes"`). All routes answer `503` until the recipe importer is wired (just after start).

- `POST /kitchen/recipe-drafts` with one of
  - `{"url"}`: the server fetches the page (public hosts only, redirects checked, size-capped, 15 s timeout,
    generic User-Agent) and reads its schema.org `Recipe` JSON-LD locally, **no model**; a page without it falls
    back to one model call over the page text. `source_url` is kept.
  - `{"text"}` (≤ 20 000 chars; pasted or dictated): ingredient lines ("200 g Mehl", "1/2 TL Salz", "2-3 Eier",
    "1 Prise Salz", "Pfeffer nach Geschmack", "1 cup flour", …) and "Title für 4: 200 g Mehl, 3 Eier … then
    steps" are parsed locally; only prose goes to the model.
  - `{"manual": {"title", "servings"?, "time_min"?, "tags"?, "ingredients": ["200g Mehl" | {name, qty, unit,
    note}], "steps"?}}`: the app's form, lines through the same local parser.

  → `{"draft": draft}`. `400` bad input / no recipe found, `502` the page or the model failed.
- `POST /kitchen/recipe-drafts/pdf` (multipart: one `file` PDF, ≤ 15 MB; cookbook export, printed page, scan)
  → `{"draft"}` (`origin: "pdf"`). A text layer is parsed locally (model only for prose); a scan sends its first
  4 pages as images in one vision call. `400` not a PDF, `413` too large. The file is deleted after reading.
- `POST /kitchen/recipe-drafts/photo` (multipart: 1-4 `file` images, several pages = one draft, ≤ 15 MB together; cookbook page,
  handwritten card, screenshot) → `{"draft"}`. One vision call; the photos are deleted right after reading.
- `GET /kitchen/recipe-drafts` → `{"drafts": [{"id", "title", "origin", "created", "ingredients": n}]}`, newest
  first. `GET /kitchen/recipe-drafts/<id>` → `{"draft"}` (`404` when gone).
- `PATCH /kitchen/recipe-drafts/<id>` with any of `{"title", "servings", "time_min" (null clears), "tags",
  "steps", "source_url", "ingredients": [line | {name, qty, unit, note, product_id?, new_product?}]}` → `{"draft"}`.
  `ingredients` replaces the list; products are matched again and the duplicate check runs again.
- `POST /kitchen/recipe-drafts/<id>/save` with `{"update"?: bool}` → `{"ok": true, "recipe"}`. When the draft
  is a flagged duplicate and `update` is missing, nothing is saved: `{"ok": false, "draft", "duplicate"}`; ask
  "already have X: update or keep both?" and send `update: true` (replace it, keeping rating and last cooked) or
  `false` (keep both).
- `POST /kitchen/recipe-drafts/<id>/tidy` with `{"note"?}` → `{"draft"}`: one model call sorts a badly read recipe
  (ingredients among the steps, units inside names, glued steps). When an ingredient, an amount or a part of the steps
  would get lost, nothing changes (`422`). For a saved recipe: `/kitchen/recipes/<id>/edit` first, then save the draft.
- `DELETE /kitchen/recipe-drafts/<id>` → `{"ok": true}` (discard).
- `POST /kitchen/ingredients/parse` with `{"lines": ["200g Mehl", …]}` (≤ 200) → `{"items": [{"name", "qty",
  "unit", "note", "unsure", "product_id", "product_name"}]}`: the local line parser for live splitting in a form.
- `GET /kitchen/products?q=&limit=50` → `{"products": [{"id", "name", "aliases", "unit", "category"}]}` (name or
  alias contains `q`): the picker for "change product".

A **draft**: `{"id", "title", "servings", "time_min", "tags", "steps", "source_url", "origin"
(link|photo|text|manual|chat), "created", "unsure": n, "duplicate": {"id", "title", "reason":
"source|title|similar"} | null, "ingredients": [{"name", "typed", "qty", "unit", "note", "unsure", "product_id",
"new_product", "match": "product|new", "suggestion"?: {"id", "name"}}]}`. Quantities are in base units (`g`, `ml`,
`pcs`) or a counted unit kept as is (`prise`, `bund`, `dose`, …); `typed` is the name as read, `name` the matched
product's name. `product_id` links the line to a kitchen product (name/alias, singular/plural-insensitive), so
"Use it up" and "shop missing" work; `new_product: true` keeps the typed name as a new product; `suggestion` is a
likely product for an unmatched line (shown, never applied). In chat the same draft gets a compact confirm card
(`show_recipe_draft`: Save / Discard, or Update / Keep both for a duplicate).

### Paperwork (`/paperwork/...`, `features.paperwork`)

Scan a letter, confirm what was read, file it. The app scans with the ML Kit Document Scanner (edge detection,
multi-page, on device) or takes a shared PDF/image, uploads it, and shows the extracted fields in an editable
review sheet (Save / Discard). A PDF's text layer is read locally; only a scan without text (page images, at most 6)
goes to the model, in one call with a fixed JSON schema. Nothing is filed before Save. Saved letters go into the
library as `paperwork/<type>/<year>/<YYYY-MM-DD> <sender> <type>.pdf` (page images are merged into one PDF);
deadlines get a reminder 7 days ahead (nudge, for you) and the day before (time critical); quiet hours apply.
A letter that needs a reply or a payment stays in the action inbox (`kind: "paperwork"`, `open: "paperwork"`) until
it is marked done; pending drafts are listed there too.

- `POST /paperwork/scan` (multipart: `file` parts, one PDF and/or up to 12 JPEG/PNG pages, ≤ 25 MB together)
  → `{"draft", "auto"}`; `auto` is `"done"` when a confident scan filed itself (autonomy kind
  `paperwork.file_scan`; the draft is gone, Undo in the "Jarvis did" feed brings it back), `"pending"` when a
  card asks, else `""`. When `"done"` the response also carries `"letter"` (the filed letter) for the app's
  "Filed as ..." line. `400` unsupported file / not a letter, `502` the model failed.
- `POST /paperwork/letters/<id>/unfile` → `{"ok": true, "draft"}`: Undo of an auto-filed scan (the letter
  goes back to the confirm queue as a draft, its library copy to the trash). `404` when gone.
- `GET /paperwork/drafts` → `{"drafts": [draft]}`, newest first. `GET /paperwork/drafts/<id>` → `{"draft"}`
  (`404` when gone).
- `PATCH /paperwork/drafts/<id>` with any field keys → `{"draft"}` (validated: unknown types become `other`,
  unreadable dates and amounts are dropped).
- `POST /paperwork/drafts/<id>/save` with `{"fields"?: {...}}` (last edits) → `{"ok": true, "letter"}`.
- `DELETE /paperwork/drafts/<id>` → `{"ok": true}` (discard; the scan is deleted).
- `GET /paperwork/letters?q=&type=&month=&year=` → `{"letters": [letter]}` (words match sender, summary,
  references; month 1-12; "insurance march" in `q` works too).
- `GET /paperwork/deadlines?days=60` → `{"deadlines": [{"id", "date", "what", "days_left", "letter"}]}` (open ones).
- `POST /paperwork/letters/<id>/done` → `{"ok": true}`: reply/payment handled (leaves the inbox, no more reminders).

**fields**: `{"sender", "type": "invoice|contract|tax|insurance|official|other", "date": "YYYY-MM-DD"|"",
"deadlines": [{"date", "what"}], "amount": number|null, "currency", "references": [str], "summary",
"action": ""|"reply"|"payment"}`. A **draft**: `{"id", "created", "origin": "app|chat", "pages", "has_pdf",
"fields"}`. A **letter**: `{"id", "created", "path" (relative to the library), "library_id", "action_done",
"fields"}`. In chat, a photo/PDF the user sends can be filed with `paperwork_scan` (same draft, a confirm card with
Save / Discard); `paperwork_deadlines`, `paperwork_find` and `paperwork_notice_deadline` (contract notice periods)
answer questions. Contract letters may also carry `term` ("24 months") and `notice` ("3 months") fields; they
prefill a contract suggestion (below).

### Contracts and subscriptions (`/contracts...`, `features.contracts`)

What the user pays regularly, with notice deadlines (`contracts.db`; shared between the partners when `contracts` is a share point, see below; shown as "Verträge & Abos" in
Money). A contract: `{"id", "name", "provider", "category" (streaming, phone, internet, insurance, gym, energy,
software, news, music, transport, storage, other), "amount_cents", "currency", "interval": "weekly|monthly|quarterly|yearly",
"start": "YYYY-MM-DD", "min_term": "12 months"|"", "notice": "3 months"|"", "end_of_month": bool,
"renewal": "none|monthly|yearly" (after the minimum term), "source": "manual|expenses|paperwork",
"doc": "paperwork:<letter id>"|"", "note", "cancelled_for": "YYYY-MM-DD"|"", "active",
"intent": "keep|cancel|unused"}` (cancel / unused = the user wants out: Jarvis offers a cancellation letter, English or
German "Kündigung" by the language setting, 30 days before `notice_by`; set it with `PATCH`, or in chat) plus computed
`monthly_cents`, `yearly_cents`, `end` (the term end you can still leave at), `notice_by` (last day to give notice
for it), `days_left`, `renews`, `ended`. A missed deadline rolls into the next term (monthly/yearly renewal).
Suggestions come from recurring expenses (stable amount, monthly/quarterly/yearly, charged lately) and from filed
contract letters; **nothing is added without a confirm** (chat card Add / Not now, the app's suggestion row, or
`accept`). Reminders go out 30 and 7 days before `notice_by` (nudge, then time critical; quiet hours and tiers
apply); open deadlines and suggestions are also action-inbox items (`kind: "money"`, `open: "money"`).

- `GET /contracts` → `{"contracts": [contract], "totals": [{"currency", "monthly_cents", "yearly_cents",
  "by_category": [{"category", "monthly_cents", "yearly_cents"}]}], "suggestions": [suggestion]}`. A **suggestion**
  is `{"key": "exp:<name>"|"pw:<letter id>", "source", "text", ...contract fields}`.
- `POST /contracts` (contract fields; `amount` or `amount_cents`) → `{"ok": true, "contract"}`; `400` invalid.
- `PATCH /contracts/<id>` (any field; `"cancelled": true|false` = notice given for the current term end / undo)
  → `{"ok": true, "contract"}`; `404`.
- `DELETE /contracts/<id>` → `{"ok": true}`; `404`.
- `POST /contracts/suggestions/accept` `{"key", "edits"?: {fields}}` → `{"ok": true, "contract"}`; `404` when gone.
- `POST /contracts/suggestions/dismiss` `{"key"}` → `{"ok": true}` (not suggested again).
- `GET /contracts/<id>/doc` → the contract's document (inline; `404` when there is none in the shared storage).
- **Shared contracts:** `jarvis-instances share contracts <a> <b> [--apply]` makes both partners use one
  `<root>/shared/contracts/contracts.db` and document folder `docs/`. A shared document has `"doc": "shared:<file>"`
  and the contract carries `"doc_file": {"name", "mime"}|null` (open it with `GET /contracts/<id>/doc`). The share
  command first backs up each `contracts.db` (`*.bak-<time>` next to it), merges both (same provider + name + start =
  one contract, the newer edit wins), copies the linked documents and keeps the originals; it is safe to rerun. Without
  `--apply` it prints only counts.

Chat tools: `contracts_overview` ("what do I pay for?"), `contracts_upcoming`, `contracts_add`, `contracts_update`,
`contracts_remove`, `contracts_suggest` (posts the confirm cards).

#### Meal plan (`/kitchen/mealplan`)

The week's dinners (`mealplan.enabled`, needs the kitchen; `features.mealplan` in `/status`; all `404` when off).
Proposed on `mealplan.propose_day`/`propose_time` (default Sunday 18:00, a chat card; quiet hours hold it) from the
user's own recipes only: use-it-up ranking first, the admin's own calendar decides quick (busy evening) or eating out
(booked evening), one leftovers day, a rough budget from receipt prices when Lidl receipts exist. Too few recipes:
no plan, a `hint` to add recipes. The partner is never read: "Ask" sends one question through the messages share
point and her answer (Yes / Something else / Not home) updates the day.

Plan: `{"week": "YYYY-MM-DD" (Monday), "end", "status": "proposed|accepted", "days": [day], "missing": [{name, qty,
unit, days: [date], on_list}], "missing_open", "budget": {estimate_eur, priced, unpriced, limit_eur}|null, "short_by",
"hint"|null, "partner": name|null, "can_ask", "asks_left"}`. Day: `{"date", "weekday": "mon".."sun", "kind":
"recipe|leftovers|out|free", "recipe": {id, title, time_min, servings}|null, "cook": "admin|partner|together|out",
"cook_name", "quick", "reasons": [str], "partner": null|"asked|yes|no|away", "cooked", "leftovers_of": date|null,
"servings": int|null, "missing": [{name, qty, unit}], "missing_count"}`. Every answer is `{"plan": plan|null,
"cooks": [...]}` plus the extras named below.

- `GET /kitchen/mealplan?week=` → this week's plan, else the next one (`week`: any date of a week).
- `POST /kitchen/mealplan/propose` with `{"week"?, "regenerate"?}` → a new proposal (`regenerate` avoids the current
  recipes); `{"plan": null, "hint"}` when there are too few recipes.
- `POST /kitchen/mealplan/accept` with `{"week"?, "add_missing"?}` → `"added": [names]`; with `add_missing` the
  missing items go on the shopping list once (items already on it are skipped).
- `POST /kitchen/mealplan/add-missing` with `{"week"?}` → `"added"`.
- `GET /kitchen/mealplan/days/<date>/alternatives` → `{"alternatives": [{recipe, missing_count, reasons}]}` (top 3).
- `POST /kitchen/mealplan/days/<date>` with `{"action": "swap" | "recipe" (+`recipe_id`) | "swap_with" (+`with`: date)
  | "cook" (+`cook`) | "kind" (+`kind`: out|leftovers|free) | "cooked" | "ask" | "choose" (+`option`: an id of the
  day's `options`, `""` keeps the dinner shown; the others go)}` → `"text"` (a short line for swap,
  cooked, ask). `cooked` subtracts the recipe from stock like `/kitchen/recipes/<id>/cooked`.

Tonight's dinner of an accepted plan is a `meal` row on `GET /today` and a line in the morning briefing; the day's
cook gets one nudge at `mealplan.nudge_time` when something is missing or the recipe takes long (the partner through
messages). Notifications of the plan carry `open: "mealplan"` (Kitchen → Week).

**Shared plan** (`mealplan` share point, docs/instances.md): both people's apps show and change one plan. `cook:
"admin"` is always the person asking and `"partner"` the other one, `plan.shared` is true, and a day has `"options":
[{id, kind, title, by}]` when two merged plans had different dinners that evening. `propose` without `regenerate`
returns the plan that is there; `regenerate` keeps past and cooked days and open `options`. Reasons never contain
calendar titles in a shared plan (only "busy evening" / "eating out").

### `POST /location`

An OwnTracks JSON message (`_type` `location`, `transition` or `waypoints`, same fields as OwnTracks HTTP
mode) → `[]`. Unknown `_type`s are ignored (`[]`), malformed bodies → `400`, `404` when `location.enabled` is
false. This lets the app replace OwnTracks; the companion app sends `location` (`lat`, `lon`, `acc`, `alt`,
`vel`, `batt`, `tst`, `conn`, `tid`, `t`, `inregions`) and `transition` (`event` enter/leave, `desc` = zone name,
`tst`, `wtst`) messages, one per request, queued on the phone while offline. The server keeps accepting
OwnTracks itself (`POST /owntracks`) as well.

### `POST /health`

Health Connect data from the app (needs `health.enabled` and `health.provider: app | auto`; else `404`).
Idempotent: days are replaced per date, sessions per start, HR buckets / SpO2 samples per timestamp. Body cap
1 MB; every list is optional but at least one must be non-empty (`400` otherwise or on invalid values).

```json
{"days": [{"date": "2026-12-09", "steps": 8432, "active_kcal": 320, "resting_hr": 54, "avg_hr": 71,
           "max_hr": 150, "spo2_avg": 96.5, "weight_kg": 72.3,
           "sleep": {"total_min": 430, "deep_min": 80, "rem_min": 95, "light_min": 230, "awake_min": 25,
                     "start": 1765321800, "end": 1765348200},
           "exercises": [{"start": 1765386000, "end": 1765388700, "type": "running", "kcal": 400,
                          "avg_hr": 150, "distance_m": 7000}]}],
 "sleep_sessions": [{"start": 1765321800, "end": 1765348200, "date": "2026-12-09",
                     "stages": [{"start": 1765321800, "end": 1765323600, "stage": "light"}]}],
 "heart_rate_5min": [{"ts": 1765321800, "avg": 61.5, "min": 55, "max": 70, "n": 12}],
 "heart_rate": [{"ts": 1765321812, "bpm": 61}],
 "spo2": [{"ts": 1765330000, "value": 96}]}
```

Times are epoch seconds; `date` is the phone's local date. A night belongs to the day it ended (as with Zepp).
`heart_rate` (raw samples) is downsampled to 5-minute buckets on the server. Limits per request: 31 days
(≤ 30 exercises each), 100 sleep sessions (≤ 300 stages), 12 000 HR buckets, 20 000 raw HR samples, 5 000
SpO2 samples. Returns `{"ok": true, "stored": {"days": 1, "sleep_sessions": 1, "heart_rate_5min": 1,
"spo2": 1}}`.

Everything lands in the never-pruned archive `<data_dir>/health/health.db` (source `app`; the Zepp provider
writes source `zepp`). Briefing/context read it through `health.provider`: `app` uses only app data, `auto`
prefers app data while the last sync is < `health.app_fresh_hours` (36) old and falls back to Zepp.

### `GET /health/summary`

Numbers for the app's Health cards and the My day card, read from the archive (local, no third party). Always
`200`; a metric without data is `null`, and `enabled` is `false` when health sync is off. Cacheable offline.

```json
{"enabled": true, "date": "2026-12-12",
 "sleep": {"as_of": "2026-12-12", "last_min": 430, "avg7_min": 415},
 "steps": {"as_of": "2026-12-12", "today": 8432, "latest": 8432, "avg7": 7600, "avg30": 7100},
 "resting_hr": {"as_of": "2026-12-12", "latest": 54, "avg7": 55.2, "trend7": [56, 55, 55, 54]},
 "weight": {"as_of": "2026-12-10", "latest_kg": 72.3, "change7_kg": -0.4, "change30_kg": -1.1}}
```

`steps.today` is `null` until today has data (`latest` is then the most recent day, see `as_of`).

### `GET /zones`

Saved places (zones) for geofencing in the app; config placeholders are excluded. `404` when location is off.

```json
{"zones": [{"name": "home", "lat": 52.5, "lon": 13.4, "radius_m": 150, "source": "user"}],
 "paused": false, "paused_until": null}
```

`source`: `user` (saved via chat/app), `config` (`location.zones`) or `owntracks` (phone region).
`paused_until` is epoch seconds, or null when not paused or paused until resumed.

### `POST /zones`

`{"name": "home", "lat": 52.5, "lon": 13.4, "radius_m": 150}` saves a place directly (the app has already
asked the user to confirm, so there are no Save/Cancel buttons). `radius_m` is optional (default 150,
25–5000). Without `lat`/`lon` the server's newest position is used (must be ≤ 15 min old and ±100 m).
Returns `{"ok": true, "text": "Saved place 'home' (radius 150 m)."}`; invalid input → `400` with the reason
in `detail`.

### `POST /location/pause` · `POST /location/resume`

Pause body (optional): `{"hours": 2}`; without `hours` it pauses until resumed. While paused the server drops
incoming points. Both return `{"ok": true, "text": "...", "paused": bool, "paused_until": <epoch> | null}`.

### `POST /help-request`

On a user instance: `{topic, text}` (at most 1000 characters) goes to the admin as one message with the app and server
version → `{ok, message}`; an empty body sends the versions only. `404` without an admin to ask.

### `GET /files/<id>?exp=…&sig=…`

Download of a file Jarvis sent. No bearer token needed: the URL is signed and valid for 15 minutes; URLs are
minted fresh in every event and history response. `403` bad or expired signature, `404` file gone.

### `POST /dashboard-session`

Signs the app's dashboard WebView in without ever handing it the dashboard master token. Body: none (or `{}`).
Response:

```json
{"path": "/app-login?t=<nonce>", "url": "<server base as seen by the request>/app-login?t=<nonce>",
 "expires_in": 60}
```

The app joins `path` with its own server URL (behind `tailscale serve`, `url` may show the local address) and
may add `&next=<url-encoded path>` to land on a page (same-origin paths only; anything else lands on `/`).
`GET /app-login?t=…` consumes the nonce once (valid 60 s), sets the normal dashboard cookie — but with a random
session token bound to the device, not the master token (HttpOnly, SameSite=Lax, Secure over HTTPS, 7 days) —
and redirects (`303`) to `next`. Sessions are kept in memory: a server restart or revoking the device signs
the WebView out at once; the app then asks for a new link. Limits: 6 links per device per minute (`429`);
after 20 failed `/app-login` or `/login` attempts in a minute, both answer `429` for the rest of the minute.
`404` when the server runs without the dashboard. The regular `/login?token=…` link also takes `&next=`.

The app's WebView adds ` JarvisCompanion/<version>` to its User-Agent; dashboard pages then render with
`<body class="in-app">`, which hides the web nav (the app shows its own quick-link chips instead).

## Proactive messages (`notify.target`)

What Jarvis posts on his own — briefing and other routines, todo reminders, alerts, task results with their
buttons and attachments, approval/confirm prompts of scheduled work, mail-listener notes, error notes with
*Investigate* — goes to `notify.target` in `config.yaml`:

```yaml
notify:
  target: app     # discord (default) | app | both
```

`app` posts into the owner's app chat (`app:<owner>`); while `app.enabled` is off or no device is paired it
falls back to the Discord main channel (checked at every post, so pairing takes effect without a restart).
`both` posts to each; a one-shot button (confirm, approval) answered in one closes it in the app, and a
second answer is ignored. Buttons in the app call `POST /actions` and run the same handlers as in Discord;
files arrive as message `files`. Routine output meant for a Discord sub-channel (`#routines`, a routine's
own channel) goes into the app chat, a chat routine's output prefixed with its name; task messages keep their
`[agent · id]` prefix; Jarvis' note on a finished task is a turn in the app conversation. Still Discord-only: the pinned
todo board (`discord_board`) and messages to an explicit `reminders.chat_id`.

## Sessions

`app.session: separate` (default) gives the app its own conversation (`app:<owner>`). `shared` uses the
Discord main channel's conversation (memory and context continue across both); replies still go to the
channel the message came from. While a turn for the shared conversation is running, a message from the other
channel is batched into that turn and answered there.

## Launcher icon colour

`/status` returns `instance.color`. The Android app enables the launcher alias of the nearest accent (`LauncherCyan`
for blue and by default, `LauncherRose` for pink, `LauncherOrb…` for green, purple, orange and teal) via `PackageManager.setComponentEnabledSetting(..., DONT_KILL_APP)`, only when it
changes. The launcher may take a few seconds to refresh (or briefly show no icon); the app is not restarted.
All icon files are drawn by `uv run --with numpy python scripts/make_icons.py`; do not edit them by hand.


## Money (shared expenses): `GET /money/summary`, `GET /money/entries`, `POST|PATCH|DELETE /money/entries`, `POST /money/settle`, `GET /money/query|breakdown|top`

Active when `expenses.enabled`; `features.expenses` in `/status`. Amounts are integer cents (`*_cents`), dates
`YYYY-MM-DD`; the viewer is this instance ("me"). An entry JSON: `{id, group, date, description, category,
type (expense|income|transfer), payer, payer_name, amount_cents, currency, created_by, source, allocations:
{member: cents}, my_share_cents, deleted}`.

- `GET /money/summary?group=` (default `household`): `{group: {id, name, kind, currency}, me, balances: [{currency,
  you_cents (> 0 you are owed), members: [{key, name, cents}], transfers: [{from, to, cents}] (those involving
  you)}], since_settle: {date|null, count} (latest settle-up and expenses booked since), groups: [...], recent:
  [last 10 entries]}`.
- `GET /money/entries?group=&limit=50&before=YYYY-MM-DD` -> `{group, entries: [...]}` (newest first). Each entry carries `receipts: [{name, mime, size}]` (files that exist) and
  `receipts_missing` (listed but not found).
- Receipts are shared like the ledger: files live in `<shared expenses dir>/receipts/<entry id>/`, whichever partner
  attached them. `GET /money/entries/{id}/receipts/{name}` serves one (inline, auth required; 404 "missing from the
  shared storage" when the file is gone); `POST /money/entries/{id}/receipts?name=` (raw body, max 25 MB) attaches one
  -> `{ok, entry}`. A receipt photo sent in chat is attached when `expense_propose` books it (`photo` = the inbox
  file name). Synced shop receipts (Lidl) are attached as a text receipt `receipt-<date>.txt` plus a structured twin `receipt-<date>.json` (`application/json`, `{v:1, store, date, currency, total_cents, items:[{name, qty, unit_cents?, total_cents}]}`); older entries get the json backfilled on the next sync. The app renders the json as a receipt card and hides the txt. On start, attachments that still point
  at a path on one instance's disk are copied into the shared folder (idempotent).
- `POST /money/entries` body `{uuid (client-generated, required), description, amount | amount_cents, date?,
  category?, type?, payer?, currency?, group?, split?, source?}` or `{uuid, text}` (a chat sentence, parsed on
  the server) -> `{ok, duplicate, entry}`. Idempotent by `uuid`: a retry from the offline queue returns the
  stored entry with `duplicate: true`. `split` is `{"mode": "equal"|"shares"|"percent"|"amounts"|"mixed", ...}`
  (default: the group's). 400 on a bad body, 404 for an unknown member/group.
- `PATCH /money/entries/{id}` body: any of `{description, amount | amount_cents, date, category, payer, split,
  type, currency}` -> `{ok, entry}`. Idempotent (same values again = no change). `DELETE /money/entries/{id}` soft
  deletes (history kept; already deleted = no-op) -> `{ok, entry}` with `deleted: true`. `POST
  /money/entries/{id}/undo` reverts the entry's latest step (add/edit/delete) -> `{ok, entry}`; 400 when there is
  nothing to undo. 404 for an unknown id, 400 for editing a deleted entry or a bad body.
- Analysis (read-only, fixed queries; default scope: every group incl. archived; transfers excluded unless
  `type=transfer|any`). Shared filters: `group` (id/name or `all`), `period` (`2025`, `last month`, `this year`,
  `jan-mar`) or `since`/`until`, `category`, `payer`, `member` (amounts become that member's share), `q` (words
  contained in the description), `min`/`max` (decimal amounts), `type` (`expense|income|transfer|any`). Amounts are
  signed cents (income/refunds negative). 400 on a bad period/amount, 404 on an unknown member/group.
  - `GET /money/query?sort=date|amount|category|description|payer&order=desc|asc&limit=50&offset=0` -> `{rows: [{id,
    group, date, description, category, type, payer, payer_name, amount_cents, currency}], total, totals: [{currency,
    cents, count}], offset, limit (<=200), more}`.
  - `GET /money/breakdown?by=category|month|payer|weekday|description&metric=sum|count|avg` -> `{by, rows: [{key,
    currency, sum_cents, count, avg_cents, value, share_pct}]}` (months/weekdays in calendar order, else biggest
    first). `mom=1` -> `{months: [{month, currency, sum_cents, count, delta_cents, delta_pct}]}`; `persons=1` ->
    `{persons: [{member, currency, paid_cents, consumed_cents, net_cents}]}`; `recurring=1[&min_count=3]` ->
    `{recurring: [{key, currency, count, sum_cents, avg_cents, first, last, months, cadence}]}`.
  - `GET /money/top?n=10` -> like `query`, sorted by amount descending.
- `POST /money/settle` body `{to, amount? | amount_cents?, from? (default me), group?}` records that `from` paid
  `to` (amount defaults to the planned transfer) -> `{ok, entry, summary}`.

## Action inbox: `GET /inbox`, `POST /inbox/read` (`features.inbox`)

`GET /inbox` lists everything waiting for the user's decision: `{items: [{id, kind, title, body, actions[], open}], count}`.
Items come from open chat cards (sub-agent approvals and questions, calendar write confirmations, the night-shift merge card,
Us questions) and from features (`Feature.inbox_items`: money to settle, uncategorised entries) and unread digests.
`kind`: `approval | question | money | invite | calendar | nightshift | digest | other`. An action is
`{label, action_id, message_id}`: send it to `POST /actions {message_id, action_id}`, exactly like pressing the card button
(the same callback runs; an expired one answers 410). `open` is the deep-link target (`chat`, `money`, `task:<id>`).
`POST /inbox/read {id}` marks a digest (`msg:<id>`) read; other items leave when they are answered.

### Single "Needs you" list: uniform items and `POST /inbox/<id>/answer`

The inbox is the one list of everything that needs the user; `GET /autonomy/feed` ("Jarvis did") sits beside it.
Every item has these additive fields (besides `id, kind, title, body, actions, open, controls, fp`):
- `source`: `chat | jobs | autonomy | <id prefix of a feature item, e.g. money>`; `urgency`: `high | normal | low`
  (approval/question/night shift high, digest low, the rest normal; a feature may set it). `created` (epoch s) when known.
- `answer`: how to answer inline. `{kind: "approve_deny", approve_label, deny_label, options: [{id,label}]}` (`options` =
  extra choices such as "allow for this task", sent as `kind: option`), `{kind: "options", options: [{id,label}]}`,
  `{kind: "text"}` (a short free-text reply, e.g. a sub-agent question without buttons) or `{kind: "open"}` (no inline
  answer: open the item's `open` target).
- Sub-agent approvals and questions (bridge) have the stable id `job:<job_id>` (card buttons or free text); held
  autonomy asks `autonomy:<row_id>` (approve_deny); other chat cards `msg:<id>`; feature items their own ids.
- Order: urgency (high, normal, low), then oldest first. `count` = open items (`snoozed_count` is separate).

`POST /inbox/<id>/answer` body `{kind: approve|deny|option|text, option_id?, text?, client_id?}` -> `{ok, id, state:
"answered", answer: <label or text>, duplicate}`. It routes to the owner: a card button (same as `POST /actions`), the
waiting job (`text`), the autonomy service (approve/deny), or `Feature.inbox_answer`. Retrying with the same `client_id`
returns `duplicate: true` without acting again. Errors: 400 bad kind, option or text (also an item without inline
answer), 404 not an open item, 409 already answered (or the job no longer waits), 410 card expired.
The answered item leaves `GET /inbox` and appears in `GET /autonomy/feed` as `{kind: "inbox", state: "answered",
answered_by: "you", answer, inbox_id, ...}` (autonomy asks keep their own row, now with `answered_by: "you"` once
approved or denied). Every feed item also gets `inbox_id` (`autonomy:<id>`). My day waiting-job items and `needs_you`
notices (`notice.inbox_id`, also in the chat message `notice`) carry `inbox_id` so a tap opens the inbox item.

**Snooze and dismiss (every item, every kind).** Each item carries `controls: ["snooze","dismiss"]`, `fp` (a fingerprint of
its content) and optionally `open_action` (`settle | review | open`, the label of the button that opens it). State is kept
server-side per instance, keyed by the item `id` and `fp`; new kinds get both automatically.
- `GET /inbox` also returns `snoozed: [{...item, until}]` and `snoozed_count` (hidden items, `until` = epoch seconds).
- `POST /inbox/snooze {id, when}`: `when` is `later_today | tomorrow | next_week | YYYY-MM-DD` (08:00) or a future epoch.
  The item disappears until then. 404 unknown item, 400 bad `when`.
- `POST /inbox/dismiss {id}`: hidden until its content changes (a settle-up amount, a new expense, ...), then it returns.
  `{ids: [...]}` dismisses several -> `{ok, dismissed, count}`.
- `POST /inbox/restore {id}` -> `{ok}`: undo either (the app's Undo); `{ids: [...]}` -> `{ok, count}`.
- `POST /inbox/clear {scope: "info"}` -> `{ok, ids, count}`: dismiss every information item (`ask: false`, urgency
  low/normal; never an approval, question or pending draft). `GET /inbox` gives `info_count` (the app's
  "Clear info (n)"; servers without it omit the field) and `ask` per item.
- Only real asks from the chat are listed (`app_api/inbox_rules.py`: notice `inbox_ask`, ask tags / needs_you /
  conversation, or a decision button; Details/Open/Undo/Retry-only cards stay in the chat). Digests leave after
  `app.inbox.info_ttl_hours` (24), chat cards after `app.inbox.card_max_age_days` (3).
Item kinds and what they offer (besides snooze and dismiss): approval/question/calendar/invite/nightshift: the card's own
buttons; digest: Mark read; money (settle up): Settle now (opens Money); money (uncategorised): Open; recipe draft and
paperwork (draft or letter to act on): Review (opens the page); any other kind: Open when it has a target. In chat:
`/inbox`, `/inbox snooze <n> <when>`, `/inbox dismiss <n>`, `/inbox restore <n>`, and the `inbox` tool.

## Stop: `POST /chat/stop`

Cancels the chat turn(s) running now (the app's Stop button). `{"ok": true, "stopped": <count>}`; 503 while starting.
Regenerate has no endpoint: the app resends the last user message with a new `client_msg_id`.

## Delete a message: `DELETE /messages/{id}`

Removes one chat message (soft delete) and sends `message.deleted` to every device. Idempotent: an id that is already gone
answers `{"ok": true, "deleted": false}`. The app long-presses a bubble to delete; offline, the delete waits in the offline queue
(kind `chat_delete`) and the message stays hidden. Quick replies under the last reply ("Yes", "No", "Tell me more") are local.

## Thumbs: `POST /chat/feedback`

Body `{message_id, rating: 1 | -1 | 0, note?}` (0 clears). Only assistant replies; kept in the instance's `app.db`. Messages carry
their `rating`. Once a week (`feedback.day`/`feedback.time`, default Sunday 19:00) the thumbs-down turns (request and reply text,
redacted locally) go to the model in one call that suggests at most five fixes; the result is one report card to the admin only
(`audience="system"`). Nothing is sent without feedback.

### `GET /money/suggest?category=groceries`

`{category, amount_cents | null, currency}`: the median of the last five entries of the category, for the kitchen's
"Add 23.40 EUR groceries?" offer after a shopping trip (booked with `source: "kitchen"`). A receipt photo
goes through the chat: the model reads it and calls `expense_propose`, which shows a confirm card (Save / Discard).

## Connections (services linked from the phone)

Bearer auth like every route. Services: `calendar`, `health`, `location`, `home`, `hue`, `mail`, `music`,
`driving`, `contacts`, plus feature-owned ones (`lidl` while `lidl.enabled`). Server config: `connections:` and `calendar.provider` in `config.yaml`.

### `GET /connections`
`{connections: {<service>: {state, source, last_sync, last_sent_summary, settings}}}`. `state`: `on` (working),
`basic` (limited: stale phone calendar, zones-only location, keyless driving), `needs_action` (e.g. Hue pairing
running, music permission missing), `paused` (the admin paused it in the admin console: settings and data
kept, nothing taken in; a calendar sync gets 400), `off`. `source`: where the data comes from (`phone`, `google`, `tomtom`,
`osrm`, `bridge`, ...). `last_sync` ISO time and `last_sent_summary` ("08:02, 14 events") feed the visible
"last sent" log (P08).

### `POST /connections/<service>` · `DELETE /connections/<service>`
`POST` body = the settings object (or `{"settings": {...}}`), e.g. calendar `{share_notes, share_attendees}`,
location `{zones_only}`, music `{enabled, permission: "granted"|"missing"}`, contacts `{enabled}`. Returns the
new status entry. `DELETE` stops using the service **and deletes what was stored for it** (phone calendar data, stored health data, location history,
queued commands, mail password, Hue credentials, home location, playlist aliases, settings, sync log);
returns `{ok, deleted: [...], status}`. Unknown service: 404.

### Calendar from the phone: `POST /calendar/sync`
```json
{"calendars": [{"id": "1", "name": "Work", "color": "#4285f4", "account": "alex@example.com",
  "events": [{"id": "e1", "start": "2026-12-14T09:00:00+01:00", "end": "2026-12-14T10:00:00+01:00",
              "all_day": false, "title": "Standup", "location": "Room 1",
              "notes": "only if share_notes", "attendees": ["only if share_attendees"]}]}],
 "window": {"past_days": 1, "future_days": 30}, "removed": ["<calendar id no longer shared>"]}
```
Each listed calendar is **replaced** (snapshot); events outside the window are dropped (server default -1/+30
days, the phone may only narrow it). Times are ISO 8601 (or epoch ms); all-day events use dates, end exclusive.
Stored in `data/calendar_phone.db`. Reply `{ok, calendars, events, dropped}`; 400 on a malformed body. Suggested
triggers: content change (debounced), every 30 min, app open, before the briefing.
`calendar.provider: auto` uses the phone while its last sync is younger than `calendar.phone_fresh_hours`, else
Google, else "not connected" (an older phone snapshot is still used as last resort; the briefing then says
"calendar as of HH:MM" when it is older than 1 h). ICS is not implemented.

### Command protocol (server -> phone)
The server sends a command as the live SSE event `command` on `GET /events` (no `id`, not replayed):
`{"id": "a1b2c3d4e5f6", "type": "calendar.write", "payload": {...}, "created": 1765700000.0}`. The phone does
it and answers `POST /commands/<id>/ack` with `{"result": {"ok": true, ...}}` (`{"ok": false, "error": "..."}` on
failure; 404 for an unknown or expired id). On every event-stream connect the phone must also call
`GET /commands` -> `{commands: [{id, type, payload, created}]}` and run what is still pending (commands sent
while it was offline, expire after `connections.command_ttl_hours`).

| type | payload | ack result | notes |
|---|---|---|---|
| `calendar.write` | `{op: "create", calendar_id, event: {title, start, end, all_day, location}}` / `{op: "update", calendar_id, event_id, patch: {title?, start?, end?, location?}}` / `{op: "delete", calendar_id, event_id}` | `{ok}` | Queued (persisted) when not acked within `command_timeout_seconds`; Jarvis asks the user to confirm first (P07). Re-sync the calendar after. |
| `contacts.lookup` | `{name}` | `{ok, contacts: [{name, phones[], emails[], address?, birthday?, organization?}]}` | Only the matches; never stored on the server; not queued. |
| `contacts.emails` | `{}` | `{ok, emails: [..]}` | E-mail addresses only (max 5000), for mail triage's known senders (`mail_triage.contacts_known`); kept on the server only as hashes. Needs the Contacts connection; not queued. |
| `contacts.birthdays` | `{}` | `{ok, contacts: [{name, birthday}]}` | Name and birthday only, for contacts that have one; the server keeps them locally (`birthdays.db`) for reminders. Needs the Contacts connection; not queued. |
| `media.control` | `{action: play\|pause\|next\|previous\|volume_up\|volume_down}` | `{ok}` | Not queued; no answer within `media_timeout_seconds` -> "Phone not reachable." |
| `media.now_playing` | `{}` | `{ok, title?, artist?, playing?, app?}` | Same. |
| `media.open` | `{uri}` (`spotify:playlist:...`) | `{ok}` | Playlist by link or alias (S02). |
| `settings.set` | `{key, value}` | `{ok, key, value, old}` | Settings from chat (docs/settings.md). Only keys on the app's allow-list (`settings/AppSettings.kt`: `voice.autoplay`, `wake.brief`, `theme.mode`, `theme.accent`, `map.style`, `app.language`, `updates.notify`, `health.write_workouts`) with a value from their schema; anything else acks `{ok: false, error}`. Not queued: offline -> "the app is offline". |
| `phone.ring` | `{seconds (default 60, phone clamps 5-120), by: "self", device?}` | `{ok, device}` / `{ok: false, error}` | Find my phone: loud alarm on the alarm stream (max alarm volume, restored afterwards), vibration, high-priority full-screen notification with a Stop button; auto-stops. Acked once it rings. `device` = a paired device's name (others ack `not this device`); `by` other than `self` is refused unless the app setting "Let others ring my phone" (`ring.allow_others`, default off) is on. Not queued: offline -> no ring. |
| `phone.ring_stop` | `{device?}` | `{ok}` | Stops the alarm. Not queued. |
| `settings.get` | `{keys: [...]}` (empty = all) | `{ok, values: {key: value}}` | Same allow-list. |

Jarvis tools: `calendar_add/update/delete` (phone source), `contact_lookup`, `media_control`,
`media_now_playing`, `media_play`, `media_alias` (aliases in `data/connections.json`).

### Find my phone: `POST /devices/ring`, `POST /devices/ring/stop`
Body `{device?}` (paired device name; none = all of your phones that are connected). `/devices/ring` sends
`phone.ring` and answers `{ok: true, message}` only after a phone acked that it is ringing; otherwise an HTTP error
with a plain text `detail`: 502 phone offline/unreachable or the phone refused, 429 (max one ring per
`findphone.min_interval_seconds`, 10), 403 (`user` in the body names someone else: nobody, the admin included, may
ring another user's phone unless that user allowed it on the phone). `/devices/ring/stop` sends `phone.ring_stop`.
Admin console: `POST /admin/findphone` (form `action=ring|stop`, `device?`, `back`; console login) calls the same service
in-process from System > This Mac & devices; it has no `user` parameter, so it only reaches this instance's own phones.
Chat: tool `find_phone(device?, stop?)` and `/findphone [device|stop]`. Limits: the app has no FCM, so the phone
only rings while its event stream is connected (Background connection on); there is no wake-up push, and an
offline phone cannot ring. Android's alarm stream rings through silent and normal Do Not Disturb; a full-screen
notification needs the notification permission. The server cannot tell which of several phones answered first.
Instances do not reach each other's phones: only the instance's own user is rung. The household's kiosk asks that person's
instance (`by: "kiosk"`; docs/kiosk.md "Find a phone"), which then posts "Asked for at the kiosk" to the app as well. A phone that
acks a ring only after the server gave up (it was asleep) gets `phone.ring_stop` at once.

### Home: `POST /home {lat, lon, label}`
Sets the instance's weather location, DWD warnings area and transit home stop (nearest stop via the EFA
client), saved in `data/home.json` (wins over config). Same path as the smart-home actions: a body with `lat`/`lon`
is "set home", `{action, id, ...}` is a Hue action. Reply `{ok, home, weather, warnings, transit_stop: {id, name}|null}`.

### Hue pairing: `POST /home/hue/pair` · `GET /home/hue/pair`
`POST` starts discovery (`smarthome.hue.host`, else mDNS, else discovery.meethue.com) and polls the bridge
(`POST /api {devicetype, generateclientkey}`) every 2 s for 30 s. `GET` -> `{state: idle|searching|waiting_button|
paired|timeout|failed, seconds_left, host, error?}` for the countdown. On success the credentials are saved
where `smarthome` reads them (set `smarthome.enabled: true`, restart to use the lights).

### Mail: `POST /connections/mail` · `GET /connections/mail`
`POST {provider, user, app_password, host?, port?}`; providers `gmail icloud gmx webde posteo mailbox.org other`
(`other` needs host and port). The IMAP login is tested first (400 on failure), then the password goes to the OS
keyring (service `jarvis-mail`, 0600 file fallback) and is never logged or returned. `GET` -> `{provider,
connected}`. With `mail_listener.enabled` and no `mail_listener.host`, the listener uses this account.

### Lidl Plus: `GET /connections/lidl/auth` · `POST /connections/lidl/callback`
Only while `lidl.enabled` (docs/lidl.md; unofficial API). One-time login in an in-app WebView:
1. `GET /connections/lidl/auth` -> `{auth_url, state, expires_in}`. The server builds the OAuth authorize URL
   (PKCE S256, client `LidlPlusNativeClient`); the verifier stays on the server, keyed by `state`, for 10 min.
2. Open `auth_url` in a WebView and let the user log in. Intercept the navigation to the Lidl app's redirect
   `com.lidlplus.app://callback?code=...&state=...` (do not let the OS open it).
3. `POST /connections/lidl/callback {state, url}` with that full URL. The server exchanges the code, stores the
   refresh token in the keyring (service `jarvis-lidl`, 0600 file fallback) and returns
   `{connected: true, account: "s***@e***.org"}` (masked; null when unknown). 400: unknown/expired/used
   `state`, no code, or Lidl rejected the code; 502: Lidl unreachable or changed. Tokens are never returned or logged.

`GET /connections` then has a `lidl` entry: `state` `on` / `error` (last sync stopped) / `off` (not logged in),
`source: "lidlplus"`, `last_sync` + `last_sent_summary` ("02:00, 3 new receipt(s)") and `settings: {account,
receipts, last_error}`. `DELETE /connections/lidl` removes the token **and all stored receipts** (lidl.db).
When the same Lidl account is connected on another instance, `settings` also has `warning` (show it on the
Lidl card) and `duplicate: {instances, skipped}`; the instance that connected later skips its sync
(`POST /connections/lidl/sync` then answers `{..., "skipped": "duplicate"}`).

`POST /connections/lidl/sync` (any paired device; "Sync now") -> `{ok: true, needs_review, new_receipts, proposed, to_stock,
to_review}`. 429 within 60 s of the last run, 409 while a sync (also the nightly one) is running, 502 `{detail}` when the
sync stopped. `settings` also has `last_ok` (ISO time) and `syncing`.

### Driving without a key
Without `TOMTOM_API_KEY`, `driving.enabled` uses a keyless estimate (OSRM `connections.osrm_url` + Nominatim
`geocode_url`, plus `rush_margin_percent` on weekday rush hours), marked "no live traffic"; `GET /connections`
shows driving as `basic`/`osrm`. With a key TomTom is used as before.

## Lists: `/lists*` (`features.lists`)

Named checklists (packing list, films to watch, gift ideas). Private lists live in this instance's `lists.db`; a list can be
**shared with the partner** (a member of `shared.us` in `instances.yaml`): it then moves to `<root>/shared/us/lists.db`, both sides read
and edit it, and each item shows who added / ticked it. Private lists never cross; only the owner can unshare or delete a shared list.
List ids are strings: `l<n>` (private) or `s<n>` (shared); sharing/unsharing **changes the id** (use the returned one).
List: `{id, name, emoji, archived, shared, owner, owner_name, mine, count, done}`; item: `{id, text, done, position, added_by,
added_by_name, done_by, done_by_name, done_at}`.

- `GET /lists?archived=` -> `{lists: [], can_share, partner}` (`can_share` false without a partner; `partner` = display name or null).
- `POST /lists {name, emoji?}` -> `{ok, list}` (400 on a duplicate name) · `GET /lists/{id}` -> `{list: {..., items: []}}` (404 unknown).
- `PATCH /lists/{id} {name?, emoji?, archived?}` -> `{ok, list}` · `DELETE /lists/{id}` -> `{ok}`.
- `POST /lists/{id}/share {shared: bool}` -> `{ok, list}` (explicit share / undo; 400 when no partner or not the owner).
- `POST /lists/{id}/items {text | texts[], client_id?}` -> `{ok, items: []}`; a repeated `client_id` returns the item it created the first time.
- `PUT /lists/{id}/items/by-client/{client_id} {text?, done?}` -> `{ok, item}`: the phone's offline add/tick. Creates
  the item once (needs `text` then; 400 without), then sets `done`; repeating it changes nothing more.
- `PATCH /lists/{id}/items/{item_id} {done?, text?}` -> `{ok, item}` · `DELETE /lists/{id}/items/{item_id}` -> `{ok}` (400 unknown item).
- `POST /lists/{id}/order {items: [item_id, ...]}` -> `{ok, list}` (unlisted items follow).
  The phone queues reorder, rename, archive and share offline (one outbox entry per list and kind, latest wins; replays
  are idempotent; a 404 counts as done, a refused share, e.g. not the owner, stays visible as "refused").

Chat: tools `lists_show`, `list_create`, `list_add`, `list_remove_item`, `list_tick`, `list_rename`, `list_archive`,
`list_delete` (needs `confirm=true` after the user said yes), `list_share`; `/list` (`/list help`); fast path "add socks to the packing
list" / "Socken auf die Packliste" / "tick X on <list>" / "show <list>" (only when the list exists; the shopping list stays in the
kitchen; switch `fastpath.intents.lists`). Feature switch: `lists.enabled`.

## Notes and journal: `/notes*`, `/journal*` (`features.notes`)

Local only (`notes.db`, per instance); Claude sees a note only when the user asks about their notes in chat.
A note is `{id, ts, text, tags[], pinned, kind: "note"|"journal", day}`; `#tags` in the text become `tags`.

- `GET /notes?q=&tag=&limit=` -> `{notes: []}`, pinned first then newest; `q` = full-text (FTS5, prefix match), `tag` filters.
- `POST /notes {text}` -> `{ok, note}` · `POST /notes/{id}/pin {pinned}` -> `{ok, note}` · `PATCH /notes/{id} {text}` -> `{ok, note}` (tags re-read; 404 when unknown) · `DELETE /notes/{id}` (404 when unknown).
- `GET /notes/search?q=&limit=` -> `{results: []}`: full-text over notes **and** journal entries.
- `GET /journal?limit=` -> `{days: [note...], prompt}` (newest day first; `prompt` = the evening prompt is on).
- `PUT /journal/{YYYY-MM-DD} {text, base?}` -> `{ok, entry}` replaces that day's entry. `base` = the text (or a list of texts) the app replaces;
  when the day changed elsewhere meanwhile, both texts are kept.

Chat: `note: ...` / `notiere: ...` (fast path), `/note`, `/notes <words>`, `/journal [text]`, tools `notes_search`, `note_add`,
`journal_day`. The optional evening prompt (`notes.journal_enabled`, `journal_time`, default off) is a "nudge" notice (quiet hours and
tiers apply); the next plain message within `answer_window_hours` is saved as that day's journal entry ("skip" drops it).

## Developer inbox: `/dev/inbox` (`features.devbridge`, admin instance only)

Two-way inbox with the Claude Code dev session (`docs/devbridge.md`); the routes exist only on the admin instance with
`devbridge.enabled`. Entry: `{id, ts, kind: hint|task|question, text, priority: low|normal|high,
status: new|seen|working|done|wontdo, answer, updated, by: jarvis|app|dev}`; text is secret-masked.

- `GET /dev/inbox?status=&limit=` -> `{entries: [], count}` newest first; `status=open` = new/seen/working.
- `POST /dev/inbox {text, kind?, priority?}` -> `{ok, entry}` (kind default hint; 400 for empty text or bad kind/priority).

## Ideas inbox: `/ideas` (`features.ideas`)

Ideas and wishes for Jarvis or the app, stored per instance in `<workspace>/ideas.md` (one line each, newest at the bottom;
see `docs/ideas.md`). An idea is `{id, ts: "YYYY-MM-DD HH:MM", text, tags[], source: "chat"|"voice"|"app", by}` (`by` = author's display name, `""` for old notes; `id` = short hash of timestamp and text).

- `GET /ideas?q=&limit=` -> `{ideas: [], count}` newest first; `q` filters by words.
- `POST /ideas {text, tag?, client_id?}` -> `{ok, idea}` (source `app`; 400 when `text` is empty; a repeated `client_id`
  -> `{ok, duplicate: true}`).
- `DELETE /ideas/{id}` -> `{ok}` (404 when no idea has that id).

The Android Notes page shows them in its "Ideas" tab (list, add, delete). Chat: `idea: ...`, plus `annoying:`/`annoys me:`/`nervt:`/`ärgert mich:`/`stört mich:` (tag `annoyance`), `/idea`, `/ideas [words|tag]`, tools `idea_add`, `ideas_list`.

## Vault: `/vault*` (`features.vault`)

End-to-end encrypted files (see `docs/vault.md`). The app encrypts before upload; the server stores and returns
ciphertext only and never decrypts. All base64 is standard with padding.

- `GET /vault` -> `{config, items[]}`. `config` is `null` until the vault is set up, else
  `{format: 1, kdf: {kdf: "pbkdf2-sha256", iterations, salt}, check_nonce, check_ct, updated_at}`. An item is
  `{id, name, hidden, name_nonce, name_ct, mime, size, kdf: {kdf, iterations, salt}, nonce, created_at, updated_at}`
  (`name` is `""` when `hidden`; `size` = plaintext bytes as the app reported them; no ciphertext in the listing).
- `PUT /vault/config {kdf, check_nonce, check_ct}` -> `{ok, config}`: set up or replace (passphrase change).
  `iterations` 600000..10000000, salt 16 bytes, nonce 12 bytes.
- `PUT /vault/items/{id} {name | hidden+name_nonce+name_ct, mime, size, kdf, nonce, data}` -> `{ok, created, item}`.
  `id` = 32 lowercase hex chars chosen by the app (it is part of the AAD); `data` = base64 AES-256-GCM ciphertext
  with the 16-byte tag appended (max `library.vault_max_mb`, default 25 MB). Same id = replace (passphrase change).
- `PATCH /vault/items/{id} {name}` or `{hidden: true, name_nonce, name_ct}` -> `{ok, item}`: rename / hide the name.
- `GET /vault/items/{id}/blob` -> the ciphertext bytes (`application/octet-stream`, `Cache-Control: no-store`).
- `DELETE /vault/items/{id}` -> `{ok}` (removed for good, no trash).

400 on malformed fields, 404 for an unknown id. The Android app shows it as the "Vault" tool (its own FLAG_SECURE
activity), as "🔒 To vault" in the attach/share sheet (also chosen when the note says "vault", "Tresor",
"geheim speichern", …) and as the "Jarvis Vault" share target; after an import it sends only
`Saved '<name>' to the vault 🔒` to the chat. The dashboard has a read-only `/vault` page that decrypts in the browser.

## Autonomy: `/autonomy/*` (`features.autonomy`)

What Jarvis did on its own ("Jarvis did" feed), undo, the open asks, and the level per action kind
(`core/autonomy.py`; levels `off < ask < tell < silent`; see docs/plugins.md "Autonomy").

- `GET /autonomy/feed?limit=` -> `{items: [{id, kind, kind_title, title, level, state, created, expires, can_undo,
  can_decide, source}], meta: {enabled, kill_switch, usage: {percent, threshold, deferring, resets_at, waiting[]},
  suggestions: [kind], lowered: [kind]}}` newest first. `state`: `done | undone | failed | pending | approved |
  denied`. `meta.usage.deferring`: the 5-hour window is at or above `autonomy.budget_pct` (90 %) and non-urgent
  background model work waits for the reset; `suggestions` = kinds approved 10 times in a row (offer to raise
  them; never automatic); `lowered` = kinds undone 3 times in 14 days (one level lower for now).
- `POST /autonomy/undo/{id}` -> `{state: "undone"}`; 409 `expired` (after 24 h) / `not_undoable`, 404 unknown.
- `POST /autonomy/approve/{id}` -> `{state: "done"}` · `POST /autonomy/deny/{id}` -> `{state: "denied"}` for a
  `pending` ask; 409 when already decided or expired (7 days). The same asks also arrive as a chat card with
  durable Do it / Skip buttons (inbox kind `approval`); an ask whose card was held (quiet hours) is listed in
  `GET /inbox` as `autonomy:<id>` (open `today`).
- `GET /autonomy/levels?instance=` -> `{instance, live, enabled, kill_switch, levels_allowed, kinds: [{name, title,
  reversible, max_level, cap, default_level, configured, level, lowered, suggest_raise, never: []}],
  labels: {kind: plain label}}`. `cap` is the
  highest level the kind can ever get (hard-never categories `pay`, `delete_data`, `read_partner_data` -> `off`,
  `send_external` -> `ask`). The Android "Jarvis did" page (More, plus a My day card when something ran in the last
  24 h) uses the feed, undo/approve/deny, and a Levels sub-page on this endpoint; the on/paused switch is `kill_switch`.
- `PUT /autonomy/levels {instance?, levels: {kind or glob: level | null}, kill_switch?}` -> the same shape. This
  instance: live at once and kept in `admin.overrides.yaml`. Another instance (`instance` set): admin only (403
  otherwise), written to that instance's overlay, `restart_needed: true`. 400 for an unknown level.

## On/off overview: `GET /status/overview` (`features.overview`)

The same overview as chat `/status all` (this instance only; details per group with `/status all <group>`).

- `GET /status/overview?lang=en|de` -> `{instance, lang, groups: [{key, title, summary, lines: [str], ...}]}`;
  keys `features` (`on`, `off`, `areas`), `automations` (`available`, `paused`, `counts`, `usage`, `kinds: [{name,
  title, level, cap, lowered}]`), `settings` (`on`, `off`), `sharing` (`location`: `on|off|paused`). `lang` defaults to the stored reply language.
- Changing levels by chat: tool `automation_set_level` (same rules as `PUT /autonomy/levels`, with an Undo card);
  other instances and feature on/off stay in the admin app.

## What Jarvis learned: `/learned` (`features.learned`)

New or changed long-term facts not yet answered in the weekly review (this instance's fact store only). A fact is
`{id, text, date}`; the id is a short hash of the normalised text and changes when the text is edited.

- `GET /learned` -> `{items: [], count}`.
- `PATCH /learned/{id} {text}` -> `{ok, id, text}` (new id; the edit counts as confirmed; 400 empty text, 404 unknown id).
- `DELETE /learned/{id}` -> `{ok}` (forget the fact everywhere; 404 unknown id).

The Android Notes page lists them in its "Learned" tab with an Edit dialog (edit text, save, delete).

## Workouts (gym log): `/workouts/...` (`features.workouts`)

Active when `workouts.enabled`. Every route reads and writes this instance's own `data/workouts.db` only (no
instance parameter exists). Weights are always kg (`weight_kg`); `unit` (`kg`|`lb`) only changes display and
the stepper (2.5 kg / 5 lb). Times are local ISO without offset. A set: `{id, workout_id, exercise_id, pos,
weight_kg, reps, seconds, metres, rpe, warmup, done_at}`; in responses `pr` lists the records it set
(`weight`, `e1rm`, `reps`, `time`, `distance`; warm-ups never count, the first session of a lift is the
baseline). Volume = kg × reps of working sets; e1RM = Epley `w × (1 + reps/30)`.

- `GET /workouts/state` -> `{unit, share_partner, rest_seconds, active: <summary>|null, week: {week, sessions,
  sets, volume, prs: [text]}, week_line, templates: [...]}` (the Training section).
- `PUT /workouts/prefs` body `{unit?, share_partner?}` -> `{unit, share_partner}`. `share_partner` sends a
  line with this week's session count to the other members of the `messages` share point after each finished
  workout (counts only; off by default).
- `GET /workouts/exercises` -> `{exercises: [{id, key, name_en, name_de, kind (weight|bodyweight|time|distance),
  aliases, custom, muscle, equipment}]}` (muscle: chest|back|shoulders|biceps|triceps|legs|glutes|core|full_body|cardio|other or ""; equipment: barbell|dumbbell|machine|cable|bodyweight|band|kettlebell|none|other or ""; unknown values -> 400); `POST /workouts/exercises` `{name, kind?, muscle?, equipment?, aliases?, name_de?, client_id?}` adds a custom one (idempotent by name; a replayed `client_id` answers with `duplicate: true`). A set row of `POST /workouts/sync` may carry `exercise: {name, kind?, muscle?, equipment?}` instead of a known `exercise_id`: the server creates or finds it by name (custom exercise made offline).
- `GET /workouts/exercises/{id}/last?exclude=<workout id>` -> `{date, sets}`: ghost values from the last
  other workout with this exercise.
- `GET /workouts/exercises/{id}/history?range=4w|3m|1y|all` -> `{exercise, range, points: [{workout_id, date,
  top_weight, e1rm, volume, best_reps, best_seconds, sets, pr}] (oldest first), sessions: [point + rows]
  (newest first), records: {weight_kg, e1rm, reps, seconds, metres}}`.
- `GET /workouts/weeks?range=` -> `{weeks: [{week (Monday), sessions, sets, volume}]}` (empty weeks included).
- `GET /workouts/list?limit=30&before=` -> `{workouts: [{id, started_at, finished_at, title, template_id,
  exercises, exercises_de, sets, volume, minutes, pr}]}` (newest first).
- `POST /workouts/start` `{title?, template_id?}` -> `{workout: <summary>, created, plan: [{exercise, sets
  (template), last (ghost sets)}]}`; returns the open workout (`created: false`) when there is one.
- `GET /workouts/{id}` -> summary `{id, started_at, finished_at, title, template_id, source, minutes, sets,
  volume, prs, exercises: [{exercise_id, key, name, name_de, kind, sets: [set + pr]}]}`; `DELETE /workouts/{id}`.
- `POST /workouts/{id}/sets` `{exercise_id, weight_kg?, reps?, seconds?, metres?, rpe?, warmup?, client_id?,
  done_at?}` -> `{workout_id, exercise, sets: [set + pr], started}`. Idempotent by `client_id` (offline queue).
- `GET /workouts/offline?exclude=<workout id>` -> `{unit, share_partner, rest_seconds, exercises, templates,
  last: {exercise_id: [set]} (the last workout with it), records: {exercise_id: {weight_kg, e1rm, reps, seconds,
  metres, reps_at: [[kg, reps]]}}}`: what the app caches to log without a connection (ghosts, library, templates,
  the records for the local PR badge).
- `POST /workouts/sync` `{client_id, started_at?, finished_at?, title?, template_id?, sets: [{client_id,
  exercise_id, weight_kg?, reps?, seconds?, metres?, warmup?, done_at}], deleted?: [set client_id],
  save_template?, discard?}` -> `{workout: <summary>, created, finished_now, set_ids: {client_id: id},
  prs: {client_id: [kind]}, kept, template, skipped: [client_id]}`. The app's offline-first logger sends the
  whole workout on every change; the workout and each set are upserted by `client_id`, so a retry never
  duplicates. The phone's values win for the sets it created; sets the server has from elsewhere (chat,
  voice) are kept and counted in `kept` (logged). A set the server cannot take (unknown exercise, no amount)
  is skipped, not the workout. `finished_at` on an open workout finishes it once (`finished_now`, finish hooks
  run once); with no sets the workout is deleted (`{deleted: true, empty: true}`). `save_template` saves it as
  a template once (no duplicate name). `discard: true` deletes it (`{deleted: true}`).
- `POST /workouts/{id}/log` `{text, exercise_id?, client_id?}`: a typed or spoken phrase ("3x8 mit 60", "+2.5") through
  the same parser as chat and the fast path; same answer as `/sets`. 400 when it cannot be read.
- `PATCH /workouts/sets/{id}` (any set field) · `DELETE /workouts/sets/{id}`.
- `POST /workouts/{id}/finish` -> summary; an empty workout is deleted instead and answers 404.
- **Workout types (templates), v2.** A type is one versioned JSON document: `{id, name, note, rev, updated, archived,
  created, uses, items, exercises, exercises_de, last_done, last_workout_id, previous}`. `items` = one entry per
  exercise, in order: `{exercise_id, note, rest_s, superset (group id | null), rule, sets}`; `sets` = one row per
  planned set `{type: working|warmup|drop|failure, reps, weight_kg, seconds, metres}` (only `working` rows take part in
  progression; other types are stored and otherwise ignored). `rule` = `{kind: "none"}` (default: repeat last time) |
  `{kind: "linear", step_kg: 2.5, deload_after: 3, deload_pct: 10, fails}` | `{kind: "double", step_kg, rep_min, rep_max,
  fails}`. Version 1 documents (`{exercise_id, sets: [{weight_kg, reps, ...}]}`) are upgraded on read; v2 only adds keys,
  so old clients keep working. `rev` goes up by one per change (the older version is kept in `history`, newest first, at most
  20). `last_done` / `last_workout_id` = the last finished workout of this type; `previous` = `{exercise_id: [set]}` from
  that workout ("previous = same type"; an exercise missing there falls back to `last`).
  Write bodies take the shorthand `{count: 3, reps: 8, weight_kg: 60}` as a set row (expanded to 3 rows).
- `GET /workouts/templates?archived=false` -> `{templates: [type]}` (also in `/workouts/state` and `/workouts/offline`) ·
  `GET /workouts/templates/{id}` -> type plus `history: [{rev, at, name, note, items}]`.
- `POST /workouts/templates` `{workout_id, name?}` saves a finished session as a type; `{name, items?, note?, client_id?}`
  creates one from scratch (same `client_id` again answers the first with `duplicate: true`).
- `PUT /workouts/templates/{id}` `{rev, name?, note?, items?, archived?}` -> the new type (`rev` + 1). `rev` is the revision
  the edit was based on; an older one answers **409** `{detail: {error: "stale", template: <current type>}}` (the client keeps
  the current type and shows "plan changed elsewhere"). An edit that changes nothing is accepted whatever `rev` (replay-safe).
  Omitting `rev` = last writer wins. 400 for invalid rules/sets/unknown exercises.
- `POST /workouts/templates/{id}/reorder` `{exercise_ids: [..], rev?}` (exactly the type's exercises, new order) -> type.
  `PATCH /workouts/templates/{id}` `{name}` renames (also bumps `rev`). `DELETE /workouts/templates/{id}` deletes the type
  (finished workouts keep their sets); `?archive=true` only hides it (`archived: true`).
- **Planned sets on logged sets.** `POST /workouts/{id}/sets`, `PATCH /workouts/sets/{id}` and the `sets` of `/workouts/sync`
  accept `target_reps`, `target_weight` (kg) and `superset`; set rows return them plus `template_id` / `template_rev` (filled
  from the workout). The summary has `template_rev`. `POST /workouts/start` -> `plan: [item + {exercise, last, previous}]`
  (`last` = latest session of that exercise, `previous` = same type).
- **Proposals.** When a workout started from a type finishes (`/finish`, or `/sync` with `finished_at`) the server computes the
  next targets per exercise and returns them as `proposals` in the summary:
  `[{exercise_id, name, name_de, rule, action: increase|deload|miss|reps, reason, fails, current: [row], next: [row], applied}]`.
  Only entries that need a decision are listed (`none` rule, skipped and unchanged exercises are not); the app shows them
  pre-ticked. `linear`: all planned reps done at the planned weight (the set's `target_reps` wins over the plan) -> `+step_kg`;
  otherwise a miss (`fails + 1`), and at `deload_after` misses the weight drops `deload_pct` % (`deload`), rounded half up to
  the step. `double`: every set at `rep_max` -> `+step_kg` and reps back to `rep_min`; otherwise each set's target = reps
  achieved + 1, capped at `rep_max` (action `reps`). Bodyweight, time and distance exercises never get proposals.
- `POST /workouts/{id}/apply` `{exercise_ids?}` (omit = all not yet applied) -> `{applied: [exercise_id], template}`: writes the
  chosen `next` rows (and the rule's `fails`) into the type as the new targets (`rev` + 1). Repeating it applies nothing
  twice. Nothing changes in the type until this call (so a miss only counts once applied). 404 without proposals.
- **Events** (core bus): `workouts.started` is also published when `/sync` creates a still-open workout (a workout that
  arrives already finished from the offline queue only publishes `finished`); payloads now carry `template_id`, and
  `workouts.finished` carries `proposals`, `increases`, `deloads` (counts only, never weights).
- **Chat tools:** `workout_types` (list types with rules and last done) and `workout_plan` (`template`; with `exercise` and
  `text` "4x6 @ 65", `rule`, `step_kg`, `rep_min`, `rep_max`, `note` it edits that exercise's targets, otherwise it shows the plan).

## Mail triage: `/mail*` (`features.mail`, the Post tab)

Active when a mail account exists (`mail_listener` host/user or the app's Connections -> Mail). New mail of **all folders** (minus
trash, spam, drafts, sent, archive; or `mail_triage.folders`) is sorted **locally from headers**, no model: `bulk`
(List-Unsubscribe, Precedence bulk/junk, newsletter-platform headers, ad words), `info` (Auto-Submitted, no-reply senders, mailing
lists, receipts/notices), `reply` (known senders: phone contacts and people you wrote to, stored as hashes; replies to your mail;
personal mail addressed to you). Jarvis stores headers only; the text is fetched from the mail server when a mail is opened.
Mail: `{id, category, reason, sender, name, subject, date (ISO UTC), unread, summary, folder, state, unsubscribe: {kind, url} | null}`.

- `GET /mail?category=reply|info|bulk` -> `{counts: {reply, info, bulk}, mails: [], settings: {summaries, unsubscribe,
  mark_read_on_archive, send_mode: "mail_app"}}` · `POST /mail/sync` -> `{ok, added}` (502 when the server is unreachable).
- `GET /mail/{id}` -> `{mail, body, draft?}` (404 unknown; 400 when the mail left its folder). Opening counts as read.
  `draft` (`{to, subject, body}`) is a reply draft Jarvis prepared after you tapped Do it on its ask card
  (`mail.reply_draft`); it is sent only like any draft: `POST /mail/{id}/send` with `reviewed: true`. It is kept in
  `mail_auto.db` (survives restarts) until sent or discarded: `DELETE /mail/{id}/draft` -> `{ok: true}`. The app
  shows it in the Post tab: editable text, "I checked the draft" tick, Send, Discard draft.
- `POST /mail/{id}/summary` -> `{summary, redacted: {NAME: 2, TEL: 1, ...}}`: **one Claude call with only this mail**, names,
  addresses, phone numbers, IBANs, postcodes, mail addresses and links replaced by placeholders (`[NAME_1]`) that are filled back in on
  the server. Nothing goes to Claude until a mail is opened or asked about. The summary is kept for the list.
- `POST /mail/{id}/draft {hint?: shorter|formal|rewrite|<text>, current?}` -> `{draft: {to, subject, body}, redacted, sent: false}`.
- `POST /mail/{id}/send {to, subject, body, reviewed: true}` -> `{ok, mode: "mail_app", mailto, sent: false}`. **Never auto-send**:
  400 unless `reviewed` is exactly `true` (the app's "I checked the draft" tick) or while the text still has a placeholder or a gap like `[?]`. Jarvis has
  no SMTP path: the phone opens `mailto` in its mail app, and the user presses send there. The mail
  stays in the reply section (and the inbox) until the app reports `PATCH /mail/{id} {replied: true}` ("Sent?" - yes).
- `POST /mail/archive {ids: []}` or `{category: "bulk", keep: [id, ...]}`, optional `mark_read` (default
  `mail_triage.mark_read_on_archive`) -> `{ok, archived}`; moves to the first existing `archive_folders` entry.
- `POST /mail/{id}/unsubscribe {confirm}`: `one_click` (https + `List-Unsubscribe-Post`, RFC 8058) is POSTed by the server **only
  with `confirm: true`** (else `{needs_confirm: true}`) -> `{done}`; `mailto` and `link` return `{open: <url>}` for the phone to open.
- `PATCH /mail/{id} {category?, done?, replied?}` re-sorts (moving to `reply` remembers the sender), hides a mail or marks it
  answered (drops a prepared draft; `false` puts the mail back).
- `POST /mail/known {emails: []}` adds phone contacts as known senders (stored only as hashes).

Needs-reply mail also appears in `GET /inbox` (`kind: "mail"`, `open: "post"`). Logs carry counts only. Config: `mail_triage.*`
(`summaries`, `unsubscribe`, `mark_read_on_archive`, `folders`, `archive_folders`, `sent_folders`, `addresses`, `known_senders`,
`redact_names`, `poll_minutes`, `keep_days`).

## Deep links: `jarvis://open/<page>[/<section>]`
Opens a page of the app (from settings replies, notifications, other apps). Card buttons with such a `url` stay in
the app; the activity also handles them as `VIEW` intents. Pages are the More page ids (`notifications`,
`appearance`, `map_style`, `language`, `customize`, `update`, `health`, `connections`, `assistant`, ...);
`connections/<card>` opens a Connections card (`calendar`, `music`, `location`, ...), `health` and
`health/training` (also `training`) open the full Health page. A notification's `open` may be `health`,
`training` or a full `jarvis://open/...` link. Mapping: `ui/EntryPoints.kt`.


## Us: bucket list and date night (`features.us`)

Only for a member of the `us` share point. Votes are private: a swipe row is visible to its owner only, the match
is computed on write and is the only thing the partner's instance ever sees.

- `GET /us/bucket` -> `{deck, matches, done}`, each a list of `{id, title, kind, link, done_at, done_note}`. `deck` = ideas
  you have not swiped yet. Never contains anyone's vote.
- `POST /us/bucket` `{title, kind?, link?}` -> `{id}` (kind: trip, restaurant, activity, try; your own vote is yes).
- `POST /us/bucket/{id}/swipe` `{vote: yes|maybe|no}` -> `{match: bool}`. Match rule: `us.bucket_match` (`yes`, or `yes_maybe`).
- `POST /us/bucket/{id}/done` `{note?, link?}` -> the item with `done_at` (only matches can be ticked off).
- `GET /us/date/proposals` -> `{proposals: [{day, start, end, title, item_id, link, hints}]}`: evenings free in your OWN
  calendar (`us.date_evening`, `us.date_days`), with bucket matches, `us.date_budget` and a weather warning hint. `link` is a
  hand-off link (map or the idea's own link); nothing is ever booked.
- `POST /us/date/ask` `{n, surprise?}` (n = 1-based proposal) -> `{text}`. Sends the partner "Date Friday? ..." with
  Yes / Other day / No; on Yes you get an "Add to calendar" confirm. `surprise: true`: the partner only gets
  "Keep Friday evening free", and your calendar entry is private (busy only).

### Who sees what (`/household/privacy`, `features.household`)

- `GET /household/privacy?lang=en|de` -> `{partner: name(s)|null, admin: name|null, you_are_admin, lang, notes: [str],
  areas: [{key, title, state: "private|partly|shared|off", others, stored}]}`. `others`: what the other person sees in
  their Jarvis; `stored`: what lies on the computer and is technically open to whoever can log in there. Areas: chat,
  mail, calendar, todos, notes, ideas, location, kitchen, mealplan, money, lists, messages, us, jokes, health, files,
  home, kiosk (show unknown keys too). `notes` also say what lies on the phone (offline copies, unsent changes, sealed
  mail replies). When something is uncertain the page says the less flattering version. Written from the running
  setup (share points this instance started with, the person's own workout switch, shared lists), see
  `household/privacy.py`; a feature that starts sharing something new must be added there. No contents, only counts.

### My to-dos on the display at home (`/household/wall`)

- `GET /household/wall` -> `{available, show}`. `available`: there is a household instance and this person is a member of the
  share `wall`; otherwise there is nothing to switch (also on `404`: an older or a single server).
- `PUT /household/wall` `{"show": bool}` -> the same; `400` for anything else. `false` deletes the published lines before it answers.
  In chat: `/wall`, `/wall on`, `/wall off`. A kiosk device gets `403`.
- For the app (not built yet): one row with a switch in Settings, shown only when `available`: "My to-dos on the display at home" /
  "Meine Aufgaben auf dem Display zu Hause", below it "Due ones, with your initial. Never private ones, bills or mail." / "Fällige, mit
  deinem Buchstaben. Nie private, Rechnungen oder Mails." Server setting, so it needs a connection.
- Whether that display may ring my phone: `GET /household/ring` -> `{available, allow}`, `PUT /household/ring` `{"allow": bool}` -> the same (`400` for
  anything else; `false` also ends a ring it asked for). `available`: member of the share `ring` with a household instance. In chat:
  `/kioskring`, `/kioskring on`, `/kioskring off`. A kiosk device gets `403`. The phone's own switch `ring.allow_others` must be on, too.
- On the household instance only, for its kiosk: `GET /kiosk/phones` -> `{people: [{id, name, badge, color, ink, state, left, wait, seen}], now}`;
  `POST /kiosk/phones` `{who: id, action: "ring"|"stop"}` -> the same, `404` for nobody who can be asked. `state`: `""`, `asked`, `ringing`
  (`left` seconds), `stopped`, `unreachable` (`seen`: epoch seconds or null), `off`, `pause` or `limit` (`wait` seconds). Live events:
  `ring.changed` `{}` (ask again) and `ring.show` `{who?}` (open the dialog; without `who`: choose).
- On the household instance `GET /todos` (kiosk) has besides the usual kiosk fields `people` `[{name, badge, color, ink, since}]`
  (empty with one person), `who` on each item and `slipped_who` (indexes into `people`), `more` (due, not listed) and `old`
  `[{name, since}]`. The event `todos.changed` `{}` tells its pages to load again.

### Presence: gone (`/us/presence*`)

Nobody's location is shared. `GET /us/presence` and `POST /us/presence/share|pause|resume` only stay for apps up to
0.8.15 and always answer `{share: false, me: {state: "off", eta_min: null, paused: false, paused_until: null},
partner: null}`; nothing is stored.

## Interests: `/interests*` (`features.interests`)

What the user follows (a club, a band, a show, a game, a tech topic, a stock ...), stored locally per instance in `interests.db`;
the other instance never sees it. Source plugins poll free public APIs with the interest's public name or id only (football:
OpenLigaDB) and a local score (no model) picks what goes into the brief's **For you** block (at most 3) and the Today feed.
Nothing about interests is ever pushed as a notification.
An interest is `{id, name, kind, kind_label, strength: 1|2|3, strength_label, watch_for[], scope: "me"|"us", origin, status:
"active"|"muted"|"suggested", muted_until: "YYYY-MM-DD"|null, spoiler, sources[], created}`. Kinds: `team`, `league`, `artist`,
`author`, `game`, `tech`, `product`, `place`, `show`, `stock`, `hobby`, `person` (public figures only).

- `GET /interests` -> `{interests: [], kinds: [{key, label}]}` (strongest first).
- `POST /interests {name, kind?, strength?, watch_for?, spoiler?, client_id?}` -> `{ok, interest}` (origin `app`; kind guessed when omitted;
  the same name again updates it). 400 on an empty name, an unknown kind or a strength outside 1..3.
- `PATCH /interests/{id} {name?, kind?, strength?, watch_for?, spoiler?, status: "active"?}` -> `{ok, interest}` (`status: active` unmutes).
- `POST /interests/{id}/mute {days: 1..365}` -> `{ok, interest}` (quiet through `muted_until`, then active again).
- `DELETE /interests/{id}[?client_id=]` -> `{ok}` (a replayed `client_id` is a no-op; a replayed add -> `{ok, duplicate}`): forget: the row and its saved events are deleted at once (the name is kept only so it is
  never suggested again).
- `GET /interests/shared` -> `{enabled, partner, shared: [{key, name, kind}], waiting: [...], declined: [...]}`: interests shared
  with the partner (needs the `us` feature and a partner; otherwise `enabled: false` and empty lists). Shared = both said yes;
  waiting = I proposed, the partner has not answered; declined = the partner said no (only "declined" crosses, no reason).
  Only name and kind of an interest I proposed ever cross; the partner's other interests never do. A shared interest has
  `scope: "us"` in `GET /interests`. Unanswered and declined proposals expire after 30 days.
- `POST /interests/{id}/share` -> `{ok, message, shared, waiting, declined}`: offer an interest as shared (409 without `us`).
- `POST /interests/shared/unshare {key}` -> `{ok, shared, waiting, declined}`: withdraw my yes (400 no key, 404 unknown).
- `POST /interests/shared/dismiss {key}` -> same shape: clean up my declined or waiting proposal.
- `POST /interests/for-you/dismiss {interest_id, title, client_id?}` -> `{ok, dismissed}`: "not interested" on a For you line; it
  stays out of `GET /interests/for-you` and the brief (400 without both fields). Idempotent.
- Offline writes: `PATCH /interests/{id}` and `POST /interests/{id}/mute` (and the dismiss above) accept an optional `client_id`;
  a repeated id is acknowledged without being applied again (last write wins by arrival, a replay never undoes a newer edit).
- `GET /interests/{id}/why` -> `{interest, rule, sources[], events: [{type, title, ts, source, url, score, strength, weight,
  freshness, nearness, passes, shown}]}`: "Why did I get this?".
- `GET /interests/live` -> `{matches: [{interest_id, interest, opponent, kickoff, started, finished, score, minute, last_goal, title}]}`:
  match-day live mode (`interests.live_enabled`): a followed club's match from `live_before_min` (15) before kick-off until the final
  whistle or `live_after_min` (120) after it, polled every `live_poll_seconds` (120). A spoiler interest only gets
  `{interest_id, interest, opponent, kickoff, started, spoiler: true}`. The My day feed carries the same match as an item with
  `live: true` (title e.g. "Example FC 1-0 Other . 30'", detail = last goal; spoiler interests: "Live - tap to reveal" with `spoiler: true`).
- `GET /interests/{id}/live` -> the full match (what "tap to reveal" fetches); 404 when no match is live. Never pushed. After the
  final whistle the card goes and the result reaches For you as usual.
- `GET /interests/for-you` -> `{items: [{interest_id, interest, kind, type, title, ts, url, source, score, ...}]}`: every current
  candidate (score >= `interests.threshold`), best first; the brief shows the top `max_for_you`.

Scoring: `strength x event weight x freshness x nearness` (weights e.g. match today 0.9, release 0.8, result 0.6, table 0.5, news 0.4;
freshness halves every 24 h). An event shown in the brief is not shown again on a later day for `dedupe_days` (30). Today feed:
items with kind `interest` for today's events scoring at least `today_threshold`. Stock/crypto interests (`interests.markets_enabled`, Yahoo quotes, no key) add `move` events (daily change of `move_pct_stock` 5 % / `move_pct_crypto` 8 %, up or down) and new 52-week highs/lows (`market_52w`); For you only, never My day. Spoiler mode replaces a result with "the result
is in". Chat: "I like X" / "ich mag X" / "follow X" / "I'm a fan of X" (one confirm card: Add · Kind · Strength · Not now; nothing
items with kind `interest` for today's events scoring at least `today_threshold`. Spoiler mode replaces a result with "Result available" (brief, My day, for-you, why);
the API items then carry `spoiler: true` and the real text in `full_title` for the app's tap-to-reveal. Chat: "I like X" / "ich mag X" / "follow X" / "I'm a fan of X" (one confirm card: Add · Kind · Strength · Not now; nothing
is saved without a tap), "forget X as interest", `/interests [add|mute|unmute|forget|why|spoiler]`, tools `interest_add`,
`interests_list`, `interest_mute`, `interest_forget`. Football: the clubs in `routines.football` are seeded once as `team` interests
(big fan) and their lines move from the Football section into For you; `/football` keeps working. Switch: `interests.enabled`.

## Files: `/library/*` (`features.files`)

One library over every file Jarvis knows: library files (uploads, reports, saved documents), scanned letters,
Lidl receipts (records, no file), contracts (their linked document gets kind `Contracts` and the provider as
sender) and the vault (locked: name, size, date only). Everything is local. The routes live under `/library`
because `/files/{id}` is the signed chat-file link. All routes need the device token. Errors are
`{"detail": "<message>"}` with 400 (refused, message is user-readable), 404 (unknown id / no file).

**Item** (every list returns these):

```json
{"id": "lib:12", "source": "library|letter|receipt|vault", "title": "Insurer letter", "kind": "Letters",
 "sender": "Insurer", "date": "2026-12-01", "year": 2026, "added": "2026-12-11T10:00:00+00:00",
 "tags": ["insurance"], "size": 48213, "mime": "application/pdf", "filename": "scan.pdf", "summary": "...",
 "locked": false, "has_file": true, "category": "paperwork",
 "needs_attention": "Deadline 2026-12-20: pay premium",
 "thumbnail_url": "/api/v1/library/lib:12/thumbnail", "download_url": "/api/v1/library/lib:12/download"}
```

`kind` is one of Letters, Receipts, Contracts, Reports, Photos, Documents, Learning, Vault, Other. `id` is
source-prefixed: `lib:<n>`, `letter:<n>` (a letter without a library copy), `receipt:<id>`, `vault:<uuid>`.
`thumbnail_url` is set for images and PDFs only (the image is generated on first request and cached; the
request may still return 404 when nothing can render the PDF: show a type icon). `download_url` is null when
`has_file` is false or `locked`. A locked item (vault) has no download here: use `/vault/items/{id}/blob`;
`has_file: false` items (receipts) are records. `needs_attention` is null or a short reason: an open
deadline, "Payment needed" / "Reply needed" on a letter, "Unread report" or "New scan" until the file is
opened (download or `POST .../seen`).

- `GET /library?kind=&sender=&year=&tag=&q=&sort=date|added|title|size&order=asc|desc&offset=0&limit=30` ->
  `{"items": [Item], "total": n, "offset": 0, "limit": 30}` (limit max 100; default order: newest/largest
  first, title A-Z). With `q` the order is relevance (unless `sort` is not `date`) and items carry
  `"snippet"` (`[match]` marks the hit).
- `GET /library/search?q=&limit=30`: same shape; full text over title, sender, tags, summary and the file's
  own text (text files, a PDF's text layer, letter summary, receipt item names) from a local SQLite FTS5
  index that updates itself (only changed files are re-read). Vault: names only.
- `GET /library/facets` -> `{"kinds": [{"name","count"}], "senders": [...], "years": [{"name": 2026, "count"}],
  "tags": [...], "total": n}`.
- `GET /library/recents?limit=20` -> `{"items": [Item]}` newest added first.
- `GET /library/attention` -> `{"items": [Item]}` everything with a `needs_attention` reason.
- `GET /library/storage` -> `{"total_bytes", "kinds": [{"kind","bytes","count"}], "trash": {"bytes","count"}}`.
- `GET /library/{id}` -> Item. `GET /library/{id}/download` -> the file (inline, marks it seen; 400 for vault).
  `GET /library/{id}/thumbnail` -> JPEG, max 320 px (404 when none). `POST /library/{id}/seen` -> `{"ok": true}`.
- `PATCH /library/{id}` body `{"title"?, "tags"?: [str], "kind"? | "category"?}` -> `{"item": Item, "undo":
  {...}}`; send `undo` back as the next PATCH body to revert. `kind` moves the file to that kind's folder
  (not `Vault`); `category` is a raw folder name (used by undo). Refused with a clear message: receipts (kept by the
  Lidl sync), letters-without-copy, moving filed letters (rename/tag work), moving vault items, renaming a vault
  item whose name is hidden.
- `DELETE /library/{id}` -> `{"ok": true, "permanent": false, "undo": {"restore": "lib:12"}}`: library files go to
  the trash (kept `library.trash_days`). A vault item is removed for good: `permanent: true`, `undo: null`;
  confirm in the UI first.
- `GET /library/trash` -> `{"items": [{"id","title","kind","size","mime","deleted_at"}]}`;
  `POST /library/{id}/restore` -> `{"ok": true, "item": Item}`; `POST /library/trash/empty` -> `{"ok": true,
  "removed": n}` (for good).
- `POST /library/{id}/ask` body `{"text"?}` -> `{"message": <chat message>}`. Starts a normal chat turn with
  that one file attached (copied to the inbox); only this file is sent to Claude, and only because the user
  asked. The reply arrives as usual over `/events`. Vault items and receipts are refused (400/404).

**Jarvis tools** (MCP server `files`): `files_find` (all sources, full text), `files_rename`, `files_move`,
`files_delete`. The three changes only *propose*: autonomy kind `files.manage` (reversible, capped at **ask**,
default ask): one card, nothing happens until the user confirms, then it is in "Jarvis did" with Undo
(rename back, move back, restore from trash). Vault items (name only, never content): rename by `name`
through the same kind; delete is its own kind `files.vault_remove` (cannot be undone, always asks).

## Background connection notification (push without Google)

The app has no FCM/UnifiedPush: it keeps one SSE connection (`EventStream`) open. Android only lets a process
do that reliably as a foreground service, and a foreground service must show a notification, so it cannot be
removed without losing pushes. The app therefore posts the quietest legal variant (Settings > Notifications >
"Quiet connection notification", default on): channel `connection_quiet` (IMPORTANCE_MIN: no status-bar icon,
collapsed at the bottom of the shade), no badge, hidden on the lock screen, title only, no time. Switching it off
uses the older `connection` channel with the explanatory second line. Logic: `notify/ConnectionNotificationLogic.kt`.
While location sharing runs, `TrackerService` is the foreground service instead (one notification, not two).
