# Jarvis companion app (Android)

Kotlin + Jetpack Compose client for the server's app API (`../docs/app-api.md`): pairing, chat with live
updates (SSE), cards and buttons, the web dashboard, status screen, a share target for files and text, an in-app
file viewer, home-screen widgets, shortcuts, quick settings tiles, voice input and voice memos, arrival and departure at your
places, notifications (own background connection) and a Health Connect sync. Android 10 or newer (minSdk 29), no
analytics. Two parts use Google Play services on the phone: the barcode scanner and the document scanner; everything else
works without them.

## Build

There is no ready-made download, in the Play Store or on the releases page, so you build the app. It needs the Android SDK
(platform 37) and JDK 17+ (Android Studio brings both).

```sh
cd android
echo "sdk.dir=$HOME/Library/Android/sdk" > local.properties   # or set ANDROID_HOME
JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home" ./gradlew assembleDebug testDebugUnitTest
```

The APK lands in `app/build/outputs/apk/debug/app-debug.apk`. It is signed with the debug key of your computer: build every
update there, because Android refuses an update with another key.

To try the app without building: the green runs of the
[CI workflow](https://github.com/FloHimself5/personal_claude_assistant/actions/workflows/ci.yml) keep an `app-debug-apk` for
14 days (needs a GitHub login). Each run has a new key, so such an app cannot be updated, only uninstalled and replaced.

## Install

Enable USB debugging on the phone, connect it, then:

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Or copy the file to the phone and open it there. Later versions need no cable: publish them to your server with
`scripts/publish_app.py`, and the app offers them with an Update button; `uv run app-pair --download` shows a QR code for
another phone ([../docs/updating.md](../docs/updating.md#the-phone-app)).

## Pairing

1. Enable the app API on the server (`app.enabled: true`) and make sure the phone is on the tailnet
   (Tailscale app connected).
2. On the server run `uv run app-pair` (or `/app pair` in Discord).
3. In the app tap **Scan QR code** and scan it. Alternatives: open the `jarvis://pair?url=…&code=…` link on
   the phone, or enter the server URL and code by hand.

The bearer token is stored encrypted with a key in the Android Keystore and is excluded from backups.
**Connections → Jarvis server → Unpair** deletes it from the phone; revoke it on the server too
(`uv run app-pair --revoke <name>`).

## Sharing

Share to **Jarvis** from any app: text and links, photos, PDFs, audio (voice memos from a recorder app), text files
and common office documents (Word/Excel/PowerPoint, OpenDocument, RTF, JSON, EPUB), one or several at once (up to
10, sent as one message). A small sheet asks for an optional note and a destination:

| Chip | Sends |
|---|---|
| **Ask Jarvis** (default) | the files plus your note as the message |
| **Save to library** | "Save this to my library." + note |
| **Job ad → JobHunt** | "Job ad: " + note / shared link |

Files are copied into the app's cache first (so a retry still works after the sharing app is gone), checked
against the server's upload cap (`GET /status` → `max_upload_bytes`), then uploaded in one `POST /upload` with a
progress bar. Network errors, 429 and 5xx are retried twice with the same `client_msg_id` (no duplicates). When
it's done the chat opens at the new message.

In the chat, the **paperclip** offers *Photo or video* (system photo picker, no storage permission), *File*
(document picker) and *Take a photo* (camera app; asks for the camera permission once). Picked files go through
the same sheet.

## Files

Tapping a file in the chat, or a download in the dashboard (library files, task reports), opens it in the app:
images (pinch to zoom), PDFs (rendered on the phone, tap a page to zoom), text and Markdown. Other types open in a
system app through the app's FileProvider. The viewer's menu has *Open with…*, *Share* and *Save to Downloads*.
Downloads are cached in the app's cache (`viewer/`, at most 100 MB, least recently viewed dropped first; Android
may clear it too). Chat links are signed and expire after 15 minutes; reopen the chat to get fresh ones.

## Widgets

### Talk to Jarvis

Ask from the home screen without opening the app. Two widgets, both resizable:

- **Talk to Jarvis (orb)** (1x1): tap it and speak.
- **Talk to Jarvis** (4x1, formerly *Ask Jarvis*): orb and mic listen, the text line opens the keyboard. A taller one also
  shows the next appointment.

A tap opens a sheet over the home screen (`widget/TalkActivity.kt`, its own task). It shows what you said, streams the
answer and plays the spoken reply. Tap the orb again to interrupt or ask a follow-up; approvals show their buttons there;
*Open in app* goes to the same conversation. Closing the sheet, pressing home or locking the phone ends listening and
speaking at once; an answer still on its way arrives in the chat. The sheet never shows over the lock screen.

The widgets show no message text unless *Notifications → Show message text on widgets* is on (off by default, applies to
the Messages widget too). On Android 16+ widgets with personal content opt out of the lock screen (`res/xml-v36`).

### Data widgets

Among others, fed by `GET /api/v1/widgets`:

- **Next up**: the next appointment (today/tomorrow), leave-by time, line and delay from the transit service;
  highlighted when delayed or cancelled.
- **Todos**: the top 5 open todos (overdue first, marked "!"); tap → sends `/todos` in the chat.
- **Job hunt**: one line from the job-hunt pipeline; tap → asks Jarvis how it's going.

There are more: Today, Board, Needs you, Scan, Shopping list, Rooms, Scenes, Agents, Messages, Parked car, Briefing,
Learn, Add expense and Quick capture. The Board shows appointment titles and no money.

**Add one**: long-press the home screen → *Widgets* → *Jarvis* → drag it onto the screen. **Refresh**: every 15 min (WorkManager, needs network), when the app opens, about 30 s after
a new Jarvis message while the background connection runs (Notifications), and when you tap ↻
(bypasses the server's 5-minute cache). Offline, the last data stays with "… · offline"; other widgets say "As of 14:05"
once their data is older than an hour.

## Shortcuts, tile and voice

- **App shortcuts** (long-press the app icon; drag one to the home screen to pin it): *Ask Jarvis* (chat with the
  keyboard open), *Voice memo* (starts recording right away: **Send** / **Cancel** in the red bar), *Send photo*
  (photo picker). "Share last screenshot" isn't offered: it would need access to all photos; share the screenshot
  from the screenshot toolbar or use *Send photo* instead.
- **Quick settings tile "Jarvis"**: pull down the quick settings, tap the pencil (edit), drag **Jarvis** into the
  active tiles. Tapping it opens the chat listening for speech.
- **Mic button** (shown while the text field is empty): **tap** = speech to text into the field (Android's
  `SpeechRecognizer`, on-device when the phone has an on-device recognizer, Android 12+), then edit and send;
  **press and hold** = record a voice memo, release to send it (AAC `.m4a`; the server transcribes it with
  whisper). Memos under a second are dropped. Asks for the microphone permission the first time.
- **Google Assistant / App Actions**: not available. App Actions (`shortcuts.xml` capabilities + built-in
  intents) only work for apps installed from the Play Store and reviewed by Google; a sideloaded APK gets none, and
  "Hey Google, ask Jarvis …" can't be routed to it. Use the tile, the pinned *Ask Jarvis* / *Voice memo*
  shortcuts or the widgets instead. (Assistant can still open the app: "Hey Google, open Jarvis".)

### Jarvis as the default assistant (0.3.17)

Jarvis registers a voice interaction service, so it can be the phone's **digital assistant**: long-press power (or the
assist gesture / headset button) shows a compact overlay and starts push-to-talk at once; the answer streams into the
overlay (same engine as the Talk widgets), **Open chat ›** continues in the app. Set it once: *More → Make Jarvis your
assistant* (opens Settings → Default digital assistant app). Limits: Samsung hides it behind **Settings → Apps →
Choose default apps → Device assistance app** (and the side key may need "Wake Bixby" set to *double press* for
long-press to reach it); some launchers or OEMs keep their own gesture. Needs the microphone permission (open Jarvis
once). `ACTION_ASSIST` on the main activity is the fallback.

### Quick capture, timers and alarms (0.3.17)

- **Quick capture** sheet (text or voice, filed by the server's local rules; answers "→ shopping ✓ Undo"): the quick
  settings tile **Capture**, the *Quick capture* app shortcut, the 1x1 **"+"** widget and the share sheet
  (**Jarvis capture**: shared text is saved at once).
- **Timers and alarms**: "set a timer for 10 minutes", "wake me at 6:45", "wake me for my first appointment" are
  executed by the clock app (permission `SET_ALARM`, no clock UI). If the app is not on screen a notification asks for
  one tap, because Android does not let a background app start the clock.

## Dashboard

**Dashboard** (More → Dashboard) shows the server's web dashboard in a WebView. The app signs it in by itself
(`POST /api/v1/dashboard-session` → one-time `/app-login` link, see `../docs/app-api.md`); the dashboard
master token never reaches the phone. When the session ends (server restart, 7 days, device revoked) the app
signs in again on the next 401, landing on the same page.

- Only pages on the server's own origin open in the tab; other links open in the system browser. JavaScript is
  on (the dashboard uses HTMX), file access and mixed content are off, no JavaScript bridge is exposed.
- Pull down to reload; the back button goes back in the dashboard's history. The page stays loaded while you
  switch tabs.
- Downloads (library files, task reports, PDFs) open in the in-app viewer (see *Files*); *Save to Downloads*
  from its menu. "Open on Mac" works as in the browser.
- The web dashboard's own nav bar is hidden inside the app (the WebView sends ` JarvisCompanion/<version>` in its
  User-Agent; the server adds `body.in-app`); the quick-link chips above the page replace it.
- **Unpair** also clears the dashboard cookie.

## Location

The app can tell your own Jarvis where you are, for routes, leave-by times, parking and lights. Nobody else sees it, not
even as "home" or "away". It is off until you switch it on under *Connections → Places*, and uses the platform's
`LocationManager`, no Google Play services.

- **Modes**: *Places only* (recommended: Jarvis learns when you arrive at or leave one of your places, no permanent
  notification), *Significant* (about every 500 m / 15 min), *Move* (about every 50 m / 1 min, for trips) and *Off*.
- **Upload**: positions and arrivals go to `/api/v1/location`. While offline they wait on the phone (up to 500, oldest
  dropped) and are sent again with growing pauses.
- **Saved places** come from the server (`GET /api/v1/zones`). *Set this place as home* saves home at the last position.
- **Pause** stops the app and the server (`/location pause`).

Permissions: location, **Allow all the time** for arrivals while the app is closed; for the continuous modes also
notifications and the battery-optimisation exemption.

### Retiring OwnTracks

1. Enable `location.enabled` on the server, pick a mode in the app and grant the permissions above.
2. Check that positions arrive: ask Jarvis "where am I?" (in *Places only* mode: arrive at or leave a place).
3. Uninstall OwnTracks. Places defined as OwnTracks regions stay known on the server (as `owntracks`
   zones); save new ones via chat or "Set this place as home". The server keeps accepting both, so you
   can switch back at any time.

## Notifications

Without Google push (FCM) the app keeps the `/events` stream open in the background itself and shows Android
notifications for new Jarvis messages while the chat is not on screen.

- **Who holds the connection**: the location foreground service when continuous location is on (one ongoing
  notification), otherwise a small "Connected to Jarvis" foreground service. It reconnects with backoff
  (2 s doubling to 5 min) and resumes with `Last-Event-ID`, so nothing is missed or shown twice; history from
  before the first connection never turns into notifications.
- **Channels**: *Messages*, *Alerts* (errors, warnings, leave-by reminders; high priority) and *Jobs* (task
  cards), picked from the server's `importance` field. Tune or mute each in Android's notification settings.
- Streaming replies notify once, when finished. Tapping opens the chat at that message. **Reply** sends an
  inline answer (`POST /chat`); up to two card buttons appear as actions (`POST /actions`; `say:` buttons send
  their text). Link buttons stay in the app.
- **Settings → Notifications**: switch the background connection off (then you only see messages in the app),
  grant the notification permission (Android 13+). Battery: the socket idles between messages (a ping every
  15 s); grant the battery-optimisation exemption (Places) so Android doesn't stop it.

## Health (Health Connect)

The app reads Health Connect (on-device, no Google account or Play services needed) and syncs it to the
server (`POST /api/v1/health`, server: `health.enabled: true`, `health.provider: app` or `auto`).

- **Read permissions**: sleep (with stages), heart rate, resting heart rate, steps, exercise, blood oxygen,
  weight and active calories, plus *history* (import data older than 30 days) and *background* reads (sync
  without opening the app) where Health Connect supports them. The only thing written
  to Health Connect are finished workouts, when you switch that on.
  Tapping "why" in the permission dialog shows the app's rationale screen.
- **Sync**: every ~3 h (WorkManager, needs network), when the app opens and with **Sync now**: per-day
  summaries for the last 7 days (sleep total/deep/REM/light/awake + bed/wake time, resting/avg/max HR, steps,
  active kcal, workouts, SpO2 average, weight), the sleep sessions with stages, 5-minute heart-rate averages
  and SpO2 samples since the last sync. Uploads are split into batches; the server stores them idempotently.
- **History import**: once, in 14-day chunks going back (up to 10 years with the history permission, else the
  30 days Health Connect allows); resumable, it continues on the next run after an interruption and stops after
  ~3 months without any data.
- **Connections → Health** shows availability (Android 14+ has Health Connect built in; older phones get an install
  link), granted permissions, the last sync and today's summary.
- **Zepp / Amazfit**: in the Zepp app enable Health Connect sync (Profile → Health Connect / third-party
  access) so the watch data reaches Health Connect.

On the server all of it goes into the long-term archive `data/health/health.db` (see `../docs/app-api.md`):
export with `uv run health-export --from 2026-01-01 --format csv` (lands in the library under `health`), ask
Jarvis about trends (`health_query`), or open the dashboard's **Health** page for charts.
